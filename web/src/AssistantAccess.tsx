import {useEffect,useRef,useState,type ReactNode} from 'react'
import {Gauge,Minus,Plus,PackagePlus,Terminal} from 'lucide-react'
import {Blocks,ChartColumn,Check,ChevronDown,ChevronRight,CircleCheck,CirclePlus,ClipboardList,Eye,EyeOff,FilePenLine,Inbox,LockKeyhole,MessagesSquare,Plug,RotateCcw,Save,Search,ShieldCheck,Table2,Trash2,UsersRound,X,type LucideIcon} from 'lucide-react'
import {ApiError,api,asMsg,isMatch,Role,Snapshot,Staff,useApp} from './domain'
import {Btn,Empty,Find,IconBtn,PageTitle} from './ui'
import './assistant-access.css'

type Policy=NonNullable<Snapshot['assistant_policy']>
type Feature=Policy['features'][number]
type Row=Record<string,boolean>
type Mode='role'|'user'
type Draft={base:Policy;roles:Record<string,Row>;users:Record<string,Row>;queries:Record<string,number>}
type Target={id:string;role:Role;person?:Staff}
type Popup='preview'|'overview'|'pick'
const icons:Record<string,LucideIcon>={
 entry:FilePenLine,chat:MessagesSquare,shop_chat:MessagesSquare,query:Search,library:Blocks,skill_create:CirclePlus,
 install_skill:PackagePlus,install_mcp:Plug,install_cli:Terminal,skill_delete:Trash2,monthly:ChartColumn,inquiry:Inbox,deals:ClipboardList,cash:Table2,external:Plug
}
const labels=(feature:Feature,enabled:boolean)=>feature.action?(enabled?'允许':'禁止'):(enabled?'可见':'不可见')
const different=(policy:Policy,original:Row|undefined,row:Row)=>
 policy.features.filter(f=>original?.[f.id]!==row[f.id])

// A personal row contains explicit exceptions only. A false value is a real denial.
function evaluate(policy:Policy,role:Role,member?:Staff){
 const personal=member?policy.users[member.id]:undefined
 const requested=(key:string)=>personal?.[key]??policy.roles[role]?.[key]??false
 function limit(key:string){
  if(member&&!member.enabled)return '账号已停用'
  return (member&&policy.user_limits?.[member.id]?.[key])||policy.limits?.[role]?.[key]||''
 }
 function barrier(f:Feature){
  if(!requested(f.id))return ''
  if(limit(f.id))return limit(f.id)
  if(f.id==='skill_create'||f.id==='skill_delete'||f.id==='playbooks')return requested('library')&&!limit('library')?'':'技能库未开启'
  if(f.group==='智能体自主安装'){
   if(!requested('query')||limit('query'))return '需先开启聊天内查数'
   if((!requested('chat')||limit('chat'))&&(!requested('shop_chat')||limit('shop_chat')||!requested('shop')||limit('shop')))return '需先开启可用的智能体'
   if(f.id==='install_mcp'&&(!requested('external')||limit('external')))return '需先开启 MCP 接入'
   if(f.id==='install_skill'&&(!requested('library')||limit('library')))return '需先开启技能库'
  }
  if(f.id==='shell'&&!requested('developer'))return '需先开启项目文件与命令'
  if(f.id==='developer'||f.id==='shell'){
   if((!requested('chat')||limit('chat'))&&(!requested('shop_chat')||limit('shop_chat')||!requested('shop')||limit('shop')))return '需先开启可用的智能体'
   if(!requested('query')||limit('query'))return '需先开启聊天内查数'
   if(!requested('files')||!requested('compute'))return '需开启个人文件和云端 Python'
  }
  if(f.id==='shop_chat'){
   if(!requested('shop')||limit('shop'))return '需先开启店铺分析'
   if(!requested('query')||limit('query'))return '需先开启聊天内查数'
  }
  if(f.id==='query'&&(!requested('shop_chat')||limit('shop_chat'))||f.group==='业务技能'&&f.channel!=='agent1688'){
   if(!requested('chat')||limit('chat'))return '业务聊天未开启'
  }
  if(f.group==='业务技能'){
   if(f.channel==='agent1688'&&(!requested('shop_chat')||limit('shop_chat')||!requested('shop')||limit('shop')))return '1688 智能体未开启'
   if(f.id==='shop_report'&&(!requested('shop')||limit('shop')))return '店铺分析未开启'
   if(!requested('library')||limit('library'))return '技能库未开启'
   if(f.needs_query!==false&&(!requested('query')||limit('query')))return '聊天查数未开启'
  }
  return ''
 }
 return policy.features.map(feature=>{
  const reason=barrier(feature)
  return {feature,reason,enabled:requested(feature.id)&&!reason}
 })
}

