import {useEffect,useLayoutEffect,useRef,useState} from 'react'
import {ArrowLeft,ArrowUp,Check,ChevronRight,Code2,Download,FileCode2,FolderInput,FolderOpen,GitCompare,GitBranch,MessageSquare,Plus,RefreshCw,Square,SquarePen,Terminal,Trash2} from 'lucide-react'
import {api,asMsg,useApp,when} from './domain'
import {Answer} from './ChatTranscript'
import {useConversation} from './useConversation'
import {Mark,Btn,IconBtn,Field,Input,Empty,FormError,Notice,Spin} from './ui'
import {DirectoryPicker,currentFolder,folderPath,useFolders} from './Folders'
import {SessionMenu} from './SessionMenu'
import {WorkDialog} from './Operations'
import './chat.css'
import './developer.css'

type Project={id:string;name:string;version:number;revision:string;folder:string;updated:string}
type Source={id:string;name:string;revision:string;files:number}
type FileInfo={path:string;state:'new'|'modified'|'clean';size:number}
type Activity={id:string;kind:'command'|'edit';at:string;summary:string;revision:number;command?:string;output?:string;passed?:boolean;exit_code?:number;paths?:string[]}
type Detail=Project&{files:FileInfo[];deleted:string[];activity:Activity[]}
type Catalog={items:Project[];commands:string[];sources:Source[]}
type View='files'|'diff'|'terminal'
type Read={text:string;more:boolean;version:number}
type Folders=ReturnType<typeof useFolders>
const alternatives={new:'新增',modified:'修改',clean:''}

function NewProject({catalog,folders,close,done}:{catalog:Catalog;folders:Folders;close:()=>void;done:(p:Project)=>void}){
 const {guard}=useApp()
 const [source,select]=useState(''),[name,rename]=useState(''),[folder,choose]=useState(folders.directory)
 const [error,fail]=useState(''),[busy,wait]=useState(false)
 const form=useRef<HTMLFormElement>(null)
 const leave=()=>{if(!busy)guard(close,form.current)}
 async function save(e:React.FormEvent){
  e.preventDefault()
  if(busy||!name.trim())return
  wait(true);fail('')
  try{
   const item=await api<Project>('projects',{name:name.trim(),source,folder})
   form.current?.removeAttribute('data-unsaved')
   done(item)
  }catch(e){fail(asMsg(e))}finally{wait(false)}
 }
 return <WorkDialog title="新建项目" close={leave}>
  <form className="dir-form dev-form" ref={form} data-unsaved={!!name||!!source} onSubmit={save}>
   <Field label="项目名称"><Input value={name} on={rename} maxLength={58} autoFocus placeholder="输入名称"/></Field>
   <Field label="工作区"><select className="control" value={folder} onChange={e=>choose(e.target.value)}>
    {folders.tree.folders.map(f=><option value={f.parent?f.id:''} key={f.id}>{folderPath(folders.tree,f.id)}</option>)}</select></Field>
   {catalog.sources.length>0&&<Field label="代码来源"><select className="control" value={source} onChange={e=>select(e.target.value)}>
    <option value="">空项目</option>{catalog.sources.map(s=><option key={s.id} value={s.id}>{s.name} · {s.revision.slice(0,8)} · {s.files} 个文件</option>)}</select></Field>}
   <small>{source?'基于已分配的 Git 版本创建个人副本，改动只保存在这里。':'从空项目开始，在对话中告诉智能体要创建哪些文件。'}</small>
   <FormError value={error}/><div className="jr-form-buttons"><Btn disabled={busy} onClick={leave}>取消</Btn>
    <Btn type="submit" busy={busy} variant="primary" disabled={!name.trim()}><Check size={15}/>创建项目</Btn></div>
  </form>
 </WorkDialog>
}

