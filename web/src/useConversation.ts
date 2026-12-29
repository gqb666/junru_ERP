import {createContext,createElement,useCallback,useContext,useEffect,useLayoutEffect,useMemo,useRef,useState,type ReactNode} from 'react'
import type {MessageFile} from './ChatFiles'
import {rememberFolder,useCurrentFolder} from './Folders'
import {discardPhotos,uploadPhotos,priorSheetStyle,type PhotoFile} from './Attachments'
import {api,asMsg,fresh,useApp,type ChatSource,type ChatStep,type ChatThread,type Snapshot,usableAsset,type AgentChannel} from './domain'

export type Message=ChatThread['messages'][number]
export type AccessMode='ask'|'full'
type Resume={id:string;version:number}
type Pending=Resume&{status:'running'|'paused'|'approval';question:string;steps:ChatStep[];approval?:Extract<Update,{type:'approval_required'}>}
type Saved=ChatThread&{pending?:Pending}
export type Attempt=Message&{resume?:Resume;recovery?:'checking'|'review';taskId?:string;sessionId?:string;transfer?:string;error:string;stopped:boolean;selection:string;files:MessageFile[];startedAt:number;replyMs?:number;approval?:Extract<Update,{type:'approval_required'}>}
type Update=
 | {type:'session';id:string;taskId?:string}
 | {type:'approval_required';task_id?:string;version?:number;thread_id?:string;tool_name:string;tool_label?:string;arguments:Record<string,unknown>;reason:string;approval_id:string;diff?:{summary?:string;count?:number;counts?:Record<string,number>;changes?:Record<string,unknown>[]}}
 | {type:'keepalive'}
 | {type:'step';step:ChatStep}
 | {type:'progress';id:string;text:string}
 | {type:'thinking';id:string;text:string}
 | {type:'tool_output';id:string;text:string}
 | {type:'reply';duration_ms:number}
 | {type:'delta';text:string}
 | {type:'reset'}
 | {type:'error';message:string}
 | {type:'done';thread_id:string;turn_id?:string;question?:string;delivery?:Message['delivery'];incomplete?:string;project?:string;folder?:string;details?:Message['details'];sources:ChatSource[];skill:string;model:string;month:string;steps:ChatStep[];media?:Message['media'];attachments?:Message['attachments'];usage?:{prompt_tokens:number;completion_tokens:number;total_tokens:number;cached_tokens:number;reasoning_tokens:number;cache_hit_rate:number;context_window:number};limits?:Message['limits']}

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


export async function tailTaskEvents(taskId:string,signal:AbortSignal,emit:(event:Update)=>void,after=0):Promise<boolean>{
 const response=await fetch('/api/tasks/'+encodeURIComponent(taskId)+'/events?after='+Math.max(0,after),{
  method:'GET',credentials:'same-origin',cache:'no-store',
  headers:{'X-Junru':'workspace',Accept:'text/event-stream'},signal})
 if(response.status===410||response.status===404)return false
 if(!response.ok){authError(response.status);return false}
 if(!response.body)return false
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
    try{event=JSON.parse(line)}catch{continue}
    emit(event)
    if(event.type==='done'||event.type==='error')return true
   }
   if(done)return true
  }
 }finally{await reader.cancel().catch(()=>{})}
 return true
}

export type ConversationItem={
 id:string;title:string;channel:'chat'|'agent1688';profile:string;updated_at:string;pinned_at:string;running?:boolean;pending?:Pending['status']
}

function channelKey(d:Snapshot,shop:boolean,profile:string){
 return (shop?'junru:1688:':'junru:chat:')+d.identity.id+':'+(shop?d.shop_chat_scope:d.chat_scope)+(profile?':'+profile:'')
}

function persistedConversationValue(key:string){
 try{
  return localStorage.getItem(key)||sessionStorage.getItem(key)||''
 }catch{
  try{return sessionStorage.getItem(key)||''}catch{return ''}
 }
}

function persistConversationValue(key:string,value:string){
 try{
  if(value)localStorage.setItem(key,value)
  else localStorage.removeItem(key)
 }catch{/* A locked browser can still keep the tab-local selection. */}
 try{
  if(value)sessionStorage.setItem(key,value)
  else sessionStorage.removeItem(key)
 }catch{/* Keep the durable value when session storage is unavailable. */}
}

