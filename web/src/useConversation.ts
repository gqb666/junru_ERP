import {useCallback,useEffect,useRef,useState} from 'react'
import {api,asMsg,fresh,useApp,type ChatSource,type ChatStep,type ChatThread} from './domain'

export type Message=ChatThread['messages'][number]
export type Attempt=Message&{error:string;stopped:boolean;selection:string;fileId?:string;startedAt:number;replyMs?:number}
type Update=
 | {type:'step';step:ChatStep}
 | {type:'progress';id:string;text:string}
 | {type:'reply';duration_ms:number}
 | {type:'delta';text:string}
 | {type:'reset'}
 | {type:'error';message:string}
 | {type:'done';thread_id:string;sources:ChatSource[];skill:string;model:string;month:string;steps:ChatStep[]}

function authError(status:number){
 if(status===401||status===428)window.dispatchEvent(new CustomEvent('auth-reset',{detail:status}))
}

// The ReadableStream may split both UTF-8 text and event boundaries anywhere.
async function readReply(base:string,body:object,signal:AbortSignal,emit:(event:Update)=>void){
 const response=await fetch('/api/'+base+'stream',{method:'POST',credentials:'same-origin',cache:'no-store',
  headers:{'X-Junru':'workspace','Content-Type':'application/json',Accept:'text/event-stream'},
  signal,body:JSON.stringify(body)})
 if(!response.ok){
  authError(response.status)
  const result=await response.json().catch(()=>null)
  throw new Error(result?.error||'暂时无法发送，请稍后重试')
 }
 if(!response.body)throw new Error('没有收到回复，请重试')
 const reader=response.body.getReader(),decoder=new TextDecoder()
 let buffered=''
 try{
  while(!signal.aborted){
   const {value,done}=await reader.read()
   buffered+=decoder.decode(value,{stream:!done})
   const chunks=buffered.split(/\r?\n\r?\n/)
   buffered=done?'':chunks.pop()||''
   for(const chunk of chunks){
    const line=chunk.split(/\r?\n/).filter(v=>v.startsWith('data:')).map(v=>v.slice(5).trimStart()).join('\n')
    if(!line)continue
    let event:Update
    try{event=JSON.parse(line)}catch{throw new Error('回复格式异常，请重新提问')}
    if(event.type==='error')throw new Error(event.message||'未能完成本次查询')
    emit(event)
    if(event.type==='done')return
   }
   if(done)throw new Error('连接中断，回复尚未完成')
  }
 }finally{await reader.cancel().catch(()=>{})}
}


