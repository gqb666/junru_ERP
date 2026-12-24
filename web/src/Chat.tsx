import {lazy,Suspense,useEffect,useLayoutEffect,useRef,useState} from 'react'
import Sender,{type SenderRef} from '@ant-design/x/es/sender'
import Welcome from '@ant-design/x/es/welcome'
import {
 ArrowDown,ArrowUp,Blocks,ChevronDown,Ellipsis,Info,PanelLeftOpen,Settings2,ShieldAlert,
 FileCode2,FolderOpen,Square,SquarePen,X,
} from 'lucide-react'
import {api,type Skill,useApp,personalSkills,usableAsset} from './domain'
import {Btn,IconBtn,Mark,Notice,Spin,useAway} from './ui'
import {useConversation,type ConversationItem} from './useConversation'
import {Answer} from './ChatTranscript'
import './chat.css'

import {SessionMenu} from './SessionMenu'
import {ThemeToggle} from './Shell'
import {AgentAvatar,ChatHistory,type AssistantOption} from './ChatHistory'
import {ExportButton} from './WorkChart'
import {useChatFiles} from './ChatFiles'
import {ChatWelcome} from './ChatWelcome'

const ProjectFiles=lazy(()=>import('./ProjectFiles'))
const overlayWidth='(max-width: 1080px)'

function AboutChat(){
 const {data,chatMonth:month,can,route}=useApp()
 const {model,query_concurrency}=data
 const {profile}=useConversation()
 const agent=data.personal.find(p=>p.kind==='agent'&&p.id===profile&&usableAsset(p))
 const boundSkills=[...personalSkills(data),...data.skills].filter(s=>s.usable&&agent?.skills?.includes(s.id))
 const services=data.personal.filter(p=>{
  if(!can('query')||p.kind!=='mcp'||!usableAsset(p))return false
  if(p.global_item)return p.tools?.some(t=>!p.global_tools||p.global_tools.includes(t.name))
  const enabled=p.enabled_tools||p.tools?.map(t=>t.name)||[]
  return agent?agent.connections?.[p.id]?.some(t=>enabled.includes(t)):p.mine&&enabled.length>0
 })
 const shop=route==='agent1688'
 const ref=useRef<HTMLDetailsElement>(null)
 useEffect(()=>{
  function outside(e:Event){if(ref.current?.open&&!ref.current.contains(e.target as Node))ref.current.open=false}
  function esc(e:KeyboardEvent){if(e.key==='Escape'&&ref.current)ref.current.open=false}
  document.addEventListener('pointerdown',outside);document.addEventListener('keydown',esc)
  return()=>{document.removeEventListener('pointerdown',outside);document.removeEventListener('keydown',esc)}
 },[])
 return <details ref={ref} className="chat-about">
  <summary aria-label="模型与会话说明" title={model.plaintext?'当前模型使用 HTTP 明文连接，点击查看详情':'查看模型与会话说明'}>
   {model.plaintext?<ShieldAlert size={16} color="#b57522"/>:<Info size={16}/>}
  </summary>
  <div>
   <b>{model.model}</b>
   <p>本次对话由 {model.endpoint} 处理，只使用本次会话的可见资料、历史摘要和已授权技能。</p>
   {can('files')&&<p>原图只在本轮读取。同一对话里导出表格可沿用模板样式。明确要求参考之前的图片格式时，模型会读取对应的缩略图。</p>}
   {shop?<p>仅查已授权的 1688 店铺。询盘按店内买家去重，查询明细会向当前模型提供旺旺账号。查询聊天记录时会按需提供对话原文，可能含联系方式。侧栏展示所有助手的历史，当前对话只接续自己的记录。</p>:can('query')&&<p>默认查询 {month}。可直接说月份和对象。仅按本人权限查表，发送必要数字与脱敏明细。</p>}
   {model.plaintext&&<p className="chat-warning">当前服务使用 HTTP 明文连接，请勿发送敏感信息。</p>}
   <p>每次提问可请求模型 60 轮、执行工具 60 次。新对话会重置上下文。</p>
   {can('query')&&<p>{query_concurrency===1?'当前逐个执行查询。':`各助手共用 ${query_concurrency} 个并发查询名额。`}{shop&&'店铺连接共 3 路。'}有先后依赖的任务按序执行。</p>}
   {boundSkills.length>0&&<p>已绑定技能　{boundSkills.map(s=>s.name).join('、')}</p>}
   {services.length>0&&<p>已接入 MCP　{services.map(s=>s.name).join('、')}</p>}
   {can('library')&&<p>输入 / 使用已授权的技能。</p>}
  </div>
 </details>
}