function TerminalPanel({data,commands,locked,refresh}:{data:Detail;commands:string[];locked:boolean;refresh:()=>void}){
 const [text,edit]=useState(''),[busy,wait]=useState(false),[error,fail]=useState('')
 const log=data.activity.filter(a=>a.kind==='command')
 async function run(e:React.FormEvent){
  e.preventDefault()
  if(!text.trim()||busy||locked)return
  fail('');wait(true)
  try{await api('projects/'+data.id+'/command',{version:data.version,command:text.trim()});edit('');refresh()}
  catch(e){fail(asMsg(e));refresh()}finally{wait(false)}
 }
 return <div className="dev-terminal">
  <form onSubmit={run} className="dev-command"><ChevronRight size={18}/>
   <Input value={text} disabled={busy||locked} on={edit} placeholder="输入项目命令" aria-label="输入项目命令"/>
   <Btn type="submit" className="sm" variant="primary" busy={busy} disabled={locked||!text.trim()}>执行</Btn></form>
  <small>命令仅在无网络的临时副本内运行。需要保留的改动请在对话中提出。</small>
  <details><summary>支持的命令</summary><div className="dev-samples">
   {commands.map(cmd=><button key={cmd} onClick={()=>edit(cmd)}>{cmd}</button>)}</div></details>
  <FormError value={error}/>
  {log.map(r=><section className="dev-output" key={r.id}>
   <header><span data-pass={!!r.passed}>退出码 {r.exit_code}</span><small>v{r.revision} · {when(r.at)}</small></header>
   <pre><strong>$ {r.command}</strong>{'\n'+(r.output||'命令无输出')}</pre>
  </section>)}
  {!log.length&&!busy&&<Empty title="还没有运行命令" help="让智能体运行测试后，结果也会出现在这里。"/>}
 </div>
}

function SourceViewer({data,diff}:{data:Detail;diff:boolean}){
 const [selected,choose]=useState(''),[text,render]=useState(''),[more,next]=useState(false)
 const [busy,wait]=useState(false),[error,fail]=useState(''),[offset,skip]=useState(0)
 const [search,filter]=useState('')
 const path=diff?'':selected
 const files=data.files.filter(f=>f.path.toLowerCase().includes(search.trim().toLowerCase()))
 useEffect(()=>{
  if(!path&&!diff)return
  const ac=new AbortController()
  wait(true);fail('')
  if(!offset){render('');next(false)}
  api<Read>('projects/'+data.id+'/read',{op:diff?'diff':'read',path,offset,version:data.version},ac.signal)
   .then(r=>{if(!ac.signal.aborted){render(old=>(offset?old:'')+r.text);next(r.more)}})
   .catch(e=>{if(!ac.signal.aborted)fail(asMsg(e))}).finally(()=>{if(!ac.signal.aborted)wait(false)})
  return()=>ac.abort()
 },[data.id,data.version,diff,path,offset])
 function select(file:string){skip(0);choose(file);fail('');render('')}
 if(!path&&!diff)return <section className="dev-file-list">
  {data.files.length>0&&<Input value={search} on={filter} placeholder="查找项目文件" aria-label="查找项目文件"/>}
  {files.map(f=><button key={f.path} onClick={()=>select(f.path)}><FileCode2 size={16}/><span>{f.path}</span>
   {f.state!=='clean'&&<em>{alternatives[f.state]}</em>}<ChevronRight size={14}/></button>)}
  {data.deleted.map(path=><small key={path}>{path} · 已移除</small>)}
  {!files.length&&<Empty title={search?'没有匹配的文件':'项目还是空的'} help={search?'换一个文件名试试。':'告诉智能体要做什么，生成的代码会显示在这里。'}/>}
 </section>
 return <section className="dev-source">
  {path&&<button className="dev-back" onClick={()=>select('')}><ArrowLeft size={14}/>{path}</button>}
  <FormError value={error}/>
  {busy&&!text?<Spin/>:!text?<Empty title={diff?'与初始版本一致':'这是空文件'}/>:<pre>{text.split('\n').map((line,i)=>
    <span key={i} data-change={diff&&/^[+-]/.test(line)?line[0]:''}>{line+'\n'}</span>)}</pre>}
  {more&&<Btn className="sm" busy={busy} onClick={()=>skip(text.length)}>继续读取</Btn>}
 </section>
}

