import {useEffect,useState,useSyncExternalStore} from 'react'
import {Check,ChevronRight,FileText,Folder,FolderOpen,FolderPlus,MoreHorizontal,Pencil,Trash2,FolderInput} from 'lucide-react'
import {api,asMsg,useApp,type OutputFile,type WorkProduct} from './domain'
import {Btn,Field,FormError,IconBtn,Spin} from './ui'
import {WorkDialog} from './Operations'
import './folders.css'

type FolderRow={id:string;name:string;parent:string;version:number;created:string}
type Tree={root:string;folders:FolderRow[]}
type Change={kind:'create'|'rename'|'move'|'remove';target?:FolderRow}
export const folderKey=(actor:string)=>'junru:working-folder:'+actor
export function currentFolder(actor:string){
 try{return sessionStorage.getItem(folderKey(actor))||''}catch{return ''}
}
export function rememberFolder(actor:string,id:string){
 try{sessionStorage.setItem(folderKey(actor),id);window.dispatchEvent(new Event('junru-folder-change'))}catch{}
}
function subscribeFolder(callback:()=>void){
 window.addEventListener('junru-folder-change',callback)
 return ()=>window.removeEventListener('junru-folder-change',callback)
}
export function useCurrentFolder(actor:string){
 return useSyncExternalStore(subscribeFolder,()=>currentFolder(actor))
}
function parents(tree:Tree,id:string){
 const list:FolderRow[]=[]
 const map=new Map(tree.folders.map(n=>[n.id,n]))
 let current=map.get(id||tree.root)
 while(current&&!list.includes(current)){
  list.unshift(current)
  current=map.get(current.parent)
 }
 return list
}
export const folderPath=(tree:Tree,id:string)=>parents(tree,id).map(f=>f.name).join(' / ')
function options(tree:Tree,exclude=''){
 return tree.folders.filter(f=>!exclude||!parents(tree,f.id).some(p=>p.id===exclude))
 .map(f=>({id:f.id,name:folderPath(tree,f.id)})).sort((a,b)=>a.name.localeCompare(b.name,'zh-CN'))
 .map(o=><option key={o.id} value={o.id}>{o.name}</option>)
}
export function useFolders(persist=true){
 const {data:d}=useApp()
 const actor=d.identity.id
 const [tree,setTree]=useState<Tree>({root:'',folders:[]})
 const [selected,set]=useState(()=>currentFolder(actor))
 const [revision,refresh]=useState(0),[err,fail]=useState('')
 function select(id:string){set(id);if(persist)rememberFolder(actor,id===tree.root?'':id)}
 useEffect(()=>{
  const controller=new AbortController()
  api<Tree>('work/folders',undefined,controller.signal).then(reply=>{
   if(controller.signal.aborted)return
   setTree(reply);fail('')
   const active=currentFolder(actor)
   if(active&&!reply.folders.some(f=>f.id===active)){rememberFolder(actor,'');set('')}
  }).catch(e=>{if(!controller.signal.aborted)fail(asMsg(e))})
  return()=>controller.abort()
 },[actor,revision,d.revision])
 const current=tree.folders.find(f=>f.id===selected)||tree.folders.find(f=>f.id===tree.root)
 return {tree,current,select,err,refresh:()=>refresh(n=>n+1),directory:current?.parent?current.id:''}
}
type Browser=ReturnType<typeof useFolders>

