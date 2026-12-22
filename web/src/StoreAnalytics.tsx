import {useEffect,useState,useRef,type FormEvent} from 'react'
import {ArrowLeft,ArrowRight,ChevronRight,ChevronDown,ChartNoAxesCombined,FileSpreadsheet,SlidersHorizontal,Search,Store} from 'lucide-react'
import {api,asMsg,useApp,when,type AnyRow} from './domain'
import {Btn,Empty,FormError,Input,PageTitle,Select,Spin,Tabs} from './ui'
import {Chart} from './WorkChart'
import {WorkDialog} from './Operations'
import {BuyerID,BuyerMessages} from './InquiryHistory'
import './store-analytics.css'

type Form=Record<string,string>
type Cell=string|number|null
type Result={openRow?:Cell[];messageTime?:string;snapshot:string;action:string;store:string;title:string;window:string;at:string;columns:string[];formats:string[];rows:Cell[][];summary:{label:string;value:Cell;format:string}[];offset:number;total:number;more:boolean;note:string}
type Entry={id:string;group:string;title:string;fields:string[];hint:string}
type Level={action:string;form:Form;data:Result}
type Option=[string,string]
const timeBefore=(date:string,n:number)=>new Date(Date.parse(date)-86400000*n).toISOString().slice(0,10)
const direct=new Set(['products','daily_trade','daily_users','daily_traffic'])
const common:Record<string,string>={store:'店铺',start:'起始日期',end:'结束日期',solution:'解决方案',plan:'计划名称',category:'广告产品',label:'计划标签',item:'商品 ID',product:'商品标题',keyword:'关键词',campaign_id:'计划 ID',solution_id:'解决方案 ID',audience:'人群或省份',channel:'渠道名称',date:'统计日期',page:'平台页码',min_spend:'最低消耗（元）'}
const choices:Record<string,Option[]>={
 days:[['7','近 7 天'],['30','近 30 天']],period:[['1','近 1 天'],['7','近 7 天'],['30','近 30 天']],
 device:[['ALL','全部设备'],['PC','电脑端'],['WIRELESS','移动端']],
 tag:[['TOTAL','计划汇总'],['prov','地域'],['identity_name','买家身份'],['credit_level','买家等级'],['tag_newbyr','新买家'],['shop_new_crowd','店铺拉新'],['cate_kj_crowd','行业跨境']],
 sort:[['spend','消耗最高'],['impressions','展现最多'],['clicks','点击最多'],['inquiries','询盘最多'],['cpl','询盘成本最高'],['ctr','点击率最高'],['cpc','点击成本最高'],['revenue','成交额最高']],
 dimension:[['plan','按计划'],['item','按商品'],['keyword','按关键词']],
 strategy:[['comprehensive','综合排序'],['sales','按销售额'],['all','全部商品']]}