function ProjectChat({id,folder}:{id:string;folder:string}){
 const {data:d}=useApp()
 const chat=useConversation()
 const {current,threads,selected,attempt,busy,active,locked}=chat
 const [text,edit]=useState('')
 const feed=useRef<HTMLDivElement>(null)
 const follow=useRef(true)
 const messages=selected?.messages||[]
 const session=attempt?.sessionId||current
 const ready=d.model.mode==='remote'
 function submit(value:string){
  if(!value.trim()||!active||!ready||locked)return
  follow.current=true
  edit('');void chat.send(value.trim())
 }
 useLayoutEffect(()=>{
  const box=feed.current
  if(!box||!follow.current)return
  if(attempt?.answer){
   const latest=box.querySelector<HTMLElement>('.chat-turn:last-of-type')
   if(latest)box.scrollTop+=latest.getBoundingClientRect().top-box.getBoundingClientRect().top-14
   follow.current=false
  }else box.scrollTop=box.scrollHeight
 },[current,attempt])
 return <section className="dev-chat">
   <div className="dev-section-head"><MessageSquare size={15}/>
    <select aria-label="项目对话" className="dev-thread" value={current} disabled={locked} onChange={e=>{chat.select(e.target.value);edit('');follow.current=true}}>
     <option value="">新对话</option>{threads.map(t=><option value={t.id} key={t.id}>{t.title}</option>)}</select>
    {session&&<SessionMenu id={session}/>}
    <IconBtn label="新对话" disabled={locked} onClick={()=>{chat.select('');edit('')}}><SquarePen size={16}/></IconBtn></div>
   <div className="dev-feed" ref={feed} onWheel={e=>{if(e.deltaY<0)follow.current=false}}>
    <FormError value={chat.error}/>
    {!active||chat.fetching?<Spin/>:!attempt&&!messages.length?<div className="dev-welcome"><Mark size={38}/>
     <strong>这次要改什么？</strong><p>可以读代码、修改文件、运行测试，再把结果打包。</p></div>:
     (attempt?[...messages,attempt]:messages).map((m,i)=><Answer key={m.renderKey||current+'-'+i} message={m}
        attempt={m===attempt?attempt:undefined} locked={locked} retry={m===attempt?()=>submit(m.question):undefined}/>)}
   </div>
   {!ready?<Notice>请先配置可用模型。</Notice>:<form className="dev-compose" onSubmit={e=>{e.preventDefault();submit(text)}}>
    <textarea aria-label="开发任务" rows={3} placeholder="描述任务或粘贴错误信息…" value={text}
      onChange={e=>edit(e.target.value)} onKeyDown={e=>{if(e.key==='Enter'&&!e.shiftKey&&!e.nativeEvent.isComposing){e.preventDefault();submit(text)}}}/>
    <div><span title={folder}><FolderOpen size={13}/>{folder}</span>
     {busy?<IconBtn label="停止执行" onClick={chat.stop}><Square size={13} fill="currentColor"/></IconBtn>:
      <IconBtn type="submit" label="发送开发任务" disabled={!text.trim()||!active||locked||chat.profile!==id}><ArrowUp size={18}/></IconBtn>}</div>
   </form>}
 </section>
}

