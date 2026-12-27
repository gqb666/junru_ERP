import {lazy,Suspense,useCallback,useEffect,useRef,useState} from 'react'
import {createRoot} from 'react-dom/client'
import {MotionConfig,AnimatePresence,motion} from 'motion/react'
import {AlertCircle,CheckCircle2,X} from 'lucide-react'
import {api,ApiError,asMsg,AssistantIntent,Context,Filter,fresh,matchOrder,noFilter,Panel,Route,Snapshot,Store} from './domain'
import {Login,Shell,pages,firstPage} from './Shell'
import {ConversationProvider} from './useConversation'
import {WorkspaceProvider,isConversation} from './Workspace'
import {IconBtn,Mark,Spin,Btn} from './ui'
const ChatPage=lazy(()=>import('./Chat').then(m=>({default:m.Chat})))
function Chat(){return <Suspense fallback={<div className="pad"><Spin/></div>}><ChatPage/></Suspense>}
import {Studio} from './Studio'
import {ScheduledTasks} from './ScheduledTasks'
import {AssistantAccess} from './AssistantAccess'
import {Permissions} from './Permissions'
import {Deals} from './Deals'
import {Sales,Approval,Plans} from './Sales'
import {AdMonitor,OnlineAnalysis} from './Operations'
import {FileDesk,StoreDesk} from './WorkDesk'
import {Connections} from './Connections'
import './workdesk.css'
import {Inquiries,Clients,Cash,Drafts} from './Business'
import {Models,Members,Audit} from './Settings'
import {PanelHost} from './Panels'
import {Assistant} from './Assistant'
import {savedForm,useWriteGuard} from './WriteGuard'
import './base.css'
import './work.css'
import './panels.css'
import './mobile.css'
import './workspace.css'
import './chat.css'
import './conversation-rail.css'
import './agent-workspace.css'