const selectLabel:Record<string,string>={period:'查询周期',days:'查询周期',device:'设备',sort:'排序',tag:'人群类型',dimension:'分析维度',strategy:'商品排序'}
const priority=['店铺','日期','预算档位','广告产品','计划名称','解决方案','商品ID','商品标题','关键词','省份','人群','入口','对比日','消耗','展现','点击','点击率','询盘','询盘成本','成交金额','取数状态']
const field=(value:Cell,fmt:string)=>{
 if(value===null||value==='')return '—'
 if(typeof value!=='number'||fmt==='s')return String(value)
 return (fmt==='¥'?'¥':'')+value.toLocaleString('zh-CN',{style:fmt==='%'?'percent':'decimal',maximumFractionDigits:fmt==='#'?4:2,minimumFractionDigits:fmt==='¥'?2:0})
}
function pack(spec:Entry,f:Form){
 const args:AnyRow={}
 if(!spec.fields.includes('stores'))args.store=f.store
 for(const k of spec.fields){
  const name=({period:'days',search:'keyword',offer:'item'} as Form)[k]||k
  const raw=f[name]?.trim()
  if(k==='stores'||!raw)continue
  if(spec.id==='ad_waste'&&f.dimension!=='plan'&&['plan','solution','category','label'].includes(k))continue
  args[name]=['days','min_spend','page'].includes(name)?Number(raw):raw
 }
 return args
}
function nextStep(value:Result,row:Cell[]):{key:string;label:string;args:Form}|undefined{
 const at=(name:string)=>String(row[value.columns.indexOf(name)]??'')
 const shop=at('店铺')
 if(value.action==='inquiry_compare'&&shop)return {label:'查看询盘',key:'inquiry_details',args:{store:shop}}
 if(shop&&at('取数状态')!=='已核对')return
 const plan=at('计划名称'),solution=at('解决方案'),label=at('计划标签'),category=at('广告产品')
 const item=at('商品ID')
 switch(value.action){
  case 'ad_compare':return {label:'查看计划',key:'ad_plans',args:{store:shop}}
  case 'ad_matrix':return {label:'逐笔核对',key:'ad_records',args:{store:shop,solution,plan,category}}
  case 'channel_compare':return {label:'渠道明细',key:'channel_traffic',args:{store:shop}}
  case 'source_compare':return {label:'查看入口',key:'traffic',args:{store:shop}}
  case 'ad_solutions':if(solution||category)return {label:'查看计划',key:'ad_plans',args:{solution,category}};break
  case 'ad_plans':
  case 'ad_records':
   if(plan||solution)return {label:'推广商品',key:'ad_items',args:{plan,solution,label,...(at('日期')?{start:at('日期'),end:at('日期')}:{})}}
   break
  case 'ad_trend':return {label:'当日计划',key:'ad_records',args:{start:at('日期'),end:at('日期')}}
  case 'ad_items':if(item)return {label:'引流词',key:'ad_keywords',args:{item}};break
  case 'ad_keywords':if(item)return {label:'单品表现',key:'product',args:{item}};break
  case 'ad_audience':if(at('计划ID'))return {label:'按地域',key:'ad_regions',args:{campaign_id:at('计划ID')}};break
  default:if(item)return {label:'单品表现',key:'product',args:{item}}
 }
}
function Summary({value}:{value:Result}){
 return value.summary.length?<div className="store-summary">{value.summary.map(x=><div key={x.label}><small>{x.label}</small><strong>{field(x.value,x.format)}</strong></div>)}</div>:null
}
function Trend({value}:{value:Result}){
 const numeric=value.columns.filter((_,i)=>value.formats[i]!=='s'&&value.rows.some(r=>typeof r[i]==='number'))
 const [key,choose]=useState(numeric[0]||'')
 const index=value.columns.indexOf(key)
 const points=value.rows.filter(r=>r[0]&&typeof r[index]==='number').map(r=>({label:String(r[0]).slice(5),value:Number(r[index])}))
 if(!points.length)return null
 const continuous=points.length===value.total&&value.rows.every((r,i)=>!i||Date.parse(String(r[0]))-Date.parse(String(value.rows[i-1][0]))===86400000)
 return <div className="store-trend"><Select value={key} aria-label="趋势指标" items={numeric} on={choose}/>
   <Chart key={key} chart={{title:value.title,kind:continuous&&points.length>1?'line':'bar',x:'日期',y:key,format:value.formats[index],points}}/></div>
}
function ResultTable({value,busy,more,drill,back,download}:{value:Result;busy:boolean;more:(offset:number)=>void;drill:(row:Cell[])=>void;back?:()=>void;download?:(()=>void)}){
 const [all,toggle]=useState(false)
 const [detail,inspect]=useState<Cell[]|undefined>(value.openRow)
 const panel=useRef<HTMLDivElement>(null)
 const headers=value.columns.map((name,i)=>({name,i,fmt:value.formats[i]}))
 const first=headers.filter(h=>priority.includes(h.name))
 const lead=(!all&&value.action.startsWith('ad_')&&first.length>=6)?first:headers
 const visible=!all&&value.action==='ad_plans'?lead.filter(h=>h.name!=='成交金额'):lead.length>11&&!all&&value.action.startsWith('ad_')?lead.filter(h=>!['广告产品','成交金额'].includes(h.name)||h.i===0):lead
 const inquiry=value.action==='inquiry_details'
 const original=inquiry&&value.columns[0]==='旺旺账号'
 const cost=value.columns.indexOf('消耗')
 const peak=Math.max(...value.rows.map(r=>Number(r[cost])||0),0)
 const format=(i:number,row:Cell[])=>field(row[i],value.formats[i])
 function page(index:number){more(index);panel.current?.scrollTo({top:0,left:0})}
 return <>
  <div className="store-result-head">
    <div className="store-result-name">{back&&<Btn variant="link" disabled={busy} onClick={back}><ArrowLeft size={15}/>返回上一级</Btn>}<b>{value.title}</b>
     <span>{value.store.split('、').length>1?value.store.split('、').length+' 家店铺':value.store} · {value.window}</span>
    </div>
    <div className="actions">
      {value.action.startsWith('ad_')&&first.length>=6&&first.length<headers.length&&<Btn variant="ghost" aria-pressed={all} onClick={()=>toggle(!all)}><SlidersHorizontal size={15}/>{all?'核心指标':'全部指标'}</Btn>}
      {download&&<Btn disabled={busy} onClick={download}><FileSpreadsheet size={16}/>导出本次结果</Btn>}
    </div>
  </div>
  <Summary value={value}/>
  {value.total>1&&!value.more&&!value.offset&&['ad_trend','traffic_trend'].includes(value.action)&&<Trend value={value}/>}
  {!value.total?<Empty title={inquiry?'未取得买家明细':'没有匹配的记录'} help={inquiry?'请查看下方的取数说明。':'可以换个统计周期或减少筛选条件。'}/>:<>
   <div ref={panel} className="store-scroll" role="region" aria-label={value.title+'表格'} tabIndex={0}>
    <table className="store-table" data-original={original||undefined} data-inquiries={inquiry||value.action==='inquiry_compare'?'yes':undefined}>
     <thead><tr>{visible.map(({name,fmt})=><th key={name} className={fmt==='s'?'':'num'}>{name}</th>)}<th>明细</th></tr></thead>
     <tbody>{value.rows.map((r,ri)=>{
       const jump=nextStep(value,r)
       return <tr key={ri} onClick={()=>inspect(r)}>{visible.map(({name,i,fmt},j)=>
        <td key={name} className={fmt==='s'?'':'num'} title={format(i,r)}>
         {i===cost&&peak>0&&typeof r[i]==='number'&&<i className="store-bar" style={{width:(Math.max(0,Number(r[i]))/peak*92)+'%'}}/>}
         {j===0?<button className="store-name" onClick={()=>inspect(r)}>{format(i,r)}</button>:<span>{format(i,r)}</span>}
        </td>)}
        <td><button disabled={busy} className="store-link" onClick={e=>{e.stopPropagation();jump?drill(r):inspect(r)}}>{jump?.label||(inquiry&&r[value.columns.indexOf('来源')]!=='仅 CRM'?'看对话':'查看')}<ChevronRight size={13}/></button></td></tr>
     })}</tbody>
    </table>
   </div>
   <div className="store-bottom"><span>第 {value.offset+1}–{value.offset+value.rows.length} 行，共 {value.total} 行</span>
    {(value.offset>0||value.more)&&<div className="actions"><Btn disabled={busy||!value.offset} onClick={()=>page(Math.max(0,value.offset-25))}>上一页</Btn><Btn disabled={busy||!value.more} onClick={()=>page(value.offset+value.rows.length)}>下一页</Btn></div>}
    <span>{when(value.at)} 读取</span>
   </div>
  </>}
  {value.note&&<p className="store-note">{value.note}</p>}
  {detail&&<WorkDialog title={original?'询盘记录':inquiry?String(detail[0])+' · 询盘记录':value.title+' · 明细'} close={()=>inspect(undefined)}>
    <p className="store-row-context">{value.store}　{value.window}</p>
    {original&&<BuyerID id={String(detail[0])}/>}
    {inquiry&&detail[value.columns.indexOf('来源')]==='仅 CRM'&&<p className="store-row-context">仅 CRM 有记录，平台未返回当天对话。</p>}
    {inquiry&&detail[value.columns.indexOf('来源')]!=='仅 CRM'&&<BuyerMessages snapshot={value.snapshot} buyer={String(detail[0])} messageTime={detail===value.openRow?value.messageTime:undefined}/>}
    <dl className="store-detail">{headers.filter(h=>!inquiry||h.i!==0).map(({name,i})=><div key={name}><dt>{name}</dt><dd>{format(i,detail)}</dd></div>)}</dl>
     {nextStep(value,detail)&&<div className="jr-form-buttons"><Btn variant="primary" onClick={()=>{inspect(undefined);drill(detail)}}>{nextStep(value,detail)?.label}<ArrowRight size={15}/></Btn></div>}
   </WorkDialog>}
 </>
}

