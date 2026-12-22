import {useEffect,useRef,useState,type FormEvent} from 'react'
import {ArrowDownToLine,ChartColumn,FilePlus2,FileSpreadsheet,FileText,Terminal,Trash2,Upload} from 'lucide-react'
import {api,asMsg,when,useApp,type AnyRow,type OutputFile,type ChartData,type WorkProduct} from './domain'
import {Btn,Empty,Field,Find,FormError,IconBtn,Input,Notice,PageTitle,Select,Spin,StateTag,Table} from './ui'
import {Chart,FileCard} from './WorkChart'
import {WorkDialog} from './Operations'

type Maker='draw_chart'|'create_workbook'|'write_file'|'run_python'
const names={draw_chart:'绘制图表',create_workbook:'制作 Excel',write_file:'新建文件',run_python:'云端计算'}
const formats:Record<string,string>={accio:'云端技能',chart:'图表',workbook:'工作簿',uploaded:'上传',assistant:'创建'}
const kinds:[string,string][]=[['bar','柱状图'],['line','折线图'],['pie','饼图']]
const toolCall=<T=AnyRow,>(tool:string,args:AnyRow)=>api<T>('work/tool',{tool,args})
export async function uploadFile(file:File){
 const form=new FormData()
 form.set('file',file)
 return api<WorkProduct>('work/upload',form)
}
const accept='.xlsx,.txt,.md,.tsv,.csv,.pdf,.json'
function MakerDialog({what,close,refresh}:{what:Maker;close:()=>void;refresh:()=>void}){
 const {data:d}=useApp(),isChart=what==='draw_chart'
 const [dataset,choose]=useState(d.work.datasets[0]?.id||''),[title,name]=useState('')
 const [month,selectMonth]=useState(d.month),[format,change]=useState('bar')
 const [source,set]=useState<{columns:string[];formats:string[];total:number}>()
 const [x,pickX]=useState(''),[y,pickY]=useState(''),[busy,wait]=useState(false)
 const [result,save]=useState<WorkProduct>(),[err,fail]=useState(''),[text,write]=useState(''),[out,show]=useState('')
 useEffect(()=>{
  if(what==='write_file'||what==='run_python'||!dataset||!month)return
  let stale=false
  const request=new AbortController()
  set(undefined);fail('')
  api<{columns:string[];formats:string[];total:number}>('work/columns',{dataset,month},request.signal).then(t=>{
   if(stale)return
   set(t);pickX(t.columns[0]||'');pickY(t.columns.find((c,i)=>t.formats[i]!=='s'&&i>0)||'')
  }).catch(e=>{if(!stale)fail(asMsg(e))})
  return()=>{stale=true;request.abort()}
 },[dataset,month,what])
 async function submit(e:FormEvent){
  e.preventDefault()
  if(busy)return
  wait(true);fail('');show('');save(undefined)
  try{
   if(what==='run_python'){
    const r=await toolCall(what,{code:text});show(r.stdout||'计算已完成，没有文本输出。')
   }else{
    const args=what==='write_file'?{name:title,content:text}:{dataset,month,...(title.trim()?{title:title.trim()}:{}),...(isChart?{x,y,kind:format}:{})}
    const item=await toolCall<WorkProduct>(what,args);save(item);refresh()
   }
  }catch(e){fail(asMsg(e))}finally{wait(false)}
 }
 return <WorkDialog title={names[what]} close={()=>{if(!busy)close()}}>
  <form onSubmit={submit}>
   {what==='run_python'?<><Field label="Python 3 标准库" wide><textarea className="jr-textarea jr-code control" value={text} required placeholder="print(sum([3, 5, 8]))" maxLength={12000} onChange={e=>write(e.target.value)}/></Field>
    <p className="jr-footnote">在公司云主机的无网络容器执行，结果以 print 输出。不要填写密钥。</p>
    {out&&<pre className="jr-content">{out}</pre>}</>:what==='write_file'?<div className="jr-fields">
    <Field label="文件名" wide><Input value={title} required on={name} placeholder="例如 月度复盘.md"/></Field>
    <Field label="正文" wide><textarea className="jr-textarea control" required maxLength={64000} value={text} onChange={e=>write(e.target.value)}/></Field>
   </div>:<>
    <div className="jr-fields">
     <Field label="数据表"><Select value={dataset} on={choose} items={d.work.datasets.map(k=>[k.id,k.title])}/></Field>
     <Field label="统计月份"><Input type="month" value={month} required on={selectMonth}/></Field>
     {isChart&&<><Field label="分类"><Select value={x} on={n=>{pickX(n);if(n===y)pickY(source?.columns.find((c,i)=>n!==c&&source.formats[i]!=='s')||'')}} items={source?.columns||[]}/></Field>
      <Field label="指标"><Select value={y} on={pickY} items={source?.columns.filter((c,i)=>c!==x&&source.formats[i]!=='s')||[]}/></Field>
      <Field label="图表类型"><Select value={format} items={kinds} on={change}/></Field></>}
     <Field label="标题" wide={!isChart}><Input value={title} on={name} placeholder="默认使用表名" maxLength={68}/></Field>
    </div>
    {source&&<p className="jr-footnote">当前可见 {source.total} 行数据。{isChart?'图表与数据一起保存在 Excel 中。':'仅导出有权查看的数据。'}</p>}
   </>}
   <FormError value={err}/>
   {result&&<FileCard item={result}/>}
   <div className="jr-form-buttons"><Btn type="button" onClick={close} disabled={busy}>{result||out?'完成':'取消'}</Btn>
   <Btn type="submit" variant="primary" busy={busy} disabled={isChart&&(!y||x===y||!source?.total)}>{what==='run_python'?'运行':what==='write_file'?'保存文件':'生成'}</Btn></div>
  </form>
 </WorkDialog>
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
    <span>{busy?'正在核对公式和图表…':current?'只检查在用工作表，保留原件':'原件和检查清单仅存入你的文件区'}</span>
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
  {v?<>{v.chart&&<Chart chart={v.chart}/>}<pre className="jr-content">{v.text||'暂无可预览内容'}</pre></>:!err&&<Spin/>}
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
 const [items,set]=useState<OutputFile[]>([]),[err,fail]=useState(''),[loading,wait]=useState(true)
 const [form,open]=useState<Maker>(),[peek,preview]=useState<OutputFile>(),[removing,confirm]=useState<OutputFile>()
 const [filter,search]=useState('')
 const input=useRef<HTMLInputElement>(null)
 const reading=useRef<AbortController|null>(null)
 async function list(){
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
 async function add(f?:File){
  if(!f)return
  wait(true)
  try{await uploadFile(f);await list();notice('文件已保存到个人空间')}catch(e){fail(asMsg(e))}finally{wait(false)}
 }
 async function del(){
  try{await api('work/remove',{id:removing?.id});await list();notice('文件已删除')}catch(e){fail(asMsg(e))}finally{confirm(undefined)}
 }
 const rows=items.filter(f=>f.name.toLowerCase().includes(filter.trim().toLowerCase()))
 return <>
  <PageTitle title="我的文件" sub="仅本人可见">
   {can('compute')&&<Btn onClick={()=>open('run_python')}><Terminal size={16}/>云端计算</Btn>}
   <Btn onClick={()=>open('write_file')}><FilePlus2 size={16}/>新建文件</Btn>
   <Btn onClick={()=>input.current?.click()}><Upload size={16}/>上传</Btn>
   <input hidden type="file" accept={accept} ref={input} onChange={e=>{void add(e.target.files?.[0]);e.target.value=''}}/>
  </PageTitle>
  <section className="card">
   <div className="table-tools">
    <Find value={filter} on={search} placeholder="搜索文件"/>
    {d.work.datasets.length>0&&<div className="actions">
     <Btn onClick={()=>open('draw_chart')}><ChartColumn size={16}/>绘制图表</Btn>
     <Btn variant="primary" onClick={()=>open('create_workbook')}><FileSpreadsheet size={16}/>制作 Excel</Btn>
    </div>}
   </div>
   <FormError value={err}/>
   <Table rows={rows} rowKey={r=>r.id} onRow={preview} columns={[
    {title:'文件名',sort:r=>r.name,render:r=><button className="jr-filename" onClick={()=>preview(r)}>{r.kind==='xlsx'?<FileSpreadsheet size={17}/>:<FileText size={17}/>}{r.name}</button>},
    {title:'来源',render:r=>formats[r.source]||r.source},{title:'文件大小',sort:r=>r.size,render:r=>r.size<1024?r.size+' B':(r.size/1024).toFixed(1)+' KB'},
    {title:'保存时间',sort:r=>r.created,render:r=>when(r.created)},
    {title:'操作',render:r=><div className="actions" onClick={e=>e.stopPropagation()}><a href={'/api/work/files/'+r.id} className="btn link sm" download><ArrowDownToLine size={15}/>下载</a>
     <IconBtn label="删除文件" onClick={()=>confirm(r)}><Trash2 size={15}/></IconBtn></div>},
   ]} empty={loading?<Spin/>:<Empty title={filter?'没有匹配的文件':'暂无文件'} help="聊天生成的图表、工作簿和文档会保存在这里。"/>}/>
  </section>
  {form&&<MakerDialog what={form} close={()=>open(undefined)} refresh={()=>void list()}/>}
  {peek&&<Preview item={peek} refresh={()=>void list()} close={()=>preview(undefined)} remove={()=>{confirm(peek);preview(undefined)}}/>}
  {removing&&<WorkDialog title="删除文件" close={()=>confirm(undefined)}>
    <p>确认删除「{removing.name}」？聊天中的下载链接也将失效。</p>
    <div className="jr-form-buttons"><Btn onClick={()=>confirm(undefined)}>取消</Btn><Btn variant="danger" onClick={del}>确认删除</Btn></div>
  </WorkDialog>}
 </>
}

export {StoreDesk} from './StoreAnalytics'
