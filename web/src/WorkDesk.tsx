import {useEffect,useRef,useState,type FormEvent} from 'react'
import {ArrowDownToLine,ChartColumn,ChevronRight,FilePlus2,FileSpreadsheet,FileText,Plus,Search,Store,Terminal,Trash2,Upload} from 'lucide-react'
import {api,asMsg,when,useApp,type AnyRow,type OutputFile,type ChartData,type WorkProduct} from './domain'
import {Btn,Empty,Field,Find,FormError,IconBtn,Input,Notice,PageTitle,Select,Spin,StateTag,Table,Tabs} from './ui'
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
  set(undefined);fail('')
  api<{columns:string[];formats:string[];total:number}>('work/columns',{dataset,month}).then(t=>{
   if(stale)return
   set(t);pickX(t.columns[0]||'');pickY(t.columns.find((c,i)=>t.formats[i]!=='s'&&i>0)||'')
  }).catch(e=>{if(!stale)fail(asMsg(e))})
  return()=>{stale=true}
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
  api<any>('work/files/'+item.id+'/preview?offset='+offset).then(d=>{if(!stale)set(d)}).catch(e=>{if(!stale)fail(asMsg(e))})
  return()=>{stale=true}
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
 async function list(){
  fail('')
  try{set((await api('work/files')).items)}catch(e){fail(asMsg(e))}finally{wait(false)}
 }
 useEffect(()=>{void list()},[d.revision])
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

const terms:Record<string,string>={today:'当日',prevDay:'前日',changes:'变化',topPlans:'前三计划',spend:'广告消耗',exposure:'展现',clicks:'点击量',visitors:'广告访客',inquiries:'广告询盘',cpc:'点击成本',ctr:'点击率',deals:'成交数',deal_amount:'平台成交额',roi:'平台ROI',visitor:'访客数',page_view:'浏览量',ad_impression:'广告展现',core_metrics:'经营指标',impression:'展现次数',click_cvr:'点击转化率',pay_cvr:'支付转化率',buyer_count:'支付买家',pay_amount:'支付金额',traffic:'流量',customer:'买家',industry_rank:'行业排名',industry_name:'行业名称',industry_total:'行业店铺总数',rank_percentile:'行业排名百分位',my_pay_amount:'本店支付额',benchmark:'行业标杆',trend:'趋势',year_on_year:'同比',week_on_week:'环比',vs_peer_avg:'较同行平均',vs_peer_good:'较同行优秀',value:'指标值',self:'本店',peer_avg:'同行平均',peer_good:'同行优秀',name:'名称',date:'日期'}
function compactReport(value:unknown,path:string[]=[]):{key:string;value:string|number}[]{
 if(value===null||path.length>10)return []
 if(typeof value!=='object')return [{key:path.join(' / '),value:typeof value==='number'?value:String(value)}]
 return Object.entries(value).flatMap(([k,v])=>compactReport(v,[...path,terms[k]||k]))
}
export function StoreDesk(){
 const {data,can,go}=useApp()
 const linked=data.work.stores.filter(s=>s.connected)
 const [section,change]=useState(linked.length?'client':'ak')
 const source=linked.length?section:'ak'
 return <>
  {linked.length>0&&<div className="jr-live-source card">
    <Tabs value={source} on={change} items={[[ 'client','Accio 实查'],['ak','1688 技能库']]}/>
    {can('admin')&&<Btn variant="link" onClick={()=>go('connections')}>管理平台连接 <ChevronRight size={15}/></Btn>}
  </div>}
  {source==='client'?<LiveStore stores={linked.map(i=>i.store)}/>:<KeyStore hasClient={!!linked.length}/>}
 </>
}
function LiveStore({stores}:{stores:string[]}){
 const {data,can}=useApp()
 const [selection,choose]=useState(stores[0]),[action,change]=useState('products')
 const store=stores.includes(selection)?selection:stores[0]
 const [date,setDate]=useState(new Date(Date.parse(data.today)-86400000).toISOString().slice(0,10))
 const [report,show]=useState<AnyRow>(),[busy,setBusy]=useState(''),[error,fail]=useState('')
 const daily=action!=='products'
 const value=report?.store===store?report:undefined
 const rows=value?compactReport(JSON.parse(value.report_json)):[]
 const reset=()=>{show(undefined);fail('')}
 const query=async()=>{
   reset();setBusy('read')
   try{show(await api('commerce/preview',{store,action,...(daily?{date}:{})}))}
   catch(e){fail(asMsg(e))}finally{setBusy('')}
 }
 const download=async()=>{
   if(!value)return
   setBusy('download');fail('')
   try{
    const res=await fetch('/api/commerce/export',{method:'POST',headers:{'X-Junru':'workspace','Content-Type':'application/json'},credentials:'same-origin',cache:'no-store',body:JSON.stringify(value)})
    if(!res.ok)throw new Error((await res.json()).error||'导出失败，请重新查询')
    const link=document.createElement('a')
    link.download=store+'_'+(daily?date:'商品概况')+'.xlsx'
    link.href=URL.createObjectURL(await res.blob())
    link.click();window.setTimeout(()=>URL.revokeObjectURL(link.href),30000)
   }catch(e){fail(asMsg(e))}finally{setBusy('')}
 }
 return <>
  <PageTitle title="1688 店铺" sub="平台实查"/>
  <section className="card jr-store-panel">
   <div className="tabbar"><h3>商家数据</h3><StateTag tone="green">Accio 已连接</StateTag></div>
   <div className="table-tools">
    <div className="actions">
     <Select aria-label="店铺" disabled={!!busy} value={store} items={stores} on={x=>{reset();choose(x)}}/>
     <Select aria-label="分析项目" disabled={!!busy} value={action} on={x=>{reset();change(x)}} items={[[ 'products','商品概况'],['daily_trade','交易日报'],['daily_traffic','流量日报'],['daily_users','买家日报']]}/>
     {daily&&<Input type="date" aria-label="统计日期" value={date} max={data.today} disabled={!!busy} on={x=>{reset();setDate(x)}}/>}
     <Btn variant="primary" onClick={()=>void query()} busy={busy==='read'} disabled={!!busy||daily&&!date}><Search size={15}/>查询店铺</Btn>
    </div>
    {value&&can('files')&&<Btn onClick={()=>void download()} busy={busy==='download'} disabled={!!busy}><FileSpreadsheet size={15}/>导出本次结果</Btn>}
   </div>
   {error?<FormError value={error}/>:busy==='read'?<div className="jr-fetch"><Spin/>正在核对商家身份并读取数据</div>:value?
    <><div className="jr-live-data">{rows.map(r=><div key={r.key}><small>{r.key}</small><b>{typeof r.value==='number'?r.value.toLocaleString('zh-CN',{maximumFractionDigits:6}):r.value}</b></div>)}</div>
     <p className="jr-footnote">{store} · {daily?date:'商品概况'} · {when(value.at)} 读取</p></>:
    <Empty title={store} help="点击「查询店铺」读取平台指标。查询结果与模拟台账分开。"/>}
  </section>
  <p className="jr-footnote">平台支付金额和合同签约额分别统计。商品概况按平台返回的统计周期展示。</p>
 </>
}