function emptyDraft(base:Policy):Draft{return {base,roles:{},users:{},queries:{}}}
function hasEdits(d:Draft){return [d.roles,d.users,d.queries].some(rows=>Object.keys(rows).length>0)}
function concurrency(p:Policy,id:string){return p.concurrency.users[id]??p.concurrency.default}
function stageQueries(d:Draft,id:string,value:number){
 const queries={...d.queries}
 if(concurrency(d.base,id)===value)delete queries[id]
 else queries[id]=value
 return {...d,queries}
}
function stage(draft:Draft,mode:Mode,id:string,row:Row):Draft{
 const section=mode==='role'?'roles':'users'
 const changed={...draft[section]}
 const initial=mode==='role'?draft.base.roles[id as Role]:draft.base.users[id]
 if(different(draft.base,initial,row).length)changed[id]=row
 else delete changed[id]
 return {...draft,[section]:changed}
}

function AccessDialog({title,dismiss,children}:{title:string;dismiss:()=>void;children:ReactNode}){
 const ref=useRef<HTMLDialogElement>(null)
 useEffect(()=>{
  const dialog=ref.current!
  dialog.showModal()
  return ()=>dialog.close()
 },[])
 return <dialog ref={ref} className="aa-dialog" aria-label={title} onCancel={dismiss} onKeyDown={e=>e.stopPropagation()}
  onClick={e=>{if(e.target===ref.current)dismiss()}}>
  <div className="aa-dialog-content">
   <div className="between"><h2>{title}</h2><IconBtn label="关闭" onClick={dismiss}><X size={18}/></IconBtn></div>
   {children}
  </div>
 </dialog>
}

export function AssistantAccess(){
 const {data:d}=useApp()
 if(!d.assistant_policy)return <Empty title="暂无助手权限配置"/>
 return <><AccessEditor live={d.assistant_policy}/><UnifiedAgentPolicy/></>
}

function UnifiedAgentPolicy(){
 const {data:d,refresh,notice}=useApp()
 const admin=d.agent_policy_admin
 const allRoles=Object.keys(d.roles) as Role[]
 const [on,setOn]=useState(!!admin?.full_access)
 const [selected,setSelected]=useState<Role[]>(admin?.roles??allRoles)
 const [saving,setSaving]=useState(false)
 useEffect(()=>{
  setOn(!!admin?.full_access)
  setSelected(admin?.roles??allRoles)
 },[d.revision,admin?.full_access,(admin?.roles??[]).join(',')])
 if(!admin)return null
 function toggle(role:Role){
  setSelected(old=>old.includes(role)?old.filter(item=>item!==role):[...old,role])
 }
 async function save(){
  if(saving)return
  setSaving(true)
  try{
   await api('work/agent-policy',{full_access:on,roles:selected})
   await refresh();notice('统一默认智能体策略已保存')
  }catch(error){notice(asMsg(error),true)}
  finally{setSaving(false)}
 }
 return <section className="card aa-board" style={{margin:'20px auto',maxWidth:1280}} aria-label="统一默认智能体">
  <div className="aa-heading"><div><h2>统一默认智能体<span className="aa-badge">1688 · 业务 · 通用</span></h2>
   <small>开启后仅选中的角色看到「默认智能体」，可使用全部已注册工具、技能、业务表和开发环境。</small></div>
   <div className="actions"><Btn variant="primary" busy={saving} onClick={()=>void save()}><Save size={15}/>保存统一策略</Btn></div></div>
  <div className="aa-desc"><ShieldCheck size={17}/><div><b>启用全权默认智能体</b>
   <small>关闭时保持各角色原来的通用助手和 1688 助手；开启后完全访问、shell/curl/npm 及外网入口打开。</small></div></div>
  <div className="aa-segment" role="group" aria-label="全权默认智能体开关">
   <button type="button" aria-pressed={!on} onClick={()=>setOn(false)}>关闭</button>
   <button type="button" aria-pressed={on} onClick={()=>setOn(true)}>开启</button>
  </div>
  <div className="aa-desc"><MessagesSquare size={17}/><div><b>可见角色</b><small>未选中的角色保持原来的权限和入口。</small></div></div>
  <div className="aa-segment" role="group" aria-label="统一默认智能体可见角色">
   {allRoles.map(role=><button type="button" key={role} aria-pressed={selected.includes(role)} onClick={()=>toggle(role)}>{d.roles[role]}</button>)}
  </div>
 </section>
}

