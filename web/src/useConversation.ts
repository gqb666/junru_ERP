import {createContext,createElement,useCallback,useContext,useLayoutEffect,useRef,useState,type ReactNode} from 'react'
import type {MessageFile} from './ChatFiles'
import {api,asMsg,fresh,useApp,type ChatSource,type ChatStep,type ChatThread} from './domain'

export type Message=ChatThread['messages'][number]
export type Attempt=Message&{awaiting?:boolean;error:string;stopped:boolean;selection:string;files:MessageFile[];startedAt:number;replyMs?:number}
type McpRequest={key:string;name:string;url:string;tool:string;args:Record<string,unknown>}
type Update=
 | {type:'mcp_request';request:McpRequest}
 | {type:'mcp_resolved'|'heartbeat'}
 | {type:'step';step:ChatStep}
 | {type:'progress';id:string;text:string}
 | {type:'reply';duration_ms:number}
 | {type:'delta';text:string}
 | {type:'reset'}
 | {type:'error';message:string}
 | {type:'done';thread_id:string;sources:ChatSource[];skill:string;model:string;month:string;steps:ChatStep[];attachments?:Message['attachments']}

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


function useChannel(shop:boolean){
 const {data:d,notice,can,chatMonth,route,tab}=useApp()
 const enabled=can(shop?'shop_chat':'chat')
 const visible=enabled&&route===(shop?'agent1688':'chat')
 const target=tab.startsWith('profile:')?tab.slice(8):''
 const [profile,bind]=useState(visible?target:'')
 const active=visible&&profile===target
 const [requesting,prompt]=useState<McpRequest>()
 const [deciding,decide]=useState(false)
 const base=shop?'chat/1688/':'chat/'
 const {model}=d
 const [threads,setThreads]=useState<ChatThread[]>([]),[current,openThread]=useState('')
 const [error,setError]=useState(''),[loading,load]=useState<'entry'|'refresh'|''>('entry'),[deleting,remove]=useState(false)
 const [attempt,setAttempt]=useState<Attempt>(),[busy,run]=useState(false)
 const controller=useRef<AbortController|null>(null),seq=useRef(0)
 useLayoutEffect(()=>{if(visible&&!busy)bind(target)},[visible,target,busy])
 const selected=threads.find(t=>t.id===current)
 const fetching=!!loading,locked=busy||deleting||fetching
 const storageKey=(shop?'junru:1688:':'junru:chat:')+d.identity.id+':'+(shop?d.shop_chat_scope:d.chat_scope)+(profile?':'+profile:'')
 const binding=JSON.stringify([storageKey,enabled,model.mode,model.id,model.version,model.provider_version,model.model])
 const lastId=useRef('')
 function remember(id:string){
  lastId.current=id
  try{if(id)sessionStorage.setItem(storageKey,id);else sessionStorage.removeItem(storageKey)}catch{}
 }
 const history=useCallback(async(blank=false)=>{
  if(controller.current)return
  const request=++seq.current
  setError('')
  try{
   const {threads:records}=await api<{threads:ChatThread[]}>(base+'history'+(profile?'?profile='+profile:''))
   if(request!==seq.current)return
   let last=lastId.current
   try{last=sessionStorage.getItem(storageKey)||''}catch{}
   if(blank){last='';remember('');setAttempt(undefined)}
   setThreads(records)
   openThread(records.some(t=>t.id===last)?last:'')
  }catch(e){if(request===seq.current)setError(asMsg(e))}
  finally{if(request===seq.current)load('')}
 },[base,storageKey,profile])
 // The stream belongs to the signed-in user and channel, not the visible page.
 // A change of scope or model invalidates both requests and displayed data.
 useLayoutEffect(()=>{
  lastId.current=''
  setThreads([]);openThread('');setAttempt(undefined);setError('')
  prompt(undefined);run(false);remove(false);load('entry')
  return()=>{seq.current++;controller.current?.abort();controller.current=null}
 },[binding])
 // Recheck saved history on entry. Never overwrite a live or interrupted turn
 // with the server's list, which only includes completed replies.
 useLayoutEffect(()=>{
  if(active&&loading)void history(loading==='entry'&&tab.startsWith('guide:'))
 },[active,binding,history,loading])
 const retain=busy||deleting||!!attempt
 useLayoutEffect(()=>{
  if(active||retain)return
  seq.current++
  setThreads(rows=>rows.length?[]:rows);openThread('');load('entry')
 },[active,retain])
 function select(id:string){
  if(locked)return
  openThread(id);remember(id);setAttempt(undefined)
 }
 async function deleteThread(id:string){
  if(locked)return
  const request=++seq.current
  remove(true)
  try{
   await api(base+'delete',{id})
   if(request!==seq.current)return
   setThreads(rows=>rows.filter(t=>t.id!==id))
   if(id===current)select('')
   notice('已删除会话')
  }catch(e){if(request===seq.current)notice(asMsg(e),true)}finally{if(request===seq.current)remove(false)}
 }
 async function send(value:string,selection='',skill='',files:MessageFile[]=[]){
  if(!active||locked||controller.current||!value.trim()||model.mode!=='remote')return
  const ac=new AbortController()
  controller.current=ac
  seq.current++
  const image=files.find(f=>'image' in f)
  const documents=files.flatMap(f=>'file_id' in f?[f.file_id]:[])
  const attachments=files.map(({name,kind,size})=>({name,kind,size}))
  const turn:Attempt={question:value,files,attachments,selection,skill,month:chatMonth,model:model.model,answer:'',sources:[],error:'',stopped:false,
    steps:[],startedAt:performance.now(),renderKey:fresh()}
  const request={text:value,profile:profile||undefined,file_ids:documents.length?documents:undefined,
    image:image&&'image' in image?image.image:undefined,image_name:image?.name,month:chatMonth,skill:selection,policy:[model.id,model.version,model.provider_version],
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
    if(event.type==='mcp_request'){turn.awaiting=true;prompt(event.request);schedule();return}
    if(event.type==='mcp_resolved'){turn.awaiting=false;prompt(undefined);schedule();return}
    if(event.type==='heartbeat')return
    if(event.type==='done'){
     finished=true
     const message:Message={renderKey:turn.renderKey,attachments:event.attachments||attachments,question:value,answer:turn.answer,sources:event.sources||[],skill:event.skill||'',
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
    controller.current=null;prompt(undefined);run(false)
   }
  }
 }
 async function decision(allow:boolean){
  if(!requesting||deciding)return
  decide(true)
  try{await api('personal/decision',{key:requesting.key,allow});prompt(now=>now?.key===requesting.key?undefined:now)}
  catch(e){notice(asMsg(e),true)}finally{decide(false)}
 }
 return {profile,active,requesting,deciding,decision,threads,current,error,fetching,locked,selected,attempt,busy,select,history:()=>load('refresh'),deleteThread,send,stop:()=>controller.current?.abort()}
}

const Conversation=createContext<ReturnType<typeof useChannel>|null>(null)
export function ConversationProvider({children}:{children:ReactNode}){
 const {route}=useApp()
 const business=useChannel(false),shop=useChannel(true)
 const value=route==='agent1688'?shop:route==='chat'?business:null
 return createElement(Conversation.Provider,{value},children)
}
export function useConversation(){
 const value=useContext(Conversation)
 if(!value)throw new Error('当前页面没有可用的会话')
 return value
}