const initial=new URLSearchParams(location.hash.slice(1))
const entry=initial.get('launch')
const setupProvider=new URLSearchParams(location.search).get('setup')==='provider'
// A bookmark can select a shop/day, the first buyer time and a message time. It
// carries no account ID, conversation text, access token or snapshot handle.
function destination(){
 const hash=location.hash.slice(1)
 if(hash==='chat/excel'||hash==='agent1688/excel')return {page:hash.split('/')[0],tab:'guide:xlsx'}
 const project=/^developer\/([a-f0-9]{32})$/.exec(hash)
 if(project||hash==='developer')return {page:'chat',tab:project?'legacy-project:'+project[1]:'daily'}
 const agent=/^(chat|agent1688)\/([a-f0-9]{32})$/.exec(hash)
 if(agent)return {page:agent[1],tab:'profile:'+agent[2]}
 const link=/^stores\/inquiry\/(\d{4}-\d\d-\d\d)\/([^/]{1,160})((?:\/(?:[01]\d|2[0-3]):[0-5]\d:[0-5]\d){0,2})$/.exec(hash)
 if(link){
  try{
   const store=decodeURIComponent(link[2])
   if(/^1688[\p{L}\p{N}_-]{1,48}$/u.test(store))
    return {page:'stores',tab:'inquiry:'+link[1]+':'+store+link[3]}
  }catch{/* Ignore an invalid percent escape. */}
 }
 return {page:hash,tab:''}
}
if(entry)history.replaceState(null,'',location.pathname+location.search+(setupProvider?'#models':initial.get('page')==='connections'?'#connections':initial.get('page')==='deals'?'#deals':initial.get('page')==='chat'?'#chat':''))
const shows:Record<Route,React.ComponentType>={
 tasks:ScheduledTasks,connections:Connections,ads:AdMonitor,online:OnlineAnalysis,files:FileDesk,stores:StoreDesk,
 chat:Chat,agent1688:Chat,skills:Studio,studio:Studio,assistant_access:AssistantAccess,empty:()=> <section className="card" style={{padding:28}}>当前账号暂无可用页面，请联系管理员。</section>,
 permissions:Permissions,deals:Deals,sales:Sales,insights:Sales,plans:Plans,approval:Approval,clients:Clients,cash:Cash,inquiries:Inquiries,
 drafts:Drafts,models:Models,agents:Studio,staff:Members,audit:Audit,
}
function App(){
 const [auth,setAuth] =useState<'loading'|'login'|'must'|'ok'|'retry'>('loading')
 const [data,setData]=useState<Snapshot>(),last=useRef<Snapshot>(undefined)
 const [chatPeriod,startChatIn]=useState('')
 const [route,setRoute]=useState<Route>('sales'),[tab,setTab]=useState('daily')
 const [filter,setFilter]=useState<Filter>(noFilter),filterRef=useRef(noFilter)
 const [stack,setStack]=useState<Panel[]>([]),[busy,setBusy]=useState(false),[online,setOnline]=useState(true)
 const [assistantIntent,setIntent]=useState<AssistantIntent>({seq:0}),[aiOpen,setAI]=useState(false)
 const [toast,setToast]=useState<{msg:string;error:boolean}>(),toaster=useRef(0)
 const [problem,setProblem]=useState(''),sequence=useRef(0)
 const reading=useRef<{query:string;controller:AbortController;result:Promise<Snapshot>}|undefined>(undefined)
 const [newVersion,setNewVersion]=useState(false)
 const startProvider=useRef(setupProvider)
 const notice:Store['notice']=useCallback((msg,error=false)=>{
  if(!msg)return
  clearTimeout(toaster.current);setToast({msg,error});toaster.current=window.setTimeout(()=>setToast(undefined),error?6200:3000)
 },[])
 const show:Store['show']=useCallback((kind,id,payload)=>setStack(a=>[...a,{kind,id,payload,key:fresh()}]),[])
 const reset=(status=401,message='')=>{
  reading.current?.controller.abort();reading.current=undefined
  sequence.current++;last.current=undefined;setData(undefined);setStack([]);setAI(false);startChatIn('');setProblem(message)
  setAuth(status===428?'must':'login');setFilter(noFilter);filterRef.current=noFilter;setIntent({seq:0});setToast(undefined)
 }
 const refresh=useCallback(async(m?:string,f?:Filter)=>{
  const id=++sequence.current
  const previous=last.current
  const params=new URLSearchParams({month:m??previous?.month??'',...(f??filterRef.current)})
  setBusy(true)
  try{
   const query='state?'+params.toString()
   if(reading.current?.query!==query){
    reading.current?.controller.abort()
    const controller=new AbortController()
    reading.current={query,controller,result:api<Snapshot>(query,undefined,controller.signal)}
   }
   const d=await reading.current.result
   if(id!==sequence.current)return
   d.rights=[...d.rights,...d.assistant_rights,'personal']
   if(!previous||previous.identity.id!==d.identity.id||previous.identity.role!==d.identity.role||previous.rights.join()!==d.rights.join()||Object.keys(d.access).some(k=>previous.access[k]!==d.access[k])){
     setIntent({seq:0})
     const target=destination()
     const desired=startProvider.current?'models':target.page
     const page=desired==='agent1688'&&d.rights.includes('shop_chat')?'agent1688':
      pages.find(r=>r.id===desired&&d.rights.includes(r.right))?.id||firstPage(d)
     setRoute(page);setTab(page===target.page&&target.tab?target.tab:page==='insights'?'manager':'daily');setStack([]);setAI(false)
     if(desired&&page!==desired)history.replaceState(null,'','#'+page)
     if(startProvider.current){
       startProvider.current=false
       history.replaceState(null,'',location.pathname+'#'+page)
       if(page==='models')setStack([{kind:'provider',key:fresh()}])
     }
   }
   if(f){setFilter(f);filterRef.current=f}
   last.current=d;setData(d);setOnline(true);setAuth('ok')
  }catch(e){
    if(id!==sequence.current)return
    if(e instanceof ApiError&&(e.status===401||e.status===428)){reset(e.status);return}
    if(!previous){setProblem(asMsg(e));setAuth('retry')}
    else{setOnline(false);notice(asMsg(e),true)}
  }finally{if(id===sequence.current){reading.current=undefined;setBusy(false)}}
 },[notice])
 const afterWrite=useCallback(async(m?:string,f?:Filter)=>{
   reading.current?.controller.abort();reading.current=undefined
   await refresh(m,f)
   return last.current?.revision??0
 },[refresh])
 const {guard,submit,overlay}=useWriteGuard(data,afterWrite,notice)
 const close:Store['close']=useCallback((all,saved)=>{
  if(saved)savedForm()
  const scope=document.querySelector<HTMLElement>(all?'.panel-box':'.panel-page:not([hidden])')
  guard(()=>setStack(a=>all?[]:a.slice(0,-1)),scope)
 },[guard])
 const boot=useCallback(async()=>{
   setAuth('loading')
   if(entry){
     try{await api('session/launch',{ticket:entry})}catch(e){reset(401,asMsg(e));return}
   }
   await refresh()
 },[refresh])
 useEffect(()=>{
   const onAuth=(e:Event)=>reset((e as CustomEvent).detail)
   window.addEventListener('auth-reset',onAuth)
   void boot()
   return()=>window.removeEventListener('auth-reset',onAuth)
 },[boot])
 const go:Store['go']=useCallback((r,tab,onEnter)=>guard(()=>{
   const d=last.current
   const compatible=r==='agent1688'&&!!d?.rights.includes('shop_chat')
   if(!d||(!compatible&&!pages.some(p=>p.id===r&&d.rights.includes(p.right))))return
   if(onEnter?.()===false)return
   if(r==='chat'&&['sales','inquiries','deals','cash','approval','insights','plans','ads','online'].includes(route)){
     startChatIn(d.month)
   }
   setToast(undefined);setStack([]);setAI(false);setRoute(r);setTab(tab||(r==='insights'?'manager':'daily'))
   const suffix=isConversation(r)&&tab?.startsWith('profile:')?'/'+tab.slice(8):
    isConversation(r)&&tab==='guide:xlsx'?'/excel':''
   const next='#'+r+suffix
   if(next!==location.hash&&!(tab&&r==='stores'&&destination().tab===tab)){
    // Preserve pane navigation for browser Back and Forward.
    if(!location.hash)history.replaceState(null,'','#'+route)
    if(location.hash!==next)history.pushState(null,'',next)
   }
   if(!['sales','insights'].includes(r)&&(Object.values(filterRef.current).some(Boolean)||
    (reading.current&&[...new URLSearchParams(reading.current.query.split('?')[1])].some(([k,v])=>k!=='month'&&v))))void refresh(undefined,noFilter)
   document.getElementById('main-view')?.scrollTo({top:0})
 }),[guard,refresh,route])
 useEffect(()=>{
  if(auth!=='ok')return
  function changePage(e:HashChangeEvent){
    const target=destination()
    if(document.querySelector('[data-unsaved="true"],.write-dialog[open]'))history.replaceState(history.state,'',e.oldURL)
    if(pages.some(p=>p.id===target.page)||(target.page==='agent1688'&&pages.some(p=>p.id==='chat')))go(target.page as Route,target.tab||undefined)
  }
  window.addEventListener('hashchange',changePage)
  return()=>window.removeEventListener('hashchange',changePage)
 },[auth,go])
 const assistant:Store['assistant']=(kind,draft,sample,text)=>{
   if(!draft&&!last.current?.rights.includes('entry'))return
   if(!kind&&!draft&&aiOpen){setAI(false);return}
   if(kind||draft)setIntent({kind,draft,sample,text,seq:Date.now()})
   setAI(true)
 }
 useEffect(()=>{
   if(auth!=='ok')return
   let pending=false
   const loaded=document.querySelector<HTMLScriptElement>('script[type="module"][src]')?.getAttribute('src')
   let lastCheck=Date.now()
   async function checkUI(){
     if(!loaded||!loaded.startsWith('/assets/'))return
     lastCheck=Date.now()
     try{
       const res=await fetch('/index.html',{cache:'no-store',credentials:'omit'})
       if(!res.ok)return
       const freshPage=new DOMParser().parseFromString(await res.text(),'text/html')
       const src=freshPage.querySelector('script[type="module"][src]')?.getAttribute('src')
       if(src&&src!==loaded)setNewVersion(true)
     }catch{/* Connection status is handled by the workspace poll. */}
   }
   async function poll(){
    if(document.hidden||pending||!last.current||reading.current)return
    pending=true
    try{
      if(Date.now()-lastCheck>60000)void checkUI()
      const r=await api('revision')
      if(r.identity!==last.current?.identity.id){location.reload();return}
      if(r.revision!==last.current?.revision&&!reading.current)await refresh()
      else setOnline(true)
    }catch{setOnline(false)}finally{pending=false}
   }
   function resume(){if(!document.hidden){lastCheck=0;void poll()}}
   void checkUI()
   const id=window.setInterval(poll,18000)
   document.addEventListener('visibilitychange',resume)
   window.addEventListener('pageshow',resume)
   return()=>{clearInterval(id);document.removeEventListener('visibilitychange',resume);window.removeEventListener('pageshow',resume)}
 },[auth,refresh])
 useEffect(()=>{
  function key(e:KeyboardEvent){
   if(auth!=='ok'||e.defaultPrevented||document.querySelector('dialog[open]'))return
   if((e.ctrlKey||e.metaKey)&&e.key.toLowerCase()==='k'){
    e.preventDefault();if(stack.at(-1)?.kind!=='palette')show('palette')
   }
   if(e.key==='Escape'&&!e.defaultPrevented){
    if(stack.length){e.preventDefault();close()}
    else if(aiOpen)setAI(false)
   }
  }
  window.addEventListener('keydown',key);return()=>window.removeEventListener('keydown',key)
 },[auth,stack,aiOpen,close,show])
 if(auth==='login'||auth==='must')return <Login key={auth} problem={problem} must={auth==='must'} onSuccess={refresh}/>
 if(!data||auth!=='ok')return <div className="boot"><div><Mark size={54}/></div><b>君如协同</b>{auth==='retry'?<><p>{problem}</p><Btn variant="primary" onClick={()=>void refresh()} busy={busy}>重新连接</Btn></>:<span><Spin/>连接工作区</span>}</div>
 const me=data.identity
 const store:Store={data,route,newVersion,chatMonth:chatPeriod||data.today.slice(0,7),go,tab,setTab,can:r=>data.rights.includes(r),show,close,guard,submit,refresh,busy,filter,notice,assistant,
   logout:()=>guard(async()=>{try{await api('session/logout',{});history.replaceState(null,'',location.pathname);reset()}catch(e){notice(asMsg(e),true)}}),
   staff:id=>data.users.find(u=>id===u.id)?.name||id||'—',
   customer:id=>data.customers.find(c=>c.id===id)?.name||data.customer_refs.find(c=>c.id===id)?.name||data.orders.find(o=>o.customer_id===id)?.name||'—',
   sellers:data.users.filter(u=>u.enabled&&['sales','owner','leader'].includes(u.role)&&
     (['owner','ops','manager','admin','finance'].includes(me.role)||u.id===me.id||me.role==='leader'&&me.team===u.team))}
 const Page=shows[route]
 const scope=JSON.stringify([me.id,me.role,me.team,data.access,data.rights])
 const chatKey=isConversation(route)?route+scope+(tab.startsWith('profile:')?tab:'')+(route==='agent1688'?data.shop_chat_scope:data.chat_scope)+JSON.stringify([data.model.id,data.model.version,data.model.provider_version]):scope
 return <Context.Provider value={store}><ConversationProvider key={scope}><WorkspaceProvider><Shell online={online} aiOpen={aiOpen} panels={<PanelHost key={scope} stack={stack}/>}>
 {newVersion&&<div className="ui-update" role="status">页面有更新，请先保存正在编辑的内容。<Btn variant="link" onClick={()=>location.reload()}>刷新到新版</Btn></div>}
 <Page key={chatKey}/></Shell></WorkspaceProvider></ConversationProvider>
 {(data.rights.includes('entry')||(data.rights.includes('view_drafts')&&!!assistantIntent.draft))&&<Assistant key={scope+data.chat_scope} open={aiOpen} intent={assistantIntent} hide={()=>setAI(false)}/>}
 {overlay}
 <AnimatePresence>{toast&&<motion.div key="toast" className={'toast'+(toast.error?' bad':'')} role="status" initial={{y:16,opacity:0}} animate={{y:0,opacity:1}} exit={{y:8,opacity:0}}>{toast.error?<AlertCircle size={18}/>:<CheckCircle2 size={18}/>}<span>{toast.msg}</span><IconBtn label="关闭提示" onClick={()=>setToast(undefined)}><X size={15}/></IconBtn></motion.div>}</AnimatePresence>
 </Context.Provider>
}
createRoot(document.getElementById('root')!).render(<MotionConfig reducedMotion="user"><App/></MotionConfig>)