function KeyStore({hasClient}:{hasClient:boolean}){
 const {data:d,refresh,notice,can,go}=useApp()
 const owner=d.identity.role==='owner'
 const [store,choose]=useState(d.work.stores[0]?.store||''),[tab,pick]=useState('metrics'),[days,period]=useState('7'),[device,setDevice]=useState('ALL')
 const [group,section]=useState('经营分析'),[keyword,query]=useState(''),[date,onDate]=useState(d.today)
 const specs=d.work.store_actions
 const groups=[...new Set(specs.map(s=>s.group))]
 const current=specs.find(s=>s.id===tab)||specs[0]
 const daily=current.date,product=current.item,periodic=current.days.length>0
 const change=(id:string)=>{
  const next=specs.find(s=>s.id===id)
  if(!next||busy)return
  reset();pick(id);section(next.group);query('')
  if(next.days.length&&!next.days.includes(Number(days)))period(String(next.days[0]))
  if(id==='traffic_trend'&&date===d.today)onDate(new Date(Date.parse(d.today)-86400000).toISOString().slice(0,10))
 }
 const [editing,edit]=useState(false),[key,setKey]=useState(''),[busy,wait]=useState(false),[err,fail]=useState('')
 const [revoking,revoke]=useState(false),[response,set]=useState<AnyRow>(),[file,save]=useState<WorkProduct>()
 const row=d.work.stores.find(x=>x.store===store)
 const entries=response?compactReport(JSON.parse(response.report_json)):[]
 const ready=!!row?.updated
 const reset=()=>{set(undefined);fail('');save(undefined)}
 async function bind(e:FormEvent){
  e.preventDefault();wait(true);fail('')
  try{
   const res=await api('work/bind',{store,updated:row?.updated,...(revoking?{remove:true}:{ak:key.trim()})})
   setKey('');edit(false);await refresh();reset();notice(res.message)
  }catch(e){fail(asMsg(e))}finally{wait(false)}
 }
 async function read(){
  reset();wait(true)
  const opts={...(daily?{date}:{}),...(periodic?{days:Number(days)}:{}),...(current.device?{device}:{}),
    ...(product?{item:keyword.trim()}:{}),...(current.keyword&&keyword.trim()?{keyword:keyword.trim()}:{})}
  try{set(await toolCall('shop_1688_'+tab,{store,...opts}))}
  catch(e){fail(asMsg(e))}finally{wait(false)}
 }
 async function sheet(){
  wait(true)
  try{save(await toolCall('create_workbook',{title:store+' '+current.title+(periodic?' 近'+days+'天':'')+(daily?' '+date:''),
   columns:['指标','数值','设备','取数时间'],rows:entries.map(r=>[r.key,r.value,current.device?device:'—',response?.at||''])}))}
  catch(e){fail(asMsg(e))}finally{wait(false)}
 }
 return <>
  <PageTitle title="1688 店铺" sub="店铺实查">
   {!hasClient&&can('admin')&&<Btn variant="soft" onClick={()=>go('connections')}>连接 Accio</Btn>}
   {owner&&<Btn onClick={()=>{edit(true);revoke(false);fail('')}}><Store size={16}/>{ready?'管理授权':'绑定店铺'}</Btn>}
  </PageTitle>
  <section className="card jr-store-panel">
   <div className="tabbar"><Tabs value={group} on={x=>change(specs.find(s=>s.group===x)!.id)} items={groups.map(x=>[x,x])}/>
    <StateTag>{d.work.cloud==='offline'?'云端未连接':d.work.cloud==='server'?'云端执行':'Netcatty'}</StateTag></div>
   <div className="table-tools">
    <div className="actions">
     <Select aria-label="店铺" disabled={busy} value={store} on={s=>{reset();choose(s)}} items={d.work.stores.filter(x=>x.native!==false).map(i=>i.store)}/>
     <Select aria-label="分析项目" value={tab} disabled={busy} on={change} items={specs.filter(x=>x.group===group).map(s=>[s.id,s.title])}/>
     {daily&&<Input aria-label="查询日期" type="date" disabled={busy} value={date} max={d.today} on={x=>{reset();onDate(x)}}/>}
     {(product||current.keyword)&&<Input aria-label={product?'商品 ID':'关键词'} value={keyword} maxLength={product?23:50} placeholder={product?'输入商品 ID':current.required?'输入商品关键词':'关键词，选填'} disabled={busy} on={x=>{reset();query(x)}}/>}
     {periodic&&<Select aria-label="查询周期" disabled={busy} value={days} on={s=>{period(s);reset()}} items={current.days.map(x=>[String(x),'近 '+x+' 天'])}/>}
     {current.device&&<Select aria-label="设备" disabled={busy} value={device} on={s=>{setDevice(s);reset()}} items={[[ 'ALL','全部设备'],['PC','电脑端'],['WIRELESS','移动端']]}/>}
     <Btn variant="primary" disabled={!ready||busy||(daily&&!date)||(current.required&&!keyword.trim())||(product&&!/^[0-9]+$/.test(keyword.trim()))} onClick={read}><Search size={15}/>{busy?'处理中':'查询店铺'}</Btn>
    </div>
    {entries.length>0&&can('files')&&<Btn onClick={sheet} disabled={busy}>保存为 Excel</Btn>}
   </div>
   {tab==='crm_inquiries'&&<p className="jr-footnote">按最近咨询时间筛选，包含老客户。只返回客户数，不显示联系人。</p>}
   {!editing&&<FormError value={err}/>}
   {entries.length>0?<><div className="jr-footnote">店铺接口返回 · {when(response?.at)}</div>
    <Table rows={entries} rowKey={r=>r.key} columns={[{title:'指标',render:r=>r.key},{title:'店铺返回值',render:r=>r.value}]}/></>:
     <Empty title={ready?'查看'+current.title:store+' 尚未授权'} help={ready?'选择查询条件后，点击「查询店铺」。':owner?'可以连接 Accio，也可以使用店铺专用 AK 绑定。':'请工作区负责人绑定店铺。'}/>}
   {file&&<FileCard item={file}/>}
  </section>
  <p className="jr-footnote">仅查询经营数据。实查结果与模拟台账分开显示，不会自动调整投放或联系买家。</p>
  {editing&&<WorkDialog title={store+' · 1688 授权'} close={()=>{if(!busy){edit(false);setKey('');fail('')}}}>
   <form onSubmit={bind}>
    {revoking?<Notice kind="warn">确认解除本店授权？其他店铺不受影响。</Notice>:<>
     <Field label="1688 Skill Hub 店铺 AK" required wide><Input type="password" autoComplete="off" required value={key} on={setKey} placeholder="粘贴当前店铺的授权密钥"/></Field>
     <p className="jr-footnote">请在 <a target="_blank" rel="noreferrer" href="https://clawhub.1688.com/">1688 技能库</a> 登录对应账号后获取。保存后密钥不回显。</p></>}
    <FormError value={err}/>
    <div className="jr-form-buttons">{ready&&<Btn type="button" variant="ghost" onClick={()=>revoke(!revoking)}>{revoking?'返回':'解除授权'}</Btn>}
    <Btn type="submit" variant={revoking?'danger':'primary'} busy={busy}>{revoking?'确认解除':'保存授权'}</Btn></div>
   </form>
  </WorkDialog>}
 </>
}