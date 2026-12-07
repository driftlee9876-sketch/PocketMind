"""Windows-owned PocketMind queue. Network clients submit app actions by name."""
import base64
import contextlib
import json
from pathlib import Path
import queue
import re
import sqlite3
import subprocess
import threading

from desktop_chat import Completion
from desktop_media import FLAGS, download, image_devices, model_folder, omni_command


class Jobs:
    def __init__(self, base):
        self.base = Path(base)
        self.base.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(self.base / "remote-jobs.sqlite3")
        self.db.row_factory = sqlite3.Row
        with self.db:
            self.db.execute("""CREATE TABLE IF NOT EXISTS jobs (
                id INTEGER PRIMARY KEY, peer TEXT, request TEXT, action TEXT, prompt TEXT,
                state TEXT, result TEXT DEFAULT '', image TEXT DEFAULT '', UNIQUE(peer,request))""")
            self.db.execute("UPDATE jobs SET state='중단',result='Windows가 종료됐어요.' WHERE state='실행 중'")

    def submit(self, peer, body):
        action, prompt, key = body.get("action"), body.get("prompt", ""), body.get("key", "")
        if action not in ("chat", "image", "downloadChat", "downloadImage"):
            raise ValueError("지원하지 않는 작업이에요.")
        if not isinstance(key, str) or not re.fullmatch(r"[A-Za-z0-9_-]{8,80}", key):
            raise ValueError("요청 번호를 확인하세요.")
        if not isinstance(prompt, str) or len(prompt) > 8000 or (action in ("chat","image") and not prompt.strip()):
            raise ValueError("명령은 1~8000자로 입력하세요.")
        with self.db:
            prior = self.db.execute("SELECT * FROM jobs WHERE peer=? AND request=?", (peer,key)).fetchone()
            if prior:
                if (prior["action"],prior["prompt"]) != (action,prompt):
                    raise ValueError("요청 번호가 이미 사용됐어요.")
                return prior["id"]
            if self.db.execute("SELECT COUNT(*) FROM jobs WHERE state='대기'").fetchone()[0] >= 40:
                raise ValueError("대기열이 가득 찼어요.")
            return self.db.execute("INSERT INTO jobs(peer,request,action,prompt,state) VALUES(?,?,?,?,'대기')",
                                   (peer,key,action,prompt)).lastrowid

    def update(self, job, state, result="", image=""):
        with self.db:
            self.db.execute("UPDATE jobs SET state=?,result=?,image=? WHERE id=?", (state,result,image,job))

    def overview(self):
        return [dict(r) for r in self.db.execute("""SELECT id,action,substr(prompt,1,100) AS prompt,state,
            substr(result,1,160) AS result,image!='' AS image FROM jobs ORDER BY id DESC LIMIT 30""")]

    def detail(self, job, offset):
        row = self.db.execute("SELECT * FROM jobs WHERE id=?", (job,)).fetchone()
        if not row or not isinstance(offset,int) or offset<0:
            raise ValueError("작업 번호를 확인하세요.")
        return {"id":job, "prompt":row["prompt"], "text":row["result"][offset:offset+12000],
                "more":offset+12000<len(row["result"]), "image":bool(row["image"]), "state":row["state"]}

    def image(self, job, offset):
        row=self.db.execute("SELECT image FROM jobs WHERE id=? AND state='완료'", (job,)).fetchone()
        if not row or not row["image"] or not isinstance(offset,int) or offset<0:
            raise ValueError("이미지가 준비되지 않았어요.")
        path=self.base / "chat-images" / Path(row["image"]).name
        with path.open("rb") as f:
            f.seek(offset);data=f.read(96*1024)
        return {"data":base64.b64encode(data).decode("ascii"),"next":offset+len(data),
                "more":offset+len(data)<path.stat().st_size}


