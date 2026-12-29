import {useEffect,useState} from 'react'
import {Braces,LayoutList,RotateCcw} from 'lucide-react'
import {api,asMsg,type ChatStep,useApp} from './domain'
import './tool-inspection.css'

type Data=Record<string,unknown>
type Snapshot={parameters:Data;result:Data|null;raw_parameters?:Data;raw_result?:Data|null;status:ChatStep['status'];error?:string}
type Report=Data&{columns:string[];rows:unknown[][];formats?:string[];offset?:number;total?:number;
 summary?:{label:string;value:unknown;format:string}[];note?:string;window?:string;store?:string;action?:string}

const names:Record<string,string>={
 tasks:'任务',command:'命令',paths:'文件',path:'项目路径',op:'操作',steps:'步骤',exit_code:'退出码',passed:'执行通过',version:'版本',duration_ms:'耗时（毫秒）',cpu_ms:'CPU 时间（毫秒）',memory_kb:'峰值内存（KB）',
 sheet:'工作表序号',search:'搜索',count:'行数',source:'数据来源',queries:'批量取数',params:'筛选条件',tables:'工作表',merchant_ids:'补商家ID',export:'导出文件',reads:'新增查询',
 reused:'复用数据',script:'运行脚本',exported:'已导出',incomplete:'来源不全',gaps:'缺失范围',
 store:'店铺',stores:'店铺',date:'日期',month:'月份',start:'开始日期',end:'结束日期',view:'查询内容',buyer_id:'旺旺账号',
 days:'近几天',offset:'起始偏移',limit:'每页上限',page:'页码',device:'设备',keyword:'关键词',campaign_id:'计划 ID',solution_id:'方案 ID',
 item:'商品 ID',plan:'计划',solution:'方案',strategy:'策略',tag:'标签',channel:'渠道',category:'类别',audience:'人群',
 label:'名称',min_spend:'最低消耗',sort:'排序',dimension:'维度',product:'商品',group_by:'分组依据',by_person:'按人汇总',
 assigned:'已分配',bucket:'区间',converted:'已转化',date_basis:'日期依据',entry_scope:'录单范围',online:'线上',payment_status:'收款状态',
 review:'审核',stage:'阶段',status:'状态',team:'分组',kind:'类型',query:'搜索内容',customer:'客户',seller:'销售',external_no:'单号',
 number:'流水号',payer:'付款方',dataset:'报表',title:'标题',columns:'列名',x:'横轴',y:'纵轴',length:'读取长度',mode:'模式',input_rows:'输入行数',input_sheets:'工作表数',
 as_of:'截至日期',total:'记录数',group_total:'分组数',approved_count:'已审核',pending_count:'待审核',rejected_count:'已退回',
 approved_orders:'已审订单',pending_orders:'待审订单',rejected_orders:'退回订单',net_sales:'净签约额',adjustments:'调整金额',
 allocated_cash:'已分配回款',signed_month_collected:'签约月已收',receivable_end:'期末未收',sales_target:'销售目标',cash_budget:'预算回款',
 sales_completion:'销售完成率',cash_completion:'回款完成率',signed_amount:'签约金额',net_amount:'净额',gross_amount:'合同金额',
 discount:'优惠',period_collected:'期间收款',collected_to_date:'累计已收',receivable:'未收金额',overpaid:'多收金额',
 received:'到账',refunds:'退款',net_received:'净回款',allocated:'已分配',unassigned:'未分配',inquiries:'询盘',effective:'有效首询',
 duplicates:'重复',pending:'待核',invalid:'无效',verified:'已核对',customers:'客户数',signed_on:'签订日期',posted_on:'到账日期',
 approved:'已审',entry_amount:'录单金额',self_entered_count:'本人录入',delegated_count:'他人代录',unknown_operator_count:'录入人未知',
 entered_on:'录入日期',entry_time:'录入时间',entry_type:'录入方式',customer_name:'客户',display_name:'名称',name:'名称',amount:'金额',
 items:'明细',people:'人员',products:'商品',groups:'分组',payments:'回款',splits:'分配',matches:'匹配',account:'账号',detail:'说明',
 service:'服务',tool:'工具',fields:'参数字段',skill_title:'技能名称',guide_length:'正文字符数',guide_more:'还有后文',
 more:'还有下一页',size:'文件字节数',characters:'字符数',engine:'运行环境',state:'状态',summary:'摘要',metrics:'指标',scoped:'限定对象',
 first:'首购',repeat:'复购',exact:'精确匹配',last_follow_on:'末次跟进',product_type:'产品类型',lead_on:'询盘日期',won_on:'成交日期',
 acquired_on:'获取日期',sales:'销售额',target:'目标',partial_payments:'部分回款',has_payment_access:'可查回款',needs_choice:'待确认',matched:'匹配'
}
const enums:Record<string,Record<string,string>>={
 source:{previous:'上次报表',current:'本轮数据',inputs:'计算前底表'},
 mode:{mapped:'已接入工具',guide:'文字方法',published:'已发布',dependency:'需要外部环境'},
 device:{ALL:'全部设备',PC:'电脑端',WIRELESS:'移动端'},view:{messages:'聊天原文',buyers:'买家明细'},
 date_basis:{entered:'首次录入时间',signed:'合同签订日'},entry_scope:{owner:'归属销售',operator:'实际录入人'},
 dimension:{plan:'投放计划',item:'推广商品',keyword:'引流词'},sort:{spend:'消耗',clicks:'点击',inquiries:'询盘',ctr:'点击率',cpc:'点击成本',cpl:'询盘成本'},
 group_by:{seller:'销售',customer:'客户',store:'店铺',day:'按天',month:'按月',team:'分组',channel:'渠道'}
}
const decimal=new Intl.NumberFormat('zh-CN',{maximumFractionDigits:6})
const ratio=new Intl.NumberFormat('zh-CN',{style:'percent',maximumFractionDigits:2})
const money=new Intl.NumberFormat('zh-CN',{style:'currency',currency:'CNY'})
const amounts=new Set('amount net_sales adjustments allocated_cash signed_month_collected receivable_end sales_target cash_budget signed_amount net_amount gross_amount discount period_collected collected_to_date receivable overpaid received refunds net_received allocated unassigned entry_amount sales target'.split(' '))
const businessOrder='date posted_on signed_on entered_on number external_no customer_name display_name payer seller product_type amount status total approved_count signed_amount net_sales net_received received refunds allocated unassigned splits'.split(' ')
function value(v:unknown,k='',format=''):string{
 if(v==null||v==='')return '—'
 if(typeof v==='boolean')return v?'是':'否'
 if(Array.isArray(v))return v.length?v.map(x=>value(x,k)).join(typeof v[0]==='object'?'\n':'、'):'—'
 if(typeof v==='object')return Object.entries(v).map(([field,x])=>(names[field]||field)+' '+value(x,field)).join(' · ')
 if(!format&&amounts.has(k)&&Number.isFinite(Number(v)))return money.format(Number(v))
 if(!format&&['sales_completion','cash_completion'].includes(k)&&Number.isFinite(Number(v)))return ratio.format(Number(v))
 if(typeof v==='number')return format==='¥'?money.format(v):format==='%'?ratio.format(v):format==='#'?decimal.format(v):String(v)
 return enums[k]?.[String(v)]??String(v)
}
function Fields({data}:{data:Data}){
 return <dl className="trace-fields">{Object.entries(data).map(([k,v])=>
  <div key={k}><dt>{names[k]||k}</dt><dd>{value(v,k)}</dd></div>)}</dl>
}
function Table({columns,rows,formats=[],label}:{columns:string[];rows:unknown[][];formats?:string[];label:string}){
 return <div className="trace-table" role="region" aria-label={label} tabIndex={0}>
  <table><thead><tr>{columns.map((column,i)=><th key={i} scope="col" data-numeric={['#','¥','%'].includes(formats[i])||undefined}>{names[column]||column}</th>)}</tr></thead>
   <tbody>{rows.map((row,index)=><tr key={index}>{row.map((cell,i)=>
    <td key={i} data-numeric={['#','¥','%'].includes(formats[i])||undefined}>{value(cell,columns[i],formats[i])}</td>)}</tr>)}</tbody>
  </table>
 </div>
}
function Messages({report:r}:{report:Report}){
 const col=(row:unknown[],title:string)=>value(row[r.columns.indexOf(title)])
 return <ol className="trace-messages" tabIndex={0} aria-label="本次返回的消息">{r.rows.map((row,i)=>{
  const actor=col(row,'发言方'),speaker=col(row,'发言人'),buyer=col(row,'旺旺账号')
  const part=col(row,'分段')
  return <li key={i} data-side={actor}>
   <div><time>{col(row,'时间')}</time><b>{actor==='买家'?buyer:speaker}</b>
    <small>{actor==='买家'?'买家':'店铺 → '+buyer}{part!=='1/1'&&part!=='—'?' · '+part:''}</small></div>
   <p>{col(row,'原文')}</p>
  </li>
 })}</ol>
}
function ReportResult({report:r}:{report:Report}){
 const from=r.offset??0,n=r.rows.length
 const range=n&&r.total!==undefined&&r.total>n?`第 ${from+1}–${from+n} 行，共 ${r.total} 行`:`本次返回 ${n} 行`
 return <>
  <div className="trace-result-title"><b>请求结果</b><span>{range}</span></div>
  {(r.store||r.window)&&<div className="trace-range">{[r.store,r.window].filter(Boolean).join(' · ')}</div>}
  {!!r.summary?.length&&<div className="trace-stats">{r.summary.map((item,i)=><span key={i}>{item.label} <b>{value(item.value,'',item.format)}</b></span>)}</div>}
  {!n?<p className="trace-empty">该页没有返回明细。</p>:r.action==='inquiry_messages'?<Messages report={r}/>:
   <Table label="本次返回的数据" columns={r.columns} rows={r.rows} formats={r.formats}/>}
  {r.note&&<p className="trace-note">{r.note}</p>}
 </>
}
function Result({data}:{data:Data}){
 if(Array.isArray(data.rows)&&Array.isArray(data.columns))return <ReportResult report={data as Report}/>
 const groups=Object.entries(data).filter(([,v])=>Array.isArray(v)) as [string,unknown[]][]
 const fields=ordered(Object.fromEntries(Object.entries(data).filter(([,v])=>!Array.isArray(v))),businessOrder)
 return <>
  <div className="trace-result-title"><b>请求结果</b></div>
  {Object.keys(fields).length>0&&<Fields data={fields}/>}
  {groups.map(([k,items])=>{
   if(!items.length)return <p key={k} className="trace-empty">{names[k]||k}为空</p>
   if(!items.every(v=>v&&typeof v==='object'&&!Array.isArray(v)))return <Fields key={k} data={{[k]:items}}/>
   const rows=items as Data[],all=new Set(rows.flatMap(row=>Object.keys(row)))
   const keys=[...new Set([...businessOrder.filter(key=>all.has(key)),...all])]
   return <Table key={k} label={names[k]||k} columns={keys} rows={rows.map(row=>keys.map(key=>row[key]))}/>
  })}
 </>
}
function GuideResult({data}:{data:Data}){
 const {total,more,title,...fields}=data
 return <Result data={{...fields,guide_length:total,guide_more:more}}/>
}
const priority=['store','stores','date','start','end','month','view','buyer_id','device','days','offset','limit']
function ordered(params:Data,order=priority){
 const keys=[...new Set([...order,...Object.keys(params)])].filter(k=>Object.hasOwn(params,k))
 return Object.fromEntries(keys.map(k=>[k,params[k]]))
}

