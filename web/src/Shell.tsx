import {ReactNode,useState,useEffect,useRef} from 'react'
import {motion,AnimatePresence} from 'motion/react'
import {ExportButton} from './WorkChart'
import {Terminal,ListChecks,Sun,Moon,Bot,Megaphone,ChartNoAxesCombined,Store,FolderClosed,MessagesSquare,Blocks,Shield,BookOpen,BriefcaseBusiness,ChartColumn,Check,ChevronDown,ChevronRight,ClipboardCheck,Coins,Command,Database,FileClock,Files,FolderOpen,History,KeyRound,Layers,LogOut,Menu,MessageSquareText,Network,PanelLeft,Plug,Plus,RefreshCw,Search,ShieldCheck,Settings2,SlidersHorizontal,Table2,Target,UserRoundCog,Users,Wallet,X,type LucideIcon} from 'lucide-react'
import {usableAsset,Route,Right,useApp,Snapshot,Panel,isMatch,Staff,asMsg,api,cash} from './domain'
import {Btn,IconBtn,AssistantMark,Mark,useAway,Find,Empty,StateTag,Input,Field,FormError,Spin,Notice} from './ui'

type Page={id:Route;title:string;icon:LucideIcon;right:Right}
export const collections:{id:string;title:string;icon:LucideIcon;pages:Page[]}[]=[
 {id:'sales',title:'业务工作台',icon:BriefcaseBusiness,pages:[
  {id:'inquiries',title:'运营询盘',icon:MessageSquareText,right:'view_inquiries'},
  {id:'clients',title:'客户跟进',icon:Users,right:'view_clients'},
  {id:'sales',title:'销售台账',icon:Table2,right:'report'},
  {id:'deals',title:'成交表',icon:FileClock,right:'deals'},
  {id:'cash',title:'财务回款',icon:Wallet,right:'view_cash'}]},
 {id:'marketing',title:'运营分析',icon:ChartNoAxesCombined,pages:[
  {id:'ads',title:'广告监测表',icon:Megaphone,right:'view_ads'},
  {id:'online',title:'线上数据分析',icon:ChartNoAxesCombined,right:'view_online'},
  {id:'stores',title:'1688 店铺',icon:Store,right:'shop'}]},
 {id:'management',title:'团队管理',icon:Layers,pages:[
  {id:'approval',title:'订单审核',icon:ClipboardCheck,right:'view_approval'},
  {id:'plans',title:'目标与预算',icon:Target,right:'view_plan'},
  {id:'insights',title:'经营总览',icon:ChartColumn,right:'overview'}]},
 {id:'agent',title:'智能体',icon:Network,pages:[
  {id:'chat',title:'业务聊天',icon:MessagesSquare,right:'chat'},
  {id:'agent1688',title:'1688 智能体',icon:MessageSquareText,right:'shop_chat'},
  {id:'developer',title:'开发智能体',icon:Terminal,right:'developer'},
  {id:'studio',title:'我的智能体',icon:Network,right:'personal'},
  {id:'tasks',title:'任务中心',icon:ListChecks,right:'personal'},
  {id:'files',title:'我的文件',icon:FolderClosed,right:'personal'},
  {id:'skills',title:'技能库',icon:Blocks,right:'personal'},
  {id:'drafts',title:'录入草稿',icon:Files,right:'view_drafts'},
  {id:'agents',title:'MCP 接入',icon:Plug,right:'personal'}]},
 {id:'admin',title:'系统设置',icon:Settings2,pages:[
  {id:'connections',title:'平台连接',icon:Plug,right:'admin'},
  {id:'models',title:'模型配置',icon:SlidersHorizontal,right:'admin'},
  {id:'staff',title:'部门与成员',icon:UserRoundCog,right:'admin'},
  {id:'permissions',title:'角色权限',icon:ShieldCheck,right:'admin'},
  {id:'assistant_access',title:'助手权限',icon:Shield,right:'admin'},
  {id:'audit',title:'操作记录',icon:History,right:'admin'}]},
]
export const pages=collections.flatMap(g=>g.pages)
export function firstPage(d:Snapshot):Route{
 const r=d.identity.role
 const initial:Route=r==='admin'?'models':r==='finance'?'cash':r==='ops'?'inquiries':r==='manager'?'insights':'sales'
 const visible=pages.filter(p=>d.rights.includes(p.right))
 return visible.find(p=>p.id===initial)?.id||visible[0]?.id||'empty'
}
function Sidebar({close}:{close:()=>void}){
 const {data:d,route,tab,go,can,busy}=useApp()
 const agents=d.personal.filter(s=>s.kind==='agent'&&s.global_item&&usableAsset(s)&&can(s.channel==='agent1688'?'shop_chat':'chat'))
 const selected=agents.find(s=>tab==='profile:'+s.id)
 const active=collections.find(g=>g.pages.some(x=>x.id===route))?.id||'sales'
 const [expanded,set]=useState<string[]>(Array.from(new Set(['sales','management',...(d.identity.role==='ops'?['marketing']:[]),active])))
 useEffect(()=>{set(prev=>Array.from(new Set([...prev,active])))},[active,route])
 const nav=useRef<HTMLElement>(null)
 useEffect(()=>{
   const timer=window.setTimeout(()=>{
     const host=nav.current,item=host?.querySelector<HTMLElement>('[aria-current="page"]')
     if(!host||!item)return
     const outer=host.getBoundingClientRect(),inner=item.getBoundingClientRect()
     if(inner.bottom>outer.bottom-8||inner.top<outer.top+8){
       host.scrollTo({top:host.scrollTop+inner.top-outer.top-(outer.height-inner.height)/2,
         behavior:matchMedia('(prefers-reduced-motion: reduce)').matches?'instant':'smooth'})
     }
   },225)
   return()=>clearTimeout(timer)
 },[route,tab])
 const counts:Partial<Record<Route,number>>={
   deals:d.identity.role==='ops'&&can('verify_contracts')?d.contract_orders.filter(o=>o.signed_on.startsWith(d.month)&&!o.deal?.match?.verified).length:0,
   approval:d.review_orders.filter(o=>o.status==='待审核').length,
   drafts:d.drafts.filter(i=>i.status==='待确认').length,
   clients:d.customers.filter(i=>i.stage==='待接收').length,inquiries:d.inquiries.filter(i=>i.status==='待核').length,
 }
 return <aside className="sidebar">
  <div className="brand"><Mark size={37}/>君如协同<IconBtn className="mobile-show" label="收起导航" onClick={close}><X size={20}/></IconBtn></div>
  <nav ref={nav} aria-label="工作区导航">{collections.map(g=>{
   const entries=g.pages.filter(p=>can(p.right))
   if(!entries.length)return null
   const open=expanded.includes(g.id)
   const count=entries.reduce((s,i)=>s+(counts[i.id]||0),0)
   return <section className={'collection'+(open?' expanded':'')+(active===g.id?' current':'')} key={g.id}>
    <button type="button" aria-expanded={open} className="group-trigger" onClick={()=>set(p=>p.includes(g.id)?p.filter(v=>v!==g.id):[...p,g.id])}>
      <g.icon size={17}/><span>{g.title}</span>{!open&&count>0&&<b>{count}</b>}<ChevronDown className="turn" size={15}/>
    </button>
    <AnimatePresence initial={false}>{open&&<motion.div initial={{height:0,opacity:0}} animate={{height:'auto',opacity:1}} exit={{height:0,opacity:0}} transition={{duration:.2,ease:[.2,.8,.3,1]}} className="links">
    {entries.flatMap(i=>{
      const active=i.id===route&&!selected&&!tab.startsWith('profile:')||i.id==='studio'&&!selected&&tab.startsWith('profile:')
      const link=<button type="button" key={i.id} aria-current={active?'page':undefined} onClick={()=>{go(i.id);close()}}>
       {active&&<span className="active-bg"/>}
       <i.icon size={16}/><span>{i.title}</span>{!!counts[i.id]&&<b>{counts[i.id]}</b>}
      </button>
      if(i.id!=='studio')return [link]
      return [...agents.map(a=><button key={a.id} className="global-agent" type="button" title={a.name} aria-current={selected?.id===a.id?'page':undefined}
          onClick={()=>{go(a.channel||'chat','profile:'+a.id);close()}}>
        {selected?.id===a.id&&<span className="active-bg"/>}<Bot size={16}/><span>{a.name}</span>
       </button>),link]
    })}</motion.div>}</AnimatePresence>
   </section>
  })}</nav>
  <div className="plant"><img src="/plant.svg" alt=""/></div>
  <div className="org"><span className="org-icon"><Layers size={19}/></span><div>{d.workspace.name}<small>JINCHENG 02</small></div></div>
 </aside>
}
type Theme='dark'|'light'
function colorScheme():Theme{
 try{
  const saved=localStorage.getItem('junru-theme')
  if(saved==='dark'||saved==='light')return saved
 }catch{/* A locked browser can still switch for this session. */}
 return matchMedia('(prefers-color-scheme: dark)').matches?'dark':'light'
}
document.documentElement.dataset.theme=colorScheme()
function ThemeToggle({menu=false}:{menu?:boolean}){
 const [theme,setTheme]=useState<Theme>(colorScheme)
 const label=theme==='dark'?'切换浅色模式':'切换深色模式'
 const icon=theme==='dark'?<Sun size={17}/>:<Moon size={16}/>
 useEffect(()=>{
  function sync(){setTheme(document.documentElement.dataset.theme as Theme)}
  function follow(e:StorageEvent){
    if(e.key==='junru-theme'){document.documentElement.dataset.theme=colorScheme();sync()}
  }
  window.addEventListener('theme-change',sync)
  window.addEventListener('storage',follow)
  return ()=>{window.removeEventListener('theme-change',sync);window.removeEventListener('storage',follow)}
 },[])
 function switchMode(){
  const next=theme==='dark'?'light':'dark'
  document.documentElement.dataset.theme=next
  try{localStorage.setItem('junru-theme',next)}catch{/* Session only. */}
  window.dispatchEvent(new Event('theme-change'))
 }
 return menu?<button type="button" className="theme-menu" onClick={switchMode}>{icon}{label}</button>:
  <IconBtn label={label} className="theme-toggle" onClick={switchMode}>{icon}</IconBtn>
}
function Profile(){
 const {data:d,show,logout}=useApp(),[visible,set]=useState(false),ref=useAway(visible,()=>set(false))
 const me=d.identity
 const display=me.name
 const levels=Object.values(d.access)
 const editable=levels.filter(level=>level==='edit').length
 const assistants=(['entry','chat','shop_chat'] as const).filter(id=>d.assistant_rights.includes(id)).length
 return <div className="profile" ref={ref}>
   <button type="button" className="profile-btn" aria-label="个人菜单" aria-expanded={visible} onClick={()=>set(!visible)}>
    <span className="avatar">{me.role==='owner'?'管':me.name[0]}</span><span>{display}</span><ChevronDown size={13}/>
   </button>
   {visible&&<div className="popover profile-card">
    <strong>{display}</strong><small>{display===d.roles[me.role]?'登录名':d.roles[me.role]} · {me.username}</small>
    {me.role==='owner'&&<div className="profile-grants" aria-label="我的权限">
      <div><Table2 size={15}/>可编辑表格<strong>{editable} / {levels.length}</strong></div>
      <div><MessagesSquare size={15}/>已开通助手<strong>{assistants} / 3</strong></div>
    </div>}
    <div className="menu-divider"/>
    <ThemeToggle menu/>
    <button onClick={()=>{show('password');set(false)}}><KeyRound size={16}/>{me.has_password?'修改登录密码':'设置登录密码'}</button>
    <button onClick={()=>{show('guide');set(false)}}><BookOpen size={16}/>使用帮助</button>
    <button onClick={logout}><LogOut size={16}/>退出登录</button>
   </div>}
 </div>
}
export function Shell({children,online,aiOpen,panels}:{children:ReactNode;online:boolean;aiOpen:boolean;panels:ReactNode}){
 const {data:d,go,show,can,route,tab,refresh,busy,assistant}=useApp()
 const [hidden,setHidden]=useState(false),[drawer,slide]=useState(false)
 const group=collections.find(g=>g.pages.some(p=>p.id===route))||{title:'工作区'}
 const name=d.personal.find(s=>s.kind==='agent'&&tab==='profile:'+s.id&&usableAsset(s))?.name||pages.find(i=>i.id===route)?.title||'暂无页面'
 useEffect(()=>{document.title=name+' · 君如协同'},[name])
 useEffect(()=>{
  const esc=(e:KeyboardEvent)=>{if(e.key==='Escape')slide(false)}
  window.addEventListener('keydown',esc)
  return()=>window.removeEventListener('keydown',esc)
 },[])
 function toggle(){if(window.innerWidth<=880)slide(!drawer);else setHidden(!hidden)}
 return <div className={'frame'+(hidden?' compact':'')+(drawer?' nav-open':'')+(aiOpen?' ai-open':'')}>
   {drawer&&<button type="button" aria-label="关闭菜单" className="mobile-mask" onClick={()=>slide(false)}/>}
   <Sidebar close={()=>slide(false)}/>
   <div className="workspace">
    <header className="top">
      <div className="crumb">
       <IconBtn label="切换侧边栏" onClick={toggle}><PanelLeft size={18}/></IconBtn>
       <span className="crumb-org">{d.workspace.name}</span><ChevronRight className="crumb-org" size={14}/><b>{group.title}</b><ChevronRight className="crumb-next" size={14}/><strong>{name}</strong>
      </div>
      <div className="tools">
       <button type="button" title="搜索与快速跳转" aria-label="全局搜索" className="global-search" onClick={()=>show('palette')}><Search size={15}/><span>搜索</span> <kbd>Ctrl K</kbd></button>
       <span className={'status-dot'+(!online?' offline':'')} title={online?(d.site==='cloud'?'云服务器运行 · 独立 MySQL 测试库':d.storage==='mysql-test'?'本机运行 · 远程 MySQL 测试库':'本地 SQLite · 模拟数据'):'连接暂时中断，请刷新'}><i/>{!online?'连接中断':d.site==='cloud'?'云端试用':d.storage==='mysql-test'?'本机试用':'本地演示'}</span>
       {!['empty','chat','agent1688','studio','skills','agents','files','tasks','developer'].includes(route)&&<ExportButton/>}
       <ThemeToggle/>
       <IconBtn label="刷新数据" onClick={()=>void refresh()} disabled={busy}><RefreshCw size={15} className={busy?'spin':''}/></IconBtn>
       {can('entry')&&<Btn className={'ai-trigger'+(aiOpen?' pressed':'')} aria-label="打开智能录单助手" onClick={()=>assistant()}><AssistantMark size={18}/><span>智能录单助手</span></Btn>}
       <Profile/>
      </div>
      {busy&&<div className="busy-line"/>}
    </header>
    <main id="main-view">
     {!online&&<Notice kind="warn">暂时无法刷新服务器数据，当前仍显示上次读取的内容。请检查连接后重试。</Notice>}
     <div className="slide-view" key={route}>{children}</div>
    </main>
    {panels}
   </div>
 </div>
}
export function Palette(){
 const {can,close,go,show,data:d}=useApp()
 const [q,set]=useState(''),[active,choose]=useState(0)
 const results:{name:string;subtitle:string;run:()=>void;icon:LucideIcon}[]=[]
 pages.filter(p=>can(p.right)&&isMatch(q,p.title)).forEach(p=>results.push({name:p.title,subtitle:'页面',run:()=>go(p.id),icon:p.icon}))
 if(q.trim()){
 d.personal.filter(s=>s.kind==='agent'&&usableAsset(s)&&can(s.channel==='agent1688'?'shop_chat':'chat')&&isMatch(q,s.name,s.description))
  .forEach(s=>results.push({name:s.name,subtitle:'智能体',run:()=>go(s.channel||'chat','profile:'+s.id),icon:Bot}))
 const visibleOrders=new Map([...d.orders,...d.review_orders].map(o=>[o.id,o]))
 ;[...visibleOrders.values()].filter(o=>isMatch(q,o.number,o.unit,o.name)).forEach(o=>results.push({name:o.number+' · '+o.name,subtitle:'订单 · ¥'+cash(o.amount),run:()=>show('order',o.id),icon:Table2}))
 d.customers.filter(c=>isMatch(q,c.name,c.contact,c.phone_mask)).forEach(c=>results.push({name:c.name,subtitle:'客户 · '+c.stage,run:()=>show('client',c.id),icon:Users}))
 d.inquiries.filter(i=>isMatch(q,i.account,i.platform)).forEach(i=>results.push({name:i.account||i.platform,subtitle:'询盘 · '+i.date,run:()=>show('inquiry',i.id),icon:MessageSquareText}))
 d.payments.filter(p=>isMatch(q,p.number,p.payer)).forEach(p=>results.push({name:p.number+' · '+p.payer,subtitle:'流水 · ¥'+cash(p.amount),run:()=>show('receipt',p.id),icon:Wallet}))
 }
 function run(n:number){if(results[n]){close();results[n].run()}}
 return <div className="palette" onKeyDown={e=>{
 if(e.key==='Enter'){e.preventDefault();run(active)}
 if(['ArrowDown','ArrowUp'].includes(e.key)){
 e.preventDefault();const next=Math.max(0,Math.min(49,results.length-1,active+(e.key==='ArrowDown'?1:-1)));choose(next)
 document.getElementById('jump-'+next)?.scrollIntoView({block:'nearest'})}
 }}>
 <div className="between"><Search size={18}/><Input autoFocus value={q} on={v=>{set(v);choose(0)}} placeholder="查客户、合同号、流水或页面"/><IconBtn label="关闭搜索" onClick={()=>close()}><X size={19}/></IconBtn></div>
 <div className="results">{results.slice(0,50).map((r,i)=><button id={'jump-'+i} key={i} className={i===active?'chose':''} onMouseEnter={()=>choose(i)} onClick={()=>run(i)}><r.icon size={16}/><span>{r.name}</span><small>{r.subtitle}</small></button>)}
 {!results.length&&<Empty title="没有匹配结果" help="请缩短关键词，或试试合同号"/>}</div>
 <footer>↑ ↓ 选择　 Enter 打开　 Esc 关闭</footer></div>
}