function compact(value:unknown,path:string[]=[]):{label:string;value:string|number}[]{
 if(value===null||path.length>8)return []
 if(typeof value!=='object')return [{label:path.join(' / '),value:typeof value==='number'?value:String(value)}]
 return Object.entries(value).flatMap(([k,v])=>compact(v,[...path,k]))
}

export function StoreDesk(){
 const {data,can,go,tab}=useApp()
 const fingerprint=data.work.stores.map(s=>[s.store,s.connected,s.shared,s.updated].join(' ')).join('/')
 return <Analytics key={tab+fingerprint+data.work.store_actions.map(x=>x.id).join(',')} data={data} can={can} go={go} tab={tab}/>
}
function Analytics({data,can,go,tab}:Pick<ReturnType<typeof useApp>,'data'|'can'|'go'|'tab'>){
 const shops=data.work.stores.filter(s=>s.connected).map(s=>s.store)
 const actions:Entry[]=data.work.store_actions
 const groups=[...new Set(actions.map(x=>x.group))]
 const requested=tab.match(/^inquiry:(\d{4}-\d\d-\d\d):([^/]*)(?:\/(\d\d:\d\d:\d\d)(?:\/(\d\d:\d\d:\d\d))?)?$/)
 const linked=requested?.[2]?'inquiry_details':'inquiry_compare'
 const allowed=!!requested&&actions.some(x=>x.id===linked)&&(!requested[2]||shops.includes(requested[2]))
 const [action,select]=useState(allowed?linked:actions.some(x=>x.id==='ad_compare')?'ad_compare':actions[0]?.id||'')
 const spec=actions.find(x=>x.id===action)||actions[0]
 const fresh=():Form=>({store:shops[0]||'',date:timeBefore(data.today,1),start:timeBefore(data.today,7),end:timeBefore(data.today,1),days:'7',device:'ALL',tag:'TOTAL',strategy:'comprehensive',dimension:'plan',sort:'spend',page:'1'})
 const [f,set]=useState<Form>(()=>allowed&&requested?{...fresh(),date:requested[1],store:requested[2]||shops[0]||''}:fresh())
 const [busy,wait]=useState(''),[err,fail]=useState(''),[filters,toggle]=useState(false)
 const [report,show]=useState<Result>(),[legacy,setLegacy]=useState<AnyRow>()
 const [history,save]=useState<Level[]>([])
 const [extra,mark]=useState('')
 const sequence=useRef(0),reading=useRef<AbortController|null>(null)
 useEffect(()=>()=>{sequence.current++;reading.current?.abort()},[])
 const compare=spec?.fields.includes('stores')
 const has=(k:string)=>spec?.fields.includes(k)
 const fieldKeys=spec?.fields||[]
 const optional=fieldKeys.filter(k=>['category','label','plan','solution','campaign_id','solution_id','item','product','audience','min_spend','sort','channel'].includes(k))
  .filter(k=>!(action==='ad_waste'&&f.dimension!=='plan'&&['category','label','plan','solution'].includes(k)))
 const labels=optional.filter(k=>!!f[k]&&k!=='sort')
 const invalid=(!compare&&!f.store)||(has('start')&&(!f.start||!f.end||f.start>f.end||Date.parse(f.end)-Date.parse(f.start)>30*86400000))
   ||(has('date')&&!f.date)||(has('offer')&&!/^[1-9]\d{0,22}$/.test(f.item||''))||(has('search')&&!f.keyword?.trim())
   ||(has('campaign_id')&&!!f.campaign_id&&!!f.solution_id)
 function clear(){
    reading.current?.abort();sequence.current++;wait('');show(undefined);setLegacy(undefined);fail('');mark('')
 }
 function change(key:string,shop=f.store){
   const target=actions.find(x=>x.id===key)
   if(!target)return
   clear();save([]);toggle(false);select(key)
   set({...fresh(),store:shop,date:f.date,start:f.start,end:f.end,sort:key==='ad_records'?'date':'spend'})
 }
 function update(k:string,v:string){
   clear();set({...f,[k]:v})
 }
 async function query(which=action,form=f,firstTime=''){
    const entry=actions.find(x=>x.id===which)
    if(!entry||busy)return
    const seq=++sequence.current
    reading.current?.abort();reading.current=new AbortController()
    wait('query');fail('');show(undefined);setLegacy(undefined)
    try{
      const args=pack(entry,form)
      if(direct.has(which)){
       const old=await api('commerce/preview',{action:which,...args},reading.current.signal)
       if(seq===sequence.current)setLegacy(old)
      }else{
       const r=await api<Result>('commerce/analytics',{action:which,args,limit:['ad_trend','traffic_trend'].includes(which)?50:25},reading.current.signal)
       if(seq!==sequence.current)return
       if(firstTime){
        if(r.action!=='inquiry_details'||r.columns[0]!=='旺旺账号')throw Error('当前账号没有这家店铺的原文权限。')
        const matches=r.rows.filter(row=>row[r.columns.indexOf('首条消息')]===firstTime)
        if(matches.length===1&&!r.more&&!r.offset&&r.window===form.date&&r.store===form.store&&!r.note.includes('对话不全')){
         r.openRow=matches[0]
         r.messageTime=requested?.[4]
        }else mark('未能按首条消息时间唯一定位买家，请在明细中核对后查看。')
       }
       show(r)
      }
    }catch(e){if(seq===sequence.current)fail(asMsg(e))}
    finally{if(seq===sequence.current)wait('')}
 }
 // A verified source link carries the shop and day, never an authorization or a previous response.
 useEffect(()=>{
   if(!requested)return
   if(!allowed){fail('当前账号无法查看这次询盘的来源。');return}
   const timer=window.setTimeout(()=>void query(action,f,requested[3]),0)
   return()=>window.clearTimeout(timer)
 },[])
 async function page(offset:number){
    if(!report||busy)return
    const seq=++sequence.current
    reading.current?.abort();reading.current=new AbortController()
    wait('page');fail('')
    try{
      const r=await api<Result>('commerce/analytics',{snapshot:report.snapshot,offset},reading.current.signal)
      if(seq===sequence.current)show(r)
    }catch(e){if(seq===sequence.current){fail(asMsg(e));show(undefined)}}
    finally{if(seq===sequence.current)wait('')}
 }
 function drill(row:Cell[]){
   if(!report||busy)return
   const jump=nextStep(report,row)
   if(!jump)return
   const form={...fresh(),start:f.start,end:f.end,date:f.date,days:f.days,device:f.device,store:f.store,sort:jump.key==='ad_records'?'date':'spend',...jump.args} as Form
   save([...history.slice(-4),{action,form:f,data:report}])
   select(jump.key);set(form);toggle(false)
   mark(jump.key==='ad_keywords'?'这里展示该商品全部付费词，平台未按原计划细分。':jump.key==='ad_items'?'按原计划名称和标签核对商品，不按预算档位分摊。':'')
   void query(jump.key,form)
 }
 function back(){
    const prev=history.at(-1)
    if(!prev)return
    clear();toggle(false);save(history.slice(0,-1));set(prev.form);select(prev.action);show(prev.data)
 }
 async function download(){
    if(busy||!(report||legacy))return
    wait('xlsx');fail('')
    try{
      const res=await fetch('/api/commerce/'+(report?'analytics/export':'export'),{method:'POST',credentials:'same-origin',cache:'no-store',
       headers:{'X-Junru':'workspace','Content-Type':'application/json'},body:JSON.stringify(report?{snapshot:report.snapshot}:legacy)})
      if(!res.ok)throw new Error((await res.json()).error||'导出失败，请重新查询。')
      const link=document.createElement('a')
      link.download=(compare?'各店':f.store)+'_'+spec.title+'.xlsx'
      link.href=URL.createObjectURL(await res.blob());link.click()
      window.setTimeout(()=>URL.revokeObjectURL(link.href),30000)
    }catch(e){fail(asMsg(e))}finally{wait('')}
 }
 function filter(k:string){
  const name=({offer:'item',search:'keyword',period:'days'} as Form)[k]||k
  const label=common[name]||selectLabel[k]
  if(choices[k])return <Select key={k} aria-label={label} value={f[name]} items={k==='sort'&&action==='ad_records'?[['date','按日期'],...choices.sort]:choices[k]} disabled={!!busy} on={v=>update(name,v)}/>
  if(['start','end','date'].includes(k))return <Input key={k} type="date" aria-label={k==='date'?'查询日期':label} value={f[name]} max={data.today} disabled={!!busy} on={v=>update(name,v)}/>
  const type=['page','min_spend'].includes(name)?'number':'text'
  return <Input key={k} type={type} placeholder={label} aria-label={label} title={label} disabled={!!busy}
    min={name==='page'?1:0} max={name==='page'?200:undefined} step={name==='min_spend'?'0.01':undefined} maxLength={140}
    value={f[name]||''} on={v=>update(name,v)}/>
 }
 const submit=(e:FormEvent)=>{e.preventDefault();if(!invalid)void query()}
 const storeOptions:Option[]=shops.map(x=>[x,x])
 const compareKey=spec?.group==='广告投放'?'ad_compare':spec?.group==='店铺流量'?'source_compare':spec?.group==='店铺询盘'?'inquiry_compare':''
 if(compareKey&&actions.some(x=>x.id===compareKey))storeOptions.unshift(['all','全部店铺 · '+shops.length+' 家'])
 return <div className="store-desk">
   <PageTitle title="1688 店铺">
    {can('admin')&&<Btn onClick={()=>go('connections')}><Store size={16}/>管理平台连接</Btn>}
   </PageTitle>
   {!shops.length||!spec?<section className="card"><Empty title="没有可查询的店铺" help={can('admin')?'前往平台连接，完成授权并核对商家。':'请联系超级管理员确认店铺查询权限。'} action={can('admin')?<Btn variant="primary" onClick={()=>go('connections')}>去授权</Btn>:undefined}/></section>:
   <section className="card store-surface">
    <div className="tabbar"><Tabs items={groups.map(x=>[x,x])} value={spec.group} on={group=>{
       const primary=group==='广告投放'?'ad_compare':group==='店铺流量'?'source_compare':group==='店铺询盘'?'inquiry_compare':''
       const target=actions.find(x=>x.id===primary)||actions.find(x=>x.group===group)
       if(target)change(target.id)
    }}/><span className="store-count"><i/>{shops.length} 家已连接</span></div>
    <form className="store-conditions" onSubmit={submit}>
      <div className="store-pickers">
       <Select aria-label="店铺" disabled={!!busy} items={storeOptions} value={compare?'all':f.store} on={v=>{
         if(v==='all')change(compareKey)
         else if(compare)change(action==='inquiry_compare'?'inquiry_details':action.startsWith('ad_')?'ad_plans':action==='channel_compare'?'channel_traffic':'traffic',v)
         else{clear();save([]);set({...fresh(),store:v,start:f.start,end:f.end,date:f.date,days:f.days,device:f.device})}
       }}/>
       <Select aria-label="分析项目" disabled={!!busy} items={actions.filter(x=>x.group===spec.group).map(s=>[s.id,s.title])} value={action} on={v=>change(v)}/>
       {has('start')&&<div className="store-range">{filter('start')}<span>至</span>{filter('end')}</div>}
       {fieldKeys.filter(k=>!['start','end','stores','category','label','plan','solution','campaign_id','solution_id','item','product','audience','min_spend','sort','channel'].includes(k)).map(filter)}
       {optional.length>0&&<Btn variant={filters||labels.length?'soft':'plain'} aria-expanded={filters} onClick={()=>toggle(!filters)}><SlidersHorizontal size={15}/>筛选{labels.length?' ('+labels.length+')':''}<ChevronDown size={13}/></Btn>}
       <Btn variant="primary" type="submit" busy={busy==='query'} disabled={!!busy||invalid}><Search size={15}/>查询店铺</Btn>
      </div>
      {filters&&optional.length>0&&<div className="store-filter-extra">{optional.map(k=><label key={k}><small>{common[k]||selectLabel[k]}</small>{filter(k)}</label>)}
       <Btn variant="link" disabled={!!busy} onClick={()=>change(action)}>清空筛选</Btn></div>}
      {!filters&&labels.length>0&&<div className="store-applied">{labels.map(k=><button key={k} type="button" disabled={!!busy} onClick={()=>update(k,'')}>{common[k]}　{f[k]}　×</button>)}</div>}
      {invalid&&has('start')&&<FormError value="请选择起止日期，最多连续 31 天。"/>}
      {has('campaign_id')&&f.campaign_id&&f.solution_id&&<FormError value="计划 ID、解决方案 ID 请选择一项填写。"/>}
    </form>
    {err&&<div className="store-exception"><FormError value={err}/></div>}
    {extra&&<p className="store-note">{extra}</p>}
    {history.length>0&&!report&&!busy&&<Btn variant="link" onClick={back}><ArrowLeft size={15}/>返回上一级</Btn>}
    {busy==='query'?<div className="store-loading"><Spin/>正在核对{compare?shops.length+' 家店铺':f.store}的{spec.title}…</div>:
     report?<ResultTable key={report.snapshot} value={report} busy={!!busy} more={i=>void page(i)} drill={drill} back={history.length?back:undefined} download={can('files')?()=>void download():undefined}/>:
     legacy?<><div className="store-result-head"><div><b>{f.store} · {spec.title}</b><span>{legacy.date||'平台统计周期'} · {when(legacy.at)} 读取</span></div>
      {can('files')&&<Btn busy={busy==='xlsx'} onClick={()=>void download()}><FileSpreadsheet size={15}/>导出本次结果</Btn>}</div>
      <div className="jr-live-data">{compact(JSON.parse(legacy.report_json)).map(x=><div key={x.label}><small>{x.label}</small><b>{field(x.value,'#')}</b></div>)}</div></>:
     !err&&<div className="store-intro"><ChartNoAxesCombined size={33}/><h3>{compare?shops.join(' · '):f.store}</h3>
        <p>{spec.id==='inquiry_details'&&can('shop_chat')?'按店铺和日期核对旺旺账号、消息数与接待情况。点击「看对话」查看当天的聊天记录。':spec.hint||'选择条件后查询本店的'+spec.title+'。'}</p></div>}
   </section>}
  </div>
}