function FolderChange({browser,action,close}:{browser:Browser;action:Change;close:()=>void}){
 const {current,tree}=browser
 const {target,kind}=action
 const {notice}=useApp()
 const [name,edit]=useState(target?.name||''),[parent,move]=useState(target?.parent||current?.id||tree.root)
 const [busy,wait]=useState(false),[error,fail]=useState('')
 const heading={create:'新建子目录',rename:'重命名目录',move:'移动目录',remove:'删除空目录'}[kind]
 async function submit(e:React.FormEvent){
  e.preventDefault()
  if(busy)return
  wait(true);fail('')
  try{
   await api('work/folders',{action:kind,name:name.trim(),id:target?.id,version:target?.version,parent})
   browser.refresh();notice({create:'已创建子目录',rename:'已更名',move:'已移动',remove:'空目录已删除'}[kind]);close()
  }catch(e){fail(asMsg(e))}finally{wait(false)}
 }
 return <WorkDialog title={heading} close={()=>{if(!busy)close()}}>
  <form onSubmit={submit}>
   <p className="dir-path">{folderPath(tree,target?.id||current?.id||'')}</p>
   {kind==='move'?<Field label="移至"><select className="control" value={parent} onChange={e=>move(e.target.value)}>{options(tree,target?.id)}</select></Field>:
    kind==='remove'?<p>确认删除「{target?.name}」？仅可删除空目录。</p>:
    <Field label="目录名称"><input className="control" required autoFocus maxLength={90} placeholder="例如  采购询价" value={name} onChange={e=>edit(e.target.value)}/></Field>}
   <FormError value={error}/>
   <div className="jr-form-buttons"><Btn disabled={busy} onClick={close}>取消</Btn>
   <Btn type="submit" busy={busy} disabled={kind!=='remove'&&!name.trim()} variant={kind==='remove'?'danger':'primary'}>{kind==='create'?'创建':kind==='remove'?'确认删除':'保存'}</Btn></div>
  </form>
 </WorkDialog>
}

export function FolderBar({browser,items,compact=false}:{browser:Browser;items:OutputFile[];compact?:boolean}){
 const {tree,current,select}=browser
 const [action,change]=useState<Change>()
 const [editing,edit]=useState<FolderRow>()
 if(browser.err)return <FormError value={browser.err}/>
 if(!current)return <Spin/>
 const path=parents(tree,current.id)
 const children=tree.folders.filter(f=>f.parent===current.id).sort((a,b)=>a.name.localeCompare(b.name,'zh-CN'))
 const count=(id:string)=>tree.folders.filter(f=>f.parent===id).length+items.filter(f=>f.folder===id).length
 function apply(kind:Change['kind']){change({kind,target:editing});edit(undefined)}
 return <div className={'dir-bar'+(compact?' compact':'')}>
  <div className="dir-top">
   <nav aria-label="工作目录路径" className="dir-trail">{path.map((f,i)=><span key={f.id}>
    {!!i&&<ChevronRight size={14}/>}<button type="button" title={f.name} onClick={()=>select(f.id)} aria-current={f.id===current.id?'location':undefined}>
    {!i&&<FolderOpen size={17}/>}<span>{f.name}</span></button></span>)}</nav>
   {compact&&<Btn variant="soft" onClick={()=>change({kind:'create'})}><FolderPlus size={16}/>新建子目录</Btn>}
  </div>
  {!!children.length&&<div className="dir-grid">{children.map(f=><div className="dir-tile" key={f.id}>
    <button type="button" onClick={()=>select(f.id)} title={f.name}>
     <Folder size={26} strokeWidth={1.65}/><span><strong>{f.name}</strong><small>{count(f.id)} 项</small></span>
    </button>
    {!compact&&<IconBtn label={'管理目录 '+f.name} onClick={()=>edit(f)}><MoreHorizontal size={17}/></IconBtn>}
  </div>)}</div>}
  {editing&&<WorkDialog title="管理目录" close={()=>edit(undefined)}>
   <p className="dir-path">{folderPath(tree,editing.id)}</p>
   <div className="dir-options">
    <Btn onClick={()=>apply('rename')}><Pencil size={16}/>重命名目录</Btn>
    <Btn onClick={()=>apply('move')}><FolderInput size={16}/>移动目录</Btn>
    <Btn onClick={()=>apply('remove')}><Trash2 size={16}/>删除空目录</Btn>
   </div></WorkDialog>}
  {action&&<FolderChange action={action} browser={browser} close={()=>change(undefined)}/>}
 </div>
}

