import {Playbooks} from './Playbooks'
import {useEffect,useId,useRef,useState,type FormEvent} from 'react'
import {ArchiveRestore,ArrowUpRight,Blocks,ChartColumn,Check,ClipboardCheck,Coins,FileText,FileUp,LockKeyhole,MessageSquareText,Pause,PencilLine,Play,Plus,ShieldCheck,Trash2,X} from 'lucide-react'
import {ApiError,asMsg,fresh,isMatch,useApp,when,type Skill} from './domain'
import {Btn,Empty,Field,Find,IconBtn,Input,Notice,PageTitle,StateTag,Tabs} from './ui'
import './skills.css'

type Stage=Skill['status']
type DialogMode='new'|'import'|'edit'|'details'|'delete'|'publish'|'disable'|'restore'
type Selection={mode:DialogMode;item?:Skill}
const titles:Record<DialogMode,string>={
 new:'新增技能',import:'导入 SKILL.md',edit:'编辑技能',details:'技能详情',
 delete:'删除技能',publish:'发布技能',disable:'停用技能',restore:'恢复技能',
}
const confirmations:Record<DialogMode,string>={
 new:'保存草稿',import:'导入为草稿',edit:'保存修改',details:'关闭',
 delete:'确认删除',publish:'确认发布',disable:'确认停用',restore:'恢复为草稿',
}
const stages:Stage[]=['已发布','草稿','已停用','回收站']
const tones:Record<Stage,string>={'已发布':'green','草稿':'blue','已停用':'amber','回收站':'gray'}
const importExample=[
 '---','name: 销售目标跟踪','description: 查看本月签约额与目标差额','tools: [sales_summary]','---',
 '先给出完成率，再列出签约额、目标和差额。未设置目标时不计算完成率。'
].join('\n')

function editableStage(item:Skill){return item.status==='草稿'||item.status==='已停用'}

function permitted(mode:DialogMode,item:Skill|undefined,create:boolean,remove:boolean){
 if(mode==='new'||mode==='import')return create
 if(!item)return false
 if(mode==='details')return true
 if(item.builtin)return false
 switch(mode){
  case 'edit':return item.can_edit&&(editableStage(item)||item.can_manage&&item.status==='已发布')
  case 'delete':return item.status!=='回收站'&&remove&&item.can_delete
  case 'publish':return editableStage(item)&&item.can_manage
  case 'disable':return item.status==='已发布'&&item.can_manage
  case 'restore':return item.status==='回收站'&&item.can_manage
 }
}

function SkillBadge({item}:{item:Skill}){
 const Icon=!item.builtin?FileText:
  item.id==='monthly'?ChartColumn:item.id==='inquiry'?MessageSquareText:
  item.id==='cash'?Coins:item.id==='deals'?ClipboardCheck:Blocks
 const color=!item.builtin?'custom':item.id==='cash'?'gold':item.id==='inquiry'?'blue':'green'
 return <span aria-hidden className={'skill-badge '+color}><Icon size={21}/></span>
}

function SkillActions({item,open}:{item:Skill;open:(mode:DialogMode)=>void}){
 const {can,go}=useApp()
 const shop=item.channel==='agent1688'
 const channel=shop?'agent1688':'chat'
 const available=can(shop?'shop_chat':'chat')
 const possible=(mode:DialogMode)=>permitted(mode,item,can('skill_create'),can('skill_delete'))
 return <div className="skill-actions">
  {possible('edit')&&<Btn variant="ghost" className="sm" onClick={()=>open('edit')}><PencilLine size={14}/>编辑</Btn>}
  {possible('disable')&&<Btn variant="ghost" className="sm" onClick={()=>open('disable')}><Pause size={14}/>停用</Btn>}
  {possible('publish')&&available&&<Btn className="sm" onClick={()=>go(channel,'test:'+item.id)}><Play size={14}/>试跑</Btn>}
  {possible('publish')&&<Btn variant="soft" className="sm" onClick={()=>open('publish')}>发布</Btn>}
  {possible('restore')&&<Btn variant="soft" className="sm" onClick={()=>open('restore')}><ArchiveRestore size={15}/>恢复</Btn>}
  {item.status==='已发布'&&item.usable&&available&&<Btn className="sm" variant="soft" onClick={()=>go(channel,item.id)}>立即使用<ArrowUpRight size={15}/></Btn>}
 </div>
}

