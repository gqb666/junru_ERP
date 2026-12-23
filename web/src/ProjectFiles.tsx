import {useEffect,useLayoutEffect,useRef,useState} from 'react'
import {ArrowLeft,Check,ChevronRight,Download,FileCode2,FolderInput,FolderOpen,GitCompare,GitBranch,Plus,RefreshCw,Terminal,Trash2,X} from 'lucide-react'
import {api,asMsg,useApp,when} from './domain'
import {useConversation} from './useConversation'
import {Btn,IconBtn,Field,Input,Empty,FormError,Spin} from './ui'
import {DirectoryPicker,currentFolder,folderPath,useFolders} from './Folders'
import {WorkDialog} from './Operations'
import './project-files.css'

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

function NewProject({catalog,folders,directory,close,done}:{catalog:Catalog;folders:Folders;directory:string;close:()=>void;done:(p:Project)=>void}){
 const {guard}=useApp()
 const [source,select]=useState(''),[name,rename]=useState(''),[folder,choose]=useState(directory)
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
    <span key={i} data-change={diff&&/^[+-]/.test(line)&&!/^([-]{3}|[+]{3}) (?:[ab]\/|\/dev\/null)/.test(line)?line[0]:''}>{line+'\n'}</span>)}</pre>}
  {more&&<Btn className="sm" busy={busy} onClick={()=>skip(text.length)}>继续读取</Btn>}
 </section>
}

