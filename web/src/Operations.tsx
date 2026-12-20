import {useState,useRef,useEffect,type FormEvent,type ReactNode} from 'react'
import {BarChart3,Check,Coins,MousePointerClick,Plus,Target,TrendingUp,Users,Wallet,X} from 'lucide-react'
import {asMsg,cash,inputMoney,toCents,useApp,type AnyRow} from './domain'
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
  return {title,amount:key!==col,sort:r=>r[key],render:r=>r[key]==null?'—':type==='¥'?amount(r[key]):type==='%'?percent(r[key]):type==='*'?multiple(r[key]):r[key]}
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
 const {data:d,submit}=useApp()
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
 return <WorkDialog title={(record.id?'修改':'新增')+(ad?'投放记录':'月度计划')} close={()=>{if(!busy)close()}}>
  <form onSubmit={save}>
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
    <Btn type="button" disabled={busy} onClick={close}>取消</Btn>
    <Btn type="submit" variant={removing?'danger':'primary'} busy={busy}>{removing?'确认作废':'保存'}</Btn>
   </div>
  </form>
 </WorkDialog>
}
const delivery='¥spend:消耗 #clicks:点击次数 ¥cpc:点击成本 #leads:广告询盘量 %ctr:询盘转化率 ¥lead_cost:询盘成本'
export function AdMonitor(){
 const {data,can}=useApp()
 const d=data.ad_monitor!
 const [tab,set]=useState('rows'),[form,open]=useState<AnyRow>()
 const edit=can('edit_ads')
 const v=d.totals
 const rows=({rows:d.rows,stages:d.stages,tools:d.tools,plans:d.plans,stores:d.stores} as Record<string,AnyRow[]>)[tab]
 const common=tab==='rows'||tab==='stages'
 const columns:Column<AnyRow>[]=common?[{title:'投放期间',render:r=>r.start===r.end?r.start:r.start+' 至 '+r.end,sort:r=>r.start},
 ...cols('store:店铺 '+(tab==='rows'?'tool:投放工具 ':'')+delivery+(tab==='rows'?' note:备注':''))]:
 tab==='plans'?cols('store:店铺 #target:目标询盘量 ¥budget:广告预算 ¥unit_goal:计划成本 ¥platform_fee:平台基础费 ¥ad_discount:广告减免 ¥platform_discount:平台减免 #phone_leads:电话分配 #wangwang_leads:旺旺询盘 note:备注'):
 tab==='tools'?cols('tool:投放工具 '+delivery):cols('store:店铺 '+delivery+' #target:目标询盘 %completion:完成率 ¥budget:广告预算 %variance:预算偏差率 ¥unit_goal:计划成本 ¥cost_gap:成本偏差')
 const editable=edit&&['rows','plans'].includes(tab)
 if(editable)columns.push({title:'操作',render:r=><Btn className="sm" variant="link" onClick={e=>{e.stopPropagation();open(r)}}>修改</Btn>})
 return <>
  <PageTitle title="广告监测表" period>
   {edit&&<><Btn onClick={()=>open({kind:'plan'})}>月度计划</Btn><Btn variant="primary" onClick={()=>open({kind:'ad'})}><Plus size={16}/>登记投放</Btn></>}
  </PageTitle>
  <div className="metrics">
   <Metric title="广告消耗" value={v.spend} note="月度预算" stat={amount(v.budget)} icon={<Wallet size={16}/>} onClick={()=>set('plans')}/>
   <Metric title="广告询盘" value={v.leads} money={false} theme="blue" note="目标完成率" stat={percent(v.completion)} icon={<Target size={16}/>} onClick={()=>set('stores')}/>
   <Metric title="询盘成本" value={v.lead_cost} theme="amber" note="询盘转化率" stat={percent(v.ctr)} icon={<MousePointerClick size={16}/>} onClick={()=>set('tools')}/>
  </div>
  <section className="card">
   <div className="tabbar"><Tabs value={tab} on={set} items={[['rows','投放明细'],['stages','阶段汇总'],['tools','工具对比'],['stores','店铺进度'],['plans','费用计划']]}/><Protected/></div>
   {tab==='tools'&&rows.length>0&&<Chart chart={{title:'广告消耗对比',x:'工具',y:'消耗金额',kind:'bar',format:'¥',points:rows.map(x=>({label:x.tool,value:x.spend/100}))}}/>}
   <Table rows={rows} rowKey={x=>x.id||[x.store,x.tool,x.start,x.end].join('/')} id={'ads-'+tab} columns={columns} onRow={editable?x=>open(x):undefined}
     empty={<Empty title={tab==='plans'?'本月还没有费用计划':'本月还没有投放数据'} help={edit?'按店铺和投放工具登记，系统会计算各阶段的询盘成本。':'切换月份查看其他记录。'}/>}/>
  </section>
  <p className="jr-footnote">投放工具报告的询盘量单独统计。实际成本低于计划时，成本偏差为正。</p>
  {form&&<AdForm record={form} close={()=>open(undefined)}/>}
 </>
}

