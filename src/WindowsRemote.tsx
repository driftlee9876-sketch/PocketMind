import React, {useEffect,useRef,useState} from 'react';
import {Image,NativeModules,Platform,Pressable,StyleSheet,Text,TextInput,View} from 'react-native';
import AsyncStorage from '@react-native-async-storage/async-storage';

type Peer={ID:string;name:string;platform?:string};
type Job={id:number;action:string;prompt:string;state:string;result:string;image:boolean};
type Reply={jobs?:Job[];progress?:string;id?:number;error?:string;text?:string;more?:boolean;
  prompt?:string;state?:string;image?:boolean;data?:string;next?:number};
const actions:Record<string,string>={chat:'채팅',image:'이미지 생성',downloadChat:'Qwen4 다운로드',downloadImage:'Omni 다운로드'};
const storage='pocketmind.windows-controller.host';
const native=Platform.OS==='ios'?NativeModules.PocketMindMetalPeer:NativeModules.PocketMindWorker;

async function call(host:string,body:object):Promise<Reply>{
  const result=JSON.parse(await native.wifiGpu(JSON.stringify({op:'control',id:host,body:JSON.stringify(body)})));
  if(result.error) throw Error(result.error);
  return result;
}

export function WindowsRemote({peers,trusted,pair,visible}:{peers:Peer[];trusted:string[];pair:(id:string)=>void;visible:boolean}){
  const [open,setOpen]=useState(false),[host,setHost]=useState(''),[prompt,setPrompt]=useState('');
  const [jobs,setJobs]=useState<Job[]>([]),[progress,setProgress]=useState(''),[error,setError]=useState('');
  const [detail,setDetail]=useState(''),[picture,setPicture]=useState(''),[busy,setBusy]=useState(false);
  const key=useRef<{host:string;action:string;prompt:string;key:string}|null>(null);
  const epoch=useRef(0),sending=useRef(false),restore=useRef(true);
  useEffect(()=>{let live=true;AsyncStorage.getItem(storage).then(id=>{if(live&&restore.current&&id)setHost(id);}).catch(()=>{});
    return ()=>{live=false;epoch.current++;};},[]);
  function select(id:string){
    restore.current=false;epoch.current++;key.current=null;setHost(id);setError('');setJobs([]);setPicture('');setDetail('');setProgress('');
    AsyncStorage.setItem(storage,id).catch(()=>{});
  }
  useEffect(()=>{
    if(!host||!open||!visible)return;
    let live=true;let timer:ReturnType<typeof setTimeout>;
    async function poll(){
      try{const r=await call(host,{op:'status'});if(live){setJobs(r.jobs||[]);setProgress(r.progress||'');setError('');}}
      catch(e){if(live)setError(e instanceof Error?e.message:'주 PC에 연결할 수 없어요.');}
      finally{if(live)timer=setTimeout(poll,2500);}
    }
    void poll();return ()=>{live=false;clearTimeout(timer);epoch.current++;};
  },[host,open,visible]);
  async function run(fn:(valid:()=>boolean)=>Promise<void>){
    if(sending.current)return;
    const n=epoch.current,valid=()=>epoch.current===n;
    sending.current=true;setBusy(true);setError('');
    try{await fn(valid);}
    catch(e){if(valid())setError(e instanceof Error?e.message:'명령을 처리하지 못했어요.');}
    finally{sending.current=false;setBusy(false);}
  }
  function submit(action:string){
    const value=(action==='chat'||action==='image')?prompt.trim():'';
    void run(async valid=>{
      let last=key.current;
      if(!last||last.prompt!==value||last.host!==host||last.action!==action){
        last={host,action,prompt:value,key:Date.now().toString(36)+'-'+Math.random().toString(36).slice(2)};
        key.current=last;
      }
      const r=await call(host,{op:'submit',action,prompt:value,key:last.key});
      if(valid()){key.current=null;if(value)setPrompt('');setDetail('주 PC에 작업 #'+r.id+'를 저장했어요.');setPicture('');}
    });
  }
  function read(id:number){
    void run(async valid=>{
      setPicture('');let offset=0,text='',title='',hasImage=false;
      for(;;){
        const r=await call(host,{op:'detail',id,offset});if(!valid())return;
        text+=r.text||'';title=r.prompt||'';hasImage=!!r.image;
        if(!r.more)break;
        offset+=12000;
      }
      setDetail([title,text].filter(Boolean).join('\n\n'));
      if(hasImage){
        let next=0;const chunks:string[]=[];
        for(;;){
          const r=await call(host,{op:'image',id,offset:next});if(!valid())return;
          if(!r.data||!r.next||r.next<=next||r.next>16*1024*1024)throw Error('PC에 저장된 이미지 크기를 확인하세요.');
          chunks.push(r.data);next=r.next;if(!r.more)break;
        }
        setPicture('data:image/png;base64,'+chunks.join(''));
      }
    });
  }
  function button(label:string,onPress:()=>void,disabled=false){
    return <Pressable key={label} accessibilityRole="button" disabled={disabled} style={[styles.button,disabled&&styles.dim]} onPress={onPress}><Text style={styles.text}>{label}</Text></Pressable>;
  }
  return <View style={styles.section}>{button(open?'Windows 주 PC 원격 제어 닫기':'Windows 주 PC 원격 제어',()=>setOpen(!open))}
    {open&&<><Text style={styles.hint}>주 PC의 GPU 그룹 창에서 모바일 원격 제어를 켜세요. 모델, 대화 기록과 생성 파일은 주 PC에 저장돼요.</Text>
      {peers.filter(p=>p.platform==='Windows'||p.platform==='PocketMind'||p.platform==='Tailscale').map(p=>button(
        (host===p.ID?'✓ ':'')+p.name+(trusted.includes(p.ID)?'':' · 페어링'),()=>trusted.includes(p.ID)?select(p.ID):pair(p.ID),busy))}
      {!host&&<Text style={styles.hint}>같은 Wi-Fi에서 Windows를 찾거나 ‘다른 Wi-Fi에서 연결’에 주 PC 초대를 붙여넣으세요.</Text>}
      {!!host&&<><TextInput multiline maxLength={8000} placeholder="주 PC에서 실행할 명령" placeholderTextColor="#aaa" value={prompt} onChangeText={setPrompt} style={styles.input}/>
        <View style={styles.row}>{Object.entries(actions).map(([a,label])=>button(label,()=>submit(a),busy||((a==='chat'||a==='image')&&!prompt.trim())))}</View>
        {!!progress&&<Text style={styles.hint}>{progress}</Text>}
        {jobs.map(job=><View key={job.id} style={styles.row}>{button('#'+job.id+' '+job.state+' · '+(job.prompt||actions[job.action]),()=>read(job.id),busy)}
          {(job.state==='대기'||job.state==='실행 중')&&button('취소',()=>{void run(async()=>{await call(host,{op:'cancel',id:job.id});});},busy)}</View>)}
        {!!detail&&<Text selectable style={styles.text}>{detail}</Text>}
        {!!picture&&<Image source={{uri:picture}} resizeMode="contain" style={styles.image}/>}</>}
      {!!error&&<Text accessibilityLiveRegion="polite" style={styles.hint}>{error}</Text>}</>}
    </View>;
}
const styles=StyleSheet.create({section:{paddingVertical:8},button:{padding:9,borderRadius:8,backgroundColor:'#333',margin:2},
  text:{color:'#fff'},hint:{color:'#bbb',marginVertical:5},input:{color:'#fff',backgroundColor:'#282828',padding:12,minHeight:60},
  row:{flexDirection:'row',flexWrap:'wrap',alignItems:'center'},image:{width:'100%',height:300},dim:{opacity:0.45}});