export function OrganizeFile({browser,item,refresh,close}:{browser:Browser;item:OutputFile;refresh:()=>void;close:()=>void}){
 const {tree}=browser
 const [folder,move]=useState(item.folder||tree.root),[name,edit]=useState(item.name)
 const [error,fail]=useState(''),[busy,wait]=useState(false)
 async function submit(e:React.FormEvent){
  e.preventDefault()
  if(busy)return
  wait(true)
  try{await api('work/organize',{id:item.id,version:item.version,name,folder});refresh();close()}
  catch(e){fail(asMsg(e))}finally{wait(false)}
 }
 return <WorkDialog title="整理文件" close={()=>{if(!busy)close()}}><form onSubmit={submit} className="dir-form">
  <Field label="文件名"><input className="control" value={name} onChange={e=>edit(e.target.value)} required maxLength={105}/></Field>
  <Field label="工作目录"><select className="control" value={folder} onChange={e=>move(e.target.value)}>{options(tree)}</select></Field>
  <FormError value={error}/><div className="jr-form-buttons"><Btn disabled={busy} onClick={close}>取消</Btn>
  <Btn type="submit" variant="primary" busy={busy}>保存</Btn></div>
 </form></WorkDialog>
}

export function DirectoryPicker({close,attach,existing,foldersOnly=false,moving=false}:{foldersOnly?:boolean;moving?:boolean;close:()=>void;attach:(f:WorkProduct[])=>void;existing:string[]}){
 const browser=useFolders(false)
 const {data:d,can,notice}=useApp()
 const [items,set]=useState<OutputFile[]>([]),[marked,mark]=useState<string[]>([])
 const [error,fail]=useState('')
 useEffect(()=>{
  const controller=new AbortController()
  if(foldersOnly||!can('files')||!can('query'))return
  api<{items:OutputFile[]}>('work/files',undefined,controller.signal).then(d=>{if(!controller.signal.aborted)set(d.items)})
    .catch(e=>{if(!controller.signal.aborted)fail(asMsg(e))})
  return()=>controller.abort()
 },[])
 const files=items.filter(f=>f.folder===browser.directory&&!['zip','png'].includes(f.kind))
 function confirm(){
  rememberFolder(d.identity.id,browser.directory)
  notice('已切换到「'+browser.current?.name+'」')
  attach(marked.map(id=>items.find(i=>i.id===id)!).map(f=>({file_id:f.id,name:f.name,kind:f.kind,size:f.size})))
  close()
 }
 return <WorkDialog title={moving?"移动项目":"切换工作区"} close={close}>
   <p className="jr-footnote">{moving?'选择项目要移入的工作区，已交付的文件保留原位置。':foldersOnly?'切换后可以查看该工作区的项目。':'选择本次任务的工作目录，智能体生成的文件会保存在这里。'}</p>
   <FolderBar browser={browser} items={items} compact/>
   {!foldersOnly&&<div className="dir-attach">{files.map(f=><label key={f.id}>
    <input type="checkbox" checked={marked.includes(f.id)||existing.includes(f.id)} disabled={existing.includes(f.id)}
     onChange={e=>mark(e.target.checked?[...marked,f.id]:marked.filter(id=>id!==f.id))}/>
    <FileText size={15}/><span>{f.name}</span></label>)}
    {!files.length&&<small>此目录暂时没有可选的任务文件</small>}
   </div>}
   <FormError value={error}/>
   <div className="jr-form-buttons"><Btn onClick={close}>取消</Btn><Btn variant="primary" disabled={!browser.current} onClick={confirm}><Check size={16}/>{moving?'移到这里':marked.length?'切换并附加 '+marked.length+' 个文件':'使用此工作区'}</Btn></div>
 </WorkDialog>
}