export function conversationURL(shop:boolean,profile:string,id:string){
 const params=new URLSearchParams()
 if(profile)params.set('profile',profile)
 if(id){params.set('thread',id);params.set('pending','1')}
 return (shop?'chat/1688/':'chat/')+'history'+(params.size?'?'+params.toString():'')
}

function useChannel(shop:boolean){
 const {data:d,notice,can,chatMonth,route,tab,refresh:refreshWorkspace}=useApp()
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
 const fetching=!!loading,locked=busy||deleting||active&&fetching
 const storageKey=channelKey(d,shop,profile)
 const binding=JSON.stringify([storageKey,enabled,can('developer'),model.mode,model.id,model.version,model.provider_version,model.model])
 // Consent stays in this signed-in tab, separate from saved chat history.
 // A login, grant, agent configuration or model change resets the choice.
 const accessScope=JSON.stringify([d.identity.id, d.identity.role, d.rights, d.assistant_rights, d.chat_scope, d.shop_chat_scope,
  d.personal.filter(p=>p.kind==='agent').map(p=>[p.id,p.version,p.status]),
  model.id,model.version,model.provider_version,model.model])
 const grants=useMemo(()=>new Set<string>(),[accessScope])
 const [,redrawMode]=useState(0)
 const session=current||attempt?.sessionId||''
 const accessKey=(id:string)=>profile+'/'+id
 const accessMode:AccessMode=grants.has(accessKey(session))&&!attempt?.approval?'full':'ask'
 function chooseAccess(mode:AccessMode){
  if(locked||!active||controller.current)return
  if(mode==='full')grants.add(accessKey(session))
  else grants.delete(accessKey(session))
  redrawMode(n=>n+1)
  if(mode==='full'&&attempt?.approval&&attempt.resume&&attempt.sessionId){
   // Resume the sealed action exactly once, without submitting a new prompt
   // or clearing anything the user has typed since that action was paused.
   void send(attempt.question,'','',[],attempt.approval.approval_id,attempt.sessionId,mode)
  }
 }
 const lastId=useRef(''),openedThread=useRef('')
 const [selectionVersion,advanceSelection]=useState(0)
 function remember(id:string){
  lastId.current=id
  persistConversationValue(storageKey,id)
  if(id)persistConversationValue(storageKey+':blank','')
 }
 const history=useCallback(async(blank=false,signal?:AbortSignal)=>{
  if(controller.current)return
  const request=++seq.current
  setError('')
  try{
   let last=lastId.current
   last=persistedConversationValue(storageKey)||last
   const explicitlyBlank=persistedConversationValue(storageKey+':blank')==='1'
   if(blank){last='';remember('');persistConversationValue(storageKey+':blank','1');setAttempt(undefined)}
   // A browser may lose tab state while the server still has the conversation.
   // Restore the newest visible thread on initial entry when the user has not
   // explicitly requested a blank conversation. Selecting "新对话" writes the
   // blank marker, so it remains blank across a full page reload.
   const restoreLatest=!last&&!legacy&&!blank&&!explicitlyBlank
   let records:Saved[]=[]
   if(restoreLatest){
    // The title index also contains server-owned paused/running tasks that
    // have no Draft transcript yet. Use it before asking for the body so a
    // timeout that happened while the browser was backgrounded remains
    // reopenable even when both browser storage buckets were cleared.
    const catalog=await api<{threads:ConversationItem[]}>('chat/conversations',undefined,signal)
    const candidate=catalog.threads.find(item=>item.channel===(shop?'agent1688':'chat')&&item.profile===profile)
    if(candidate){last=candidate.id;remember(last)}
   }
   if(last||legacy||restoreLatest)
    records=(await api<{threads:Saved[]}>(conversationURL(shop,profile,legacy?'':last),undefined,signal)).threads
   if(restoreLatest&&records.length){
    last=records[0].id
    remember(last)
   }
   if(request!==seq.current)return
   const picked=records.find(t=>t.id===last)
   if(picked?.folder!==undefined&&openedThread.current!==picked.id)rememberFolder(d.identity.id,picked.folder)
   openedThread.current=picked?.id||''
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
   if(picked?.pending){
    const {id,version,question,steps,approval}=picked.pending
    const running=picked.pending.status==='running'
    setAttempt({...(running?{}:{resume:{id,version}}),taskId:id,sessionId:picked.id,question,answer:'',selection:'',skill:'',
     sources:[],files:[],startedAt:performance.now(),steps,stopped:!approval&&!running,
     recovery:running?'checking':undefined,error:approval?'当前操作需要确认后才能继续。':running?'任务仍在后台执行，正在恢复最新状态。':'',approval})
   }else if(last)setAttempt(undefined)
   setThreads(records)
   openThread(records.some(t=>t.id===last)?last:'')
  }catch(e){if(request===seq.current)setError(asMsg(e))}
  finally{if(request===seq.current)load('')}
 },[base,storageKey,profile,legacy])
 // The stream belongs to the signed-in user and channel, not the visible page.
 // A change of scope or model invalidates both requests and displayed data.
 useLayoutEffect(()=>{
  lastId.current='';openedThread.current='';openedLegacy.current='';pin(undefined)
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
  const requested=persistedConversationValue(storageKey+':open-task')
  if(!requested)return
  persistConversationValue(storageKey+':open-task','')
  remember(requested);pin(undefined);setAttempt(undefined);load('refresh')
 },[active,busy,deleting,storageKey])
 // Recheck saved history on entry. Never overwrite a live or interrupted turn
 // with the server's list, which only includes completed replies.
 useLayoutEffect(()=>{
  if(!active||!loading)return
  const request=new AbortController()
  void history(loading==='entry'&&tab.startsWith('guide:'),request.signal)
  return()=>request.abort()
 },[active,binding,history,loading,selectionVersion])
 // A stream can disappear after a successful operation but before its final
 // event. Always reconcile the original task before offering another action.
 const interrupted=attempt?.recovery==='checking'?attempt.taskId:undefined
 useEffect(()=>{
  if(!active||busy||!interrupted)return
  const taskId=interrupted
  const abort=new AbortController()
  let timer=0
  function review(message:string){
   if(abort.signal.aborted)return
   setAttempt(prior=>prior&&prior.taskId===taskId?{...prior,recovery:'review',error:message}:prior)
  }
  async function reconcile(round:number){
   try{
    const item=await api<{thread:string;status:string;version:number;answer?:string;steps?:ChatStep[];sources?:ChatSource[];incomplete?:string}>(
     'tasks/'+interrupted+'/detail',undefined,abort.signal)
    if(abort.signal.aborted||item.thread!==attempt?.sessionId)return
    if(item.status==='running'){
     // First attempt live SSE reconnect to the server's monotonic event broker
     // so the user receives real-time deltas and steps after a tab reload.
     // Fall back to durable checkpoint polling if the live buffer expired.
     setAttempt(prior=>prior&&prior.taskId===taskId?{...prior,recovery:'checking',error:'',
       answer:item.answer||prior.answer,
       steps:item.steps?.length?item.steps:prior.steps,
       sources:item.sources?.length?item.sources:prior.sources,
       incomplete:item.incomplete||prior.incomplete}:prior)
     let tailed=false
     try{
      tailed=await tailTaskEvents(taskId,abort.signal,event=>{
       if(abort.signal.aborted)return
       if(event.type==='step'){
        setAttempt(prior=>{
         if(!prior||prior.taskId!==taskId)return prior
         const steps=prior.steps||[]
         const idx=steps.findIndex(s=>s.id===event.step.id)
         const next=idx>=0?steps.map((s,i)=>i===idx?event.step:s):[...steps,event.step]
         return {...prior,steps:next}
        })
       }else if(event.type==='progress'){
        setAttempt(prior=>{
         if(!prior||prior.taskId!==taskId)return prior
         const next=(prior.steps||[]).map(s=>s.id===event.id?{...s,caption:(s.caption||'')+event.text}:s)
         return {...prior,steps:next}
        })
       }else if(event.type==='thinking'){
        setAttempt(prior=>{
         if(!prior||prior.taskId!==taskId)return prior
         const next=(prior.steps||[]).map(s=>s.id===event.id?{...s,thinking:((s.thinking||'')+event.text).slice(-16000)}:s)
         return {...prior,steps:next}
        })
       }else if(event.type==='tool_output'){
        setAttempt(prior=>{
         if(!prior||prior.taskId!==taskId)return prior
         const next=(prior.steps||[]).map(s=>s.id===event.id?{...s,output:((s.output||'')+event.text).slice(-16000)}:s)
         return {...prior,steps:next}
        })
       }else if(event.type==='delta'){
        setAttempt(prior=>prior&&prior.taskId===taskId?{...prior,answer:prior.answer+event.text}:prior)
       }else if(event.type==='reset'){
        setAttempt(prior=>prior&&prior.taskId===taskId?{...prior,answer:''}:prior)
       }else if(event.type==='done'||event.type==='approval_required'){
        load('refresh')
       }else if(event.type==='error'){
        review(event.message||'任务未完成')
       }
      })
     }catch{/* Network interruption falls through to checkpoint reconcile. */}
     if(abort.signal.aborted)return
     timer=window.setTimeout(()=>void reconcile(round+1),tailed?500:Math.min(1000+round*250,5000))
     return
    }
    if(item.status==='paused'){
     setAttempt(prior=>prior&&prior.taskId===taskId?{...prior,recovery:undefined,stopped:true,
       resume:{id:taskId,version:item.version},error:'',answer:item.answer||prior.answer,
       steps:item.steps?.length?item.steps:prior.steps,sources:item.sources?.length?item.sources:prior.sources,
       incomplete:item.incomplete||prior.incomplete}:prior)
    }else if(['done','incomplete','approval'].includes(item.status)){
     // The server holds the verified answer or the exact sealed proposal.
     load('refresh')
    }else if(item.status==='blocked'){
     review('这项操作的结果待核实，请先检查原任务，避免重复执行。')
    }else if(item.status==='image'){
     review('已停止。请先查看已有结果，如需继续，请重新附图。')
    }else if(item.status==='cancelled'){
      // Cancellation is an explicit task action. Keep the recovery message in
      // the current conversation so mobile users do not have to infer why the
      // stream disappeared from a generic task-center prompt.
      review('任务已取消，执行记录已保留。')
    }else if(item.status==='advanced'){
      // A newer turn has already moved the conversation head forward. Reload
      // the current thread instead of sending the user to a separate page.
      load('refresh')
    }else{
     // Older servers may return a status introduced after this client. Give
     // the conversation one chance to rehydrate its sealed result before
     // showing a recovery notice. This keeps browser reconnects in place.
     load('refresh')
     review('原任务状态已变化，正在恢复已保存的结果。')
    }
   }catch(e){
    if(!abort.signal.aborted)review(asMsg(e))
   }
  }
  void reconcile(0)
  return()=>{abort.abort();window.clearTimeout(timer)}
 },[active,busy,interrupted,attempt?.sessionId])
 const retain=busy||deleting||!!attempt
 useLayoutEffect(()=>{
  if(active||retain)return
  seq.current++
  // Keep the selected ID for return navigation. Re-authorize the body on entry.
  setThreads(rows=>rows.length?[]:rows);load('entry')
 },[active,retain])
 function select(id:string,refresh=false){
  if(busy||deleting)return
  if(!id){grants.delete(accessKey(''));persistConversationValue(storageKey+':blank','1')}
  // A newer click supersedes only a pending history read. The delete
  // response also clears its selection and still owns the pending request.
  if(fetching)seq.current++
  const picked=threads.find(t=>t.id===id)
  if(picked?.folder!==undefined&&openedThread.current!==id)rememberFolder(d.identity.id,picked.folder)
  pin(undefined);remember(id);setAttempt(undefined)
  if(id&&(!picked||refresh)){
   openThread('');load('refresh');advanceSelection(v=>v+1)
  }else{
   openedThread.current=id
   openThread(id);load('')
  }
 }
 async function deleteThread(id:string){
  if(locked)return
  const request=++seq.current
  remove(true)
  try{
   await api(base+'delete',{id,profile})
   if(request!==seq.current)return
   grants.delete(accessKey(id))
   setThreads(rows=>rows.filter(t=>t.id!==id))
   if(id===current)select('')
   notice('已删除会话')
   return true
  }catch(e){if(request===seq.current)notice(asMsg(e),true)}finally{if(request===seq.current)remove(false)}
 }
 async function send(value:string,selection='',skill='',files:MessageFile[]=[],approvalId='',threadOverride='',mode=accessMode){
  if(!active||locked||controller.current||!value.trim()||model.mode!=='remote')return
  const resume=threadOverride&&attempt?.resume&&threadOverride===attempt.sessionId?attempt.resume:undefined
  const ac=new AbortController()
  controller.current=ac
  seq.current++
  const photos=approvalId||resume?[]:files.filter((f):f is PhotoFile=>'original' in f)
  const attachments=files.map(f=>'original' in f?f:{name:f.name,kind:f.kind,size:f.size})
  const turn:Attempt={question:value,files,attachments,selection,skill,month:chatMonth,model:model.model,answer:'',sources:[],error:'',stopped:false,
    sessionId:threadOverride||undefined,
    steps:[],startedAt:performance.now(),renderKey:fresh()}
  function bindAccess(id:string){
   if(!session)grants.delete(accessKey(''))
   if(mode==='full')grants.add(accessKey(id))
   else grants.delete(accessKey(id))
  }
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
     month:chatMonth,skill:selection,policy:[model.id,model.version,model.provider_version],thread_id:threadOverride||(selected?.messages.length?current:''),key,
     ...(approvalId?{approval_id:approvalId}:{})}
   resetTimeout()
   const path=resume?'tasks/'+resume.id+'/':base
   const payload={...(resume?{version:resume.version,approval_id:approvalId||undefined}:request),access_mode:mode}
   await readReply(path,payload,ac.signal,event=>{
    if(controller.current!==ac||ac.signal.aborted)return
    resetTimeout()
    if(event.type==='keepalive')return
    if(event.type==='done'){
     finished=true
     bindAccess(event.thread_id)
     const message:Message={turn_id:event.turn_id,renderKey:turn.renderKey,delivery:event.delivery,usage:event.usage,limits:event.limits,incomplete:event.incomplete,details:event.details,media:event.media,attachments:event.attachments||attachments,question:event.question||value,answer:turn.answer,sources:event.sources||[],skill:event.skill||'',
       model:event.model,month:event.month,steps:event.steps||turn.steps}
     const thread:ChatThread={id:event.thread_id,project:event.project,folder:event.folder,title:selected?.title||value.slice(0,60),updated_at:new Date().toISOString(),
       messages:[...(selected?.messages||[]),message]}
     setThreads(rows=>[thread,...rows.filter(row=>row.id!==thread.id)])
     openedThread.current=thread.id
     pin(undefined);openThread(thread.id);remember(thread.id);setAttempt(undefined);setError('')
     return
    }
    if(event.type==='session'){bindAccess(event.id);turn.sessionId=event.id;turn.taskId=event.taskId}
    else if(event.type==='approval_required'){
     turn.approval=event
     turn.sessionId=event.thread_id||turn.sessionId
     if(event.task_id&&event.version)turn.resume={id:event.task_id,version:event.version}
     if(turn.sessionId)remember(turn.sessionId)
    }
    else if(event.type==='step'){
     const prior=turn.steps||[]
     turn.steps=prior.some(s=>s.id===event.step.id)?prior.map(s=>s.id===event.step.id?event.step:s):[...prior,event.step]
    }else if(event.type==='progress'){
     turn.steps=turn.steps?.map(s=>s.id===event.id?{...s,caption:(s.caption||'')+event.text}:s)
    }else if(event.type==='thinking'){
     turn.steps=turn.steps?.map(s=>s.id===event.id?{...s,thinking:((s.thinking||'')+event.text).slice(-16000)}:s)
    }else if(event.type==='tool_output'){
     turn.steps=turn.steps?.map(s=>s.id===event.id?{...s,output:((s.output||'')+event.text).slice(-16000)}:s)
    }else if(event.type==='reply')turn.replyMs=event.duration_ms
    else if(event.type==='delta')turn.answer+=event.text
    else if(event.type==='reset'){turn.answer='';turn.replyMs=undefined}
    schedule()
   },resume?'resume':'stream')
  }catch(e){
   if(photos.length)discardPhotos(key,channel)
   if(!ac.signal.aborted)turn.error=e instanceof TypeError?'连接中断，请重试':asMsg(e)
  }finally{
   window.cancelAnimationFrame(frame);window.clearTimeout(timeout)
   if(controller.current===ac){
    if(!finished&&turn.sessionId&&turn.taskId)remember(turn.sessionId)
    if(!finished)setAttempt({...turn,recovery:turn.sessionId&&turn.taskId&&!turn.resume?'checking':undefined,
      steps:turn.steps?.map(s=>s.status==='running'&&(!ac.signal.aborted||expired)?{...s,status:'error'}:s),
      stopped:ac.signal.aborted&&!expired,error:expired?'模型响应超时，请重试。':turn.error})
    controller.current=null;run(false)
    if(turn.steps?.some(step=>step.status==='done'&&['import_skill','add_mcp'].includes(step.tool||''))){
     void refreshWorkspace().catch(()=>notice('扩展已保存，请刷新列表查看。'))
    }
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
  const saved=attempt?.resume
  if(!saved||locked)return
  try{
   await api('tasks/'+saved.id+'/cancel',{version:saved.version})
   setAttempt(prev=>prev?.resume===saved?undefined:prev)
   if(!selected?.messages.length){openThread('');remember('')}
   notice(attempt.approval?'已取消，未执行该操作':'已归档暂停的任务')
   return true
  }catch(e){notice(asMsg(e),true)}
 }
 async function stop(){
  const task=attempt?.taskId
  if(task){try{await api('tasks/'+task+'/cancel',{})}catch{/* the stream may already have ended */}}
  controller.current?.abort()
 }
 function recheck(){
  const task=attempt?.taskId
  if(!task||busy||controller.current)return
  setAttempt(prior=>prior?.taskId===task?{...prior,recovery:'checking',error:''}:prior)
 }
 return {profile,folder,project,chooseProject,active,decline,supplement,threads,current,error,fetching,locked,selected,attempt,busy,select,history:()=>load('refresh'),deleteThread,send,accessMode,chooseAccess,stop,recheck}
}