export default function Developer(){
 const {data:d,go,tab,notice}=useApp()
 const folders=useFolders()
 const chat=useConversation()
 const [catalog,setList]=useState<Catalog>(),[data,show]=useState<Detail>()
 const [rev,refresh]=useState(0),[error,fail]=useState(''),[modal,dialog]=useState('')
 const [view,choose]=useState<View>('files'),[reading,read]=useState(false)
 const storageKey='junru:developer:last:'+d.identity.id
 const project=tab.startsWith('project:')?tab.slice(8):''
 const active=catalog?.items.find(i=>i.id===project)
 const matching=catalog?.items.filter(p=>p.folder===(active?.folder??currentFolder(d.identity.id)))||[]
 const current=data?.id===project?data:undefined
 const locked=chat.busy
 const latest=chat.attempt?.steps?.filter(s=>s.status==='done'&&s.tool).length||0
 const location=folderPath(folders.tree,current?.folder||active?.folder||'')
 const reload=()=>refresh(n=>n+1)
 const select=(id:string)=>{
  if(id)sessionStorage.setItem(storageKey,id)
  else sessionStorage.removeItem(storageKey)
  go('developer',id?'project:'+id:undefined)
  read(false);choose('files')
 }
 useEffect(()=>{
  const ac=new AbortController()
  fail('')
  api<Catalog>('projects',undefined,ac.signal).then(c=>{
   if(ac.signal.aborted)return
   setList(c)
   if(!c.items.some(i=>i.id===project)){
    const key=chat.busy&&chat.profile||sessionStorage.getItem(storageKey)
    const list=c.items.filter(i=>i.folder===currentFolder(d.identity.id))
    const row=chat.busy?c.items.find(i=>i.id===key):list.find(i=>i.id===key)||list[0]
    if(row)select(row.id)
    else if(project)select('')
   }
  }).catch(e=>{if(!ac.signal.aborted)fail(asMsg(e))})
  return()=>ac.abort()
 },[d.identity.id,rev,project])
 useEffect(()=>{
  if(!project)return
  const ac=new AbortController()
  api<Detail>('projects/'+project,undefined,ac.signal).then(r=>{if(!ac.signal.aborted)show(r)})
   .catch(e=>{if(!ac.signal.aborted)fail(asMsg(e))})
  return()=>ac.abort()
 },[rev,project,locked,latest])
 function viewAt(v:View){read(true);choose(v)}
 function close(){dialog('')}
 async function manage(action:string){
  if(!current||locked)return
  try{
   await api('projects/'+current.id+'/manage',{action,version:current.version,folder:currentFolder(d.identity.id)})
   if(action==='remove'){setList(undefined);show(undefined);select('')}
   notice(action==='remove'?'已移除项目副本':'项目工作区已更换')
   reload();close()
  }catch(e){notice(asMsg(e),true);reload()}
 }
 return <div className="dev-page" data-panel={reading?'files':'chat'}>
  <header className="dev-title">
   <h1>开发智能体</h1>
   {!!matching.length&&<label className="dev-project"><GitBranch size={15}/>
    <select aria-label="当前项目" value={project} disabled={locked} onChange={e=>select(e.target.value)}>
     {matching.map(p=><option value={p.id} key={p.id}>{p.name}</option>)}</select>
   </label>}
   <div className="dev-actions">
    <IconBtn label="刷新项目" onClick={reload}><RefreshCw size={15}/></IconBtn>
    <Btn variant="soft" className="sm" onClick={()=>dialog('folder')} disabled={locked}>
     <FolderOpen size={15}/>切换工作区</Btn>
    <Btn variant="primary" className="sm" disabled={locked||!catalog} onClick={()=>dialog('create')}><Plus size={16}/>新建项目</Btn>
   </div>
  </header>
  <FormError value={error||folders.err}/>
  {!catalog||matching.length&&!current?<div className="dev-loading"><Spin/></div>:!active||!current?
   <div className="dev-intro card"><Code2 size={35}/><h2>在这里创建开发项目</h2>
    <p>在个人工作区里完成开发和测试。你可以随时查看修改内容，下载项目副本。</p>
    <Btn variant="primary" onClick={()=>dialog('create')}><Plus size={15}/>创建项目</Btn></div>:
   <div className="dev-layout">
    <ProjectChat key={project} id={project} folder={location}/>
    <aside className="dev-inspector">
     <div className="dev-section-head dev-inspector-head">
      <button className="dev-chat-link" aria-pressed={!reading} onClick={()=>read(false)}><MessageSquare size={15}/>对话</button>
      <button aria-pressed={reading&&view==='files'} data-tab={view==='files'} onClick={()=>viewAt('files')}><FolderOpen size={15}/>文件</button>
      <button aria-pressed={reading&&view==='diff'} data-tab={view==='diff'} onClick={()=>viewAt('diff')}><GitCompare size={15}/>差异</button>
      <button aria-pressed={reading&&view==='terminal'} data-tab={view==='terminal'} onClick={()=>viewAt('terminal')}><Terminal size={15}/>终端</button>
      <span>v{current.version}</span>
     </div>
     <div className="dev-inspector-body">
      {view==='terminal'?<TerminalPanel data={current} commands={catalog.commands} locked={locked} refresh={reload}/>:
       <SourceViewer key={project+view+current.version} data={current} diff={view==='diff'}/>}
     </div>
     <div className="dev-section-foot">
      <span title={current.revision||location}>{current.revision?current.revision.slice(0,8):'个人副本'} · {current.files.length} 个文件</span>
      {current.files.length>0&&<a className="btn link sm" href={'/api/projects/'+project+'/download?version='+current.version} download>
       <Download size={14}/>下载 ZIP</a>}
      <IconBtn label="移动项目" disabled={locked} onClick={()=>dialog('move')}><FolderInput size={15}/></IconBtn>
      <IconBtn label="移除项目副本" disabled={locked} onClick={()=>dialog('remove')}><Trash2 size={15}/></IconBtn>
     </div>
    </aside>
   </div>}
  {modal==='create'&&catalog&&<NewProject catalog={catalog} folders={folders} close={close}
   done={p=>{close();folders.select(p.folder);setList({...catalog,items:[p,...catalog.items]});select(p.id);reload()}}/>}
  {(modal==='folder'||modal==='move')&&<DirectoryPicker close={()=>{close();folders.refresh()}} existing={[]} foldersOnly moving={modal==='move'} attach={()=>{
   const next=currentFolder(d.identity.id)
   folders.select(next)
   if(modal==='move'){
    if(current&&next!==current.folder)void manage('move')
   }else if(!current||current.folder!==next)select(catalog?.items.find(i=>i.folder===next)?.id||'')
  }}/>}
  {modal==='remove'&&current&&<WorkDialog title="移除项目副本" close={close}>
   <p>将移除「{current.name}」的个人代码和终端记录，关联对话将不再可见。源仓库和已交付的压缩包会保留。</p>
   <div className="jr-form-buttons"><Btn onClick={close}>取消</Btn><Btn variant="danger" onClick={()=>void manage('remove')}>确认移除</Btn></div>
  </WorkDialog>}
 </div>
}
