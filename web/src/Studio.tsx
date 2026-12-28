import {useEffect,useId,useRef,useState,type FormEvent} from 'react'
import {ArchiveRestore,FileArchive,ArrowLeft,ArrowUpRight,Check,ChevronDown,Copy,Download,Globe2,KeyRound,LockKeyhole,MoreHorizontal,Pause,PencilLine,Play,Plug,Plus,Share2,Trash2,Users,X} from 'lucide-react'
import {api,asMsg,fresh,isMatch,personalSkills,usableAsset,useApp,type AgentChannel,type Asset,type AssetKind,type Role,type ToolInfo} from './domain'
import {Btn,Empty,Field,Find,IconBtn,Input,Notice,StateTag,Tabs,useAway} from './ui'
import {SkillCenter} from './SkillCenter'
import {SkillPackage,ResourceNames,type ImportedSkill} from './SkillPackage'
import {WorkspaceTitle,useWorkspace} from './Workspace'
import {useConversation} from './useConversation'
import {AgentAvatar} from './ChatHistory'
import {Access} from './Settings'
import './studio.css'
import './skills.css'

const labels={agent:'智能体',skill:'技能',mcp:'MCP 服务'}
const titles={agent:'我的智能体',skill:'技能库',mcp:'MCP 接入'}
const channels={agent1688:'1688 智能体',chat:'业务聊天'}
const actions={share:'发布共享',unshare:'取消共享',disable:'停用',enable:'启用',delete:'删除',restore:'恢复'}
type ImportedServer={name:string;url:string;token:string;transport:string;headers:Record<string,string>}
type Mode='edit'|'new'|'copy'|'view'|'import'|keyof typeof actions
type Picked={mode:Mode;item?:Asset;seed?:{name:string;description:string;content:string;channel?:AgentChannel}}
const scope=(s:Asset)=>s.status==='回收站'?'回收站':s.global_item?'全局':s.status==='已共享'?'共享':'个人'
const toggle=<T,>(a:T[],n:T)=>a.includes(n)?a.filter(x=>x!==n):[...a,n]
function saveMarkdown(item:Asset){
 const md=['---','name: '+JSON.stringify(item.name),'description: '+JSON.stringify(item.description||item.name),
   'channel: '+item.channel,'auto: '+!!item.auto,'---','',item.content,''].join('\n')
 const href=URL.createObjectURL(new Blob([md],{type:'text/markdown;charset=utf-8'}))
 const a=document.createElement('a')
 a.href=href;a.download='SKILL.md';a.click()
 window.setTimeout(()=>URL.revokeObjectURL(href),1000)
}
function AssetActions({item,open}:{item:Asset;open:(mode:Mode)=>void}){
 const {can}=useApp()
 const chat=useConversation()
 const {pickSkill}=useWorkspace()
 const [more,expand]=useState(false),[up,placeAbove]=useState(false)
 const ref=useAway(more,()=>expand(false))
 const {kind,mine,status,global_item:global}=item
 const bin=status==='回收站',paused=status==='已停用'
 const channel=item.channel||'chat'
 const usable=usableAsset(item)&&can(channel==='agent1688'?'shop_chat':'chat')&&(kind!=='skill'||can('library'))
 function pick(mode:Mode){expand(false);open(mode)}
 if(bin)return <Btn className="sm" variant="soft" onClick={()=>pick('restore')}><ArchiveRestore size={14}/>恢复</Btn>
 return <>
  <div className="resource-buttons">
   {mine?<Btn className="sm" variant="link" onClick={()=>pick('edit')}><PencilLine size={14}/>编辑</Btn>:
    !global&&<Btn className="sm" variant="link" onClick={()=>pick('copy')}><Copy size={14}/>复制到我的</Btn>}
   {mine&&!global&&!paused&&<Btn className="sm" variant="ghost" onClick={()=>pick(status==='已共享'?'unshare':'share')}><Share2 size={14}/>{status==='已共享'?'取消共享':'发布共享'}</Btn>}
   {(mine||kind!=='mcp')&&<div className="studio-menu" ref={ref}>
    <IconBtn label="更多操作" aria-expanded={more} onClick={e=>{
     placeAbove(innerHeight-e.currentTarget.getBoundingClientRect().bottom<210)
     expand(!more)
    }}><MoreHorizontal size={16}/></IconBtn>
    {more&&<div className={'studio-options'+(up?' open-up':'')} onKeyDown={e=>{if(e.key==='Escape')expand(false)}}>
     {(mine||global)&&kind!=='mcp'&&<Btn variant="ghost" onClick={()=>pick('copy')}><Copy size={15}/>复制为个人{labels[kind]}</Btn>}
     {kind==='skill'&&mine&&!!item.resources?.length&&<Btn variant="ghost" onClick={()=>{
      const a=document.createElement('a')
      a.href='/api/personal/skill-package/'+encodeURIComponent(item.id)+'?version='+item.version
      a.download=item.name+'.zip';a.click();expand(false)
     }}><FileArchive size={15}/>导出技能包 ZIP</Btn>}
     {kind==='skill'&&<Btn variant="ghost" onClick={()=>{saveMarkdown(item);expand(false)}}><Download size={15}/>导出 SKILL.md</Btn>}
     {mine&&<>
      <Btn variant="ghost" onClick={()=>pick(paused?'enable':'disable')}>{paused?<Play size={15}/>:<Pause size={15}/>}{paused?'启用':'停用'}</Btn>
      <Btn variant="ghost" className="studio-delete" onClick={()=>pick('delete')}><Trash2 size={15}/>删除</Btn>
     </>}
    </div>}
   </div>}
  </div>
  <div className="resource-buttons">
   {paused?<Btn variant="soft" className="sm" onClick={()=>pick('enable')}>启用</Btn>:
    kind==='mcp'?<Btn variant="soft" className="sm" onClick={()=>pick('view')}>查看工具</Btn>:
    usable?<Btn className="sm" variant="soft" onClick={()=>{
     if(kind==='skill'){pickSkill(item.id,item.name,channel);return}
     const option=chat.assistants.find(a=>a.id==='profile:'+item.id)
     if(option)chat.chooseAssistant(option)
    }}>立即使用<ArrowUpRight size={14}/></Btn>:
    <small>当前未分配</small>}
  </div>
 </>
}