function AccessEditor({live}:{live:Policy}){
 const {data:d,submit,refresh,notice}=useApp()
 const [mode,setMode]=useState<Mode>('role')
 const [selected,setRole]=useState<Role>('sales')
 const [memberId,setMember]=useState('')
 const [draft,setDraft]=useState<Draft|null>(null)
 const [saving,setSaving]=useState(false)
 const [popup,open]=useState<Popup>()
 const [search,setSearch]=useState(''),[filter,setFilter]=useState('')
 const [conflict,flag]=useState(false)
 const personal=mode==='user'
 const base=draft?.base??live
 const policy:Policy={...base,limits:live.limits,user_limits:live.user_limits,
  roles:{...base.roles,...draft?.roles},users:{...base.users,...draft?.users}}
 const roles=(Object.keys(d.roles) as Role[]).filter(key=>policy.roles[key])
 const users=d.users.filter(u=>policy.roles[u.role])
 const staff=new Map(users.map(u=>[u.id,u]))
 const department=new Map(d.departments.map(item=>[item.id,item.name]))
 const roleMembers=(r:Role)=>users.filter(u=>u.role===r)
 const roleId=roles.includes(selected)?selected:roles[0]
 const person=personal?(staff.get(memberId)??roleMembers(roleId)[0]??users[0]):undefined
 const role=person?.role??roleId,id=person?.id??role
 const {default:standard,maximum}=policy.concurrency
 const queryCount=(key:string)=>draft?.queries[key]??concurrency(base,key)
 const slots=queryCount(id)
 const validSlots=(v:number)=>Number.isInteger(v)&&v>=1&&v<=maximum
 const invalid=draft&&Object.keys(draft.queries).find(key=>!validSlots(draft.queries[key]))
 const row=person?policy.users[id]||{}:policy.roles[role]
 const original=person?base.users[id]||{}:base.roles[role]
 const choice=person?.name||d.roles[role]
 const allRoles=roles.map(role=>({id:role,role}))
 const allPeople=users.map(person=>({id:person.id,role:person.role,person}))
 const overrides=(uid:string)=>Object.keys(policy.users[uid]??{}).length
 const customized=(uid:string)=>overrides(uid)>0||queryCount(uid)!==standard
 const exceptions=roleMembers(role).filter(u=>overrides(u.id)).length
 const groups=Array.from(new Set(policy.features.map(f=>f.group)))
 const effective=evaluate(policy,role,person)
 const allowEdit=live.manageable.includes(role)&&(!personal||!!person)
 const stale=!!draft&&!saving&&(conflict||live.version!==base.version||
   live.features.length!==base.features.length||live.features.some((f,i)=>f.id!==base.features[i].id)||
   [...Object.keys(draft.users),...Object.keys(draft.queries)].some(key=>!staff.has(key)||!live.manageable.includes(staff.get(key)!.role)))
 const disabled=stale||saving||!allowEdit
 const count=draft?Object.entries(draft.roles).reduce((n,[key,value])=>n+different(base,base.roles[key as Role],value).length,0)
  +Object.entries(draft.users).reduce((n,[key,value])=>n+different(base,base.users[key],value).length,0)+Object.keys(draft.queries).length:0
 const affected=draft?users.filter(u=>{
  if(u.id in draft.queries)return true
  if(!draft.roles[u.role]&&!draft.users[u.id])return false
  const previous=evaluate(base,u.role,u)
  return evaluate(policy,u.role,u).some((item,index)=>previous[index].enabled!==item.enabled)
 }).length:0
 const defaults:Row=personal?{}:{...policy.defaults[role]}
 for(const feature of policy.features){
  if(feature.locked&&row[feature.id]!==undefined)defaults[feature.id]=row[feature.id]
 }
 const atDefault=!different(policy,defaults,row).length
 const scope=personal?'个人设置优先，其余项目跟随角色。':
   exceptions?exceptions+' 人有单独设置，修改角色会保留个人例外。':'新成员自动跟随角色设置。'

 useEffect(()=>{
  if(!draft)return
  const warn=(e:BeforeUnloadEvent)=>{e.preventDefault();e.returnValue=true}
  window.addEventListener('beforeunload',warn)
  return ()=>window.removeEventListener('beforeunload',warn)
 },[!!draft])
 function select(target:Target){
  setMode(target.person?'user':'role')
  if(target.person)setMember(target.person.id)
  setRole(target.role)
  open(undefined)
  document.getElementById('main-view')?.scrollTo({top:0})
 }
 function switchMode(next:Mode){
  if(next===mode)return
  setSearch('')
  const current=staff.get(memberId)
  const candidate=current?.role===role?current:roleMembers(role)[0]??users[0]
  if(next==='user'&&candidate)select({id:candidate.id,role:candidate.role,person:candidate})
  else select({id:role,role})
 }
 function showPopup(name:Popup){setFilter('');open(name)}
 function matches(t:Target,q:string){
  const u=t.person
  return isMatch(q,d.roles[t.role],u?.id,u?.name,u?.username,u?.team,u&&department.get(u.department_id))
 }
 function update(next:Row){
  if(disabled)return
  const edit=stage(draft??emptyDraft(live),mode,id,next)
  setDraft(hasEdits(edit)?edit:null)
 }
 function setSlots(value:number){
  if(disabled||!person)return
  const edit=stageQueries(draft??emptyDraft(live),person.id,value)
  setDraft(hasEdits(edit)?edit:null)
 }
 function setFeature(key:string,value:'inherit'|'show'|'hide'){
  const next={...row}
  if(value==='inherit')delete next[key]
  else next[key]=value==='show'
  update(next)
 }
 function undo(){setDraft(null);flag(false)}
 // Reapply only changed cells to the latest snapshot. Never overwrite another
 // administrator's unrelated settings or revive a skill that has been removed.
 function reconcile(){
  if(!draft)return
  let merged=emptyDraft(live)
  let skipped=false
  const currentKeys=new Set(live.features.map(f=>f.id))
  for(const mode of ['role','user'] as const){
   const isUser=mode==='user'
   for(const [key,row] of Object.entries(isUser?draft.users:draft.roles)){
    const target=isUser?staff.get(key)?.role:key as Role
    if(!target||!live.manageable.includes(target)){skipped=true;continue}
    const next={...(isUser?live.users[key]:live.roles[target])}
    for(const f of different(base,isUser?base.users[key]:base.roles[target],row)){
     if(!currentKeys.has(f.id)){skipped=true;continue}
     if(row[f.id]===undefined)delete next[f.id]
     else next[f.id]=row[f.id]
    }
    merged=stage(merged,mode,key,next)
   }
  }
  for(const [key,value] of Object.entries(draft.queries)){
   const member=staff.get(key)
   if(!member||!live.manageable.includes(member.role)){skipped=true;continue}
   merged=stageQueries(merged,key,value)
  }
  const pending=hasEdits(merged)
  setDraft(pending?merged:null)
  flag(false)
  notice(skipped?'已跳过失效或无权修改的项目，请重新核对':pending?'已载入最新设置，请核对标记的修改后再保存':'已同步最新权限')
 }
 async function save(){
  if(!draft||saving||stale||invalid)return
  setSaving(true)
  try{
   await submit('assistant_policy',{version:base.version,roles:draft.roles,users:draft.users,query_concurrency:draft.queries})
   undo()
  }catch(error){
   if(error instanceof ApiError&&error.status===409){flag(true);await refresh()}
   notice(asMsg(error),true)
  }finally{setSaving(false)}
 }
 function picker(q:string,overview=false){
  const items:Target[]=(overview||personal?allPeople:allRoles).filter(t=>matches(t,q))
  return items.length?items.map(target=>{
   const u=target.person,key=target.id
   const changed=u?draft?.users[key]||draft?.queries[key]!==undefined:draft?.roles[key]
   const enabled=overview&&u?evaluate(policy,u.role,u).filter(item=>item.enabled):[]
   return <button type="button" className="aa-subject" key={key} data-subject={key} aria-pressed={overview?undefined:key===id}
     onClick={()=>{if(overview)setSearch('');select(target)}}>
    {u&&<span className="aa-person">{u.name[0]}</span>}
    <span className="aa-identity"><b>{u?.name||d.roles[target.role]}{changed&&<i className="aa-dot" aria-label="有修改" role="img"/>}</b>
     {u&&<small>{d.roles[u.role]} · {u.team||department.get(u.department_id)}{!u.enabled&&' · 已停用'}</small>}
    </span>
    {overview?<span className="aa-names">并发 {queryCount(key)||'—'} · {enabled.map(item=>item.feature.title).join('、')||'无可用功能'}</span>:
     <span className="aa-count">{u?<span className={customized(key)?'aa-blocked':''}>并发 {queryCount(key)||'—'}</span>:roleMembers(target.role).length+' 人'}</span>}
    {live.manageable.includes(target.role)?<ChevronRight size={14}/>:<LockKeyhole size={14}/>}
   </button>
  }):<p className="aa-none">无匹配结果</p>
 }
 const enabled=effective.filter(e=>e.enabled).map(e=>e.feature)
 const canSee=(key:string)=>enabled.some(f=>f.id===key)
 const blocked=effective.filter(e=>e.reason)
 return <>
  <PageTitle title="助手权限"><Btn onClick={()=>showPopup('overview')}><UsersRound size={16}/>全员概览</Btn></PageTitle>
  <div className="aa-layout" data-unsaved={!!draft}>
   <section className="card aa-side" aria-label="设置对象">
    <div className="aa-segment" role="group" aria-label="授权范围">
     <button type="button" data-mode="role" aria-pressed={!personal} onClick={()=>switchMode('role')}>按角色</button>
     <button type="button" data-mode="user" aria-pressed={personal} disabled={!users.length} onClick={()=>switchMode('user')}>按个人</button>
    </div>
    <div className="aa-directory">
     <Find value={search} on={setSearch} placeholder={personal?'搜索姓名、部门或角色':'搜索角色'}/>
     <small>{personal?users.length+' 名成员 · '+users.filter(u=>customized(u.id)).length+' 人单独设置':roles.length+' 个角色'}</small>
     <div className="aa-list" key={mode}>{picker(search)}</div>
    </div>
    <button type="button" id="assistant-subject" aria-label={personal?'选择成员':'选择角色'} onClick={()=>showPopup('pick')}>
     <span>{choice}{personal&&' · '+d.roles[role]}</span><ChevronDown size={15}/>
    </button>
   </section>
   <section className="card aa-board" aria-label="功能权限">
    <div className="aa-heading">
     <div>
      <h2>{choice}<span className="aa-badge">{person?d.roles[role]+' · '+(person.team||department.get(person.department_id)||'未分组'):roleMembers(role).length+' 人'}</span></h2>
      <small>{allowEdit?scope:'仅超级管理员可修改该对象的权限。'}</small>
     </div>
     <div className="actions">
      {allowEdit&&<Btn id="inheritAll" variant="ghost" className="sm" onClick={()=>update(defaults)} disabled={disabled||atDefault} reason={atDefault?'当前已使用默认设置':'当前设置不可编辑'}>
       <RotateCcw size={14}/>{personal?'全部跟随角色':'恢复角色默认'}
      </Btn>}
      <Btn id="preview" variant="soft" className="sm" onClick={()=>showPopup('preview')}><Eye size={15}/>{personal?'预览员工界面':'预览角色界面'}</Btn>
     </div>
    </div>
    {person&&<div className="aa-concurrency">
     <div className="aa-desc"><Gauge size={17}/><div>
      <b>并发查询数{draft?.queries[id]!==undefined&&<i className="aa-dot" role="img" aria-label="已修改"/>}</b>
      <small id="query-hint">可设 1–{maximum}，业务聊天与 1688 智能体共用。店铺连接共 3 路，繁忙时排队。</small>
     </div></div>
     <div className="actions">
      <div className="aa-stepper">
       <button type="button" aria-label="减少并发数" disabled={disabled||slots<=1} onClick={()=>setSlots(slots-1)}><Minus size={15}/></button>
       <input aria-label="并发查询数" aria-describedby="query-hint" type="number" inputMode="numeric" min={1} max={maximum} step={1}
        aria-invalid={!validSlots(slots)} disabled={disabled} value={slots||''} onChange={e=>setSlots(Number(e.target.value))}/>
       <button type="button" aria-label="增加并发数" disabled={disabled||slots>=maximum} onClick={()=>setSlots(slots+1)}><Plus size={15}/></button>
      </div>
      <Btn variant="link" className="sm" disabled={disabled||slots===standard} reason={slots===standard?'已使用默认并发数':'此成员不可编辑'} onClick={()=>setSlots(standard)}>恢复默认 {standard}</Btn>
     </div>
    </div>}
    <div className="aa-headings"><span>功能</span><span>{personal?'个人设置':'角色默认'}</span><span>实际权限</span></div>
    {groups.map(group=><section className="aa-group" key={group}>
     {group&&<h3 className="aa-group-title">{group}
      {group==='业务技能'&&<small>查数类技能还需开启聊天查数</small>}
      {group==='智能体自主安装'&&<small>仅超级管理员可配置，完全访问模式自动批准</small>}
      {group==='技能库管理'&&<small>单独授权，需开启技能库</small>}
     </h3>}
     {effective.filter(item=>item.feature.group===group).map(({feature:f,enabled,reason})=>{
      const k=f.id,Icon=icons[k]||Blocks
      const setting=row[k]===undefined?'inherit':row[k]?'show':'hide'
      const source=!personal?'角色默认':setting==='inherit'?'跟随'+d.roles[role]:'个人设置'
      const changed=original[k]!==row[k]
      const help=k==='skill_delete'?(['owner','admin'].includes(role)?'工作区自定义技能，删除需确认':'仅本人创建的自定义技能'):f.help
      return <div className="aa-feature" key={k} data-feature={k}>
       <div className="aa-desc"><Icon size={17}/><div>
        <b>{f.title}{changed&&<i className="aa-dot" role="img" aria-label="已修改"/>}</b><small>{help}</small>
       </div></div>
       <div className="aa-segment" role="group" aria-label={f.title}>
        {personal&&<button type="button" disabled={disabled||f.locked} data-setting="inherit" aria-pressed={setting==='inherit'} onClick={()=>setFeature(k,'inherit')}>跟随角色</button>}
        {([false,true] as const).map(value=>{
         const key=value?'show':'hide',Symbol=f.action?value?Check:X:value?Eye:EyeOff
         return <button type="button" key={key} disabled={disabled||f.locked||(value&&!!f.allowed_roles&&!f.allowed_roles.includes(role))} data-setting={key} aria-pressed={setting===key} onClick={()=>setFeature(k,key)}>
          <Symbol size={14}/>{labels(f,value)}
         </button>
        })}
       </div>
       <div className="aa-effective" data-effective={enabled?'show':'hide'}>
        <b>{labels(f,enabled)}</b><small className={reason?'aa-blocked':''}>{reason||source}</small>
       </div>
      </div>
     })}
    </section>)}
    <div className="aa-footer">
     <div aria-live="polite">{stale?<b>权限已更新，请重新核对</b>:invalid?<b>{staff.get(invalid)?.name}的并发数须为 1 至 {maximum} 的整数</b>:draft?<b>{count} 处修改 · {affected} 人受影响</b>:
      <span className="inline"><CircleCheck size={15}/>已同步</span>}</div>
     <div className="actions">
      {draft&&<Btn variant="ghost" disabled={saving} onClick={undo}>撤销修改</Btn>}
      {stale?<Btn variant="primary" onClick={reconcile}>重新核对</Btn>:
       <Btn variant="primary" id="save" disabled={!draft||!!invalid} reason={invalid?'请检查并发查询数':'没有需要保存的设置'} busy={saving} onClick={save}><Save size={16}/>保存设置</Btn>}
     </div>
    </div>
   </section>
  </div>
  <p className="aa-info"><ShieldCheck size={15}/>助手只能在现有表权限和数据范围内操作。</p>
  {popup&&<AccessDialog key={popup} title={popup==='overview'?'全员概览':popup==='preview'?'界面预览':personal?'选择成员':'选择角色'} dismiss={()=>open(undefined)}>
   {popup==='preview'?<>
    <p>{choice} · {personal?d.roles[role]:'角色默认'}{draft?'。预览包含未保存的修改。':''}</p>
    <div className="aa-sample">
     <div className="between"><b>君如协同</b>{canSee('entry')&&<span className="aa-badge"><FilePenLine size={14}/>智能录单助手</span>}</div>
     {!enabled.length&&<p>暂无可用助手</p>}
     {canSee('chat')&&<div className="aa-preview-row"><MessagesSquare size={17}/>业务聊天
      <span className="aa-badge">{canSee('query')?'可查授权数据':'仅普通对话'}</span></div>}
     {canSee('shop_chat')&&<div className="aa-preview-row"><MessagesSquare size={17}/>1688 智能体<span className="aa-badge">授权店铺</span></div>}
     {canSee('library')&&<>
      <div className="aa-preview-row"><Blocks size={17}/>技能库
       {canSee('skill_create')&&<span className="aa-badge">新增技能</span>}
       {canSee('skill_delete')&&<span className="aa-badge">删除技能</span>}
      </div>
      <div className="aa-skills">{enabled.some(f=>f.group==='业务技能')?
       enabled.filter(f=>f.group==='业务技能').map(f=><span className="aa-badge" key={f.id}>{f.title}</span>):<small>暂无可用业务技能</small>}</div>
     </>}
     {canSee('external')&&<div className="aa-preview-row"><Plug size={17}/>MCP 接入</div>}
    </div>
    {!!blocked.length&&<><h3>以下设置暂未生效</h3><div className="aa-block-list">
     {blocked.map(({feature,reason})=><div key={feature.id}>{feature.title}<small>{reason}</small></div>)}
    </div></>}
    {!personal&&<p>有单独设置的成员，以个人设置为准。</p>}
    <Btn onClick={()=>showPopup('overview')}><UsersRound size={15}/>查看全员</Btn>
   </>:<>
    {popup==='overview'&&<p>点击成员可单独设置权限。{draft?'当前预览包含未保存的修改。':''}</p>}
    <Find placeholder={popup==='overview'||personal?'搜索姓名、部门或角色':'搜索角色'} value={filter} on={setFilter}/>
    <div className={'aa-list'+(popup==='overview'?' aa-overview':'')}>{picker(filter,popup==='overview')}</div>
   </>}
  </AccessDialog>}
 </>
}
