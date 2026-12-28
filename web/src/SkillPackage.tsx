import {useRef,useState} from 'react'
import {ChevronDown,FileArchive,FolderOpen,Globe2,Paperclip} from 'lucide-react'
import {api,asMsg,type AgentChannel} from './domain'
import {Btn,Input,Spin} from './ui'

export type ImportedSkill={
 name:string;description:string;content:string;channel?:AgentChannel
 entry:string;resources:string[];package:string
}
type Preview={entries:string[];skill:ImportedSkill}
type Props={
 value?:ImportedSkill;locked:boolean;channel?:AgentChannel
 onLoad:(item:ImportedSkill)=>void
 onBatchDone?:(count:number)=>void
 loading:(v:boolean)=>void
 error:(message:string)=>void
}

export function ResourceNames({names}:{names?:string[]}){
 if(!names?.length)return null
 return <details className="package-paths">
  <summary><Paperclip size={14}/>{names.length} 个配套文件</summary>
  <ul>{names.map(path=><li key={path}>{path}</li>)}</ul>
 </details>
}

const ignored=/(^|\/)(?:\.git|\.ssh|\.aws|\.env(?:\.[^/]*)?|node_modules|\.venv|__pycache__|\.npmrc|\.netrc|\.pypirc|\.DS_Store|id_rsa|id_ed25519)(\/|$)|\.(?:pem|p12|pfx|key)$/i

export function SkillPackage({value,locked,channel='chat',onLoad,onBatchDone,loading,error}:Props){
 const picker=useRef<HTMLInputElement>(null),directory=useRef<HTMLInputElement>(null)
 const files=useRef<File[]>([])
 const [entries,setEntries]=useState<string[]>([])
 const [pending,setPending]=useState(false)
 const [remoteUrl,setRemoteUrl]=useState('')
 const [sourceUrl,setSourceUrl]=useState('')
 async function inspect(selected:File[],entry=''){
  if(locked||pending||!selected.length)return
  error('')
  const form=new FormData()
  const list=selected.filter(file=>!ignored.test(file.webkitRelativePath||file.name))
  if(!list.length||list.length>600||list.reduce((n,f)=>n+f.size,0)>20*1024*1024){
   error('请选择 20 MB 以内的技能包，最多 600 个文件。')
   return
  }
  for(const file of list)form.append('files',file,file.webkitRelativePath||file.name)
  if(entry)form.append('entry',entry)
  setPending(true);loading(true)
  try{
   const result=await api<Preview>('personal/skill-package',form)
   files.current=list
   setEntries(result.entries)
   onLoad(result.skill)
  }catch(e){error(asMsg(e))}
  finally{setPending(false);loading(false)}
 }
 function choose(el:HTMLInputElement){
  const list=Array.from(el.files||[])
  el.value=''
  void inspect(list)
 }
 async function fetchRemote(url:string,entry=''){
  const trimmed=url.trim()
  if(locked||pending||!trimmed)return
  error('')
  setPending(true);loading(true)
  try{
   const result=await api<Preview>('personal/skill-from-url',{url:trimmed,entry})
   files.current=[]
   setSourceUrl(trimmed)
   setEntries(result.entries)
   onLoad(result.skill)
  }catch(e){error(asMsg(e))}
  finally{setPending(false);loading(false)}
 }
 async function importAll(){
  if(locked||pending||!files.current.length)return
  error('')
  const form=new FormData()
  for(const file of files.current){
   form.append('files',file,file.webkitRelativePath||file.name)
  }
  form.append('channel',channel)
  setPending(true);loading(true)
  try{
   const res=await api<{count:number}>('personal/skill-package-batch',form)
   onBatchDone?.(res.count)
  }catch(e){error(asMsg(e))}
  finally{setPending(false);loading(false)}
 }
 return <div className="skill-package">
  <div className="package-choices">
   <Btn className="sm" variant="soft" disabled={locked} onClick={()=>picker.current?.click()}><FileArchive size={16}/>导入 ZIP 或 Markdown</Btn>
   <Btn className="sm" disabled={locked} onClick={()=>directory.current?.click()}><FolderOpen size={16}/>选择文件夹</Btn>
   <input ref={picker} type="file" hidden aria-label="ZIP 或 Markdown 文件" accept=".zip,.md" onChange={e=>choose(e.currentTarget)}/>
   <input ref={directory} type="file" hidden aria-label="技能文件夹" multiple {...{webkitdirectory:''}} onChange={e=>choose(e.currentTarget)}/>
   {pending?<Spin/>:<small>{value?.entry||'含 .md 文件与配套脚本，最大 20 MB'}</small>}
  </div>
  <div className="package-choices" style={{marginTop:8}}>
   <Input value={remoteUrl} on={setRemoteUrl} disabled={locked||pending} placeholder="粘贴 GitHub 仓库或 .zip / .md 的 HTTPS 链接一键拉取"/>
   <Btn className="sm" variant="soft" disabled={locked||pending||!remoteUrl.trim()} onClick={()=>void fetchRemote(remoteUrl)}><Globe2 size={15}/>从链接导入</Btn>
  </div>
  {entries.length>1&&<div style={{display:'flex',gap:8,alignItems:'flex-end',flexWrap:'wrap',marginTop:8}}>
   <label style={{flex:1,minWidth:200}}>选择要导入的技能
    <span className="package-select"><select className="control" disabled={locked} value={value?.entry}
      onChange={e=>sourceUrl?void fetchRemote(sourceUrl,e.target.value):void inspect(files.current,e.target.value)}>
     {entries.map(path=><option key={path} value={path}>{path}</option>)}
    </select><ChevronDown size={15} aria-hidden="true"/></span>
   </label>
   {files.current.length>0&&onBatchDone&&<Btn className="sm" variant="primary" disabled={locked||pending} onClick={()=>void importAll()}>一键导入全部 {entries.length} 个技能</Btn>}
  </div>}
  <ResourceNames names={value?.resources}/>
 </div>
}
