import {createContext,createElement,useCallback,useContext,useLayoutEffect,useRef,useState,type ReactNode} from 'react'
import type {MessageFile} from './ChatFiles'
import {rememberFolder,useCurrentFolder} from './Folders'
import {discardPhotos,uploadPhotos,priorSheetStyle,type PhotoFile} from './Attachments'
import {api,asMsg,fresh,useApp,type ChatSource,type ChatStep,type ChatThread} from './domain'

export type Message=ChatThread['messages'][number]
export type Attempt=Message&{taskId?:string;sessionId?:string;transfer?:string;error:string;stopped:boolean;selection:string;files:MessageFile[];startedAt:number;replyMs?:number;approval?:Extract<Update,{type:'approval_required'}>}
type Update=
 | {type:'session';id:string;taskId?:string}
 | {type:'approval_required';task_id?:string;version?:number;thread_id?:string;tool_name:string;arguments:Record<string,unknown>;reason:string;approval_id:string}
 | {type:'keepalive'}
 | {type:'step';step:ChatStep}
 | {type:'progress';id:string;text:string}
 | {type:'reply';duration_ms:number}
 | {type:'delta';text:string}
 | {type:'reset'}
 | {type:'error';message:string}
 | {type:'done';thread_id:string;question?:string;delivery?:Message['delivery'];incomplete?:string;project?:string;folder?:string;details?:Message['details'];sources:ChatSource[];skill:string;model:string;month:string;steps:ChatStep[];media?:Message['media'];attachments?:Message['attachments']}

function authError(status:number){
 if(status===401||status===428)window.dispatchEvent(new CustomEvent('auth-reset',{detail:status}))
}