type Room=ReturnType<typeof useChannel>
export type AssistantOption={id:string;name:string;route:AgentChannel}
export function assistantId(channel:AgentChannel,profile:string){
 return profile?'profile:'+profile:channel
}

function availableAssistants(d:Snapshot):AssistantOption[]{
 const list:AssistantOption[]=[]
 const allowed=(route:AgentChannel)=>d.rights.includes(route==='agent1688'?'shop_chat':'chat')
 if(d.agent_policy?.full_access){
  if(allowed('chat')||allowed('agent1688'))list.push({id:'chat',name:'默认智能体',route:'chat'})
 }else{
  if(allowed('chat'))list.push({id:'chat',name:'通用助手',route:'chat'})
  if(allowed('agent1688'))list.push({id:'agent1688',name:'1688 经营助手',route:'agent1688'})
 }
 for(const item of d.personal){
  if(item.kind!=='agent'||!usableAsset(item)||!allowed(item.channel||'chat'))continue
  list.push({id:'profile:'+item.id,name:item.name,route:item.channel||'chat'})
 }
 return list
}

type Navigation={
 visible:boolean;assistants:AssistantOption[];assistant?:AssistantOption
 returnToChat:(onEnter?:()=>void)=>void;chooseAssistant:(a:AssistantOption)=>void;draftId:string
 startBlank:()=>void
 index:ConversationItem[];loadingIndex:boolean;indexError:string;refreshIndex:()=>void
 openItem:(item:ConversationItem)=>void;pinItem:(item:ConversationItem)=>Promise<void>
 deleteItem:(item:ConversationItem)=>Promise<boolean|undefined>;returnToLive?:()=>void
}
const Conversation=createContext<(Room&Navigation)|null>(null)

