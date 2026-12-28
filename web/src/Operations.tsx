import {useState,useRef,useEffect,type FormEvent,type ReactNode} from 'react'
import {BarChart3,Check,Coins,MousePointerClick,Plus,Target,TrendingUp,Users,Wallet,X} from 'lucide-react'
import {api,asMsg,cash,inputMoney,toCents,useApp,type AnyRow} from './domain'
import {Btn,Empty,Field,FormError,IconBtn,Input,Metric,Money,Notice,PageTitle,Protected,Select,Table,Tabs,type Column} from './ui'
import {Chart} from './WorkChart'

const percent=(v?:number|null)=>v==null?'—':(v*100).toLocaleString('zh-CN',{maximumFractionDigits:2})+'%'
const amount=(v?:number|null)=>v==null?'—':'¥'+cash(v)
const multiple=(v?:number|null)=>v==null?'—':v.toLocaleString('zh-CN',{maximumFractionDigits:3})+' 倍'
const prices=['spend','budget','platform_fee','ad_discount','platform_discount','unit_goal']
const counts=['clicks','leads','phone_leads','wangwang_leads','target']
const labels:Record<string,string>={spend:'消耗（元）',budget:'广告预算（元）',platform_fee:'平台基础费（元）',ad_discount:'广告减免（元）',platform_discount:'平台减免（元）',unit_goal:'计划询盘成本（元）',
 clicks:'点击次数',leads:'广告询盘量',target:'目标询盘量',phone_leads:'电话分配信息量',wangwang_leads:'旺旺询盘量'}