type PanelProps={small:boolean;close:()=>void}
export default function ProjectFiles({small,close}:PanelProps){
 const {data:d,notice}=useApp()
 const chat=useConversation()
 const {folder,project,chooseProject,busy,locked}=chat
 const folders=useFolders(false)
 const lastFolder=useRef(folder)
 useEffect(()=>{
  if(lastFolder.current!==folder)folders.refresh()
  lastFolder.current=folder
 },[folder])
 const [catalog,setList]=useState<Catalog>(),[data,show]=useState<Detail>()
 const [rev,refresh]=useState(0),[error,fail]=useState(''),[modal,dialog]=useState('')
 const [view,choose]=useState<View>('files')
 const nav=useRef<HTMLDialogElement>(null)
 const items=catalog?.items.filter(p=>p.folder===folder)||[]
 const active=items.find(p=>p.id===project)||(items.length===1&&!project?items[0]:undefined)
 const current=active?.id===data?.id?data:undefined
 const latest=chat.attempt?.steps?.filter(s=>s.status==='done'&&s.tool?.startsWith('project_')).length||0
 const location=folderPath(folders.tree,folder)
 const reload=()=>refresh(n=>n+1)
 useLayoutEffect(()=>{
  const el=nav.current!
  if(small)el.showModal()
  else el.show()
  return()=>el.close()
 },[small])
 useEffect(()=>{
  if(small||modal)return
  function esc(e:KeyboardEvent){
   if(e.key==='Escape'&&!document.querySelector('dialog.jr-dialog[open]'))close()
  }
  window.addEventListener('keydown',esc)
  return()=>window.removeEventListener('keydown',esc)
 },[small,modal,close])
 useEffect(()=>{
  const ac=new AbortController()
  fail('')
  api<Catalog>('projects',undefined,ac.signal).then(c=>{
   if(ac.signal.aborted)return
   setList(c)
  }).catch(e=>{if(!ac.signal.aborted)fail(asMsg(e))})
  return()=>ac.abort()
 },[d.identity.id,folder,project,busy,latest,rev])
 useEffect(()=>{
  if(!active)return
  const ac=new AbortController()
  api<Detail>('projects/'+active.id,undefined,ac.signal).then(r=>{if(!ac.signal.aborted)show(r)})
   .catch(e=>{if(!ac.signal.aborted)fail(asMsg(e))})
  return()=>ac.abort()
 },[rev,active?.id,active?.version,busy,latest])
 function select(id:string,dir:string){
  chooseProject(id,dir)
  choose('files')
 }
 async function manage(action:string){
  if(!current||locked)return
  try{
   const next=currentFolder(d.identity.id)
   await api('projects/'+current.id+'/manage',{action,version:current.version,folder:next})
   if(action==='remove'){
    show(undefined);select('',folder)
    if(chat.selected?.project===current.id){chat.select('');chat.history()}
   }else select(current.id,next)
   notice(action==='remove'?'已移除项目副本':'项目已移到所选工作区')
   reload();dialog('')
  }catch(e){notice(asMsg(e),true);reload()}
 }
 return <dialog ref={nav} id="chat-project" className="project-panel" aria-label="项目文件" onCancel={e=>{e.preventDefault();close()}}>
  <div className="project-head"><strong>项目文件</strong>
   <IconBtn label="刷新项目" onClick={reload}><RefreshCw size={15}/></IconBtn>
   <IconBtn label="新建项目" disabled={locked||!catalog||!folders.tree.root} onClick={()=>dialog('create')}><Plus size={17}/></IconBtn>
   <IconBtn label="收起项目文件" onClick={close}><X size={18}/></IconBtn>
  </div>
  <small className="project-location" title={location}><FolderOpen size={13}/>{location}</small>
  <FormError value={error||folders.err}/>
  {!!items.length&&<label className="dev-project"><GitBranch size={15}/>
   <select aria-label="当前项目" value={active?.id||''} disabled={locked} onChange={e=>select(e.target.value,folder)}>
    {!active&&<option value="">选择已有项目</option>}
    {items.map(p=><option value={p.id} key={p.id}>{p.name}</option>)}</select>
  </label>}
  {(!catalog||active&&!current)&&!error?<div className="project-loading"><Spin/></div>:!current?
   error?null:<Empty title={items.length?'请选择项目':'工作区还没有项目'} help={items.length?'在上方选择要使用的项目。':'直接在对话中写下需求，首次保存代码时会自动创建项目。也可从已分配的代码库开始。'}
    action={<Btn variant="soft" disabled={locked||!folders.tree.root} onClick={()=>dialog('create')}><Plus size={15}/>创建项目</Btn>}/>:
   <>
    <div className="dev-inspector-head">
     <button aria-pressed={view==='files'} onClick={()=>choose('files')}><FolderOpen size={15}/>文件</button>
     <button aria-pressed={view==='diff'} onClick={()=>choose('diff')}><GitCompare size={15}/>差异</button>
     <button aria-pressed={view==='terminal'} onClick={()=>choose('terminal')}><Terminal size={15}/>终端</button>
     <span>v{current.version}</span>
    </div>
    <div className="dev-inspector-body">
     {view==='terminal'?<TerminalPanel key={current.id} data={current} commands={catalog?.commands||[]} locked={locked} refresh={reload}/>:
      <SourceViewer key={current.id+view+current.version} data={current} diff={view==='diff'}/>}
    </div>
    <div className="dev-section-foot">
     <span title={current.revision||location}>{current.revision?current.revision.slice(0,8):'个人副本'} · {current.files.length} 个文件</span>
     {current.files.length>0&&<a className="btn link sm" href={'/api/projects/'+current.id+'/download?version='+current.version} download>
      <Download size={14}/>下载 ZIP</a>}
     <IconBtn label="移动项目" disabled={locked} onClick={()=>dialog('move')}><FolderInput size={15}/></IconBtn>
     <IconBtn label="移除项目副本" disabled={locked} onClick={()=>dialog('remove')}><Trash2 size={15}/></IconBtn>
    </div>
   </>}
  {modal==='create'&&catalog&&<NewProject catalog={catalog} folders={folders} directory={folder} close={()=>dialog('')}
   done={p=>{dialog('');setList({...catalog,items:[p,...catalog.items]});select(p.id,p.folder);reload()}}/>}
  {modal==='move'&&current&&<DirectoryPicker close={()=>{dialog('');folders.refresh()}} existing={[]} foldersOnly moving attach={()=>{
   if(currentFolder(d.identity.id)!==current.folder)void manage('move')
  }}/>}
  {modal==='remove'&&current&&<WorkDialog title="移除项目副本" close={()=>dialog('')}>
   <p>移除「{current.name}」后，其项目文件、命令记录及相关消息将不再可见。源仓库和已交付的压缩包会保留。</p>
   <div className="jr-form-buttons"><Btn onClick={()=>dialog('')}>取消</Btn><Btn variant="danger" onClick={()=>void manage('remove')}>确认移除</Btn></div>
  </WorkDialog>}
 </dialog>
}