const views:Record<string,string>={stores:'店铺',sellers:'销售',weeks:'周次',trend:'月份',comparisons:'对比'}
export function OnlineAnalysis(){
 const {data,can,submit,notice}=useApp()
 const d=data.online!
 const [tab,set]=useState('stores')
 const [key,choose]=useState('')
 const [note,edit]=useState<{value:string;version:number;month:string}>()
 const stats=d.totals,s=d.sources
 const groups=d[tab as keyof typeof d] as AnyRow[]
 const labels:Record<string,string>={}
 const col=(k:string,name:string,format='')=>{labels[k]=name;return format+k+':'+name}
 const fields:string[]=[]
 const byStore=tab!=='sellers'&&tab!=='weeks'
 if(s.inquiries)fields.push(col('effective','有效询盘','#'),col('inquiries','总询盘','#'),col('duplicates','重复','#'),col('invalid','无效','#'),col('phone_rate','留电率','%'))
 if(s.contracts)fields.push(col('orders','成交单数','#'),col('first','首购','#'),col('repeat','复购','#'),col('sales','成交金额','¥'),col('new_sales','首购金额','¥'),col('profit','预估毛利','¥'))
 if(s.inquiries&&s.contracts)fields.push(col('conversion','首购单数/有效询盘','%'),col('order_rate','总单数/有效询盘','%'))
 if(s.ads&&byStore)fields.push(col('target','目标询盘','#'),col('platform_count','平台信息量','#'),col('progress','完成率','%'),col('spend','广告费','¥'),col('budget_gap','预算偏差率','%'),col('platform_fee','平台基础费','¥'),col('net_cost','减免后总费用','¥'),col('ad_cost','平台广告询盘成本','¥'),col('full_cost','含平台费成本','¥'))
 if(s.contracts&&s.ads&&byStore)fields.push(col('new_roi','首购ROI','*'),col('roi','总ROI','*'),col('store_roi','减免前平台ROI','*'))
 const metric=labels[key]?key:s.contracts?'sales':s.inquiries?'effective':'spend'
 const fmt=tab==='comparisons'?'%':fields.find(f=>f.slice(1).startsWith(metric+':'))?.[0]||'#'
 const points=groups.filter(g=>g.has_data!==false&&g[metric]!=null).map(g=>({label:g.label,value:g[metric]/(fmt==='¥'?100:1)}))
 const columns=cols('label:'+views[tab]+(tab==='comparisons'?' base_month:基期':'')+' '+fields.map(k=>tab==='comparisons'?'%'+k.slice(1):k).join(' '))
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
   {s.inquiries&&<Metric title="有效询盘" value={stats.effective} money={false} note="留电率" stat={percent(stats.phone_rate)} icon={<Users size={17}/>} onClick={()=>{set('stores');choose('effective')}}/>}
   {s.contracts&&<Metric theme="blue" title="线上成交额" value={stats.sales} note="首购成交" stat={amount(stats.new_sales)} icon={<TrendingUp size={17}/>} onClick={()=>{set('trend');choose('sales')}}/>}
   {s.ads&&<Metric theme="amber" title="减免后总投入" value={stats.net_cost} note={s.contracts?'毛利 ROI':'广告消耗'} stat={s.contracts?multiple(stats.roi):amount(stats.spend)} icon={<Coins size={17}/>} onClick={()=>{set('stores');choose('spend')}}/>}
  </div>
  {current?.text&&<div className="jr-recap">{current.text}</div>}
  <section className="card">
   <div className="tabbar"><Tabs value={tab} on={set} items={[['stores','店铺分析'],['sellers','销售转化'],['weeks','周转化'],['trend','月度趋势'],['comparisons','同比与环比']]}/>
    {fields.length>0&&<Select aria-label="图表指标" value={metric} on={choose} items={Object.entries(labels)}/>}</div>
   {points.length>0&&<Chart chart={{title:views[tab]+' · '+labels[metric],kind:tab==='trend'||tab==='weeks'?'line':'bar',x:views[tab],y:labels[metric],format:fmt,points}}/>}
   <Table rows={groups.map(g=>g.has_data===false?{label:g.label}:g)} columns={columns} rowKey={g=>g.label} id={'online-'+tab} empty={<Empty title="本月没有可见记录" help="切换月份，或检查询盘、已审合同和广告的查看权限。"/>}/>
  </section>
  <p className="jr-footnote">按合同签约月统计已审线上成交，调整按生效月计入。总 ROI = 含复购的预估毛利 ÷ 减免后总费用。缺少利润率、费用或可比基数时显示「—」。</p>
  {tab==='sellers'&&<Notice>店铺费用尚未分摊到销售个人，本页保留成交与转化数据。</Notice>}
  {note&&<WorkDialog title={note.month+' 月度复盘'} close={()=>edit(undefined)}>
    <textarea className="control jr-textarea" value={note.value} maxLength={400} onChange={e=>edit({...note,value:e.target.value})} placeholder="本月变化、原因和下月安排" aria-label="复盘内容"/>
    <div className="jr-form-buttons"><Btn onClick={()=>edit(undefined)}>取消</Btn><Btn variant="primary" onClick={save}><Check size={16}/>保存</Btn></div>
  </WorkDialog>}
 </>
}