export function Studio(){
 const {data:d,can,route,tab:intent,setTab:clearIntent,show}=useApp()
 const chat=useConversation()
 const kind:AssetKind=route==='agents'?'mcp':route==='skills'?'skill':'agent'
 const id=intent.startsWith('edit:')?intent.slice(5):new URLSearchParams(location.search).get('edit')
 const [other,switchTo]=useState('')
 const [selection,select]=useState<Picked>()
 useEffect(()=>{
  if(intent==='new')select({mode:'new'})
  else if(id){
   const item=d.personal.find(s=>s.kind===kind&&s.id===id)
   if(item)select({item,mode:item.mine&&item.status!=='回收站'?'edit':'view'})
   const url=new URL(location.href)
   if(url.searchParams.has('edit')){
    url.searchParams.delete('edit')
    history.replaceState(null,'',url)
   }
  }
  if(intent==='new'||intent.startsWith('edit:'))clearIntent('daily')
 },[id,intent,kind])
 const [tab,setTab]=useState('全部'),[q,search]=useState('')
 const [skillRefreshKey,setSkillRefreshKey]=useState(0)
 const globalServices=d.personal.filter(s=>s.kind==='mcp'&&s.global_item&&usableAsset(s)).length
 const available=d.personal.filter(s=>s.kind===kind)
 const visible=available.filter(item=>(tab==='全部'?item.status!=='回收站':scope(item)===tab)
   &&isMatch(q,item.name,item.author,item.description,item.content,...(item.tools||[]).map(t=>t.name)))
 const tabs=['全部','个人','共享','全局','回收站']
 const builtins=kind==='agent'&&tab==='全部'?chat.assistants.filter(a=>
  !a.id.startsWith('profile:')&&isMatch(q,a.name,channels[a.route])):[]
 function done(changed=false){
  select(undefined)
  if(changed){setTab('全部');search('');if(kind==='skill')setSkillRefreshKey(value=>value+1)}
 }
 if(kind==='skill')return <div className="studio skill-library unified-skill-center">
  <SkillCenter onCreate={()=>select({mode:'new'})} onImport={()=>select({mode:'import'})}
   onView={item=>select({mode:'view',item})} refreshKey={skillRefreshKey}
   actions={item=><AssetActions item={item} open={mode=>select({mode,item})}/>}/>
  {selection&&<StudioDialog kind="skill" picked={selection} done={done}/>}
 </div>
 if(other==='legacy'&&can('external'))return <>
  <WorkspaceTitle title="令牌与工具">
   <Btn onClick={()=>switchTo('')}><ArrowLeft size={16}/>返回 MCP 接入</Btn>
   <Btn variant="primary" onClick={()=>show('token')}><Plus size={16}/>创建令牌</Btn>
  </WorkspaceTitle>
  <div className="directory-body token-list"><Access/></div>
 </>
 return <div className="studio">
  <WorkspaceTitle title={titles[kind]}>
   {kind==='mcp'&&can('external')&&<Btn onClick={()=>switchTo('legacy')}><KeyRound size={15}/>令牌与工具</Btn>}
    {(kind!=='agent'||can('admin'))&&<Btn variant="primary" onClick={()=>select({mode:'new'})}><Plus size={16}/>{kind==='mcp'?'新建 MCP 服务':'新建智能体'}</Btn>}
  </WorkspaceTitle>
  <div className="directory-body">
   <div className="directory-tools">
    <Tabs value={tab} items={tabs.map(t=>[t,t])} on={setTab}/>
    <Find value={q} on={search} placeholder={'搜索'+labels[kind]+'或创建人'}/>
   </div>
   <section aria-label={titles[kind]+'列表'} className="resource-list">
    {visible.map(item=>{
     const area=scope(item)
     const open=(mode:Mode)=>select({mode,item})
     const available=usableAsset(item)
     const service=kind==='mcp'
     const tools=item.tools||[]
     const allowed=item.global_item?item.global_tools:item.enabled_tools
     const enabled=tools.filter(t=>!allowed||allowed.includes(t.name))
     const privateMcp=Object.keys(item.connections||{}).length
     const origin=item.global_item?'管理员配置':item.mine?'我创建的':item.author+' 分享'
     const access=item.status==='已停用'?'已停用':item.included===false?'未分配':area==='个人'?'仅自己':area
     return <article key={item.id} className="resource-row studio-card" data-item-id={item.id}>
      <div className="resource-icon">{service?<Plug size={19}/>:<AgentAvatar role={{
       id:'profile:'+item.id,name:item.name,route:item.channel||'chat'
      }}/>}</div>
      <div className="resource-info">
       <h2><button className="resource-name" onClick={()=>open('view')}>{item.name}</button>
        <StateTag tone={!available?'gray':area==='全局'?'green':area==='共享'?'blue':'gray'}>{access}</StateTag>
       </h2>
       <p>{service?[...new Set(tools.map(t=>t.description||t.name))].slice(0,3).join(' · '):item.description||item.content}</p>
       <div className="resource-meta">
        <span>{origin}</span>
        {service?<><span>{enabled.length} / {tools.length} 个工具</span>
         <span>{item.transport==='local'?'本机直连':item.protocol==='sse'?'SSE':'Streamable HTTP'}</span>
         {item.transport==='http'&&<span>HTTP 明文</span>}
         {item.has_token&&<span>{item.mine||item.global_item?'已配置密钥':'需个人密钥'}</span>}</>:
         <><span>{item.channel==='agent1688'?'1688 经营助手':'通用助手'}</span>
          {!!item.skills?.length&&<span>{item.skills.length} 项技能</span>}
          {globalServices>0&&<span>{globalServices} 个全局 MCP</span>}
          {privateMcp>0&&<span>{privateMcp} 个专属 MCP</span>}</>}
       </div>
      </div>
      <div className="resource-actions"><AssetActions item={item} open={open}/></div>
     </article>
    })}
    {!!builtins.length&&<h2 className="resource-section">系统助手</h2>}
    {builtins.map(option=><article key={option.id} className="resource-row system-assistant">
     <div className="resource-icon"><AgentAvatar role={option}/></div>
     <div className="resource-info">
      <h2><button className="resource-name" onClick={()=>chat.chooseAssistant(option)}>{option.name}</button></h2>
      <p>{option.route==='chat'?'查阅授权台账，整理文件和日常工作。':'核对已授权店铺的询盘、投放和商品表现。'}</p>
     </div>
     <div className="resource-actions">
      <Btn className="sm" variant="soft" onClick={()=>chat.chooseAssistant(option)}>开始对话<ArrowUpRight size={14}/></Btn>
     </div>
    </article>)}
    {!visible.length&&!builtins.length&&<Empty title={q?'没有匹配的结果':tab==='回收站'?'回收站为空':tab==='全部'?'还没有'+labels[kind]:'暂无'+tab+labels[kind]}
     help={q?'换个名称或创建人试试。':tab==='回收站'?'删除的项目可以在这里恢复。':kind==='agent'?'写下工作要求，选好技能和 MCP 工具后即可对话。':'添加远程服务后，测试连接并选择要开放的工具。'}/>}
   </section>
  </div>
  {selection&&<StudioDialog kind={kind} picked={selection} done={done}/>}
 </div>
}