function skillText(s:Pick<Skill,'id'>){
 return ({monthly:'本月签约多少？距目标还差多少？',inquiry:'本月有效询盘和重复询盘各有多少？',
          cash:'本月到账多少？还有哪些款项未分配？',deals:'哪些已审合同还需要运营核对？'} as Record<string,string>)[s.id]||''
}

export function Chat(){
 const {data:d,can,tab,notice,go,route}=useApp()
 const shop=route==='agent1688'
 const chat=useConversation()
 const {current,selected,attempt,locked,busy}=chat
 const sessionId=current||attempt?.sessionId||''
 const profile=d.personal.find(s=>s.kind==='agent'&&s.id===chat.profile&&usableAsset(s))
 const assistantOptions:AssistantOption[]=[...(can('chat')?[{id:'chat',name:'通用助手',route:'chat' as const}]:[]),...(can('shop_chat')?[{id:'agent1688',name:'1688 经营助手',route:'agent1688' as const}]:[]),...d.personal.filter(s=>s.kind==='agent'&&usableAsset(s)&&can(s.channel==='agent1688'?'shop_chat':'chat')).map(s=>({id:'profile:'+s.id,name:s.name,route:(s.channel||'chat') as 'chat'|'agent1688'}))]
 const [assistantOpen,setAssistantOpen]=useState(false)
 const assistantMenu=useAway(assistantOpen,()=>setAssistantOpen(false))
 const [actionOpen,toggleActions]=useState(false)
 const actionMenu=useAway(actionOpen,()=>toggleActions(false))
 const currentAssistant=assistantOptions.find(item=>item.id===(profile?'profile:'+profile.id:shop?'agent1688':'chat'))||assistantOptions[0]
 const {model}=d
 const ready=model.mode==='remote'
 const historyKey='junru:conversations:hide-history:'+d.identity.id
 const [desktopHistory,setDesktopHistory]=useState<'auto'|'open'|'hidden'>(()=>{
  try{if(localStorage.getItem(historyKey)==='1')return 'hidden'}catch{}
  return 'open'
 })
 const [drawerOpen,setDrawerOpen]=useState(false)
 const [small,resize]=useState(()=>window.matchMedia(overlayWidth).matches)
 const [inspecting,inspect]=useState(tab.startsWith('legacy-project:'))
 useEffect(()=>{if(tab.startsWith('legacy-project:'))inspect(true)},[tab])
 const projectOpen=can('developer')&&inspecting
 const historyOpen=!projectOpen&&(small?drawerOpen:desktopHistory==='open')
 const historyAction=historyOpen&&!small?'隐藏侧边栏':'历史会话'
 const started=!!current||!!attempt
 const [welcome,restartWelcome]=useState(0)
 // Open once on the first accepted message or a restored thread. Streaming
 // updates must never override a deliberate close.
 useLayoutEffect(()=>{
  if(started&&!small)setDesktopHistory(state=>state==='auto'?'open':state)
 },[started,small])
 function setHistoryOpen(open:boolean){
  if(open)inspect(false)
  if(small){setDrawerOpen(open);return}
  setDesktopHistory(open?'open':'hidden')
  try{
   if(open)localStorage.removeItem(historyKey)
   else localStorage.setItem(historyKey,'1')
  }catch{}
 }
 useEffect(()=>{
  const size=window.matchMedia(overlayWidth)
  const change=()=>{resize(size.matches);setDrawerOpen(false)}
  size.addEventListener('change',change)
  return()=>size.removeEventListener('change',change)
 },[])
 const [question,write]=useState(''),[selection,selectSkill]=useState('')
 const [below,more]=useState(false)
 const [menuIndex,highlight]=useState(0)
 const uploads=useChatFiles(locked,()=>focus())
 const {uploading}=uploads
 const input=useRef<SenderRef>(null),feed=useRef<HTMLDivElement>(null)
 const follow=useRef<'reply'|'end'|'manual'>('reply'),historyButton=useRef<HTMLButtonElement>(null)
 const userScroll=useRef(false)
 function reading(){userScroll.current=true}
 const messages=selected?.messages||[]
 const empty=!messages.length&&!attempt
 type Option=Pick<Skill,'id'|'name'|'description'>
 const [storeSkills,choices]=useState<Option[]>([])
 useEffect(()=>{
  if(!shop||!can('playbooks'))return
  let active=true
  const request=new AbortController()
  api<{items:{id:string;title:string;summary:string;mode:string}[]}>('chat/1688/skills',undefined,request.signal).then(r=>{
    if(active)choices(r.items.map(s=>({id:'guide:'+s.id,name:s.title,
      description:s.mode==='mapped'?s.summary:'仅参考方法 · '+s.summary})))
  }).catch(()=>{if(active)notice('店铺技能暂时无法加载',true)})
  return()=>{active=false;request.abort()}
 },[shop,d.shop_chat_scope])
 const library=can('library')?[...personalSkills(d),...d.skills].filter(s=>s.usable&&(s.channel==='agent1688')===shop):[]
 const workbook=can('library')&&can('playbooks')&&can('query')&&can('files')
 const skills:Option[]=shop?[...library,...storeSkills]:workbook?[...library,
  {id:'guide:xlsx',name:'Excel 工作簿',description:'说清用途即可制表，也可参考样图，保留布局和公式。'}]:library
 const names=(s:Option)=>s.id==='guide:xlsx'?[s.name,s.id,'excel','xlsx','表格']: [s.name,s.id]
 const trial=can('library')&&can('admin')&&tab.startsWith('test:')?d.skills.find(s=>(s.channel==='agent1688')===shop&&s.id===tab.slice(5)&&s.can_manage&&['草稿','已停用'].includes(s.status)):undefined
 const [guide,loadGuide]=useState<{id:string;name:string;description:string}>()
 const skill=trial&&selection===tab?trial:guide?.id===selection?guide:skills.find(s=>s.id===selection)
 const slash=question.match(/^\/([^\s]*)$/)
 const options=slash?skills.filter(s=>names(s).some(name=>shop?name.toLowerCase().includes(slash[1].toLowerCase()):name.toLowerCase().startsWith(slash[1].toLowerCase()))).slice(0,shop?skills.length:7):[]
 useEffect(()=>{
  if(!slash||!options.length)return
  document.querySelector<HTMLElement>('.chat-slash [aria-selected="true"]')?.scrollIntoView({block:'nearest'})
 },[menuIndex,question,options.length])
 function focus(){window.requestAnimationFrame(()=>input.current?.focus())}
 function useSkill(s:Option){
  selectSkill(s===trial?tab:s.id);write(skillText(s));highlight(0);focus()
 }
 useEffect(()=>{
  if(tab==='daily')return
  if(tab==='guide:xlsx'&&!workbook)return
  if(shop){
   const selected=trial||skills.find(s=>s.id===tab)
   if(selected&&selection!==tab)useSkill(selected)
   return
  }
  if(tab.startsWith('guide:')&&can('playbooks')){
   let stale=false
   const id=tab.slice(6)
   api('work/playbooks/'+id).then(r=>{
    if(stale)return
    loadGuide({id:tab,name:r.title,description:r.mode==='dependency'?'仅参考工作方法，外部依赖未接入。':r.summary})
    chat.select('');selectSkill(tab);focus()
   }).catch(()=>{if(!stale)notice('无法读取该技能，请刷新确认权限',true)})
   return()=>{stale=true}
  }
  const picked=trial||skills.find(s=>s.id===tab)
  if(picked)useSkill(picked)
 },[tab,storeSkills])
 useEffect(()=>{
  if(!historyOpen)return
  const close=(e:KeyboardEvent)=>{
   if(e.key!=='Escape'||e.defaultPrevented||document.querySelector('dialog[open],.session-menu,.chat-about[open],.chat-frame.nav-open'))return
   if(assistantOpen||actionOpen){setAssistantOpen(false);toggleActions(false);return}
   if(small)setDrawerOpen(false)
   else setDesktopHistory(started?'hidden':'auto')
   historyButton.current?.focus({preventScroll:true})
  }
  document.addEventListener('keydown',close)
  return()=>document.removeEventListener('keydown',close)
 },[historyOpen,small,started,assistantOpen,actionOpen])
 // Follow short replies, but let a long analysis grow below its opening.
 // Scrolling by hand or choosing the down arrow takes precedence.
 function positionReply(){
  const scroll=feed.current
  if(!scroll||follow.current==='manual')return
  if(scroll.querySelector('.agent-tool[open]'))return
  const turn=scroll.querySelector<HTMLElement>('.chat-turn:last-child')
  const answer=turn?.querySelector<HTMLElement>('.chat-answer')
  if(turn&&answer&&turn.querySelector('.chat-markdown')&&follow.current==='reply'){
   // The timeline is still folding while the first tokens arrive. The top of
   // the answer (avatar), unlike the first paragraph, stays in the same place.
   const head=Math.max(turn.getBoundingClientRect().top-12,answer.getBoundingClientRect().top-86)
   scroll.scrollTop+=head-scroll.getBoundingClientRect().top
  }else scroll.scrollTop=scroll.scrollHeight
  more(scroll.scrollHeight-scroll.scrollTop-scroll.clientHeight>36)
 }
 useLayoutEffect(positionReply,[attempt,current,selected?.updated_at])
 useLayoutEffect(()=>{
  const scroll=feed.current,content=scroll?.firstElementChild
  if(!scroll||!content)return
  let charts=0
  const observer=new ResizeObserver(()=>{
   // Excel previews arrive after the final stream event. Keep a short reply
   // and its download in view, without moving someone reading earlier turns.
   const count=content.querySelectorAll('.chat-turn:last-child .jr-chart').length
   if((busy||count>charts)&&follow.current!=='manual')positionReply()
   else more(scroll.scrollHeight-scroll.scrollTop-scroll.clientHeight>36)
   charts=count
  })
  observer.observe(scroll)
  observer.observe(content)
  return()=>observer.disconnect()
 },[busy,current])
 function bottom(){
  userScroll.current=false;follow.current='end';more(false)
  if(feed.current)feed.current.scrollTo({top:feed.current.scrollHeight,behavior:busy||window.matchMedia('(prefers-reduced-motion:reduce)').matches?'instant':'smooth'})
 }
 function switchThread(id:string){
  if(locked||uploading)return
  uploads.clear()
  chat.select(id);write('');selectSkill('')
  if(!id)restartWelcome(n=>n+1)
  if(small)setDrawerOpen(false)
  userScroll.current=false;follow.current='reply';more(false);focus()
 }
 function visit(row:ConversationItem){
  if(uploading)return
  if(row.id!==current||chat.returnToLive){uploads.clear();write('');selectSkill('')}
  chat.openItem(row)
  if(small)setDrawerOpen(false)
  userScroll.current=false;follow.current='reply';more(false)
 }
 function chooseAssistant(role:AssistantOption){
  if(uploading)return
  setAssistantOpen(false)
  if(small)setDrawerOpen(false)
  const target=role.id.startsWith('profile:')?role.id.slice(8):''
  const existing=chat.index.filter(t=>t.channel===role.route&&t.profile===target)
  const live=existing.find(t=>t.running)
  if(live)return visit(live)
  if(role.id===currentAssistant?.id&&!chat.returnToLive){focus();return}
  const activeElsewhere=chat.index.some(t=>t.channel===role.route&&t.running)
  if(activeElsewhere&&existing.length)return visit(existing[0])
  if(activeElsewhere){notice('该助手组有任务正在执行，可先查看历史会话。');return}
  go(role.route,target?role.id:undefined)
 }
 function send(value=question,choice=selection,skillName='',files=uploads.files,approvalId='',threadOverride=''){
  if(busy&&value.trim()&&attempt?.taskId){
   void chat.supplement(value).then(ok=>{if(ok)write(current=>current===value?'':current)})
   return
  }
  if(!ready||locked||uploading||(!value.trim()&&!files.length))return
  let text=value.trim()||'请概括附件的主要内容。',id=choice
  if(text.startsWith('/')){
   const command=text.slice(1)
   const keyword=command.split(/\s+/)[0].toLowerCase()
   const named=skills.find(item=>names(item).some(name=>name.toLowerCase()===keyword))
   if(!named){notice('没有找到这项技能。输入 / 查看可用技能。',true);return}
   text=command.slice(keyword.length).trim()
   if(named.id==='guide:xlsx')text=text.replace(/^工作簿(?:\s+|$)/,'')
   if(!text){useSkill(named);return}
   id=named.id
  }
  const chosen=trial&&id===tab?trial:guide?.id===id?guide:skills.find(s=>s.id===id)
  if(id&&!chosen){notice('此技能已停用或未授权。',true);return}
  userScroll.current=false;follow.current='reply';more(false);write('');selectSkill('');highlight(0)
  void chat.send(text,id,skillName||chosen?.name,files,approvalId,threadOverride)
  uploads.clear()
  focus()
 }
 if(!can(shop?'shop_chat':'chat'))return null
 if(!chat.active)return <section className="chat-empty">{busy?<><p>这个频道还有对话正在执行，完成后将自动切换。</p>
  <Btn onClick={()=>go(shop?'agent1688':'chat',chat.profile?'profile:'+chat.profile:undefined)}>查看正在执行的对话</Btn></>:<Spin/>}</section>
 if(chat.profile&&(!profile||profile.channel!==route))return <section className="chat-empty"><p>此智能体已停用、取消共享或不在你的使用范围。</p><Btn onClick={()=>go('studio')}>返回我的智能体</Btn></section>
 const jump=below&&<IconBtn label="滚动到最新回复" className="chat-latest" onClick={bottom}><ArrowDown size={16}/></IconBtn>
 function closeHistory(){
  setHistoryOpen(false)
  window.requestAnimationFrame(()=>historyButton.current?.focus({preventScroll:true}))
 }
 return <section className={'chat-page'+(historyOpen?' history-open':'')+(projectOpen?' project-open':'')}>
  {historyOpen&&small&&<button type="button" className="chat-shade" tabIndex={-1} aria-label="关闭历史会话" onClick={closeHistory}/>}
  <ChatHistory assistants={assistantOptions} activeRole={currentAssistant?.id||''}
   newChat={()=>switchThread('')} choose={chooseAssistant} visit={visit} disabled={uploading}
   close={closeHistory} open={historyOpen} small={small}/>
  <div className="chat-stage" inert={small&&historyOpen} {...uploads.events}>
   <div className="chat-title">
    <div className="chat-heading">
     <button type="button" ref={historyButton} className="chat-toolbtn history-reveal" hidden={historyOpen&&!small}
      aria-label={historyAction} title={historyAction} aria-expanded={historyOpen} aria-controls="chat-history-panel"
      onClick={()=>setHistoryOpen(!historyOpen)}><PanelLeftOpen size={18}/></button>
     <div className="assistant-switcher-wrap" ref={assistantMenu}>
      <h1 aria-label={profile?.name||(shop?'1688 智能体':'业务聊天')}>
       <button type="button" className="assistant-switcher" aria-label="切换助手" aria-haspopup="menu"
        aria-expanded={assistantOpen} onClick={()=>setAssistantOpen(value=>!value)}>
        <span>{currentAssistant?.name||'智能体对话'}</span><ChevronDown size={16}/>
       </button>
      </h1>
      {assistantOpen&&<div className="assistant-menu" role="menu" onKeyDown={e=>{
       if(e.key==='Escape'){e.stopPropagation();setAssistantOpen(false)}
      }}>
       {assistantOptions.map(item=><button type="button" role="menuitem" key={item.id}
        className={item.id===currentAssistant?.id?'selected':''} disabled={uploading} onClick={()=>chooseAssistant(item)}>
        <AgentAvatar role={item}/><span>{item.name}</span>
       </button>)}
       {can('personal')&&<div className="assistant-settings">
        <button type="button" role="menuitem" onClick={()=>go('studio',profile?'edit:'+profile.id:'new')}>
         <Settings2 size={16}/>{profile?(profile.mine?'编辑智能体':'查看智能体'):'新建智能体'}
        </button>
       </div>}
      </div>}
     </div>
     {ready&&<AboutChat/>}
     {sessionId&&<SessionMenu key={sessionId} id={sessionId}/>}
    </div>
    <div className="chat-actions">
     <div className="conversation-actions" ref={actionMenu}>
      <button type="button" className="chat-toolbtn more-tools" aria-label="更多对话工具"
       aria-expanded={actionOpen} onClick={()=>toggleActions(v=>!v)}><Ellipsis size={19}/></button>
      <div className={'conversation-tools'+(actionOpen?' show':'')} onClick={()=>toggleActions(false)}>
       <button type="button" className="chat-toolbtn switch-workspace" aria-label="切换工作区" title="切换工作区"
        disabled={locked||uploading} onClick={uploads.switchFolder}><FolderOpen size={17}/><span>切换工作区</span></button>
       {can('developer')&&<button type="button" className="chat-toolbtn project-switch"
        aria-label="项目文件" title="项目文件、差异与终端" aria-expanded={projectOpen} aria-controls="chat-project"
        onClick={()=>{setDrawerOpen(false);inspect(!inspecting)}}><FileCode2 size={17}/><span>项目文件</span></button>}
       {!!current&&!!messages.length&&<ExportButton thread={current}/>}
       {projectOpen&&!small&&<ThemeToggle/>}
      </div>
     </div>
     <button type="button" className="chat-toolbtn new-chat" disabled={locked||uploading}
      aria-label="新对话" onClick={()=>switchThread('')}><SquarePen size={16}/>新对话</button>
    </div>
   </div>

   <div className={'chat-main'+(empty?' chat-start':'')}>
    <div className="chat-feed" ref={feed} onWheel={e=>{if(e.deltaY)reading()}} onPointerDown={reading}
     onTouchMove={reading} onKeyDown={e=>{if(['ArrowUp','ArrowDown','PageUp','PageDown','Home','End',' '].includes(e.key))reading()}} onScroll={e=>{
     const el=e.currentTarget
     const below=el.scrollHeight-el.scrollTop-el.clientHeight
     // Folding the tool timeline also moves the scroll position. It must not
     // cancel following the reply while an asynchronous chart is arriving.
     if(userScroll.current)follow.current=below>36?'manual':'end'
     more(below>36)
    }}>
     <div className="chat-wrap">
      {empty?<section className="chat-empty">
       {chat.fetching?<Spin/>:<>
        {ready&&!skill&&!profile?<ChatWelcome key={welcome}/>:<Welcome variant="borderless" className="jr-welcome" classNames={{title:'jr-welcome-title',description:'jr-welcome-description'}}
         icon={<Mark size={48}/>} title={ready?skill?.name||profile?.name:'还没有分配聊天模型'}
         description={ready?skill?.description||profile?.description||'告诉我这次要处理什么。':can('admin')?'添加模型服务并分配给成员，之后就能在这里直接聊天。':'请联系管理员为你的账号分配模型。'}/>}
        {!ready&&can('admin')&&<Btn variant="primary" onClick={()=>go('models')}>配置模型</Btn>}
        {chat.error&&<Btn variant="link" onClick={()=>void chat.history()}>重新加载历史会话</Btn>}
       </>}
      </section>:<>
       {(attempt?[...messages,attempt]:messages).map((m,index)=><Answer key={m.renderKey||current+'-'+index}
        message={m} attempt={m===attempt?attempt:undefined} locked={locked} decline={chat.decline}
        profile={chat.profile} onUse={locked?undefined:text=>{write(prev=>prev?prev+'\n\n'+text:text);focus()}}
        retry={m===attempt?attempt.resume?
         ()=>void chat.send(m.question,'','',[],attempt.approval?.approval_id,attempt.sessionId):
         ()=>send(m.question,attempt.selection,attempt.skill,attempt.files,attempt.approval?.approval_id,attempt.approval?attempt.sessionId:''):
         m.retryable&&ready&&index===messages.length-1&&!attempt?()=>send(m.question,'','',[]):undefined}/>)}
      </>}
     </div>
    </div>

    {chat.returnToLive?<div className="chat-wrap chat-bottom chat-reading">
      <span>{chat.error||'正在浏览历史，另一段对话还在执行。'}</span>
      <Btn onClick={chat.returnToLive}>返回执行中的对话</Btn></div>:ready?<div className="chat-wrap chat-bottom">
     {!small&&jump}
     {!!options.length&&<div className="chat-slash" role="listbox" aria-label="可用技能">
      {options.map((s,i)=><button type="button" key={s.id} role="option" aria-selected={menuIndex===i} onClick={()=>useSkill(s)}>
       <Blocks size={15}/><b>{s.name}</b><small>{s.description}</small></button>)}
     </div>}
     {skill&&<button className="chat-skill-pill" type="button" aria-label="移除技能" onClick={()=>{selectSkill('');if(question===skillText(skill))write('');focus()}}>
       <Blocks size={14}/>{selection.startsWith('test:')?'试跑 · ':''}{skill.name}<X size={13}/></button>}
     {uploads.strip}
     {uploads.input}
     <Sender prefix={uploads.button||undefined} ref={input} className="chat-compose" aria-label="输入问题" value={question} onChange={s=>{write(s);highlight(0)}}
      autoSize={{minRows:1,maxRows:6}} placeholder={busy?'补充要求，按回车发送…':uploads.files.length?'写下要求，或直接发送…':skill?'使用「'+skill.name+'」提问':empty?shop?can('playbooks')?'问询盘、投放或流量，输入 / 选技能':'问询盘、投放或流量…':'输入问题…':'继续追问…'}
      submitType="enter" loading={busy} onSubmit={v=>send(v)} onCancel={chat.stop}
      onKeyDown={e=>{
       if(e.nativeEvent.isComposing||e.keyCode===229)return false
       if(!options.length){
        if(e.key==='Enter'&&!e.shiftKey&&!e.ctrlKey&&!e.altKey&&!e.metaKey){
         e.preventDefault()
         if(!e.repeat)send()
         return false
        }
        return
       }
       if(e.key==='ArrowDown'||e.key==='ArrowUp'){e.preventDefault();highlight((menuIndex+(e.key==='ArrowDown'?1:-1)+options.length)%options.length);return false}
       if(e.key==='Escape'){write('');return false}
       if(e.key==='Enter'&&!e.shiftKey){e.preventDefault();useSkill(options[menuIndex]||options[0]);return false}
      }}
      suffix={<>{small&&jump}
       {busy&&question.trim()&&attempt?.taskId&&<button type="button" className="chat-send" aria-label="补充要求" title="补充要求" onClick={()=>send()}><ArrowUp size={20}/></button>}
       {busy?<button type="button" className="chat-send" aria-label="停止生成" title="停止生成" onClick={chat.stop}><Square size={14} fill="currentColor"/></button>:
       <button type="button" className="chat-send" aria-label="发送" title="发送" disabled={locked||uploading||(!question.trim()&&!uploads.files.length)} onClick={()=>send()}><ArrowUp size={20} strokeWidth={2.3}/></button>}</>}
     />
    </div>:!empty&&<div className="chat-wrap chat-bottom"><Notice>当前账号尚未分配聊天模型。</Notice></div>}
   </div>
  </div>
  {projectOpen&&<Suspense fallback={null}><ProjectFiles small={small} close={()=>inspect(false)}/></Suspense>}
 </section>
}