function RawBlock({label,data}:{label:string;data:unknown}){
 if(data===undefined||data===null)return null
 return <details className="trace-raw" open>
  <summary>{label}</summary>
  <pre tabIndex={0}>{JSON.stringify(data,null,2)}</pre>
 </details>
}

export function ToolInspection({step,stopped,time}:{step:ChatStep;stopped:boolean;time?:string}){
 const {route}=useApp()
 const {inspect,id,status}=step
 const [snapshot,setSnapshot]=useState<Snapshot>()
 const [failure,fail]=useState(''),[revision,retry]=useState(0),[json,showJSON]=useState(false)
 const base=route==='agent1688'?'chat/1688/':'chat/'
 useEffect(()=>{
  if(!inspect||stopped)return
  let current=true
  fail('')
  api<Snapshot>(base+'step',{turn:inspect,step:id}).then(data=>{
   if(current)setSnapshot(data)
  }).catch(e=>{if(current){setSnapshot(undefined);fail(asMsg(e))}})
  return()=>{current=false}
 },[base,id,inspect,status,stopped,revision])
 const running=!stopped&&status==='running'
 const visible=snapshot&&snapshot.status!=='running'
 return <section className="trace-panel" aria-label={step.title+'详情'}>
  <div className="trace-panel-head">
   <b>{!inspect?'执行摘要':json?'调用详情':'请求参数'}</b>
   <span>{stopped?'已停止':running?'执行中':status==='error'?'未完成':'已完成'}{time?' · '+time:''}</span>
   {snapshot&&<button type="button" aria-pressed={json} onClick={()=>showJSON(!json)}>{json?<LayoutList size={14}/>:<Braces size={14}/>}{json?'简明视图':'JSON'}</button>}
  </div>
  {!inspect||stopped?<><p className="agent-tool-range">{stopped?'已停止生成。':step.detail||step.summary}</p>
   {!inspect&&<p className="trace-note">此步骤只保留了执行摘要。</p>}</>:
   failure.includes('执行记录不存在或已不可见')?<><p className="agent-tool-range">{step.detail||step.summary}</p><p className="trace-note">当前只能查看执行摘要。</p></>:
   failure?<div className="trace-failure">{failure}<button type="button" onClick={()=>retry(n=>n+1)}><RotateCcw size={13}/>重新读取</button></div>:
   !snapshot?<p className="trace-wait">正在读取本次调用…</p>:
   json?<pre className="trace-json" tabIndex={0}>{JSON.stringify({tool:step.tool,...snapshot},null,2)}</pre>:
   <>
    {Object.keys(snapshot.parameters).length?<Fields data={ordered(snapshot.parameters)}/>:<p className="trace-empty">没有可展示的参数。</p>}
    {!visible?<><div className="trace-result-title"><b>请求结果</b></div><p className="trace-wait">{running?'等待工具返回…':'正在读取结果…'}</p></>:
     snapshot.result?step.tool==='load_skill'?<GuideResult data={snapshot.result}/>:<Result data={snapshot.result}/>:<><div className="trace-result-title"><b>请求结果</b></div><p className="trace-failure">{snapshot.error||step.detail}</p></>}
    <RawBlock label="原始请求参数（已脱敏）" data={snapshot.raw_parameters}/>
    <RawBlock label="原始返回（已脱敏）" data={snapshot.raw_result}/>
    {step.tool!=='batch_shop_data'&&step.tool!=='load_skill'&&step.detail&&step.summary&&!running&&!snapshot.result?.summary&&!snapshot.result?.window&&<p className="agent-tool-range">{step.detail}</p>}
   </>}
  {step.tool!== 'load_skill'&&step.tool&&!step.tool.includes('accio')&&!json&&<code className="trace-method">{step.tool}</code>}
 </section>
}