export function Skills(){
 const {data:d,can,go}=useApp()
 const [q,search]=useState(''),[tab,setTab]=useState('all')
 const [action,setAction]=useState<Selection|undefined>(()=>{
  const id=new URLSearchParams(location.search).get('edit')
  const item=d.skills.find(s=>s.id===id&&s.can_edit)
  return item?{mode:'edit',item}:undefined
 })
 useEffect(()=>{
  const url=new URL(location.href)
  if(url.searchParams.has('edit')){
   url.searchParams.delete('edit')
   history.replaceState(null,'',url)
  }
 },[])
 const [expanded,browse]=useState(false)
 const create=can('skill_create'),remove=can('skill_delete'),admin=can('admin')
 const count=(stage?:string)=>d.skills.filter(s=>stage?s.status===stage:s.status!=='回收站').length
 const tabs:[string,React.ReactNode][]=[['all',<>全部技能 <small aria-hidden>{count()}</small></>]]
 for(const status of stages){
  if(status==='已发布'||count(status)||admin||(create&&status==='草稿')||(remove&&status==='回收站'))
   tabs.push([status,<>{status} <small aria-hidden>{count(status)}</small></>])
 }
 const active=tabs.some(([v])=>v===tab)?tab:'all'
 const skills=d.skills.filter(s=>(active==='all'?s.status!=='回收站':s.status===active)&&isMatch(q,s.name,s.description,s.author,s.content||'')).sort((a,b)=>Number(b.channel==='agent1688')-Number(a.channel==='agent1688'))
 const tools=new Map(d.skill_tools.map(t=>[t.id,t.title]))
 function done(next?:Stage){
  setAction(undefined)
  if(next){search('');setTab(next)}
 }
 if(expanded&&can('playbooks'))return <Playbooks back={()=>browse(false)}/>
 return <div className="skill-library">
  <PageTitle title="技能库">
   {can('playbooks')&&<Btn onClick={()=>browse(true)}>扩展技能</Btn>}
   {create&&<>
    <Btn data-action="import-skill" onClick={()=>setAction({mode:'import'})}><FileUp size={16}/>导入 SKILL.md</Btn>
    <Btn variant="primary" data-action="create-skill" onClick={()=>setAction({mode:'new'})}><Plus size={17}/>新增技能</Btn>
   </>}
  </PageTitle>
  <section className="card skill-toolbar">
   <Tabs items={tabs} value={active} on={setTab}/>
   <Find placeholder="搜索技能或创建人" value={q} on={search}/>
  </section>
  {skills.length?<div className="skill-grid">
   {skills.map(s=>{
    const open=(mode:DialogMode)=>setAction({mode,item:s})
    return <article className="card skill-card" key={s.id} data-skill-id={s.id}>
     <div className="skill-card-heading">
      <SkillBadge item={s}/>
      <div className="skill-identity">
       <h2><button type="button" onClick={()=>open('details')}>{s.name}</button></h2>
       <small>{s.builtin?'系统内置':s.channel==='agent1688'?'1688 智能体':s.author+' 创建'}{s.updated_at?' · '+when(s.updated_at):''}</small>
      </div>
      <StateTag tone={tones[s.status]}>{s.status}</StateTag>
     </div>
     <p className="skill-desc">{s.description}</p>
     <div className="skill-tool-tags">
      {s.auto&&<span className="skill-auto">自动匹配</span>}
      {s.tools.length?<>
        {s.tools.slice(0,3).map(k=><span key={k}>{tools.get(k)||k}</span>)}
        {s.tools.length>3&&<span>另 {s.tools.length-3} 项</span>}
      </>:<span>{s.channel==='agent1688'?'跟随店铺权限':'不调用工具'}</span>}
     </div>
     {s.status==='已发布'&&!s.usable&&<small className="skill-blocked"><LockKeyhole size={13}/>{s.reason||'暂不可用，请联系管理员'}</small>}
     <div className="skill-card-footer">
      <div className="skill-actions">
       <Btn className="sm" variant="link" onClick={()=>open('details')}>详情</Btn>
       {permitted('delete',s,create,remove)&&<Btn data-action="delete-skill" className="sm skill-remove" variant="ghost" onClick={()=>open('delete')}><Trash2 size={14}/>删除</Btn>}
      </div>
      <SkillActions item={s} open={open}/>
     </div>
    </article>
   })}
  </div>:<div className="card skill-empty">
    <Empty title={q.trim()?'未找到匹配技能':active==='回收站'?'回收站为空':'暂无'+(active==='all'?'可见':active)+'技能'}
     help={q.trim()?'可以换个名称或创建人试试。':active==='回收站'?'删除的自定义技能可由管理员恢复。':create?'新建或导入技能，先保存为草稿。':'请联系管理员分配技能。'}
     action={q&&<Btn variant="link" onClick={()=>search('')}>清空搜索</Btn>}/>
  </div>}
  <div className="footline">
   <span><ShieldCheck size={14}/>{active==='回收站'?'恢复后转为草稿，重新发布前仅供核对。':'技能只能查询你有权查看的数据。'}</span>
   {admin?<Btn variant="link" onClick={()=>go('assistant_access')}>分配助手权限<ArrowUpRight size={14}/></Btn>:
    <span>{[create?'可新增草稿':'',remove?'可删除本人创建的技能':''].filter(Boolean).join(' · ')||'新增或删除技能需单独授权'}</span>}
  </div>
  {action&&<SkillDialog key={action.mode} action={action} done={done} open={setAction}/>}
 </div>
}