function cols(spec:string):Column<AnyRow>[]{
 return spec.split(' ').filter(Boolean).map(entry=>{
  const [col,title]=entry.split(':')
  const type=col[0],key=col.replace(/^[#¥%*]/,'')
  return {title,priority:({label:1,store:2,tool:3,spend:4,leads:5,lead_cost:6,sales:7,effective:8,net_cost:9,roi:10,base_month:2} as Record<string,number>)[key],amount:key!==col,sort:r=>r[key],render:r=>r[key]==null?'—':type==='¥'?amount(r[key]):type==='%'?percent(r[key]):type==='*'?multiple(r[key]):r[key]}
 })
}
export function WorkDialog({title,close,children}:{title:string;close:()=>void;children:ReactNode}){
 const dlg=useRef<HTMLDialogElement>(null)
 useEffect(()=>{const current=dlg.current;current?.showModal();return()=>current?.close()},[])
 return <dialog ref={dlg} className="jr-dialog" aria-label={title} onCancel={e=>{e.preventDefault();close()}}>
  <div className="jr-dialog-header"><h2>{title}</h2><IconBtn label="关闭弹窗" onClick={close}><X size={18}/></IconBtn></div>
  {children}
 </dialog>
}
function AdForm({record,close}:{record:AnyRow;close:()=>void}){
 const {data:d,submit,guard}=useApp()
 const ad=record.kind==='ad'
 const day=d.today.startsWith(d.month)?d.today:d.month+'-01'
 const [v,set]=useState<AnyRow>(()=>{
  const o:AnyRow={kind:record.kind,store:record.store||'',note:record.note||'',...(record.id?{id:record.id,version:record.version}:{}),
   ...(ad?{start:record.start||day,end:record.end||day,tool:record.tool||''}:{month:d.month})}
  for(const k of ad?['spend','clicks','leads']:['target','budget','platform_fee','unit_goal','ad_discount','platform_discount','phone_leads','wangwang_leads']){
   o[k]=prices.includes(k)?inputMoney(record[k]):String(record[k]??'')
  }
  return o
 })
 const [busy,setBusy]=useState(false),[err,fail]=useState(''),[removing,confirm]=useState(false)
 const initial=useRef(v)
 const unsaved=JSON.stringify(initial.current)!==JSON.stringify(v)
 const cancel=()=>{if(!busy)guard(close)}
 const patch=(k:string,x:string)=>set(old=>({...old,[k]:x}))
 async function save(e:FormEvent){
  e.preventDefault()
  if(busy)return
  setBusy(true);fail('')
  try{
   const data={...v}
   for(const k of counts)if(k in data)data[k]=data[k]===''?null:Number(data[k])
   await submit(removing?'ad_void':'ad_save',removing?{id:v.id,version:v.version}:data)
   close()
  }catch(e){fail(asMsg(e))}finally{setBusy(false)}
 }
 const fields=(keys:string[])=>keys.map(k=><Field key={k} label={labels[k]} required={ad}>
   {prices.includes(k)?<Money value={v[k]} on={t=>patch(k,t)} required={ad} placeholder={ad?'0.00':'未填'}/>:<Input required={ad} type="number" min={0} step={1} value={v[k]} placeholder={ad?'0':'未填'} on={t=>patch(k,t)}/>}
 </Field>)
 return <WorkDialog title={(record.id?'修改':'新增')+(ad?'投放记录':'月度计划')} close={cancel}>
  <form onSubmit={save} data-unsaved={unsaved} inert={busy}>
   <div className="jr-fields">
    <Field label="店铺 / 来源" required><Select value={v.store} on={x=>patch('store',x)} required items={d.ad_stores||[]} placeholder="选择店铺"/></Field>
    {ad?<><Field label="投放工具" required><Input list="jr-ad-tools" value={v.tool} required maxLength={60} placeholder="选择或输入名称" on={x=>patch('tool',x)}/>
      <datalist id="jr-ad-tools">{d.ad_tools?.map(k=><option value={k} key={k}/>)}</datalist></Field>
     <Field label="开始日期" required><Input type="date" value={v.start} required on={x=>set({...v,start:x,end:v.start===v.end||v.end<x?x:v.end})}/></Field>
     <Field label="结束日期" required><Input type="date" min={v.start} value={v.end} required on={x=>patch('end',x)}/></Field>
     {fields(['spend','clicks','leads'])}
     <div className="jr-estimate"><span>单条询盘成本</span><strong>{Number(v.leads)>0&&v.spend?amount(Math.round(toCents(v.spend)/Number(v.leads))):'—'}</strong></div>
    </>:<><Field label="计划月份" required><Input type="month" value={v.month} required on={x=>patch('month',x)}/></Field>
     {fields(['target','budget','unit_goal','platform_fee','ad_discount','platform_discount','phone_leads','wangwang_leads'])}
    </>}
    <Field label="备注" wide><Input value={v.note} maxLength={240} on={x=>patch('note',x)} placeholder="选填"/></Field>
   </div>
   {!ad&&<Notice>电话分配、旺旺询盘用于核对平台总量。没有基础费请填 0，留空时不计算 ROI。</Notice>}
   {removing&&<Notice kind="warn">确认作废这条记录？作废后会从报表移除，操作记录保留。</Notice>}
   <FormError value={err}/>
   <div className="jr-form-buttons">
    {record.id&&<Btn type="button" variant="ghost" className={removing?'':'jr-danger'} disabled={busy} onClick={()=>confirm(!removing)}>{removing?'取消作废':'作废'}</Btn>}
    <Btn type="button" disabled={busy} onClick={cancel}>取消</Btn>
    <Btn type="submit" variant={removing?'danger':'primary'} busy={busy}>{removing?'确认作废':'保存'}</Btn>
   </div>
  </form>
 </WorkDialog>
}
const delivery='¥spend:消耗 #clicks:点击次数 ¥cpc:点击成本 #leads:广告询盘量 %ctr:询盘转化率 ¥lead_cost:询盘成本'
export function AdMonitor(){
 const {data,can}=useApp()
 const d=data.ad_monitor!
 const [requested,set]=useState('rows'),[form,open]=useState<AnyRow>()
 const tab=requested==='breakdown'&&!d.has_archive?'rows':requested
 const [importing,importSheet]=useState(false)
 const edit=can('edit_ads')
 const v=d.totals
 const rows=({rows:d.rows,stages:d.stages,tools:d.tools,plans:d.plans,stores:d.stores,breakdown:d.breakdown} as Record<string,AnyRow[]>)[tab]
 const hasLedger=d.rows.length>0
 const common=tab==='rows'||tab==='stages'
 const columns:Column<AnyRow>[]=common?[{title:'投放期间',render:r=>r.start===r.end?r.start:r.start+' 至 '+r.end,sort:r=>r.start},
 ...cols('store:投放来源 '+(tab==='rows'?'tool:投放工具 ':'')+delivery+(tab==='rows'?' note:备注':''))]:
 tab==='plans'?cols('store:店铺 #target:目标询盘量 ¥budget:广告预算 ¥unit_goal:计划成本 ¥platform_fee:平台基础费 ¥ad_discount:广告减免 ¥platform_discount:平台减免 #phone_leads:电话分配 #wangwang_leads:旺旺询盘 note:备注'):
 tab==='breakdown'?cols('store:店铺 source:投放来源 '+delivery):tab==='tools'?cols('tool:投放工具 '+delivery):cols('store:店铺 '+delivery+' #target:目标询盘 %completion:完成率 ¥budget:广告预算 %variance:预算偏差率 ¥unit_goal:计划成本 ¥cost_gap:成本偏差')
 const editable=edit&&['rows','plans'].includes(tab)
 if(editable)columns.push({title:'操作',render:r=>r.store==='1688君如联营'?<span className="muted">历史记录</span>:<Btn className="sm" variant="link" onClick={e=>{e.stopPropagation();open(r)}}>修改</Btn>})
 return <>
  <PageTitle title="广告监测表" period>
   {edit&&<><Btn onClick={()=>importSheet(true)}>导入 Excel</Btn><Btn onClick={()=>open({kind:'plan'})}>月度计划</Btn><Btn variant="primary" onClick={()=>open({kind:'ad'})}><Plus size={16}/>登记投放</Btn></>}
  </PageTitle>
  <div className="metrics">
   <Metric title="广告消耗" value={hasLedger?v.spend:null} note={hasLedger?'月度预算':'台账状态'} stat={hasLedger?amount(v.budget):'未登记'} icon={<Wallet size={16}/>} onClick={()=>set('plans')}/>
   <Metric title="广告询盘" value={hasLedger?v.leads:null} money={false} theme="blue" note={hasLedger?'目标完成率':'数据来源'} stat={hasLedger?percent(v.completion):'请查1688实时数据'} icon={<Target size={16}/>} onClick={()=>set('stores')}/>
   <Metric title="询盘成本" value={hasLedger?v.lead_cost:null} theme="amber" note={hasLedger?'询盘转化率':'当前页面'} stat={hasLedger?percent(v.ctr):'仅显示登记台账'} icon={<MousePointerClick size={16}/>} onClick={()=>set('tools')}/>
  </div>
  <section className="card">
   <div className="tabbar"><Tabs value={tab} on={set} items={[['rows','投放明细'],['stages','阶段汇总'],['tools','工具对比'],['stores','店铺进度'],...(d.has_archive?[['breakdown','历史来源'] as [string,string]]:[]),['plans','费用计划']]}/><Protected/></div>
   {tab==='tools'&&rows.length>0&&<Chart chart={{title:'广告消耗对比',x:'工具',y:'消耗金额',kind:'bar',format:'¥',points:rows.map(x=>({label:x.tool,value:x.spend/100}))}}/>}
   {tab==='breakdown'&&<p className="jr-footnote">联营已停用。本月历史消耗已计入君如全店。</p>}
   <Table rows={rows} rowKey={x=>x.id||[x.store,x.source,x.tool,x.start,x.end].join('/')} id={'ads-'+tab} columns={columns} onRow={editable?x=>{if(x.store!=='1688君如联营')open(x)}:undefined}
     empty={tab==='plans'?<Empty title="本月还没有费用计划" help={edit?'按店铺和投放工具登记，系统会计算各阶段的询盘成本。':'切换月份查看其他记录。'}/>:<Empty title="本月尚未登记投放台账" help="这里展示的是内部登记台账，空表不代表店铺没有广告投放。需要真实平台数据时，请通过 1688 智能体查询授权店铺。" action={<Btn variant="link" onClick={()=>{window.location.hash='agent1688'}}>查询1688实时投放数据</Btn>}/>}/>
  </section>
  <p className="jr-footnote">投放工具报告的询盘量单独统计。实际成本低于计划时，成本偏差为正。</p>
  {importing&&<AdUpload close={()=>importSheet(false)}/>}
  {form&&<AdForm record={form} close={()=>open(undefined)}/>}
 </>
}

const views:Record<string,string>={stores:'店铺',breakdown:'投放来源',sellers:'销售',weeks:'周次',trend:'月份',comparisons:'对比'}
function OnlineGaps(){
 const {data,can,show}=useApp()
 const [form,open]=useState<AnyRow>()
 const list=data.online?.gaps||[]
 if(!list.length)return null
 const editing=can('edit_ads')
 const stores=[...new Set(list.map(row=>row.store))]
 return <>
  <details className="jr-gaps">
   <summary><span><b>有 {list.length} 项数据待补充</b><small>{stores.length} 个店铺或渠道 · 费用不全时不估算</small></span><span className="jr-gaps-toggle"><span>查看清单</span><span>收起清单</span></span></summary>
   <div>{stores.map(store=>{
     const gaps=list.filter(x=>x.store===store)
     const missing=gaps.some(x=>x.code==='no_rate'),source=gaps.some(x=>x.code==='source')
     const plan=data.ad_monitor?.plans.find(p=>p.store===store)
     const order=(checkRate:boolean)=>data.contract_orders.find(o=>o.deal&&(o.deal.extra.store||o.channel)===store
       &&(!checkRate||o.deal.extra.rate==null)&&(o.signed_on.startsWith(data.month)||o.changes.some(x=>x.effective_on.startsWith(data.month))))
     const target=missing?order(true):source?order(false):undefined
     const lead=source?data.inquiries.find(i=>i.date.startsWith(data.month)&&i.platform===store&&!i.store):undefined
     const expense=editing&&data.ad_stores?.includes(store)
     const hint=source?'已有店铺明细，请先核对归属，避免重复记费。':gaps.some(x=>x.code==='no_spend')?'本月未投放可登记 0 元。':''
     return <div key={store} className="jr-gap-item">
      <div><b>{store}</b><span>{gaps.map(x=>x.issue).join('、')}</span>
       {hint&&<small>{hint}</small>}
      </div>
      <div className="jr-gap-actions">
       {lead&&<Btn variant="link" className="sm" onClick={()=>show('inquiry',lead.id)}>核对询盘</Btn>}
       {expense&&gaps.some(x=>x.code==='no_spend')&&<Btn variant="link" className="sm" onClick={()=>open({kind:'ad',store})}>补投放</Btn>}
       {expense&&gaps.some(x=>['no_plan','no_fee','discount'].includes(x.code))&&<Btn variant="link" className="sm" onClick={()=>open(plan||{kind:'plan',store})}>{plan?'核对费用':'补计划'}</Btn>}
       {target&&<Btn variant="link" className="sm" onClick={()=>show('deal',target.id)}>{missing&&can('edit_contracts')?'补利润率':'查看合同'}</Btn>}
      </div>
     </div>
   })}</div>
  </details>
  {form&&<AdForm record={form} close={()=>open(undefined)}/>}
 </>
}
export function OnlineAnalysis(){
 const {data,can,submit,notice,guard}=useApp()
 const d=data.online!
 const [requested,set]=useState('stores')
 const tab=requested==='breakdown'&&!d.has_archive?'stores':requested
 const [key,choose]=useState('')
 const [note,edit]=useState<{value:string;version:number;month:string}>()
 const stats=d.totals,s=d.sources
 const groups=d[tab as keyof typeof d] as AnyRow[]
 const labels:Record<string,string>={}
 const col=(k:string,name:string,format='')=>{labels[k]=name;return format+k+':'+name}
 const fields:string[]=[]
 const byStore=tab!=='sellers'&&tab!=='weeks'&&tab!=='breakdown'
 if(s.inquiries)fields.push(col('effective','有效询盘','#'),col('inquiries','总询盘','#'),col('duplicates','重复','#'),col('invalid','无效','#'),col('phone_rate','留电率','%'))
 if(s.contracts)fields.push(col('orders','成交单数','#'),col('first','首购','#'),col('repeat','复购','#'),col('sales','成交金额','¥'),col('new_sales','首购金额','¥'),col('profit','预估毛利','¥'))
 if(s.inquiries&&s.contracts)fields.push(col('converted','同月成交人数','#'),col('customer_rate','同月询盘转化率','%'),col('conversion','首购单数/有效询盘','%'),col('order_rate','总单数/有效询盘','%'))
 if(s.ads&&tab==='breakdown'){
  fields.push(col('spend','广告费','¥'))
  if(s.inquiries)fields.push(col('effective_cost','有效询盘成本','¥'))
 }
 if(s.ads&&byStore)fields.push(col('target','目标询盘','#'),col('platform_count','平台信息量','#'),col('progress','完成率','%'),col('spend','广告费','¥'),col('budget_gap','预算偏差率','%'),col('platform_fee','平台基础费','¥'),col('net_cost','减免后总费用','¥'),col('ad_cost','平台广告询盘成本','¥'),col('full_cost','含平台费成本','¥'))
 if(s.contracts&&s.ads&&byStore)fields.push(col('new_roi','首购ROI','*'),col('roi','总ROI','*'),col('store_roi','减免前平台ROI','*'))
 const metric=labels[key]?key:s.contracts?'sales':s.inquiries?'effective':'spend'
 const fmt=tab==='comparisons'?'%':fields.find(f=>f.slice(1).startsWith(metric+':'))?.[0]||'#'
 const points=groups.filter(g=>g.has_data!==false&&g[metric]!=null).map(g=>({label:g.label,value:g[metric]/(fmt==='¥'?100:1)}))
 const columns=cols((tab==='breakdown'?'store:店铺 ':'')+'label:'+views[tab]+(tab==='comparisons'?' base_month:基期':'')+' '+fields.map(k=>tab==='comparisons'?'%'+k.slice(1):k).join(' '))
 const presets=[
   ['主要指标',['effective','orders','sales','spend','profit','customer_rate','net_cost','roi']],
   ['询盘',['effective','inquiries','duplicates','invalid','phone_rate','target','platform_count','progress']],
   ['成交',['orders','sales','new_sales','first','repeat','profit','converted','customer_rate','conversion','order_rate']],
   ['费用',['spend','budget_gap','platform_fee','net_cost','ad_cost','full_cost','effective_cost']],
   ['回报',['sales','roi','new_roi','store_roi','profit','net_cost']]
 ] as [string,string[]][]
 const available=presets.filter(([_,keys])=>keys.some(k=>labels[k]))
 const [selectedPreset,preset]=useState('')
 const focused=available.find(([name])=>name===selectedPreset)??available[0]
 columns.forEach((c,i)=>{
  const field=Object.keys(labels).find(k=>labels[k]===c.title)
  if(!field){c.priority=i;return}
  const rank=focused?.[1].indexOf(field)??-1
  c.priority=field===metric&&!selectedPreset?2:rank<0?50+i:3+rank
 })
 const current=data.notes.online
 async function save(){
  if(!note)return
  try{await submit('table_note',{table:'online',month:note.month,version:note.version,text:note.value});edit(undefined)}
  catch(e){notice(asMsg(e),true)}
 }
 return <>
  <PageTitle title="营销二部线上数据分析表" period>
   {can('edit_online')&&<Btn onClick={()=>edit({value:current?.text||'',version:current?.version||0,month:data.month})}>月度复盘</Btn>}
  </PageTitle>
  <div className="metrics">
   {s.inquiries&&<Metric title="有效询盘" value={stats.effective} money={false} note={s.contracts?'同月成交 '+stats.converted+' 人':'留电率'} stat={percent(s.contracts?stats.customer_rate:stats.phone_rate)} icon={<Users size={17}/>} onClick={()=>{set('stores');choose(s.contracts?'customer_rate':'effective')}}/>}
   {s.contracts&&<Metric theme="blue" title="线上成交额" value={stats.sales} note="首购成交" stat={amount(stats.new_sales)} icon={<TrendingUp size={17}/>} onClick={()=>{set('trend');choose('sales')}}/>}
   {s.ads&&<Metric theme="amber" title="减免后总投入" value={stats.net_cost} note={s.contracts?'毛利 ROI':'广告消耗'} stat={s.contracts?multiple(stats.roi):amount(stats.spend)} icon={<Coins size={17}/>} onClick={()=>{set('stores');choose('spend')}}/>}
  </div>
  <OnlineGaps/>
  {current?.text&&<div className="jr-recap">{current.text}</div>}
  <section className="card">
   <div className="tabbar"><Tabs value={tab} on={set} items={[['stores','店铺分析'],...(d.has_archive?[['breakdown','历史来源'] as [string,string]]:[]),['sellers','销售转化'],['weeks','周转化'],['trend','月度趋势'],['comparisons','同比与环比']]}/>
    {fields.length>0&&<Select aria-label="图表指标" value={metric} on={choose} items={Object.entries(labels)}/>}</div>
   {tab==='breakdown'&&<p className="jr-footnote">联营已停用。本月历史成交和费用已计入君如全店，平台基础费仅计一次。</p>}
   {points.length>0&&<Chart chart={{title:views[tab]+' · '+labels[metric],kind:tab==='trend'||tab==='weeks'?'line':'bar',x:views[tab],y:labels[metric],format:fmt,points}}/>}
   {available.length>1&&<div className="metric-groups" role="group" aria-label="优先显示的指标">
    {available.map(([name])=><button type="button" key={name} aria-pressed={focused?.[0]===name} onClick={()=>preset(name)}>{name}</button>)}
    <small>展开行可查看全部指标</small>
   </div>}
   <Table key={tab} rows={groups.map(g=>g.has_data===false?{label:g.label}:g)} columns={columns} rowKey={g=>g.label} id={'online-'+tab} empty={<Empty title="本月没有可见记录" help="切换月份，或检查询盘、已审合同和广告的查看权限。"/>}/>
  </section>
  <p className="jr-footnote">按签约月统计线上成交，调整计入生效月。总 ROI = 预估毛利（含复购）÷ 减免后总费用。缺少数据时显示「—」。</p>
  {s.contracts&&s.inquiries&&<p className="jr-footnote">同月询盘转化率按有效首询去重，同一人当月多次签约只算 1 人。首购和复购单数按签约月份统计。</p>}
  {data.identity.role==='ops'&&<p className="jr-footnote">询盘与投放只统计你登记的记录，成交按可见的已审合同统计。</p>}
  {tab==='sellers'&&<Notice>店铺费用尚未分摊到销售个人，本页保留成交与转化数据。</Notice>}
  {note&&<WorkDialog title={note.month+' 月度复盘'} close={()=>guard(()=>edit(undefined))}>
    <textarea className="control jr-textarea" data-unsaved={note.value!==(current?.text||'')} value={note.value} maxLength={400} onChange={e=>edit({...note,value:e.target.value})} placeholder="本月变化、原因和下月安排" aria-label="复盘内容"/>
    <div className="jr-form-buttons"><Btn onClick={()=>guard(()=>edit(undefined))}>取消</Btn><Btn variant="primary" onClick={save}><Check size={16}/>保存</Btn></div>
  </WorkDialog>}
 </>
}

type AdPreview={sheet:string;sheets:string[];rows:{row:number;record:AnyRow}[];warnings:{row:number;reason:string}[];skipped:number}
function AdUpload({close}:{close:()=>void}){
 const {data:d,submit}=useApp()
 const [store,set]=useState(''),[file,choose]=useState<File>()
 const [busy,wait]=useState(false),[result,preview]=useState<AdPreview>(),[err,fail]=useState('')
 const [selected,select]=useState<number[]>([])
 const chosen=result?.rows.filter(x=>selected.includes(x.row))||[]
 async function read(sheet=''){
  if(!file||!store||busy)return
  wait(true);fail('')
  try{
   const f=new FormData();f.set('file',file)
   const data=await api<AdPreview>('work/ad-preview?'+new URLSearchParams({store,month:d.month,sheet}),f)
   preview(data);select(data.rows.map(r=>r.row))
  }catch(e){fail(asMsg(e))}finally{wait(false)}
 }
 async function save(){
  if(!result||!chosen.length||busy)return
  wait(true);fail('')
  try{await submit('ad_batch',{confirmed:true,month:d.month,rows:chosen.map(x=>x.record)});close()}
  catch(e){fail(asMsg(e))}finally{wait(false)}
 }
 return <WorkDialog close={()=>{if(!busy)close()}} title={'导入投放明细 · '+d.month}>
   <div className="jr-fields">
    <Field label="店铺 / 来源"><Select items={d.ad_stores||[]} disabled={busy} value={store} placeholder="选择店铺" on={x=>{set(x);preview(undefined)}}/></Field>
    <Field label="广告监测表"><input className="control" disabled={busy} type="file" accept=".xlsx" onChange={e=>{choose(e.target.files?.[0]);preview(undefined)}}/></Field>
    {!!result&&result.sheets.length>1&&<Field label="在用工作表" wide><Select value={result.sheet} disabled={busy} on={s=>{if(s)void read(s)}} items={result.sheets} placeholder="请选择工作表"/></Field>}
   </div>
   <p className="jr-footnote">按日期、工具、消耗、点击次数、询盘量读取。合计行、隐藏页和名称以「停」结尾的表会跳过。</p>
   {!!result?.sheet&&<>
    <Notice kind={result.warnings.length?'warn':'ok'}>可导入 {result.rows.length} 条 · 需核对 {result.warnings.length} 条 · 已选消耗 {amount(chosen.reduce((n,x)=>n+toCents(x.record.spend),0))}</Notice>
    {result.warnings.length>0&&<details className="jr-warnings"><summary>查看未导入原因</summary>{result.warnings.map(x=><p key={x.row}>第 {x.row} 行 · {x.reason}</p>)}</details>}
    <div className="jr-checkrows">{result.rows.map(({record:r,row})=><label key={row}>
     <input type="checkbox" checked={selected.includes(row)} onChange={e=>select(e.target.checked?[...selected,row]:selected.filter(y=>y!==row))}/>
     <span>{r.start.slice(5)} 至 {r.end.slice(5)} · {r.store} · {r.tool}</span><span>¥{r.spend}</span><small>{r.clicks} 点击 · {r.leads} 询盘</small>
    </label>)}</div>
   </>}
   <FormError value={err}/>
   <div className="jr-form-buttons"><Btn onClick={close} disabled={busy}>取消</Btn>
   {result?.sheet?<Btn variant="primary" busy={busy} disabled={!chosen.length} onClick={save}>确认导入 {chosen.length} 条</Btn>:
   <Btn variant="primary" busy={busy} disabled={!file||!store} onClick={()=>void read()}>预览明细</Btn>}</div>
  </WorkDialog>
}
