import {useEffect,useRef,useState} from 'react'
import {FolderInput,ArrowDownToLine,FileSpreadsheet,FileText,MessageSquarePlus,Trash2} from 'lucide-react'
import {api,asMsg,when,useApp,type AnyRow,type OutputFile,type ChartData,type WorkProduct} from './domain'
import {Btn,Empty,Field,Find,FormError,IconBtn,Notice,Spin,Table} from './ui'
import {Chart,FileCard} from './WorkChart'
import {WorkDialog} from './Operations'
import {FolderBar,OrganizeFile,useFolders,folderPath} from './Folders'
import {WorkspaceTitle,useWorkspace} from './Workspace'
import {useConversation} from './useConversation'

const formats:Record<string,string>={accio:'云端技能',chart:'图表',workbook:'工作簿',uploaded:'上传',assistant:'智能体生成',program:'脚本输出',project:'开发项目'}
const toolCall=<T=AnyRow,>(tool:string,args:AnyRow)=>api<T>('work/tool',{tool,args})
export async function uploadFile(file:File){
 const form=new FormData()
 form.set('file',file)
 return api<WorkProduct>('work/upload',form)
}
export function WorkbookCheck({current,done}:{current?:OutputFile;done?:()=>void}){
 const [busy,wait]=useState(false),[error,fail]=useState(''),[report,show]=useState<WorkProduct&{summary:string}>()
 const [source,hold]=useState<File>()
 const stored=useRef<string|undefined>(undefined)
 async function inspect(){
  if(busy||(!current&&!source))return
  wait(true);fail('')
  try{
   const id=current?.id||stored.current||(await uploadFile(source!)).file_id
   stored.current=id
   show(await toolCall<WorkProduct&{summary:string}>('accio_workbook_check',{file_id:id}))
   done?.()
  }catch(e){fail(asMsg(e))}finally{wait(false)}
 }
 return <div className="jr-native jr-check">
  {!current&&<>
   <p>定位无效引用、引用停用表的公式和图表异常。原文件保留，检查结果另存为工作簿。</p>
   <Field label="选择工作簿" required><input className="control" type="file" accept=".xlsx" disabled={busy} onChange={e=>{
     stored.current=undefined;hold(e.target.files?.[0]);show(undefined);fail('')
   }}/></Field>
  </>}
  <FormError value={error}/>
  {report?<div aria-live="polite"><Notice>{report.summary}</Notice><FileCard item={report}/></div>:
   <div className="jr-native-footer">
    <span>{busy?'正在核对公式和图表…':current?'只检查在用工作表，保留原件':'原件用作临时输入，仅将检查结果保存到我的文件'}</span>
    <Btn disabled={!current&&!source} busy={busy} variant={current?'soft':'primary'} onClick={()=>void inspect()}><FileSpreadsheet size={16}/>检查工作簿</Btn>
   </div>}
 </div>
}
function Preview({item,close,remove,refresh}:{item:OutputFile;close:()=>void;remove:()=>void;refresh:()=>void}){
 const {can}=useApp()
 const [v,set]=useState<{chart?:ChartData;text:string;more:boolean}>(),[err,fail]=useState('')
 const [offset,page]=useState(0)
 useEffect(()=>{
  let stale=false
  const request=new AbortController()
  api<any>('work/files/'+item.id+'/preview?offset='+offset,undefined,request.signal).then(d=>{if(!stale)set(d)}).catch(e=>{if(!stale)fail(asMsg(e))})
  return()=>{stale=true;request.abort()}
 },[item.id,offset])
 return <WorkDialog title={item.name} close={close}>
  {v?<>{v.chart&&<Chart chart={v.chart}/>}{item.kind==='png'?<img className="dir-output-image" alt={item.name} src={'/api/work/files/'+item.id+'/image'}/>:<pre className="jr-content">{v.text||'暂无可预览内容'}</pre>}</>:!err&&<Spin/>}
  <FormError value={err}/>
  {item.kind==='xlsx'&&can('playbooks')&&<WorkbookCheck current={item} done={refresh}/>}
  <div className="jr-form-buttons">
   <Btn variant="ghost" onClick={remove}><Trash2 size={15}/>删除</Btn>
   {offset>0&&<Btn onClick={()=>page(offset-8000)}>上一页</Btn>}
   {v?.more&&<Btn onClick={()=>page(offset+8000)}>下一页</Btn>}
   <a download href={'/api/work/files/'+item.id} className="btn primary">下载</a>
  </div>
 </WorkDialog>
}
export function FileDesk(){
 const {can,data:d,notice}=useApp()
 const {attach,uploads}=useWorkspace()
 const chat=useConversation()
 const mayAttach=can('query')&&!!chat.assistant&&d.model.mode==='remote'
 const usable=(file:OutputFile)=>mayAttach&&['pdf','xlsx','docx','pptx','txt','md','csv','tsv','json'].includes(file.kind)
 function attachButton(file:OutputFile){
  if(!usable(file))return null
  return <Btn className="sm use-in-chat" variant="link" disabled={chat.locked||uploads.uploading}
   title="附加到当前对话" onClick={e=>{e.stopPropagation();attach(file)}}>
   <MessageSquarePlus size={15}/>用于对话
  </Btn>
 }
 const browser=useFolders(false)
 const [editing,edit]=useState<OutputFile>()
 const [items,set]=useState<OutputFile[]>([]),[err,fail]=useState(''),[loading,wait]=useState(true)
 const [peek,preview]=useState<OutputFile>(),[removing,confirm]=useState<OutputFile>()
 const [filter,search]=useState('')
 const reading=useRef<AbortController|null>(null)
 async function list(){
  if(!can('files'))return
  reading.current?.abort()
  const request=new AbortController()
  reading.current=request
  fail('')
  try{
   const reply=await api('work/files',undefined,request.signal)
   if(!request.signal.aborted)set(reply.items)
  }catch(e){if(!request.signal.aborted)fail(asMsg(e))}finally{if(!request.signal.aborted)wait(false)}
 }
 useEffect(()=>{void list();return()=>reading.current?.abort()},[d.revision])
 async function del(){
  try{await api('work/remove',{id:removing?.id});await list();notice('文件已删除')}catch(e){fail(asMsg(e))}finally{confirm(undefined)}
 }
 const term=filter.trim().toLowerCase()
 const rows=items.filter(f=>term?f.name.toLowerCase().includes(term):f.folder===browser.directory)
 if(!can('files'))return <><WorkspaceTitle title="我的文件"/><section className="directory-body file-directory"><FolderBar browser={browser} items={[]}/>
  <Empty title="工作目录已分配" help="可在智能体中切换工作区。保存成果需开启个人文件权限。"/></section></>
 return <>
  <WorkspaceTitle title="我的文件">
   <small>仅本人可见</small>
  </WorkspaceTitle>
  <section className="directory-body file-directory">
   <FolderBar browser={browser} items={items}/>
   <div className="table-tools">
    <Find value={filter} on={search} placeholder="搜索全部文件"/>
    <small>可在智能体的「切换工作区」中新建子目录</small>
   </div>
   <FormError value={err}/>
   <Table rows={rows} rowKey={r=>r.id} onRow={preview} columns={[
    {title:'文件名',cl:'file-name-cell',priority:0,sort:r=>r.name,render:r=><div>
     <button type="button" className="jr-filename" onClick={e=>{e.stopPropagation();preview(r)}}>
      {r.kind==='xlsx'?<FileSpreadsheet size={17}/>:<FileText size={17}/>}<span>{r.name}</span>
     </button>
     {term&&<button type="button" className="dir-target" onClick={e=>{e.stopPropagation();browser.select(r.folder);search('')}}>
      <FolderInput size={13}/><span>{folderPath(browser.tree,r.folder)}</span></button>}
    </div>},
    ...(mayAttach?[{title:'对话',cl:'file-attach-cell',priority:1,render:(r:OutputFile)=>attachButton(r)||'—'}]:[]),
    {title:'来源',render:r=>formats[r.source]||r.source},{title:'文件大小',sort:r=>r.size,render:r=>r.size<1024?r.size+' B':(r.size/1024).toFixed(1)+' KB'},
    {title:'保存时间',sort:r=>r.created,render:r=>when(r.created)},
    {title:'操作',render:r=><div className="actions" onClick={e=>e.stopPropagation()}>
     <a href={'/api/work/files/'+r.id} className="btn link sm" download><ArrowDownToLine size={15}/>下载</a>
     <IconBtn label="整理文件" onClick={()=>edit(r)}><FolderInput size={15}/></IconBtn>
     <IconBtn label="删除文件" onClick={()=>confirm(r)}><Trash2 size={15}/></IconBtn></div>},
   ]} empty={loading?<Spin/>:<Empty title={filter?'没有匹配的文件':'暂无文件'} help="聊天生成的图表、工作簿和文档会保存在这里。"/>}/>
  </section>
  {editing&&<OrganizeFile browser={browser} item={editing} close={()=>edit(undefined)} refresh={()=>void list()}/>}
  {peek&&<Preview item={peek} refresh={()=>void list()} close={()=>preview(undefined)} remove={()=>{confirm(peek);preview(undefined)}}/>}
  {removing&&<WorkDialog title="删除文件" close={()=>confirm(undefined)}>
    <p>确认删除「{removing.name}」？聊天中的下载链接也将失效。</p>
    <div className="jr-form-buttons"><Btn onClick={()=>confirm(undefined)}>取消</Btn><Btn variant="danger" onClick={del}>确认删除</Btn></div>
  </WorkDialog>}
 </>
}

export {StoreDesk} from './StoreAnalytics'
