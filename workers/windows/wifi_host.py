"""Run a PC GGUF with paired PocketMind GPU donors over the private network."""
import contextlib
import ipaddress
import json
import os
from pathlib import Path
import queue
import re
import socket
import threading
from desktop_chat import DesktopChat
from remote_host import RemoteHost

from wifi_offer import Transport, interfaces

SERVICE = "_pmgpu._tcp.local."


def mesh_peer(invite, local):
    parts = invite.strip().split("|")
    if len(parts) != 3 or parts[0] != "pmgpu1" or not re.fullmatch(r"[A-Za-z0-9_-]{43}", parts[2]):
        raise ValueError("원격 GPU 초대를 확인하세요.")
    if not local.get("Mesh") or ipaddress.ip_address(parts[1]) not in ipaddress.ip_network("100.64.0.0/10"):
        raise ValueError("두 기기에서 같은 Tailscale 네트워크를 선택하세요.")
    return dict(local, IP=parts[1], ID=parts[2], Port=47832)


def open_host(root, bundle, executable, model, loaded_model, chat_spec):
    import tkinter as tk
    from tkinter import filedialog, ttk
    from zeroconf import IPVersion, ServiceBrowser, ServiceListener, Zeroconf

    window = tk.Toplevel(root)
    window.title("PocketMind · Wi-Fi GPU로 대화")
    frame = ttk.Frame(window, padding=12)
    frame.pack(fill="both", expand=True)
    routes = interfaces()
    choice = tk.StringVar(value=next(iter(routes), ""))
    selector = ttk.Combobox(frame,textvariable=choice,values=list(routes),state="readonly")
    selector.pack(fill="x")
    status = tk.StringVar(value="연결할 네트워크를 선택하고 기기를 찾으세요.")
    notices = queue.Queue()
    peers = {}
    peer_keys = []
    base = Path(os.environ.get("LOCALAPPDATA",str(Path.home()))) / "PocketMind"
    saved_group = base / "host-gpu-group.json"
    try:
        preferred = json.loads(saved_group.read_text(encoding="utf-8"))
    except (ValueError,OSError):
        preferred = []
    remote_ids = []
    session = None
    active = False
    closed = False
    generation = 0
    zc = browser = pending = None
    stopped = threading.Event()
    try:
        transport = Transport(bundle)
    except Exception as exc:
        status.set(str(exc))
        return window
    listing = tk.Listbox(frame, selectmode="extended", exportselection=False, height=4)
    ttk.Label(frame, text="Ctrl을 누른 채 갤탭과 아이폰을 선택하면 PC와 함께 한 모델을 실행해요.").pack(anchor="w")
    listing.pack(fill="x")
    invite = tk.StringVar()
    ttk.Entry(frame,textvariable=invite).pack(fill="x")

    def redraw():
        chosen = {peer_keys[i] for i in listing.curselection()}
        by_id = {}
        for key, (_, endpoint) in peers.items():
            if endpoint["ID"] not in by_id or endpoint.get("near"):
                by_id[endpoint["ID"]] = key
        peer_keys[:] = list(by_id.values())
        listing.delete(0,"end")
        state = transport.call("status")
        trusted = state["trusted"]
        for i, key in enumerate(peer_keys):
            name, endpoint = peers[key]
            group = endpoint.get("Group","")
            if group:
                name = ("내 그룹" if group==state["group"] else "주변 그룹")+" "+group[:6]+" · "+name
            listing.insert("end",f"{name} · {endpoint.get('IP','인터넷')} · " + ("승인됨" if endpoint["ID"] in trusted or (state["group"] and state["group"]==endpoint.get("Group")) else "처음 연결"))
            if key in chosen or endpoint["ID"] in preferred:
                listing.selection_set(i)

    def stop_browse():
        nonlocal browser,zc,generation
        generation += 1
        if browser:
            browser.cancel()
        if zc:
            zc.close()
        browser = zc = None

    def browse():
        if active:
            raise ValueError("기기를 바꾸려면 실행 중인 모델을 먼저 중지하세요.")
        stop_browse()
        peers.clear()
        for endpoint in transport.call("status")["internetPeers"]:
            peers[endpoint["ID"]] = (endpoint["name"],endpoint)
        redraw()
        local = routes[choice.get()]
        if local.get("Mesh") or local.get("Internet"):
            status.set("갤탭의 원격 GPU 초대를 붙여넣고 추가하세요.")
            return
        own=transport.call("status")["id"]
        epoch = generation
        class Listener(ServiceListener):
            def remove_service(self, client, kind, name):
                notices.put(("lost",(epoch,name)))
            def add_service(self, client, kind, name):
                info = client.get_service_info(kind,name,timeout=2500)
                if not info:
                    return
                pin = info.properties.get(b"id",b"").decode("ascii",errors="ignore")
                if pin==own or not re.fullmatch(r"[A-Za-z0-9_-]{43}",pin):
                    return
                network = ipaddress.ip_network(f"{local['Local']}/{local['Prefix']}",strict=False)
                for addr in info.parsed_addresses(IPVersion.V4Only):
                    if ipaddress.ip_address(addr) in network:
                        endpoint = dict(local,IP=addr,ID=pin,Port=info.port,Group=info.properties.get(b"group",b"").decode("ascii",errors="ignore"),near=b"near" in info.properties)
                        notices.put(("found",(epoch,name,endpoint)))
                        return
            update_service = add_service
        zc = Zeroconf(interfaces=[local["Local"]],ip_version=IPVersion.V4Only)
        browser = ServiceBrowser(zc,SERVICE,Listener())
        status.set("같은 Wi-Fi에서 PocketMind가 열린 기기와 그룹을 찾고 있어요.")

    def add_remote():
        if active:
            raise ValueError("모델 실행을 먼저 중지하세요.")
        value = invite.get().strip()
        endpoint = transport.call("importInternet",Value=value) if value.startswith("pmgpu2|") else mesh_peer(value,routes[choice.get()])
        peers[endpoint["ID"]] = ("원격 GPU",endpoint)
        redraw()

    def selected(optional=False):
        result = [peers[peer_keys[i]][1] for i in listing.curselection()]
        if not result and not optional:
            raise ValueError("목록에서 연산을 제공할 기기를 선택하세요.")
        return result

    def pair():
        donors = selected()
        if active or len(donors)!=1:
            raise ValueError("처음 연결할 기기 한 대를 선택하세요.")
        transport.call("pair",Endpoint=donors[0])

    otp=tk.StringVar()
    ttk.Entry(frame,textvariable=otp).pack(fill="x")

    def vote(accept):
        if pending:
            if accept:
                transport.call("enter",Challenge=pending["id"],Value=otp.get())
            else:
                transport.call("vote",Challenge=pending["id"],Accept=False)
            otp.set("")

    def start(donors=None):
        nonlocal active,model
        if active:
            stopped.set()
            return
        if donors is None:
            donors = selected(optional=True)
        if not Path(model).is_file():
            model = filedialog.askopenfilename(parent=window,filetypes=[("GGUF","*.gguf")])
        if not model:
            return
        if not Path(executable).is_file():
            raise ValueError("기본 창에서 llama-server.exe를 선택하고 다시 여세요.")
        # The bundled Windows runtime has 16 backend slots, including local GPU and CPU.
        if len(donors)>14:
            raise ValueError("이 Windows 실행기는 보조 GPU를 최대 14대까지 지원해요.")
        bridges = transport.call("bridges",Endpoints=donors)["bridges"] if donors else []
        stopped.clear()
        active = True
        status.set("보조 GPU에 모델 레이어를 올리고 있어요…")
        def run():
            try:
                progress = (lambda: transport.call("status")["relayBytes"]) if any(p.get("Relay") for p in donors) else None
                with loaded_model(executable,model,bridges,stopped,allow_remote_only=True,relay_progress=progress) as (port,token,devices,process):
                    notices.put(("ready",(port,token,devices)))
                    while not stopped.wait(.5):
                        if process.poll() is not None:
                            raise RuntimeError("모델 또는 GPU 연결이 종료됐어요.")
            except Exception as exc:
                notices.put(("error",str(exc)))
            finally:
                transport.call("stop")
                notices.put(("ended",None))
        threading.Thread(target=run).start()

    def group_image():
        if active:
            raise ValueError("채팅 모델을 중지하고 이미지 생성에 사용할 GPU를 선택하세요.")
        donors = selected()
        desktop.media("image", image_group=group_bridges(donors))

    def group_bridges(donors):
        @contextlib.contextmanager
        def bridges():
            try:
                endpoints = transport.call("bridges", Endpoints=donors)["bridges"]
                if len(endpoints) != len(donors) or len(set(endpoints)) != len(donors):
                    raise ValueError("선택한 기기의 전용 GPU 연결을 모두 열 수 없어요.")
                yield endpoints
            finally:
                transport.call("stop")

        return bridges

    def prepare_remote(action, cached, attempted):
        nonlocal model
        if action == "chat" and session:
            return session,None,False
        if active:
            if action=="image" and not stopped.is_set():
                stopped.set()
            return None,None,True
        if action=="chat" and attempted:
            raise ValueError(status.get() or "주 PC가 모델을 시작하지 못했어요.")
        available = {p["ID"]:p for _,p in peers.values()}
        if any(key not in available for key in remote_ids):
            raise ValueError("저장된 GPU 그룹의 모든 기기에서 PocketMind를 열어 주세요.")
        donors = [available[key] for key in remote_ids]
        if action=="image":
            return None,group_bridges(donors) if donors else None,False
        if not Path(model).is_file():
            if not cached.is_file():
                raise ValueError("주 PC에 채팅 모델을 먼저 받거나 PC에서 GGUF를 선택하세요.")
            model=str(cached)
        start(donors)
        return None,None,True

    def save_selection(_):
        nonlocal preferred
        preferred=[p["ID"] for p in selected(optional=True)]
    listing.bind("<<ListboxSelect>>",save_selection)

    def guard(fn):
        def clicked():
            try:
                fn()
            except Exception as exc:
                status.set(str(exc))
        return clicked
    for title, fn in [("주변 GPU 찾기",browse),("원격 초대 추가",add_remote),("선택한 기기와 페어링",pair),
                      ("상대 코드 입력 · 연결",lambda:vote(True)),("거절",lambda:vote(False)),("모델 시작 / 중지",start),
                      ("선택한 GPU로 Qwen 이미지 생성",group_image)]:
        ttk.Button(frame,text=title,command=guard(fn)).pack(fill="x")
    def toggle_setup():
        if frame.winfo_manager():
            frame.pack_forget()
        else:
            frame.pack(before=desktop.frame,fill="x")
    toolbar=ttk.Frame(window)
    toolbar.pack(before=frame,fill="x")
    ttk.Button(toolbar,text="GPU 연결 설정",command=toggle_setup).pack(side="left")
    ttk.Label(toolbar,textvariable=status,wraplength=450).pack(side="left")
    window.geometry("760x760")
    desktop=DesktopChat(window,lambda:session,status,bundle)
    remote = RemoteHost(base,bundle,transport,chat_spec,prepare_remote,lambda: bool(desktop.task))
    remote_label=tk.StringVar(value="모바일 원격 제어 켜기")
    internet=tk.BooleanVar(value=False)
    def toggle_remote():
        nonlocal remote_ids
        if not remote.enabled:
            remote_ids=list(preferred)
            tmp=saved_group.with_suffix(".tmp")
            tmp.write_text(json.dumps(remote_ids),encoding="utf-8")
            tmp.replace(saved_group)
        remote.toggle(internet.get())
        remote_label.set("모바일 원격 제어 끄기" if remote.enabled else "모바일 원격 제어 켜기")
        status.set(f"원격 제어 켜짐 · 주 PC + 보조 {len(remote_ids)}대" if remote.enabled else "원격 제어 꺼짐")
    def copy_control():
        if not remote.invite:
            raise ValueError("다른 네트워크 허용을 선택하고 원격 제어를 켠 뒤 중계 연결을 기다려 주세요.")
        root.clipboard_clear();root.clipboard_append(remote.invite);status.set("모바일용 주 PC 초대를 복사했어요.")
    panel=ttk.Frame(window)
    panel.pack(before=desktop.frame,fill="x")
    ttk.Checkbutton(panel,text="다른 네트워크 허용",variable=internet).pack(side="left")
    ttk.Button(panel,textvariable=remote_label,command=guard(toggle_remote)).pack(side="left")
    ttk.Button(panel,text="주 PC 초대 복사",command=guard(copy_control)).pack(side="left")
    def show_jobs():
        view=tk.Toplevel(window);view.title("주 PC 원격 작업")
        box=tk.Text(view,wrap="word");box.pack(fill="both",expand=True)
        for row in remote.jobs.overview():
            result=remote.jobs.db.execute("SELECT prompt,result,image FROM jobs WHERE id=?",(row["id"],)).fetchone()
            box.insert("end",f"#{row['id']} · {row['state']} · {row['action']}\n{result['prompt']}\n{result['result']}\n{result['image']}\n\n")
        box.configure(state="disabled")
    ttk.Button(panel,text="원격 작업 기록",command=show_jobs).pack(side="left")
    selector.bind("<<ComboboxSelected>>",lambda _:guard(browse)())
    last_trust = set()
    def poll():
        nonlocal pending,active,session,last_trust
        if closed:
            return
        while not notices.empty():
            kind,data = notices.get()
            if kind in ("found","lost"):
                if data[0]!=generation:
                    continue
                if kind=="found":
                    peers[data[1]]=(data[1].removesuffix("."+SERVICE),data[2])
                else:
                    peers.pop(data[1],None)
                redraw()
            elif kind=="ready":
                session=data
                frame.pack_forget()
                status.set("모델 실행 중 · "+", ".join(data[2]))
            elif kind=="error":
                status.set(data)
            elif kind=="ended":
                session=None
                active=False
                if desktop.task: desktop.task.stop()
                if stopped.is_set():
                    status.set("모델 실행을 중지했어요.")
        try:
            remote.tick()
        except (ValueError,OSError) as exc:
            status.set(str(exc))
        state=transport.call("status")
        pending=state.get("pending")
        if pending:
            status.set("내 코드 · "+pending["code"])
        elif state.get("issue"):
            status.set(state["issue"])
        if last_trust!=set(state["trusted"]):
            last_trust=set(state["trusted"])
            redraw()
            if not active:
                status.set("기기 승인이 저장됐어요. 목록에서 선택하고 모델을 시작하세요.")
        window.after(450,poll)
    def cleanup(event):
        nonlocal closed
        if event.widget==window and not closed:
            closed=True
            remote.close()
            stopped.set()
            stop_browse()
            transport.call("stop")
    def close():
        if active:
            stopped.set()
            status.set("모델과 연결을 정리하는 중…")
            window.after(150,close)
        else:
            desktop.close()
            window.destroy()
    window.protocol("WM_DELETE_WINDOW",close)
    window.bind("<Destroy>",cleanup)
    guard(browse)()
    poll()
    return window