export function StudioDialog({kind,picked:{item,mode,seed},done}:{kind:AssetKind;picked:Picked;done:(changed?:boolean)=>void}){
 const {data:d,can,submit}=useApp()
 const dialog=useRef<HTMLDialogElement>(null),heading=useId()
 const [bundle,setBundle]=useState<ImportedSkill>()
 const creating=mode==='new'||mode==='copy'||mode==='import'&&!!bundle,form=creating||mode==='edit'
 const editing=mode==='edit',view=mode==='view'
 const subject=labels[kind]
 const action=mode in actions?actions[mode as keyof typeof actions]:''
 const [name,setName]=useState((item?.name||seed?.name||'')+(mode==='copy'&&item?.mine?' 副本':''))
 const [description,setDescription]=useState(item?.description||seed?.description||''),[body,write]=useState(item?.content||seed?.content||'')
 const [channel,setChannel]=useState<AgentChannel>(item?.channel||seed?.channel||(!can('chat')&&can('shop_chat')?'agent1688':'chat'))
 const [auto,match]=useState(!!item?.auto)
 const [chosen,choose]=useState(item?.skills||[])
 const [bindings,bind]=useState<Record<string,string[]>>(item?.connections||{})
 const [global,company]=useState(!!item?.global_item&&mode!=='copy')
 const allRoles=Object.keys(d.roles) as Role[]
 const [roles,setRoles]=useState<Role[]>(item?.roles||allRoles)
 const applicable=kind!=='mcp'&&channel==='agent1688'?allRoles.filter(r=>['owner','ops','manager'].includes(r)):allRoles
 const [url,address]=useState(item?.url||''),[token,secret]=useState(''),[clear,wipe]=useState(false)
 const [mcpJson,setMcpJson]=useState(''),[importing,setImporting]=useState(false)
 const [probe,setProbe]=useState(''),[tools,setTools]=useState<ToolInfo[]>(item?.tools||[])
 const [transport,setTransport]=useState<Asset['transport']>(item?.transport)
 const [protocol,setProtocol]=useState<'sse'|'streamable_http'>(item?.protocol||'streamable_http')
 const [headers,putHeaders]=useState(''),[candidates,setCandidates]=useState<ImportedServer[]>([])
 const [duration,setDuration]=useState<number>()
 const plain=/^http:\/\//i.test(url.trim())
 const [exposed,expose]=useState<string[]>(item?.global_tools||item?.enabled_tools||item?.tools?.map(t=>t.name)||[])
 const [busy,wait]=useState(false),[testing,test]=useState(false),[error,fail]=useState('')
 const [dirty,change]=useState(false),[discard,warn]=useState(false)
 const key=useRef({fingerprint:'',value:''})
 const locked=busy||testing||importing
 const publishing=editing&&item?.status==='已共享'
 const stale=!!item&&!d.personal.some(r=>r.id===item.id&&r.version===item.version)
 const title=discard?'放弃未保存的修改？':mode==='import'?'导入 SKILL.md':view?item!.name:action?action+subject:(creating?'新建':'编辑')+subject
 const selectedRoles=roles.filter(r=>applicable.includes(r))
 const assigned=d.personal.filter(s=>s.kind==='skill'&&s.global_item&&s.included===false&&s.status==='已共享')
 const hubSkills=(d.agent_skills||[]).filter(s=>s.usable&&(s.channel==='all'||(s.channel||'chat')===channel))
 const skills=[...personalSkills(d),...d.skills.filter(s=>s.usable),...hubSkills,...(global&&can('admin')?assigned:[])].filter((s,i,a)=>
   (s.channel==='all'||(s.channel||'chat')===channel)&&a.findIndex(v=>v.id===s.id)===i)
 const servers=d.personal.filter(s=>s.kind==='mcp'&&usableAsset(s)&&!s.global_item)
 const globalTools=d.personal.filter(s=>s.kind==='mcp'&&usableAsset(s)&&s.global_item)
 useEffect(()=>{
  const el=dialog.current!
  el.showModal()
  return ()=>el.close()
 },[])
 useEffect(()=>{
  if(!dirty||locked)return
  const leave=(e:BeforeUnloadEvent)=>{e.preventDefault();e.returnValue=true}
  window.addEventListener('beforeunload',leave)
  return ()=>window.removeEventListener('beforeunload',leave)
 },[dirty,locked])
 function close(){
  if(locked)return
  if(discard)warn(false)
  else if(dirty&&!stale)warn(true)
  else done()
 }
 function invalidate(){setProbe('');setDuration(undefined);setTransport(undefined);setTools([]);fail('')}
 function connection(){
  let values:Record<string,string>|undefined
  if(headers.trim()){
   try{values=JSON.parse(headers)}catch{throw new Error('请按 JSON 对象格式填写附加请求头')}
  }
  return {...(editing?{id:item?.id,version:item?.version}:{}),url:url.trim(),token:token.trim(),clear_token:clear,
   protocol,...(values?{headers:values}:{})}
 }
 async function verify(){
  test(true);fail('')
  try{
   const res=await api<{probe:string;tools:ToolInfo[];transport:Asset['transport'];duration_ms:number}>('personal/probe',connection())
   setProbe(res.probe);setTools(res.tools);setTransport(res.transport);setDuration(res.duration_ms)
   expose(global?[]:editing?exposed.filter(t=>res.tools.some(v=>v.name===t)):res.tools.map(t=>t.name))
  }catch(e){fail(asMsg(e))}
  finally{test(false)}
 }
 function applyImport(value:ImportedServer){
  setName(value.name);address(value.url);secret(value.token||'')
  setProtocol(value.transport==='sse'?'sse':'streamable_http')
  putHeaders(Object.keys(value.headers).length?JSON.stringify(value.headers,null,2):'')
  wipe(editing);setMcpJson('');invalidate();change(true)
 }
 async function importMcp(){
  setImporting(true);fail('')
  try{
   const res=await api<{items:ImportedServer[]}>('personal/import-mcp',{json:mcpJson})
   setCandidates(res.items)
   if(res.items.length===1)applyImport(res.items[0])
  }catch(e){fail(asMsg(e))}
  finally{setImporting(false)}
 }
 async function importMcpBatch(){
  setImporting(true);fail('')
  try{
   const res=await api<{imported:{name:string;tools:number}[];failed:{name:string;error:string}[]}>('personal/import-mcp-batch',{json:mcpJson})
   if(res.imported.length){
    if(res.failed.length)fail(`已导入 ${res.imported.length} 个服务；失败：${res.failed.map(x=>x.name+'('+x.error+')').join('、')}`)
    else{done(true);return}
   }else if(res.failed.length){
    fail(res.failed.map(x=>x.name+'：'+x.error).join('；'))
   }
  }catch(e){fail(asMsg(e))}
  finally{setImporting(false)}
 }
 function setTool(key:string,names:string[]){
  const next={...bindings}
  if(names.length)next[key]=names
  else delete next[key]
  bind(next)
 }
 async function send(e:FormEvent){
  e.preventDefault()
  if(discard||view||locked||stale)return
  const ref=!creating&&item?{id:item.id,version:item.version}:{}
  const sharing=global?{global_item:true,roles:selectedRoles}:{}
  const props={...ref,kind,name:name.trim(),...sharing,publish:publishing}
  const copy=mode==='copy'&&!item?.mine&&item?.url===url?{source:item?.id}:{}
  const resources=bundle?{package:bundle.package}:mode==='copy'&&item?.resources?.length?
   {copy_from:item.id,copy_version:item.version}:{}
  const data=action?{...ref,kind,action:mode}:mode==='import'&&!bundle?{kind,markdown:body}:
    kind==='mcp'?{...props,...connection(),...copy,probe,...(global?{global_tools:exposed}:{enabled_tools:exposed})}:
     {...props,channel,description:description.trim(),content:body.trim(),...(kind==='skill'?{auto,...resources}:{skills:chosen,connections:bindings})}
  const fingerprint=JSON.stringify(data)
  if(key.current.fingerprint!==fingerprint)key.current={fingerprint,value:fresh()}
  wait(true);fail('')
  try{await submit(action?'personal_change':'personal_save',data,key.current.value);done(true)}
  catch(e){fail(asMsg(e))}
  finally{wait(false)}
 }
 function loadSkill(skill:ImportedSkill){
  setBundle(skill);setName(skill.name);setDescription(skill.description);write(skill.content)
  if(skill.channel&&can(skill.channel==='chat'?'chat':'shop_chat'))setChannel(skill.channel)
  change(true)
 }
 const scopeName=global?'全局':publishing?'已共享':'仅自己'
 const target=kind==='agent'?'工作要求':'技能内容'
 return <dialog ref={dialog} className={'skill-dialog studio-dialog'+(form?' skill-text-dialog':'')} aria-labelledby={heading}
  onCancel={e=>{e.preventDefault();close()}} onKeyDown={e=>e.stopPropagation()}>
  <form onSubmit={send} onChange={()=>change(true)}>
   <div className="skill-dialog-head">
    <h2 id={heading}>{title}</h2>
    {form&&<span className="studio-access">{global?<Globe2 size={13}/>:publishing?<Users size={13}/>:<LockKeyhole size={13}/>}{scopeName}</span>}
    <IconBtn label="关闭" disabled={locked} onClick={close}><X size={18}/></IconBtn>
   </div>
   <div className="skill-body">
    {kind==='skill'&&!stale&&!discard&&['new','import'].includes(mode)&&
     <SkillPackage value={bundle} locked={locked} channel={channel} onLoad={loadSkill} onBatchDone={()=>done(true)} loading={setImporting} error={fail}/>}
    {item?.kind==='skill'&&!action&&!discard&&<ResourceNames names={item.resources}/>}
    {stale?<Notice kind="warn">内容已更新或不再共享，请关闭后重新打开。</Notice>:discard?<p>关闭后会丢失这次修改。</p>:
     view&&item?<>
      {item.description&&<p className="skill-detail-desc">{item.description}</p>}
      {item.content&&<pre>{item.content}</pre>}
      {item.kind==='agent'&&<small>{channels[channel]} · {chosen.length} 项技能 · {Object.keys(bindings).length} 个专属 MCP</small>}
      {kind==='mcp'&&<>{item.url&&<p className="studio-url">{item.url}</p>}<ToolRows items={tools}/></>}
     </>:action&&item?<>
      <h3>{item.name}</h3>
      <p className="skill-detail-desc">{mode==='share'?(kind==='mcp'?'成员能看到服务地址和工具清单，个人密钥不会共享。需要密钥时，成员先复制再配置自己的连接。':'成员可以查看、使用或复制这份内容，原件仍由你管理。请先移除内容里的私人信息。'):
       mode==='unshare'?'其他成员将不能继续使用这份共享内容。已创建的副本会保留。':
       mode==='delete'?'移入回收站后立即停止使用，引用它的智能体也会受到影响。之后可以恢复。':
       mode==='disable'?'停用后将停止调用，引用它的智能体也会受到影响。':
       mode==='restore'?(global?'恢复后先保持停用。':'恢复后仅自己可见。'):(global?'按原来的角色范围重新开放。':'重新启用后仅自己可见。')}</p>
     </>:mode==='import'&&!bundle?<>
      <Field label="技能文件内容"><textarea className="control" rows={12} required maxLength={12000} value={body} onChange={e=>write(e.currentTarget.value)}
       placeholder={'---\nname: 周报整理\ndescription: 整理本周工作进度\nchannel: chat\n---\n\n按完成情况、问题和待办分别列出。'}/></Field>
     </>:<fieldset className="skill-form" disabled={locked}>
      {kind!=='mcp'&&can('chat')&&(can('shop_chat')||global&&can('admin'))&&<div className="skill-target" role="group" aria-label="适用智能体">
       {(['chat','agent1688'] as const).map(k=><Btn key={k} className="sm" variant="ghost" aria-pressed={channel===k}
        onClick={()=>{if(channel!==k){change(true);setChannel(k);choose([])}}}>{channels[k]}</Btn>)}
      </div>}
      <Field required label={subject+'名称'}><Input required aria-label={subject+'名称'} maxLength={50} value={name} on={setName}
       placeholder={kind==='agent'?'例如 运营日报助手':kind==='skill'?'例如 询盘复盘':'例如 产品资料库'}/></Field>
      {kind==='mcp'?<>
       <details className="studio-group">
        <summary>导入标准 MCP JSON <small>Claude Desktop / Cursor</small><ChevronDown size={15}/></summary>
        <textarea className="control" rows={5} aria-label="标准 MCP JSON" value={mcpJson}
         onChange={e=>{setMcpJson(e.currentTarget.value);setCandidates([])}}
         placeholder={'{"mcpServers":{"资料":{"url":"https://example.com/mcp"}}}'}/>
        <div style={{display:'flex',gap:8,flexWrap:'wrap'}}>
         <Btn className="sm" onClick={()=>void importMcp()} busy={importing} disabled={!mcpJson.trim()}>导入并回填</Btn>
         <Btn className="sm" variant="primary" onClick={()=>void importMcpBatch()} busy={importing} disabled={!mcpJson.trim()}>一键测试并全部导入</Btn>
        </div>
        {candidates.length>1&&<div className="mcp-candidates"><small>选择要配置的服务</small>
         {candidates.map(row=><Btn key={row.name} className="sm" variant="soft" onClick={()=>applyImport(row)}>{row.name}</Btn>)}
        </div>}
       </details>
       <Field label="传输协议">
        <select className="control" aria-label="传输协议" value={protocol}
         onChange={e=>{setProtocol(e.target.value==='sse'?'sse':'streamable_http');invalidate()}}>
         <option value="streamable_http">Streamable HTTP</option><option value="sse">SSE</option>
        </select>
       </Field>
       <Field required label="服务地址"><Input type="url" required aria-label="服务地址" value={url} on={v=>{address(v);invalidate()}} placeholder="https://example.com/mcp"/></Field>
       <Field label="访问密钥"><Input type="password" autoComplete="new-password" aria-label="访问密钥" value={token} on={v=>{secret(v);wipe(false);invalidate()}}
        placeholder={editing&&item?.has_token?'已配置，留空保留原密钥':'按需填写 Bearer 令牌'}/></Field>
       {editing&&item?.has_token&&<label className="checkbox"><input type="checkbox" checked={clear} onChange={e=>{wipe(e.target.checked);secret('');invalidate()}}/>清除原密钥</label>}
       <details className="studio-group" open={!!headers}>
        <summary>附加请求头 <small>{item?.header_names?.length?'已配置 '+item.header_names.join('、'):'可选'}</small><ChevronDown size={15}/></summary>
        <textarea className="control" aria-label="附加请求头 JSON" rows={3} value={headers} onChange={e=>{putHeaders(e.target.value);invalidate()}}
         placeholder={'例如 {"X-Workspace":"团队编号"}，留空保留已配置内容，填 {} 清空'}/>
       </details>
       <div className="studio-probe"><Btn aria-label="测试连接" onClick={verify} busy={testing} disabled={!url.trim()}><Plug size={15}/>测试连接并拉取工具</Btn>
        <small aria-live="polite">{probe?'连接成功 · '+tools.length+' 个工具 · '+duration+' 毫秒':tools.length?'上次检测到 '+tools.length+' 个工具':!plain?'支持 HTTP 和 HTTPS':''}
         {plain&&<>{tools.length?' · ':''}{transport==='local'?'服务器本机直连':'HTTP 明文传输，请使用可信地址'}</>}</small></div>
      </>:<>
       <Field label="用途说明"><Input aria-label="用途说明" value={description} on={setDescription} maxLength={240} placeholder="简要说明在什么情况下使用"/></Field>
       <Field required label={target}><textarea required aria-label={target} className="control" rows={kind==='skill'?9:6} maxLength={kind==='skill'?120000:8000} value={body} onChange={e=>write(e.currentTarget.value)}
        placeholder={kind==='skill'?'写下处理步骤、业务叫法和希望的输出格式。':'说明要解决的问题、做事方法和回复风格。'}/></Field>
       {kind==='skill'?<label className="checkbox skill-match"><input type="checkbox" checked={auto} onChange={e=>match(e.target.checked)}/>按名称、用途和引号中的关键词自动匹配</label>:
        <>
         <details className="studio-group">
          <summary>使用技能 <small>已选 {chosen.length} 项</small><ChevronDown size={15}/></summary>
          <div className="studio-checks">
           {skills.map(s=><label key={s.id} className="checkbox"><input type="checkbox" checked={chosen.includes(s.id)} onChange={()=>choose(toggle(chosen,s.id))}/>{s.name}</label>)}
           {chosen.filter(k=>!skills.some(s=>s.id===k)).map(k=><label key={k} className="checkbox"><input type="checkbox" checked onChange={()=>choose(toggle(chosen,k))}/>不可用，取消引用</label>)}
           {!chosen.length&&!skills.length&&<small>还没有可用技能，可先去技能库添加。</small>}
          </div>
         </details>
         <details className="studio-group">
          <summary>MCP 工具 <small>{globalTools.length} 个全局服务 · {Object.values(bindings).flat().length} 个专属工具</small><ChevronDown size={15}/></summary>
          {(globalTools.length>0||servers.length>0)&&<small>智能体会按需直接调用已开放的工具。</small>}
          {globalTools.length>0&&<div className="skill-tool-tags">{globalTools.map(s=><span key={s.id}>{s.name} · 全局</span>)}</div>}
          {servers.map(s=><div className="studio-bind" key={s.id}>
           <b>{s.name}</b>
           {!s.mine&&s.has_token?<small>请先从 MCP 接入复制服务并填写个人密钥。</small>:
             <ToolRows items={(s.tools||[]).filter(t=>!s.enabled_tools||s.enabled_tools.includes(t.name))} selected={bindings[s.id]||[]} update={n=>setTool(s.id,n)}/>}
          </div>)}
          {Object.keys(bindings).filter(k=>!servers.some(s=>s.id===k)).map(k=><label key={k} className="checkbox"><input type="checkbox" checked onChange={()=>setTool(k,[])}/>服务不可用，取消引用</label>)}
          {!servers.length&&!Object.keys(bindings).length&&<small>可以在「MCP 接入」添加个人服务。</small>}
         </details>
        </>}
      </>}
      {can('admin')&&<>
       {(!item?.global_item||creating)&&<label className="checkbox studio-global">
        <input type="checkbox" checked={global} onChange={e=>{company(e.target.checked);if(kind==='mcp')expose(e.target.checked?[]:tools.map(t=>t.name));if(!e.target.checked&&!can('shop_chat')){setChannel('chat');choose([])}}}/>{kind==='mcp'?'设为全局 MCP 服务':'设为全局'+subject}
       </label>}
       {global&&<details className="studio-group" open={creating||!item?.global_item}>
        <summary>使用角色 <small>{selectedRoles.length===applicable.length?'所有适用角色':selectedRoles.map(r=>d.roles[r]).join('、')||'请至少选一项'}</small><ChevronDown size={15}/></summary>
        <div className="studio-checks">{applicable.map(r=>
         <label key={r} className="checkbox"><input type="checkbox" checked={roles.includes(r)} onChange={()=>setRoles(toggle(roles,r))}/>{d.roles[r]}</label>)}</div>
       </details>}
      </>}
      {kind==='mcp'&&tools.length>0&&<section>
       {global&&<><h3>全局开放的工具</h3><small>所选角色的智能体可直接调用这些工具，密钥由服务器保管。</small></>}
       {!global&&<small>已勾选工具在默认助手中可用，自定义助手可单独指定。</small>}
       <ToolRows items={tools} selected={exposed} update={expose}/>
      </section>}
     </fieldset>}
   </div>
   <div className="skill-dialog-foot">
    {error&&!stale&&!discard&&<Notice kind="error">{error}</Notice>}
    <div className="skill-footer-buttons">
     {discard?<><Btn onClick={close}>继续编辑</Btn><Btn variant="danger" onClick={()=>done()}>放弃修改</Btn></>:
     view||stale?<Btn onClick={()=>done()}>关闭窗口</Btn>:<>
      <Btn variant="ghost" disabled={locked} onClick={close}>取消</Btn>
      <Btn type="submit" variant={mode==='delete'?'danger':'primary'} busy={busy} disabled={testing||importing||form&&kind==='mcp'&&!tools.length}>
       {!busy&&<Check size={15}/>}{action?'确认'+action:mode==='import'?'导入到我的':publishing||global&&(!editing||item?.status!=='已停用')?'保存并发布':'保存'}
      </Btn>
     </>}
    </div>
   </div>
  </form>
 </dialog>
}

function ToolRows({items,selected=[],update}:{items:ToolInfo[];selected?:string[];update?:(next:string[])=>void}){
 const [q,search]=useState('')
 const shown=items.filter(t=>isMatch(q,t.name,t.description))
 return <div className="studio-tools">
  {items.length>5&&<Find placeholder="搜索工具" value={q} on={search}/>}
  <div>{shown.map(t=><label key={t.name}>
   {update&&<input type="checkbox" aria-label={t.name} checked={selected.includes(t.name)} onChange={()=>update(toggle(selected,t.name))}/>}
   <span><b>{t.name}</b><small className={t.readonly?'tool-readonly':'tool-confirm'}>{t.readonly?'只读':'写入 · 默认需确认'}</small><small>{t.description||'未提供说明'}</small></span>
  </label>)}</div>
 </div>
}