function liveRow(channel:ConversationItem['channel'],room:Room):ConversationItem|undefined{
 const attempt=room.attempt
 if(!room.busy||!attempt)return
 return {channel,profile:room.profile,id:room.current||attempt.sessionId||'running-'+channel,
  updated_at:new Date().toISOString(),pinned_at:'',running:true,
  title:room.selected?.title||attempt.question.slice(0,60)}
}

export function ConversationProvider({children}:{children:ReactNode}){
 const {route,tab,data:d,go,notice}=useApp()
 const business=useChannel(false),shop=useChannel(true)
 const visible=route==='agent1688'||route==='chat'
 const assistants=useMemo(()=>availableAssistants(d),[d])
 const placeKey='junru:last-assistant:'+d.identity.id
 const [previous,savePrevious]=useState(()=>{
  try{return sessionStorage.getItem(placeKey)||''}catch{return ''}
 })
 const requestedRole=visible?assistantId(route,tab.startsWith('profile:')?tab.slice(8):''):previous
 const assistant=assistants.find(a=>a.id===requestedRole)||assistants[0]
 const channel=visible?route:assistant?.route||'chat'
 const room=channel==='agent1688'?shop:business
 const profileId=requestedRole.startsWith('profile:')&&(visible||requestedRole===assistant?.id)?requestedRole.slice(8):''
 useLayoutEffect(()=>{
  if(!visible||assistant?.id!==requestedRole)return
  savePrevious(requestedRole)
  try{sessionStorage.setItem(placeKey,requestedRole)}catch{/* Keep in memory in private browsing. */}
 },[visible,requestedRole,assistant?.id,placeKey])
 const scope=JSON.stringify([d.identity.id,d.chat_scope,d.shop_chat_scope,d.rights,
  d.personal.filter(p=>p.kind==='agent').map(p=>[p.id,p.version,p.status])])
 const [index,setIndex]=useState<ConversationItem[]>([])
 const [indexError,setError]=useState(''), [loadingIndex,load]=useState(false)
 const [revision,refresh]=useState(0)
 const refreshIndex=()=>refresh(n=>n+1)
 const [preview,show]=useState<{row:ConversationItem;thread?:ChatThread;error?:string}>()
 const live=[liveRow('chat',business),liveRow('agent1688',shop)].filter((i):i is ConversationItem=>!!i)
 const peek=preview?.row.channel===channel&&preview.row.profile===profileId?preview:undefined
 useLayoutEffect(()=>{setIndex([]);show(undefined);setError('')},[scope])
 useEffect(()=>{
  if(!assistants.length)return
  const abort=new AbortController()
  // Live rows are merged locally while this authorized index refreshes.
  load(true)
  api<{threads:ConversationItem[]}>('chat/conversations',undefined,abort.signal).then(data=>{
   if(!abort.signal.aborted){setIndex(data.threads);setError('')}
  }).catch(error=>{
   if(!abort.signal.aborted){setIndex([]);setError(asMsg(error))}
  }).finally(()=>{if(!abort.signal.aborted)load(false)})
  return()=>abort.abort()
 },[scope,revision,business.busy,shop.busy,business.attempt?.resume?.id,shop.attempt?.resume?.id])
 function openItem(item:ConversationItem){
  const destination=item.channel==='agent1688'?shop:business
  const same=route===item.channel&&profileId===item.profile
  function select(){
   if(!item.running&&destination.busy){
    // The live stream is still running. A second thread is initially read-only.
    show({row:item})
    return
   }
   show(undefined)
   if(item.running)return
   if(same&&destination.active)return destination.select(item.id,true)
   const key=channelKey(d,item.channel==='agent1688',item.profile)
   try{persistConversationValue(key+':open-task',item.id)}catch{
    notice('浏览器暂时无法切换会话。',true);return false
   }
  }
  if(same)select()
  else go(item.channel,item.profile?'profile:'+item.profile:undefined,select)
 }
 useLayoutEffect(()=>{
  if(!visible||!peek||room.busy||!room.active||room.locked)return
  room.select(peek.row.id,true);show(undefined)
 },[visible,peek,room.busy,room.active,room.locked])
 useEffect(()=>{
  const row=peek?.row
  if(!visible||!row||!room.busy)return
  const abort=new AbortController()
  api<{threads:ChatThread[]}>(conversationURL(row.channel==='agent1688',row.profile,row.id),undefined,abort.signal)
   .then(({threads})=>{
    if(abort.signal.aborted)return
    const thread=threads.find(t=>t.id===row.id)
    show(thread?{row,thread}:{row,error:'这段会话已不可见。'})
   }).catch(e=>{if(!abort.signal.aborted)show({row,error:asMsg(e)})})
  return()=>abort.abort()
 },[visible,peek?.row,room.busy])
 async function pinItem(item:ConversationItem){
  try{
   const result=await api<{pinned_at:string}>('chat/conversations/pin',{id:item.id,channel:item.channel,pinned:!item.pinned_at})
   setIndex(rows=>rows.map(t=>t.id===item.id?{...t,pinned_at:result.pinned_at}:t))
   refreshIndex()
  }catch(e){notice(asMsg(e),true)}
 }
 async function deleteItem(item:ConversationItem){
  if(item.running)return
  const target=item.channel==='agent1688'?shop:business
  if(target.busy)return
  if(item.channel===route&&room.active&&room.profile===item.profile){
   if(!await room.deleteThread(item.id))return
  }else{
   try{
    await api((item.channel==='agent1688'?'chat/1688/':'chat/')+'delete',{id:item.id,profile:item.profile})
    notice('已删除会话')
   }catch(e){notice(asMsg(e),true);return}
  }
  const key=channelKey(d,item.channel==='agent1688',item.profile)
  if(persistedConversationValue(key)===item.id)persistConversationValue(key,'')
  if(persistedConversationValue(key+':open-task')===item.id)persistConversationValue(key+':open-task','')
  setIndex(rows=>rows.filter(t=>t.id!==item.id))
  refreshIndex()
  return true
 }
 const merged=[...live.map(t=>({...t,pinned_at:index.find(r=>r.id===t.id)?.pinned_at||''})),
  ...index.filter(t=>!live.some(r=>r.id===t.id))]
 function returnToChat(onEnter?:()=>void){
  if(assistant)go(assistant.route,assistant.id.startsWith('profile:')?assistant.id:undefined,onEnter)
 }
 function startBlank(){
  const key=channelKey(d,channel==='agent1688',profileId)
  persistConversationValue(key+':open-task','')
  persistConversationValue(key,'')
  persistConversationValue(key+':blank','1')
  if(room.profile===profileId)room.select('')
  show(undefined)
 }
 function chooseAssistant(next:AssistantOption){
  const profile=next.id.startsWith('profile:')?next.id.slice(8):''
  const current=merged.filter(t=>t.channel===next.route&&t.profile===profile)
  const running=current.find(t=>t.running)
  if(running)return openItem(running)
  if(merged.some(t=>t.channel===next.route&&t.running)){
   if(current.length)return openItem(current[0])
   notice('当前有任务正在执行，可先查看已有对话。')
   return
  }
  show(undefined)
  go(next.route,profile?next.id:undefined)
 }
 // Pending navigation can change the profile before its transcript arrives.
 // The compose buffer must already be keyed to the destination at that point.
 let draftId=peek?.row.id||room.current||room.attempt?.sessionId||''
 if(!peek&&(!room.active||room.fetching)&&!room.busy){
  const key=channelKey(d,channel==='agent1688',profileId)
  draftId=persistedConversationValue(key+':open-task')||persistedConversationValue(key)||''
 }
 const nav={visible,assistants,assistant,returnToChat,startBlank,chooseAssistant,draftId:assistantId(channel,profileId)+'/'+draftId,
  index:merged,loadingIndex,indexError,refreshIndex,openItem,pinItem,deleteItem,
  decline:async()=>{if(await room.decline())refreshIndex();return undefined}}
 const activeTask=live.find(t=>t.channel===channel)
 const value=peek?{...room,...nav,active:true,profile:peek.row.profile,current:peek.row.id,
  selected:peek.thread,attempt:undefined,busy:false,locked:true,error:peek.error||'',fetching:!peek.thread&&!peek.error,
  project:peek.thread?.project||'',returnToLive:()=>{if(activeTask)openItem(activeTask);else show(undefined)}}:{...room,...nav}
 return createElement(Conversation.Provider,{value},children)
}
export function useConversation(){
 const value=useContext(Conversation)
 if(!value)throw new Error('当前页面没有可用的会话')
 return value
}
