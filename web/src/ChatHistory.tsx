import {useEffect,useRef,useState,type ReactNode} from 'react'
import {ChevronDown,History,PanelLeftClose,Pin,RotateCcw,Search,Store,UserRound,X} from 'lucide-react'
import {SessionMenu} from './SessionMenu'
import {useApp,when} from './domain'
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

export function AgentPanel({modal,children}:{modal:boolean;children:ReactNode}){
 const chat=useConversation()
 const {data}=useApp()
 const {small,close,open,uploads,visit,setDrawer,draft}=useWorkspace()
 const {assistants,assistant,visible}=chat
 const activeRole=visible?assistant?.id:''
 const disabled=uploads.uploading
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
  if(!open||!assistants.length)return
  const timer=window.setInterval(()=>tick(Date.now()),60000)
  return()=>window.clearInterval(timer)
 },[open,assistants.length])
 useEffect(()=>{
  if(!open){confirm('');search('');find(false);return}
  if(small&&panel.current){
   panel.current.scrollTop=0
   panel.current.querySelector<HTMLButtonElement>('.rail-collapse')?.focus({preventScroll:true})
  }
 },[open,small])
 useEffect(()=>{
  if(!open||term||!visible)return
  const selected=panel.current?.querySelector<HTMLButtonElement>('.chat-thread[aria-current="true"]')
  const list=selected?.closest<HTMLElement>('.chat-history-list')
  if(!selected||!list||list.scrollHeight<=list.clientHeight)return
  const bounds=list.getBoundingClientRect(),item=selected.getBoundingClientRect()
  if(item.top<bounds.top)list.scrollTop+=item.top-bounds.top
  else if(item.bottom>bounds.bottom)list.scrollTop+=item.bottom-bounds.bottom
 },[open,activeId,chat.index.length,mode,term,visible])
 useEffect(()=>{if(searchOpen)box.current?.focus()},[searchOpen])
 useEffect(()=>{if(chat.busy){confirm('');search('');fold(prev=>prev.filter(k=>k!==activeRole))}},[chat.busy,activeRole])
 function trap(e:React.KeyboardEvent){
  if(e.key==='Escape'&&(pending||searchOpen)){
   e.stopPropagation();confirm('');search('');find(false);return
  }
  if(!modal||e.key!=='Tab')return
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
     {item.pending==='approval'?'待确认':item.pending==='paused'?'已暂停':item.pending==='running'?'执行中':hasDraft?'草稿':relativeTime(item.updated_at,now)}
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
 const collapse=<IconBtn className="rail-collapse" label="收起智能体导航" onClick={close}
  aria-expanded={open} aria-controls="chat-history-panel">
  {small?<X size={18}/>:<PanelLeftClose size={16}/>}
 </IconBtn>
 return <div className="chat-rail" id="chat-history-panel" inert={!open} aria-hidden={!open||undefined}>
  <aside ref={panel} className="chat-history unified-history" aria-label="智能体工作区" role={modal?'dialog':undefined}
   aria-modal={modal||undefined} onKeyDown={trap}>
   {(small||!assistants.length)&&<header className="rail-head agent-pane-head">
    <h2>智能体</h2>{collapse}
   </header>}
   {children}
   {!!assistants.length&&<>
   <header className="rail-head">
    <h2>历史会话</h2>
    <IconBtn label="搜索会话" aria-expanded={searchOpen} onClick={()=>{search('');find(!searchOpen)}}>
     <Search size={16}/>
    </IconBtn>
    <IconBtn label="刷新历史" disabled={chat.loadingIndex} onClick={()=>{chat.refreshIndex();if(visible&&!chat.locked)chat.history()}}>
     <RotateCcw size={14}/>
    </IconBtn>
    {!small&&collapse}
   </header>
   <div className="rail-content">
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
   </div>
   </>}
  </aside>
 </div>
}
