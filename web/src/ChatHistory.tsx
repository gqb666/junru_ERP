import {useEffect,useRef,useState,type ReactNode} from 'react'
import {Blocks,ChevronDown,Clock3,FolderOpen,History,MessagesSquare,PanelLeftClose,Pin,
 Plus,Plug,RotateCcw,Search,SquarePen,Store,UserRound,UsersRound,X} from 'lucide-react'
import {SessionMenu} from './SessionMenu'
import {useApp,when,type Route} from './domain'
import {Btn,IconBtn,Mark,Notice,Spin} from './ui'
import {useWorkspace} from './Workspace'
import {useConversation,type AssistantOption,type ConversationItem} from './useConversation'

function roleId(item:ConversationItem){
 return item.profile?'profile:'+item.profile:item.channel
}

function relativeTime(stamp:string,now:number){
 const elapsed=Math.max(0,Math.floor((now-Date.parse(stamp))/60000))
 if(elapsed<1)return '刚刚'
 if(elapsed<60)return elapsed+'分'
 if(elapsed<1440)return Math.floor(elapsed/60)+'时'
 if(elapsed<43200)return Math.floor(elapsed/1440)+'天'
 return when(stamp).slice(5,10).replace('-','/')
}

export function AgentAvatar({role}:{role:AssistantOption}){
 if(role.id==='chat')return <span className="agent-face general"><Mark size={20}/></span>
 if(role.id==='agent1688')return <span className="agent-face market"><Store size={14}/></span>
 const tint=Array.from(role.name).reduce((sum,char)=>sum+char.charCodeAt(0),0)%5
 return <span className={'agent-face tone-'+tint} aria-hidden>{Array.from(role.name)[0]||<UserRound size={14}/>}</span>
}

