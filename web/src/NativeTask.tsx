import {useRef,useState,type FormEvent} from 'react'
import {FileSpreadsheet} from 'lucide-react'
import {api,asMsg,useApp,type WorkProduct} from './domain'
import {Btn,Field,FormError,Input,Notice,Select,Tabs} from './ui'
import {FileCard} from './WorkChart'
import {uploadFile} from './WorkDesk'

type Produced=WorkProduct&{summary:string}
export const hasProgram=(tools:string[])=>tools.some(name=>name.startsWith('accio_'))
export function NativeTask({tools}:{tools:string[]}){
 const {data:d}=useApp()
 const ad=tools.includes('accio_ad_monitor')
 const [source,pick]=useState('ledger'),[date,when]=useState(ad?d.month:d.today.startsWith(d.month)?d.today:d.month+'-01')
 const [store,choose]=useState(''),[result,save]=useState<Produced>(),[busy,wait]=useState(false),[error,fail]=useState('')
 const crm=useRef<HTMLInputElement>(null),chats=useRef<HTMLInputElement>(null)
 const files=!ad&&source==='files'
 const stores=ad?d.ad_stores||[]:d.work.stores.filter(x=>x.native!==false).map(x=>x.store)
 const reset=()=>{save(undefined);fail('')}
 async function submit(e:FormEvent){
   e.preventDefault()
   if(busy)return
   reset();wait(true)
   try{
    const tool=ad?'accio_ad_monitor':files?'accio_inquiry_files':'accio_inquiry_check'
    const args:Record<string,string>={}
    if(files){
     const list=crm.current?.files?.[0],events=chats.current?.files?.[0]
     if(!list||!events)throw new Error('请选择客户清单和询盘记录')
     if(list.size>5242880||events.size>5242880)throw new Error('单个导出文件不能超过 5 MB')
     args.file_id=(await uploadFile(list)).file_id
     args.inquiry_file_id=(await uploadFile(events)).file_id
    }else if(store)args.store=store
    args[ad?'month':'date']=date
    save(await api<Produced>('work/tool',{tool,args}))
   }catch(e){fail(asMsg(e))}finally{wait(false)}
 }
 return <form onSubmit={submit} className="jr-native">
  {!ad&&tools.includes('accio_inquiry_files')&&<Tabs small value={source} on={v=>{if(!busy){pick(v);reset()}}} items={[['ledger','运营询盘'],['files','核对两份导出']]}/>}
  <p>{ad?'按投放工具汇总广告台账，计算点击成本、询盘转化率和询盘成本。':files?'使用同一店铺的两份 JSON 导出。延迟入库和未建档客户会单列，供你核对。':'按首条询盘核对 1688 客户，重复咨询单列。台账保持原样。'}</p>
  <div className="jr-fields">
   <Field label={ad?'投放月份':'询盘日期'} required wide={files}><Input type={ad?'month':'date'} value={date} required disabled={busy} on={v=>{when(v);reset()}}/></Field>
   {!files&&<Field label="店铺"><Select value={store} items={stores} on={v=>{choose(v);reset()}} placeholder={ad?'全部可见店铺':'全部 1688 询盘'} disabled={busy}/></Field>}
   {files&&<>
     <Field label="CRM 客户清单" required><input className="control" type="file" required accept=".json" disabled={busy} ref={crm} onChange={reset}/></Field>
     <Field label="当日询盘记录" required><input className="control" type="file" required accept=".json" disabled={busy} ref={chats} onChange={reset}/></Field>
   </>}
  </div>
  <FormError value={error}/>
  {result?<div aria-live="polite"><Notice kind="ok">{result.summary}</Notice><FileCard item={result}/></div>:
    <div className="jr-native-footer">
      <span>{busy?'正在云端核对数据…':files?'源文件和结果仅存入你的文件区':'结果会保存到「我的文件」'}</span>
      <Btn type="submit" variant="primary" busy={busy}><FileSpreadsheet size={16}/>{ad?'生成监测表':'生成核对表'}</Btn>
    </div>}
 </form>
}