export function useConversation(startBlank=false){
 const {data:d,notice,can,chatMonth,route}=useApp()
 const shop=route==='agent1688'
 const base=shop?'chat/1688/':'chat/'
 const {model}=d
 const [threads,setThreads]=useState<ChatThread[]>([]),[current,openThread]=useState('')
 const [error,setError]=useState(''),[fetching,load]=useState(true),[deleting,remove]=useState(false)
 const [attempt,setAttempt]=useState<Attempt>(),[busy,run]=useState(false)
 const controller=useRef<AbortController|null>(null),seq=useRef(0)
 const selected=threads.find(t=>t.id===current)
 const locked=busy||deleting||fetching
 const freshEntry=useRef(startBlank)
 const storageKey=(shop?'junru:1688:':'junru:chat:')+d.identity.id+':'+(shop?d.shop_chat_scope:d.chat_scope)
 function remember(id:string){
  try{if(id)sessionStorage.setItem(storageKey,id);else sessionStorage.removeItem(storageKey)}catch{}
 }
 const history=useCallback(async()=>{
  const request=++seq.current
  load(true);setError('')
  try{
   const {threads:records}=await api<{threads:ChatThread[]}>(base+'history')
   if(request!==seq.current)return
   let last=''
   try{last=sessionStorage.getItem(storageKey)||''}catch{}
   if(freshEntry.current){freshEntry.current=false;last='';remember('')}
   setThreads(records)
   openThread(records.some(t=>t.id===last)?last:'')
  }catch(e){if(request===seq.current)setError(asMsg(e))}
  finally{if(request===seq.current)load(false)}
 },[storageKey])
 useEffect(()=>{
  void history()
  return()=>{seq.current++;controller.current?.abort();controller.current=null}
 },[history])
 function select(id:string){
  if(locked)return
  openThread(id);remember(id);setAttempt(undefined)
 }
 async function deleteThread(id:string){
  if(locked)return
  remove(true)
  try{
   await api(base+'delete',{id})
   setThreads(rows=>rows.filter(t=>t.id!==id))
   if(id===current)select('')
   notice('已删除会话')
  }catch(e){notice(asMsg(e),true)}finally{remove(false)}
 }
 async function send(value:string,selection='',skill='',fileId?:string){
  if(locked||controller.current||!can(shop?'shop_chat':'chat')||!value.trim()||model.mode!=='remote')return
  const ac=new AbortController()
  controller.current=ac
  seq.current++;load(false)
  const turn:Attempt={question:value,fileId,selection,skill,month:chatMonth,model:model.model,answer:'',sources:[],error:'',stopped:false,
    steps:[],startedAt:performance.now(),renderKey:fresh()}
  const request={text:value,file_id:fileId,month:chatMonth,skill:selection,policy:[model.id,model.version,model.provider_version],
    thread_id:current,key:fresh()}
  setAttempt({...turn});run(true)
  let frame=0,timeout=0,expired=false,finished=false
  const schedule=()=>{
   if(frame)return
   frame=window.requestAnimationFrame(()=>{
    frame=0
    if(controller.current===ac&&!finished&&!ac.signal.aborted)setAttempt({...turn})
   })
  }
  const resetTimeout=()=>{
   window.clearTimeout(timeout)
   timeout=window.setTimeout(()=>{expired=true;ac.abort()},110000)
  }
  resetTimeout()
  try{
   await readReply(base,request,ac.signal,event=>{
    if(controller.current!==ac||ac.signal.aborted)return
    resetTimeout()
    if(event.type==='done'){
     finished=true
     const message:Message={renderKey:turn.renderKey,question:value,answer:turn.answer,sources:event.sources||[],skill:event.skill||'',
       model:event.model,month:event.month,steps:event.steps||turn.steps}
     const thread:ChatThread={id:event.thread_id,title:selected?.title||value.slice(0,60),updated_at:new Date().toISOString(),
       messages:[...(selected?.messages||[]),message]}
     setThreads(rows=>[thread,...rows.filter(row=>row.id!==thread.id)])
     openThread(thread.id);remember(thread.id);setAttempt(undefined);setError('')
     return
    }
    if(event.type==='step'){
     const prior=turn.steps||[]
     turn.steps=prior.some(s=>s.id===event.step.id)?prior.map(s=>s.id===event.step.id?event.step:s):[...prior,event.step]
    }else if(event.type==='progress'){
     turn.steps=turn.steps?.map(s=>s.id===event.id?{...s,caption:(s.caption||'')+event.text}:s)
    }else if(event.type==='reply')turn.replyMs=event.duration_ms
    else if(event.type==='delta')turn.answer+=event.text
    else if(event.type==='reset'){turn.answer='';turn.replyMs=undefined}
    schedule()
   })
  }catch(e){
   if(!ac.signal.aborted)turn.error=e instanceof TypeError?'连接中断，请重试':asMsg(e)
  }finally{
   window.cancelAnimationFrame(frame);window.clearTimeout(timeout)
   if(controller.current===ac){
    if(!finished)setAttempt({...turn,steps:turn.steps?.map(s=>s.status==='running'&&(!ac.signal.aborted||expired)?{...s,status:'error'}:s),
      stopped:ac.signal.aborted&&!expired,error:expired?'模型响应超时，请重试。':turn.error})
    controller.current=null;run(false)
   }
  }
 }
 return {threads,current,error,fetching,locked,selected,attempt,busy,select,history,deleteThread,send,stop:()=>controller.current?.abort()}
}