export function ChatHistory({business,footer}:{business:ReactNode;footer:ReactNode}){
 const chat=useConversation()
 const {data,go,can,route,show}=useApp()
 const {small,close,open,uploads,visit,newChat,back,setDrawer,launchEditor,draft}=useWorkspace()
 const {assistants,assistant,visible}=chat
 const activeRole=visible?assistant?.id:''
 const disabled=uploads.uploading
 function navigate(target:Route,tab?:string){
  go(target,tab)
  setDrawer(false)
 }
 const [pending,confirm]=useState(''),[filter,search]=useState(''),[searchOpen,find]=useState(false)
 const [folded,fold]=useState<string[]>([])
 const modeKey='junru:conversations:mode:'+data.identity.id
 const [mode,sort]=useState(()=>{try{return localStorage.getItem(modeKey)==='recent'?'recent':'assistant'}catch{return 'assistant'}})
 const [now,tick]=useState(Date.now)
 const panel=useRef<HTMLElement>(null),box=useRef<HTMLInputElement>(null)
 const activeId=chat.current||chat.attempt?.sessionId||''
 const roles=new Map(assistants.map(r=>[r.id,r]))
 const term=filter.trim().toLocaleLowerCase()
 const rows=chat.index.filter(t=>{
  const role=roles.get(roleId(t))
  return role&&(t.title+' '+role.name).toLocaleLowerCase().includes(term)
 })
 const pinned=rows.filter(t=>t.pinned_at).sort((a,b)=>b.pinned_at.localeCompare(a.pinned_at))
 const recent=rows.filter(t=>!t.pinned_at).sort((a,b)=>Date.parse(b.updated_at)-Date.parse(a.updated_at))
 const visibleRoles=assistants.filter(r=>!term||recent.some(t=>roleId(t)===r.id))
 function changeMode(next:string){
  sort(next)
  try{localStorage.setItem(modeKey,next)}catch{/* The current tab still works. */}
 }
 useEffect(()=>{
  if(!open)return
  const timer=window.setInterval(()=>tick(Date.now()),60000)
  return()=>window.clearInterval(timer)
 },[open])
 useEffect(()=>{
  if(!open){confirm('');search('');find(false);return}
  if(small)panel.current?.querySelector<HTMLButtonElement>('.rail-collapse')?.focus({preventScroll:true})
 },[open,small])
 useEffect(()=>{
  if(!open||term||!visible)return
  const selected=panel.current?.querySelector<HTMLButtonElement>('.chat-thread[aria-current="true"]')
  selected?.scrollIntoView({block:'nearest'})
 },[open,activeId,chat.index.length,mode,term,visible])
 useEffect(()=>{if(searchOpen)box.current?.focus()},[searchOpen])
 useEffect(()=>{if(chat.busy){confirm('');search('');fold(prev=>prev.filter(k=>k!==activeRole))}},[chat.busy,activeRole])
 function trap(e:React.KeyboardEvent){
  if(e.key==='Escape'&&(pending||searchOpen)){
   e.stopPropagation();confirm('');search('');find(false);return
  }
  if(!small||e.key!=='Tab')return
  const all=Array.from(panel.current?.querySelectorAll<HTMLElement>('button:enabled,input')||[])
   .filter(button=>button.getClientRects().length)
  if(!all?.length)return
  const first=all[0],last=all[all.length-1]
  if(e.shiftKey&&document.activeElement===first){e.preventDefault();last.focus()}
  if(!e.shiftKey&&document.activeElement===last){e.preventDefault();first.focus()}
 }
 function thread(item:ConversationItem){
  const current=activeRole===roleId(item)&&(activeId===item.id||!!(item.running&&chat.busy&&!activeId))
  const role=roles.get(roleId(item))!
  const hasDraft=!current&&draft.has(role.id+'/'+item.id)
  const stamp=when(item.updated_at)
  const id=item.id.startsWith('running-')?'':item.id
  const control=()=>{confirm('');visit(item)}
  return <div key={item.id} className={'chat-history-item'+(current?' current':'')+(item.pinned_at?' pinned':'')}>
   <button type="button" className="chat-thread" aria-current={current} aria-busy={!!item.running}
    title={item.title+' · '+role.name+' · '+stamp} disabled={disabled} onClick={control}>
    {item.pinned_at?<Pin size={13}/>:mode==='recent'?<AgentAvatar role={role}/>:null}
    <strong>{item.title||'新对话'}</strong>
    {!item.running&&<time className={item.pending?'rail-wait':hasDraft?'rail-draft':''} dateTime={item.updated_at}>
     {item.pending==='approval'?'待确认':item.pending==='paused'?'已暂停':hasDraft?'草稿':relativeTime(item.updated_at,now)}
    </time>}
   </button>
   <SessionMenu history id={id} running={item.running} pinned={!!item.pinned_at}
    pin={item.running||item.pending?undefined:()=>void chat.pinItem(item)} onOpen={()=>confirm('')}
    remove={item.running||item.pending||chat.locked?undefined:()=>confirm(item.id)}/>
   {pending===item.id&&<div className="chat-confirm">
    <Btn className="sm" variant="ghost" onClick={()=>confirm('')}>取消</Btn>
    <Btn className="sm" variant="danger" disabled={chat.locked} onClick={async()=>{if(await chat.deleteItem(item))draft.forget(roleId(item)+'/'+item.id);confirm('')}}>确认删除</Btn>
   </div>}
  </div>
 }
 return <div className="chat-rail" id="chat-history-panel" inert={!open}>
  <aside ref={panel} className="chat-history unified-history" aria-label="工作区侧边栏" role={small?'dialog':undefined}
   aria-modal={small||undefined} onKeyDown={trap}>
   <header className="rail-head">
    <div className="rail-brand"><Mark size={26}/>君如协同</div>
    <IconBtn label={assistants.length?'搜索会话':'搜索与快速跳转'} aria-expanded={searchOpen}
     onClick={()=>{if(!assistants.length){setDrawer(false);show('palette');return}search('');find(!searchOpen)}}>
     <Search size={17}/>
    </IconBtn>
    <IconBtn className="rail-collapse" label={small?(visible?'收起历史':'收起导航'):'隐藏侧边栏'} onClick={close}>
     {small?<X size={18}/>:<PanelLeftClose size={17}/>}
    </IconBtn>
   </header>
   <div className="rail-content">
    <nav className="rail-tools" aria-label="工作区导航">
     {!!assistant&&<div className={'rail-shortcut'+(visible?' selected':'')}>
      <button type="button" aria-current={visible?'page':undefined} onClick={back}>
       <MessagesSquare/>智能体对话</button>
      <IconBtn label="新任务" title="新任务" disabled={disabled||chat.locked} onClick={newChat}><SquarePen size={16}/></IconBtn>
     </div>}
     {can('personal')&&<>
      <div className={'rail-shortcut'+(route==='studio'?' selected':'')}>
       <button type="button" aria-current={route==='studio'?'page':undefined} onClick={()=>navigate('studio')}>
        <UsersRound/>我的智能体</button>
       <IconBtn label="快速新建智能体" title="新建智能体" onClick={()=>launchEditor()}><Plus size={16}/></IconBtn>
      </div>
      <button type="button" aria-current={route==='skills'?'page':undefined} onClick={()=>navigate('skills')}><Blocks/>技能库</button>
      <button type="button" aria-current={route==='agents'?'page':undefined} onClick={()=>navigate('agents')}><Plug/>MCP 接入</button>
      <button type="button" aria-current={route==='tasks'?'page':undefined} onClick={()=>navigate('tasks')}><Clock3/>任务中心</button>
      <button type="button" aria-current={route==='files'?'page':undefined} onClick={()=>navigate('files')}><FolderOpen/>我的文件</button>
     </>}
     {business}
    </nav>
   {!!assistants.length&&<>
   {searchOpen&&<div className="chat-search">
    <Search size={15}/><input ref={box} value={filter} onChange={e=>{search(e.target.value);confirm('')}}
     placeholder="搜索标题或助手" aria-label="搜索所有会话"/>
    <IconBtn label="关闭搜索" onClick={()=>{find(false);search('')}}><X size={15}/></IconBtn>
   </div>}
   <div className="rail-options">
    <div role="group" aria-label="会话排序">
     <button type="button" aria-pressed={mode==='assistant'} onClick={()=>changeMode('assistant')}>按助手</button>
     <button type="button" aria-pressed={mode==='recent'} onClick={()=>changeMode('recent')}>最近</button>
    </div>
    <IconBtn label="刷新历史" disabled={chat.loadingIndex} onClick={()=>{chat.refreshIndex();if(visible&&!chat.locked)chat.history()}}>
     <RotateCcw size={14}/>
    </IconBtn>
   </div>
   <div className="chat-history-list" aria-label="全部对话">
    {chat.indexError&&<Notice kind="error">{chat.indexError}</Notice>}
    {chat.loadingIndex&&!chat.index.length?<span className="chat-progress"><Spin/>加载中</span>:<>
     {!!pinned.length&&<section className="rail-pins"><h3>已置顶</h3>{pinned.map(thread)}</section>}
     {mode==='recent'?recent.map(thread):visibleRoles.map(role=>{
      const items=recent.filter(t=>roleId(t)===role.id)
      const expanded=!folded.includes(role.id)||!!term
      return <section key={role.id} className="rail-group">
       <div className={'rail-group-title'+(role.id===activeRole?' here':'')}>
        <button type="button" disabled={disabled} title={'使用'+role.name} onClick={()=>{chat.chooseAssistant(role);setDrawer(false)}}>
         <AgentAvatar role={role}/><span>{role.name}</span>
        </button>
        {!!items.length&&!term&&<button type="button" aria-expanded={expanded} aria-label={(expanded?'折叠':'展开')+role.name+'的会话'}
         onClick={()=>fold(prev=>expanded?[...prev,role.id]:prev.filter(n=>n!==role.id))}><ChevronDown size={14}/></button>}
       </div>
       {expanded&&items.map(thread)}
      </section>
     })}
     {!rows.length&&!chat.indexError&&<div className="chat-history-empty">
      {term?<Search size={20}/>:<History size={20}/>}<p>{term?'没有匹配的会话':'还没有对话'}</p>
     </div>}
    </>}
   </div>
   </>}
   </div>
   <footer className="rail-footer">{footer}</footer>
  </aside>
 </div>
}