// The ReadableStream may split both UTF-8 text and event boundaries anywhere.
export async function readReply(base:string,body:object,signal:AbortSignal,emit:(event:Update)=>void,suffix='stream'){
 const response=await fetch('/api/'+base+suffix,{method:'POST',credentials:'same-origin',cache:'no-store',
  headers:{'X-Junru':'workspace','Content-Type':'application/json',Accept:'text/event-stream'},
  signal,body:JSON.stringify(body)})
 if(!response.ok){
  authError(response.status)
  const result=await response.json().catch(()=>null)
  throw new Error(result?.error||'暂时无法发送，请稍后重试')
 }
 const id=response.headers.get('X-Junru-Session-ID')
 if(id&&/^[0-9a-f]{32}$/.test(id))emit({type:'session',id,taskId:response.headers.get('X-Junru-Task-ID')||undefined})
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
    if(chunk.startsWith(': keep-alive')){emit({type:'keepalive'});continue}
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
 const base=shop?'chat/1688/':'chat/'
 const {model}=d
 const [threads,setThreads]=useState<ChatThread[]>([]),[current,openThread]=useState('')
 const [error,setError]=useState(''),[loading,load]=useState<'entry'|'refresh'|''>('entry'),[deleting,remove]=useState(false)
 const [attempt,setAttempt]=useState<Attempt>(),[busy,run]=useState(false)
 const controller=useRef<AbortController|null>(null),seq=useRef(0)
 useLayoutEffect(()=>{if(visible&&!busy)bind(target)},[visible,target,busy])
 const selected=threads.find(t=>t.id===current)
 const folder=useCurrentFolder(d.identity.id)
 const [choice,pin]=useState<{project:string;folder:string}>()
 const legacy=!shop&&tab.startsWith('legacy-project:')&&can('developer')?tab.slice(15):''
 const openedLegacy=useRef('')
 const project=can('developer')&&(choice||selected)?.folder===folder?(choice||selected)?.project||'':''
 function chooseProject(id:string,directory:string){
  if(busy)return
  rememberFolder(d.identity.id,directory)
  pin({project:id,folder:directory})
 }
 const fetching=!!loading,locked=busy||deleting||fetching
 const storageKey=(shop?'junru:1688:':'junru:chat:')+d.identity.id+':'+(shop?d.shop_chat_scope:d.chat_scope)+(profile?':'+profile:'')
 const binding=JSON.stringify([storageKey,enabled,can('developer'),model.mode,model.id,model.version,model.provider_version,model.model])
 const lastId=useRef('')
 function remember(id:string){
  lastId.current=id
  try{if(id)sessionStorage.setItem(storageKey,id);else sessionStorage.removeItem(storageKey)}catch{}
 }
 const history=useCallback(async(blank=false,signal?:AbortSignal)=>{
  if(controller.current)return
  const request=++seq.current
  setError('')
  try{
   const {threads:records}=await api<{threads:ChatThread[]}>(base+'history'+(profile?'?profile='+profile:''),undefined,signal)
   if(request!==seq.current)return
   let last=lastId.current
   try{last=sessionStorage.getItem(storageKey)||''}catch{}
   if(blank){last='';remember('');setAttempt(undefined)}
   if(legacy&&legacy!==openedLegacy.current){
    const old=records.find(t=>t.project===legacy)
    let directory=old?.folder
    if(!old){
     const catalog=await api<{items:{id:string;folder:string}[]}>('projects',undefined,signal)
     if(request!==seq.current||signal?.aborted)return
     directory=catalog.items.find(item=>item.id===legacy)?.folder
    }
    last=old?.id||''
    remember(last)
    pin(directory===undefined?undefined:{project:legacy,folder:directory})
    if(directory!==undefined)rememberFolder(d.identity.id,directory)
    else notice('该项目已移除或不在你的工作区。',true)
    openedLegacy.current=legacy
    if(location.hash.startsWith('#developer'))window.history.replaceState(null,'','#chat')
   }
   setThreads(records)
   openThread(records.some(t=>t.id===last)?last:'')
  }catch(e){if(request===seq.current)setError(asMsg(e))}
  finally{if(request===seq.current)load('')}
 },[base,storageKey,profile,legacy])
 // The stream belongs to the signed-in user and channel, not the visible page.
 // A change of scope or model invalidates both requests and displayed data.
 useLayoutEffect(()=>{
  lastId.current='';openedLegacy.current='';pin(undefined)
  setThreads([]);openThread('');setAttempt(undefined);setError('')
  run(false);remove(false);load('entry')
  return()=>{seq.current++;controller.current?.abort();controller.current=null}
 },[binding])
 useLayoutEffect(()=>{
  if(!legacy){openedLegacy.current='';return}
  if(active&&!busy&&!deleting&&openedLegacy.current!==legacy)load('entry')
 },[active,busy,deleting,legacy])
 // An explicit task selection supersedes a stale failed attempt, never a live stream.
 useLayoutEffect(()=>{
  if(!active||busy||deleting||controller.current)return
  const requested=sessionStorage.getItem(storageKey+':open-task')
  if(!requested)return
  sessionStorage.removeItem(storageKey+':open-task')
  remember(requested);pin(undefined);setAttempt(undefined);load('refresh')
 },[active,busy,deleting,storageKey])
 // Recheck saved history on entry. Never overwrite a live or interrupted turn
 // with the server's list, which only includes completed replies.
 useLayoutEffect(()=>{
  if(!active||!loading)return
  const request=new AbortController()
  void history(loading==='entry'&&tab.startsWith('guide:'),request.signal)
  return()=>request.abort()
 },[active,binding,history,loading])
 const retain=busy||deleting||!!attempt
 useLayoutEffect(()=>{
  if(active||retain)return
  seq.current++
  setThreads(rows=>rows.length?[]:rows);openThread('');load('entry')
 },[active,retain])
 function select(id:string){
  if(locked)return
  const picked=threads.find(t=>t.id===id)
  if(picked?.project)rememberFolder(d.identity.id,picked.folder||'')
  pin(undefined);openThread(id);remember(id);setAttempt(undefined)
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
 async function send(value:string,selection='',skill='',files:MessageFile[]=[],approvalId='',threadOverride=''){
  if(!active||locked||controller.current||!value.trim()||model.mode!=='remote')return
  const ac=new AbortController()
  controller.current=ac
  seq.current++
  const photos=approvalId?[]:files.filter((f):f is PhotoFile=>'original' in f)
  const attachments=files.map(f=>'original' in f?f:{name:f.name,kind:f.kind,size:f.size})
  const turn:Attempt={question:value,files,attachments,selection,skill,month:chatMonth,model:model.model,answer:'',sources:[],error:'',stopped:false,
    steps:[],startedAt:performance.now(),renderKey:fresh()}
  const key=fresh(),channel=shop?'agent1688':'chat'
  if(photos.length)turn.transfer='正在上传图片 · 0 / '+photos.length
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
   const ids=await uploadPhotos(photos,key,channel,ac.signal,done=>{
    if(controller.current!==ac||ac.signal.aborted)return
    turn.transfer='正在上传图片 · '+done+' / '+photos.length
    resetTimeout();schedule()
   })
   turn.transfer=undefined
   ac.signal.throwIfAborted()
   let photo=0
   const refs=approvalId?[]:files.map(f=>'file_id' in f?{file_id:f.file_id}:{image_id:ids[photo++]})
   const prior=!refs.length&&/模板|图片格式|照片|导出|样表|版式|excel|xlsx/i.test(value)
    ?priorSheetStyle(selected?.messages.slice(-6).reverse().find(m=>m.attachments?.length)?.attachments):undefined
   const request={text:value,folder,project,profile:profile||undefined,attachments:refs.length?refs:undefined,prior_style:prior,
     month:chatMonth,skill:selection,policy:[model.id,model.version,model.provider_version],thread_id:threadOverride||current,key,
     ...(approvalId?{approval_id:approvalId}:{})}
   resetTimeout()
   await readReply(base,request,ac.signal,event=>{
    if(controller.current!==ac||ac.signal.aborted)return
    resetTimeout()
    if(event.type==='keepalive')return
    if(event.type==='done'){
     finished=true
     const message:Message={renderKey:turn.renderKey,delivery:event.delivery,incomplete:event.incomplete,details:event.details,media:event.media,attachments:event.attachments||attachments,question:event.question||value,answer:turn.answer,sources:event.sources||[],skill:event.skill||'',
       model:event.model,month:event.month,steps:event.steps||turn.steps}
     const thread:ChatThread={id:event.thread_id,project:event.project,folder:event.folder,title:selected?.title||value.slice(0,60),updated_at:new Date().toISOString(),
       messages:[...(selected?.messages||[]),message]}
     setThreads(rows=>[thread,...rows.filter(row=>row.id!==thread.id)])
     pin(undefined);openThread(thread.id);remember(thread.id);setAttempt(undefined);setError('')
     return
    }
    if(event.type==='session'){turn.sessionId=event.id;turn.taskId=event.taskId}
    else if(event.type==='approval_required'){
     turn.approval=event
     turn.sessionId=event.thread_id||turn.sessionId
    }
    else if(event.type==='step'){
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
   if(photos.length)discardPhotos(key,channel)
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
 const supplementing=useRef(false)
 async function supplement(text:string){
  if(!busy||!attempt?.taskId||!attempt.sessionId||!text.trim()||supplementing.current)return false
  supplementing.current=true
  try{
   await api('tasks/'+attempt.taskId+'/updates',{thread:attempt.sessionId,key:fresh(),text:text.trim()})
   notice('已收到，接下来按补充要求处理')
   return true
  }catch(e){notice(asMsg(e),true);return false}
  finally{supplementing.current=false}
 }
 async function decline(){
  const approval=attempt?.approval
  if(!approval?.task_id||locked)return
  try{
   await api('tasks/'+approval.task_id+'/cancel',{version:approval.version})
   setAttempt(prev=>prev?.approval===approval?undefined:prev)
   notice('已取消，未执行该操作')
  }catch(e){notice(asMsg(e),true)}
 }
 return {profile,folder,project,chooseProject,active,decline,supplement,threads,current,error,fetching,locked,selected,attempt,busy,select,history:()=>load('refresh'),deleteThread,send,stop:()=>controller.current?.abort()}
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