function SkillDialog({action:{item,mode},done,open}:{action:Selection;done:(next?:Stage)=>void;open:(s:Selection)=>void}){
 const {data:d,can,refresh,submit}=useApp()
 const modal=useRef<HTMLDialogElement>(null),title=useId()
 const [name,setName]=useState(item?.name||''),[description,setDesc]=useState(item?.description||'')
 const [content,setContent]=useState(item?.content||''),[tools,setTools]=useState<string[]>(item?.tools||[])
 const initialShop=item?.channel==='agent1688'||(!item&&!can('chat')&&can('shop_chat'))
 const [shop,setShop]=useState(initialShop)
 const [auto,match]=useState(!!item?.auto)
 const publishing=mode==='edit'&&item?.status==='已发布'
 const [markdown,setMarkdown]=useState(''),[file,setFile]=useState('')
 const [busy,setBusy]=useState(false),[reading,setReading]=useState(false),[error,setError]=useState('')
 const [discard,setDiscard]=useState(false)
 const request=useRef({fingerprint:'',key:''})
 const live=item?d.skills.find(s=>s.id===item.id):undefined
 const stale=!!item&&live?.version!==item.version
 const allowed=permitted(mode,live,can('skill_create'),can('skill_delete'))
 const form=mode==='new'||mode==='edit'
 const dirty=mode==='import'?!!markdown:form&&(name!==(item?.name||'')||description!==(item?.description||'')||
  shop!==initialShop||auto!==!!item?.auto||content!==(item?.content||'')||tools.join()!==(item?.tools||[]).join())
 const locked=busy||reading
 const toolName=(id:string)=>d.skill_tools.find(t=>t.id===id)?.title||id
 useEffect(()=>{
  const dialog=modal.current!
  dialog.showModal()
  return ()=>dialog.close()
 },[])
 useEffect(()=>{
  if(!dirty||busy)return
  const leave=(e:BeforeUnloadEvent)=>{e.preventDefault();e.returnValue=true}
  window.addEventListener('beforeunload',leave)
  return ()=>window.removeEventListener('beforeunload',leave)
 },[dirty,busy])
 function close(){
  if(locked)return
  if(dirty&&allowed&&!stale)setDiscard(true)
  else done()
 }
 async function readFile(f:File){
  setError('')
  if(!/\.md$/i.test(f.name)){setError('请选择 .md 文件');return}
  if(f.size>48004){setError('文件过大，最多可导入 12,000 字。');return}
  setReading(true)
  try{
   const text=new TextDecoder('utf-8',{fatal:true}).decode(await f.arrayBuffer())
   if(!text.trim())setError('文件为空，请重新选择')
   else if(text.length>12000)setError('文件过长，最多可导入 12,000 字。')
   else{setMarkdown(text);setFile(f.name)}
  }catch{setError('无法读取文件，请保存为 UTF-8 编码的 Markdown 文件。')}
  finally{setReading(false)}
 }
 async function save(e:FormEvent){
  e.preventDefault()
  if(!allowed||stale||locked||discard||mode==='details')return
  if(form&&(!name.trim()||!description.trim()||!content.trim())){setError('请填写技能名称、用途说明和技能内容。');return}
  if(mode==='import'&&!markdown.trim()){setError('请选择文件或粘贴 SKILL.md 内容。');return}
  const fields={name:name.trim(),description:description.trim(),content:content.trim(),tools,channel:shop?'agent1688':'chat',auto,...(publishing?{publish:true}:{})}
  const command=mode==='import'||mode==='new'?'skill_create':'skill_'+mode
  const payload=mode==='import'?{markdown}:mode==='new'?fields:{id:item!.id,version:item!.version,...(mode==='edit'?fields:{})}
  const fingerprint=JSON.stringify(payload)
  if(request.current.fingerprint!==fingerprint)request.current={fingerprint,key:fresh()}
  setBusy(true);setError('')
  try{
   await submit(command,payload,request.current.key)
   done(mode==='delete'?'回收站':mode==='disable'?'已停用':mode==='publish'||publishing?'已发布':'草稿')
  }catch(e){
   setError(asMsg(e))
   if(e instanceof ApiError&&e.status===409)await refresh()
  }finally{setBusy(false)}
 }
 return <dialog ref={modal} aria-labelledby={title} className={'skill-dialog'+(form?' skill-text-dialog':'')} aria-modal="true"
   onCancel={e=>{e.preventDefault();if(discard)setDiscard(false);else close()}}
   onKeyDown={e=>e.stopPropagation()}>
  <form onSubmit={save}>
   <div className="skill-dialog-head">
    <h2 id={title}>{discard?'放弃未保存的修改？':shop&&mode==='edit'?'编辑技能 · 1688 智能体':titles[mode]}</h2>
    <IconBtn label="关闭" disabled={locked} onClick={discard?()=>setDiscard(false):close}><X size={19}/></IconBtn>
   </div>
   <div className="skill-body">
    {!allowed||stale?<Notice kind="warn">{stale?'技能已更新或移除，请关闭后重新打开。':'你的权限已变更，请关闭后重试。'}</Notice>:
     discard?<p>关闭后，这次输入的内容将丢失。</p>:<>
     {form&&<fieldset disabled={locked} className="skill-form">
      {can('shop_chat')&&can('chat')&&!publishing&&<div className="skill-target" role="group" aria-label="适用智能体">
       <Btn variant="ghost" className="sm" aria-pressed={!shop} onClick={()=>{if(shop){setShop(false);setTools([])}}}>业务聊天</Btn>
       <Btn variant="ghost" className="sm" aria-pressed={shop} onClick={()=>{if(!shop){setShop(true);setTools([])}}}>1688 智能体</Btn>
      </div>}
      <Field label="技能名称" required><Input required aria-label="技能名称" value={name} on={setName} maxLength={50} placeholder="例如 销售目标跟踪"/></Field>
      <Field label="用途说明" required><Input required aria-label="用途说明" value={description} on={setDesc} maxLength={240} placeholder="说明适用的场景或问题"/></Field>
      <Field label="技能内容" required><textarea required aria-label="技能内容" className="control" rows={shop?11:7} maxLength={8000} value={content} onChange={e=>setContent(e.target.value)}
       placeholder="直接写下处理步骤、业务叫法和希望的回复格式。"/></Field>
      <label className="checkbox skill-match"><input type="checkbox" checked={auto} onChange={e=>match(e.currentTarget.checked)}/>按名称、用途和引号中的关键词自动匹配</label>
      {!shop&&<fieldset className="skill-tools" disabled={publishing}>
       <legend>可调用的只读工具</legend>
       <small>不勾选时可用作写作模板。查询仍受成员的表权限限制。</small>
       <div>{d.skill_tools.map(t=><label key={t.id} className="checkbox" title={t.id}>
        <input type="checkbox" value={t.id} checked={tools.includes(t.id)} onChange={e=>setTools(e.target.checked?[...tools,t.id]:tools.filter(k=>k!==t.id))}/>{t.title}
       </label>)}</div>
      </fieldset>}
      {mode==='new'&&<small>保存为草稿后，由管理员试跑、发布和分配。</small>}
     </fieldset>}
     {mode==='import'&&<fieldset disabled={locked} className="skill-form">
      <label className="skill-file"><FileUp size={23}/><span><strong>{file||'选择 SKILL.md 文件'}</strong><small>UTF-8 编码 · 最多 12,000 字</small></span>
       <input aria-label="选择 SKILL.md 文件" type="file" accept=".md,text/markdown" onChange={e=>{const f=e.currentTarget.files?.[0];e.currentTarget.value='';if(f)void readFile(f)}}/>
      </label>
      <Field label="文件内容" hint="也可以直接粘贴。文件头需包含 name、description，tools 可选。">
       <textarea className="control" aria-label="文件内容" rows={10} value={markdown} placeholder={importExample} maxLength={12000} onChange={e=>{setMarkdown(e.target.value);setFile('');setError('')}}/>
      </Field>
      <Notice>只导入文字和工具声明，不执行脚本。导入后先保存为草稿。</Notice>
     </fieldset>}
     {item&&mode!=='edit'&&<>
      <div className="skill-card-heading">
       <SkillBadge item={item}/>
       <div className="skill-identity"><h3>{item.name}</h3><small>{item.builtin?'系统内置':item.author+' 创建'} · 版本 {item.version}</small></div>
       <StateTag tone={tones[item.status]}>{item.status}</StateTag>
      </div>
      {mode==='delete'&&<Notice kind="warn">确定将「{item.name}」移入回收站？{item.status==='已发布'?'所有已获授权的成员将无法再使用此技能。':''}恢复后需要管理员重新发布。</Notice>}
      {mode==='disable'&&<Notice kind="warn">停用后，已获授权的成员将无法再使用此技能。你可以修改内容并重新发布。</Notice>}
      {mode==='restore'&&<Notice>恢复后保存为草稿。请核对内容与权限，再重新发布。</Notice>}
      {mode==='publish'&&<Notice>请先核对内容和工具范围。发布后请在「助手权限」中检查角色和个人分配，新技能默认不向普通成员开放。</Notice>}
      {(mode==='details'||mode==='publish')&&<>
       <p className="skill-detail-desc">{item.description}</p>
       <section><h3>只读工具</h3><div className="skill-tool-tags">
        {item.tools.length?item.tools.map(t=><span key={t}>{toolName(t)}</span>):<small>{shop?'跟随 1688 智能体的店铺权限':'无'}</small>}
       </div></section>
        {item.content&&<section><h3>技能内容</h3><pre>{item.content}</pre></section>}
       {mode==='details'&&item.reason&&!item.usable&&<Notice>{item.reason}</Notice>}
      </>}
     </>}
    </>}
   </div>
   <div className="skill-dialog-foot">
    {error&&!stale&&allowed&&!discard&&<Notice kind="error">{error}</Notice>}
    <div className="skill-footer-buttons">
     {!allowed||stale?<Btn onClick={()=>done()}>关闭窗口</Btn>:discard?<><Btn onClick={()=>setDiscard(false)}>继续编辑</Btn><Btn variant="danger" onClick={()=>done()}>放弃修改</Btn></>:
      mode==='details'&&item?<><Btn variant="ghost" onClick={close}>返回</Btn><SkillActions item={item} open={mode=>open({mode,item})}/></>:
      <><Btn variant="ghost" disabled={locked} onClick={close}>取消</Btn>
       <Btn type="submit" busy={busy} disabled={reading} variant={mode==='delete'?'danger':mode==='disable'?'warn':'primary'}>
        {!busy&&(mode==='delete'?<Trash2 size={15}/>:<Check size={15}/>)}{publishing?'保存并发布':confirmations[mode]}
       </Btn>
      </>}
    </div>
   </div>
  </form>
 </dialog>
}