export function Login({must,problem,onSuccess}:{must:boolean;problem:string;onSuccess:()=>Promise<void>}){
 const [site,setSite]=useState('')
 useEffect(()=>{let current=true;void api('health').then(r=>{if(current)setSite(r.public?'public':r.site)}).catch(()=>{});return()=>{current=false}},[])
 const [username,setUsername]=useState(''),[pw,setPw]=useState(''),[next,setNext]=useState(''),[error,setError]=useState(problem),[busy,start]=useState(false)
 async function enter(e:React.FormEvent){
  e.preventDefault();if(busy)return
  start(true);setError('')
  try{
   if(must)await api('session/password',{current:pw,password:next})
   else await api('session/login',{username,password:pw})
   await onSuccess()
  }catch(err){setError(asMsg(err))}finally{start(false)}
 }
 return <div className="login-page"><div className="login-box">
 <section className="login-brand"><div className="brand"><Mark/>君如协同</div><h2>金城二部</h2><p>运营 · 销售 · 财务</p><img src="/plant.svg" alt=""/></section>
 <form onSubmit={enter}><h1>{must?'更新登录密码':'登录工作区'}</h1><p>{must?'首次使用请更改临时密码。':site==='public'?'云端工作区 · 公网登录':site==='cloud'?'云端工作区 · 独立测试环境':site==='desktop'?'本机工作区 · 独立测试环境':'独立测试环境'}</p>
 {!must&&<Field label="登录名"><Input value={username} on={setUsername} autoComplete="username" placeholder="输入员工账号" required autoFocus/></Field>}
 <Field label={must?'临时密码':'密码'}><Input type="password" value={pw} on={setPw} autoComplete="current-password" required placeholder={must?'输入管理员设置的临时密码':'输入登录密码'}/></Field>
 {must&&<Field label="新密码"><Input type="password" value={next} on={setNext} autoComplete="new-password" required placeholder="至少 10 个字符"/></Field>}
 <FormError value={error}/><Btn variant="primary" type="submit" busy={busy}>{must?'保存并进入':'登录'}</Btn>
 <div className="login-tip">{must?<Btn variant="link" onClick={async()=>{await api('session/logout',{});location.reload()}}>返回登录</Btn>:site==='public'?<>请使用管理员开通的员工账号。<br/>首次登录后请设置个人密码。</>:site==='cloud'?<>请使用云端工作区开通的员工账号。<br/>管理员也可使用「打开云端君如.cmd」。</>:site==='desktop'?<>本机负责人可双击项目目录下的<br/><b>「打开君如.cmd」</b>直接进入。</>:null}</div>
 </form></div></div>
}