class RemoteHost:
    def __init__(self, base, bundle, transport, spec, prepare, local_busy):
        self.jobs=Jobs(base)
        self.transport=transport
        self.runtime=Path(bundle)/"media"
        self.spec=spec
        self.prepare=prepare
        self.local_busy=local_busy
        self.current=None
        self.started=False
        self.worker=None
        self.cancelled=threading.Event()
        self.events=queue.Queue()
        self.progress=""
        self.invite=""
        self.enabled=False
        self.stop_io=None

    def toggle(self, internet=False):
        if self.enabled:
            self.transport.call("controlOff")
            self.enabled=False
            self.invite=""
        else:
            self.transport.call("controlOn",Accept=internet)
            self.enabled=True

    def request(self, peer, body):
        op=body.get("op")
        if op=="status":
            return {"jobs":self.jobs.overview(),"progress":self.progress}
        if op=="submit":
            return {"id":self.jobs.submit(peer,body)}
        job=body.get("id")
        if not isinstance(job,int):
            raise ValueError("작업 번호가 필요해요.")
        if op=="detail":
            return self.jobs.detail(job,body.get("offset",0))
        if op=="image":
            return self.jobs.image(job,body.get("offset",0))
        if op=="cancel":
            if self.current and self.current["id"]==job:
                self.cancelled.set()
                if self.stop_io:
                    self.stop_io()
            else:
                with self.jobs.db:
                    self.jobs.db.execute("UPDATE jobs SET state='취소' WHERE id=? AND state='대기'",(job,))
            return {"ok":True}
        raise ValueError("지원하지 않는 명령이에요.")

    def tick(self):
        if self.enabled:
            inbox=self.transport.call("controlPoll")
            self.invite=inbox["invite"]
            for msg in inbox.get("requests") or []:
                try:
                    result=self.request(msg["peer"],json.loads(msg["body"]))
                except (AttributeError,ValueError,OSError,sqlite3.Error) as exc:
                    result={"error":str(exc)}
                self.transport.call("controlReply",RequestID=msg["id"],Value=json.dumps(result,ensure_ascii=False))
        while not self.events.empty():
            kind,value=self.events.get_nowait()
            if kind=="progress":
                self.progress=value
            elif kind=="end":
                state,text,image=value
                self.jobs.update(self.current["id"],state,text,image)
                self.current=self.worker=self.stop_io=None
                self.progress=""
        if self.worker is not None or self.local_busy():
            return
        if self.current is None:
            row=self.jobs.db.execute("SELECT * FROM jobs WHERE state='대기' ORDER BY id LIMIT 1").fetchone()
            if not row or not self.enabled:
                return
            self.current=dict(row)
            self.cancelled.clear()
            self.started=False
            self.jobs.update(row["id"],"실행 중")
        try:
            row=self.current
            if self.cancelled.is_set():
                self.events.put(("end",("취소","","")));return
            spec=self.spec if row["action"] in ("chat","downloadChat") else json.loads((self.runtime/"qwen-image.json").read_text(encoding="utf-8"))
            base=self.jobs.base / ("models" if spec is self.spec else "media-models")
            directory=model_folder(base,spec)
            session=group=None
            history=[]
            if row["action"] in ("chat","image"):
                session,group,waiting=self.prepare(row["action"],directory/spec["files"][0]["path"],self.started)
                self.started=True
                if waiting:
                    self.progress="주 PC에서 모델과 GPU 그룹을 준비하고 있어요.";return
            if row["action"]=="chat":
                history=list(reversed(self.jobs.db.execute("""SELECT prompt,result FROM jobs WHERE action='chat'
                       AND state='완료' AND id<? ORDER BY id DESC LIMIT 8""",(row["id"],)).fetchall()))
            self.worker=threading.Thread(target=self.run,args=(row,base,spec,session,group,history),daemon=True)
            self.worker.start()
        except Exception as exc:
            self.events.put(("end",("실패",str(exc),"")))

    def run(self,row,base,spec,session,group,history):
        out=None
        def progress(s):
            self.events.put(("progress",s))
        try:
            action=row["action"]
            result=""
            if action.startswith("download"):
                last=None
                def report(value):
                    nonlocal last
                    if last!=value:
                        progress(value);last=value
                download(base,spec,self.cancelled,report)
                result=spec.get("name","Qwen4")+" · 주 PC에 저장했어요."
            elif action=="chat":
                messages=[]
                for pair in history:
                    messages.extend([{"role":"user","content":pair["prompt"]},{"role":"assistant","content":pair["result"]}])
                messages.append({"role":"user","content":row["prompt"]})
                chat=Completion(session[0])
                self.stop_io=chat.stop
                if self.cancelled.is_set():
                    chat.stop()
                parts=[]
                class Stream:
                    def put(_, event):
                        _,kind,value=event
                        if kind=="error":raise RuntimeError(value)
                        if kind=="text":parts.append(value)
                chat.run(session[1],messages,Stream(),remote=True)
                result="".join(parts)
                if not result and not self.cancelled.is_set():
                    raise ValueError("모델이 빈 응답을 보냈어요.")
            else:
                directory=model_folder(base,spec)
                if not (directory/"ready").is_file():
                    raise ValueError("먼저 주 PC에 이미지 모델을 다운로드하세요.")
                out=self.jobs.base/"chat-images"/("remote-"+str(row["id"])+".png")
                out.parent.mkdir(exist_ok=True)
                args=omni_command(self.runtime,directory,row["prompt"],out)
                with group() if group else contextlib.nullcontext([]) as bridges:
                    if bridges:
                        rpc=["--rpc-servers",",".join(bridges)]
                        probe=subprocess.run([args[0],*rpc,"--list-devices"],capture_output=True,text=True,
                                             encoding="utf-8",errors="replace",check=True,timeout=90,creationflags=FLAGS)
                        args.extend([*rpc,"--backend",image_devices(probe.stdout,bridges)])
                    if not self.cancelled.is_set():
                        with subprocess.Popen(args,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,creationflags=FLAGS) as process:
                            self.stop_io=process.terminate
                            if self.cancelled.is_set():process.terminate()
                            if process.wait() or not out.is_file():raise ValueError("이미지 생성에 실패했어요. GPU 메모리와 연결을 확인하세요.")
                result="주 PC에 이미지 저장 완료"
            final=("완료",result,out.name if out else "")
        except Exception as exc:
            final=("실패",str(exc),"")
        finally:
            self.stop_io=None
        if self.cancelled.is_set():
            final=("취소","","")
        if out and final[0]!="완료":out.unlink(missing_ok=True)
        self.events.put(("end",final))

    def close(self):
        if self.enabled:self.toggle()
        self.cancelled.set()
        if self.stop_io:self.stop_io()
        self.jobs.db.close()
