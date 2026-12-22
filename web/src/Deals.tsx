import {useState} from 'react'
import {ChartColumn,ChevronRight,ClipboardCheck,FileCheck2,Info,ListFilter,RefreshCw,Sheet,UsersRound} from 'lucide-react'
import {Order,cash,isMatch,sum,unique,useApp} from './domain'
import {Btn,Empty,Find,Metric,Notice,PageTitle,Pair,Select,SmartBtn,StateTag,Table,Tabs} from './ui'
import {SlipLedger} from './Slips'
import {DealProgress,needsChoice} from './DealMatch'
export {DealPanel} from './DealMatch'

function OpsDeals(){
 const {data:d,show,staff}=useApp()
 const [q,search]=useState('')
 const leads=new Map(d.inquiries.map(i=>[i.id,i]))
 const rows=d.conversions.map(c=>({...c,lead:leads.get(c.inquiry_id)!})).filter(r=>r.lead&&r.signed_on.startsWith(d.month)&&isMatch(q,r.lead.account,r.lead.platform,staff(r.owner_id)))
 return <>
 <section className="card"><div className="table-tools"><Find value={q} on={search} placeholder="用户 ID 或平台"/><span className="muted">我登记的询盘 · {rows.length} 笔已审成交</span></div>
 <Table rows={rows} rowKey={r=>r.id} onRow={r=>show('inquiry',r.inquiry_id)} columns={[
 {title:'获客日',render:r=>r.lead.date},{title:'签约日',render:r=>r.signed_on},
 {title:'用户 ID',render:r=><b>{r.lead.account||'未留'}</b>},{title:'平台',render:r=>r.lead.platform},
 {title:'成交销售',render:r=>staff(r.owner_id)},{title:'类型',render:r=><StateTag>{r.category}</StateTag>},
 {title:'',cl:'chev-col',render:()=><ChevronRight size={15}/>}]} empty={<Empty title="本月还没有关联成交" help="只显示本人登记、已关联有效首询的合同"/>}/></section>
 <div className="footline"><span><Info size={14}/>按签约月展示关联结果，复购不会增加有效询盘。</span></div></>
}

export function Deals(){
 const {data:d,tab,setTab,can,show}=useApp()
 const tabs:[string,string][]=[]
 if(can('view_contracts'))tabs.push(['contracts','已审合同'])
 if(can('view_slips'))tabs.push(['slips','销售群报单'])
 if(d.identity.role==='ops'&&can('view_slips')&&can('view_inquiries'))tabs.push(['conversions','关联询盘'])
 if(!tabs.length)return <Empty title="暂无可查看的成交表"/>
 const selected=tabs.find(([id])=>id===tab)??tabs[0]
 const active=selected[0],register=active==='slips'&&can('slip')
 const writable=register||(active==='contracts'&&can('edit_contracts'))
 return <>
 <PageTitle title="成交表" period sub={writable?undefined:'只读'}>
  {register&&<><SmartBtn kind="slip"/><Btn variant="primary" onClick={()=>show('slip')}>登记群报单</Btn></>}
 </PageTitle>
 <div className="report-tabs"><Tabs small value={active} on={setTab} items={tabs}/></div>
 {active==='slips'?<SlipLedger/>:active==='contracts'?<ContractDeals/>:<OpsDeals/>}
 </>
}
function ContractDeals(){
 const {data:d,show,staff}=useApp()
 const [q,search]=useState(''),[kind,setKind]=useState(''),[view,setView]=useState('detail')
 const [queue,setQueue]=useState(d.identity.role==='ops'?'pending':'all'),[expanded,expand]=useState(false)
 const [channel,setPlatform]=useState(''),[check,setCheck]=useState(''),[seller,setSeller]=useState('')
 const approved=d.contract_orders.filter(o=>o.status==='已审核'&&o.deal&&o.signed_on.startsWith(d.month))
 const checkOf=(o:Order)=>o.deal?.review.status||'待核'
 const platform=(o:Order)=>o.deal?.extra.store||o.channel||'待定'
 const matches=approved.filter(o=>(!seller||seller===o.owner_id)&&(!channel||platform(o)===channel)&&(!check||checkOf(o)===check)
   &&isMatch(q,o.name,o.number,o.unit,staff(o.owner_id),o.deal?.extra.client_type,o.deal?.extra.address,o.channel,platform(o)))
 const subset=matches.filter(o=>!kind||o.category===kind)
 const queues=[
  {id:'all',label:'全部',items:subset},
  {id:'pending',label:'待核对',items:subset.filter(o=>!o.deal?.match?.verified)},
  {id:'multiple',label:'待选择询盘',items:subset.filter(o=>needsChoice(o.deal?.match))},
  {id:'verified',label:'已核对',items:subset.filter(o=>o.deal?.match?.verified)}
 ]
 const rows=queues.find(s=>s.id===queue)!.items
 const filters=[kind,channel,seller,check].filter(Boolean).length
 const first=matches.filter(o=>o.category==='首购'),again=matches.filter(o=>o.category==='复购')
 const pending=matches.length-first.length-again.length
 const total=sum(matches,o=>o.amount)
 const adjustments=d.contract_orders.flatMap(o=>o.changes.filter(c=>c.effective_on.startsWith(d.month)))
 const by=unique(rows.map(platform)).map(label=>{
   const orders=rows.filter(o=>platform(o)===label)
   const first=orders.filter(o=>o.category==='首购'),repeat=orders.filter(o=>o.category==='复购')
   return {label,total:orders.length,first:first.length,repeat:repeat.length,unknown:orders.length-first.length-repeat.length,
        firstSales:sum(first,o=>o.amount),repeatSales:sum(repeat,o=>o.amount),sales:sum(orders,o=>o.amount)}
 }).sort((a,b)=>b.sales-a.sales)
 const change=(v:string)=>{setKind(v);setQueue('all');setView('detail')}
 const reset=()=>{setKind('');setCheck('');setPlatform('');setSeller('');search('');setQueue('all')}
 const number=(x:Order[])=>'¥ '+cash(sum(x,o=>o.amount))
 const empty=queue==='pending'&&subset.length?<Empty title="当前范围已全部核对" action={<Btn variant="link" onClick={()=>setQueue('all')}>查看全部合同</Btn>}/>:
  <Empty title={queue==='multiple'?'没有待选择的询盘':queue==='verified'?'还没有核对完成的合同':'未找到本月已审成交'}
    help={approved.length?undefined:'审核通过的订单会按签约月份自动显示在这里'}
    action={(filters||q||queue!=='all')?<Btn variant="link" onClick={reset}>查看全部合同</Btn>:undefined}/>
 return <>
 
 <div className="metrics">
 <Metric money={false} title="已审成交" icon={<FileCheck2 size={18}/>} value={matches.length} note="原合同净额" stat={'¥ '+cash(total)} onClick={()=>change('')}/>
 <Metric money={false} title="首购订单" theme="blue" icon={<UsersRound size={17}/>} value={first.length} note="首购金额" stat={number(first)} onClick={()=>change('首购')}/>
 <Metric money={false} title="复购订单" theme="amber" icon={<RefreshCw size={17}/>} value={again.length} note="复购金额" stat={number(again)} onClick={()=>change('复购')}/>
 </div>
 <section className="card deals-ledger">
 <div className="tabbar"><Tabs value={view} on={setView} items={[['detail',<><Sheet size={16}/>成交明细</>],['platform',<><ChartColumn size={16}/>平台汇总</>],['extra',<><ClipboardCheck size={16}/>利润与核对</>]]}/>
 <span className="lock"><FileCheck2 size={15}/>来自已审订单</span></div>
 <div className="table-tools deal-tools">
 <div className="deal-queue" role="group" aria-label="运营核对进度">
  {queues.map(s=><button type="button" key={s.id} data-queue={s.id} aria-pressed={s.id===queue} onClick={()=>setQueue(s.id)}>{s.label}<b>{s.items.length}</b></button>)}
 </div>
 <div className="inline">
 <Find value={q} on={search} placeholder="客户或合同号"/>
 <Btn className="sm" variant={expanded||filters?'soft':'plain'} aria-expanded={expanded} onClick={()=>expand(!expanded)}><ListFilter size={15}/>筛选{filters?' · '+filters:''}</Btn>
 {!!filters&&!expanded&&<Btn variant="link" onClick={reset}>重置</Btn>}
 </div>
 {expanded&&<div className="inline deal-filters">
 <Select aria-label="首购复购" placeholder="全部类型" items={['首购','复购','待核']} value={kind} on={setKind}/>
 <Select aria-label="店铺筛选" placeholder="全部来源" items={unique(approved.map(platform))} value={channel} on={setPlatform}/>
 <Select aria-label="成交人员" placeholder="全部销售" items={unique(approved.map(o=>o.owner_id)).map(id=>[id,staff(id)])} value={seller} on={setSeller}/>
 <Select aria-label="是否一致" placeholder="是否一致" value={check} on={setCheck} items={['待核','一致','有差异']}/>
 {(filters||q)?<Btn variant="link" onClick={reset}>重置</Btn>:null}
 </div>}
 </div>
 {view==='detail'?<Table key="deals" id="deal-rows" rows={rows} rowKey={o=>o.id} onRow={o=>show('deal',o.id)} columns={[
 {title:'获客日',render:o=><time>{o.deal?.lead_on||'—'}</time>,sort:o=>o.deal?.lead_on},
 {title:'成交日',render:o=><time>{o.deal?.extra.won_on||'—'}</time>,sort:o=>o.deal?.extra.won_on},
 {title:'签约日',render:o=><b title={o.signed_on}>{o.signed_on.slice(5)}</b>,sort:o=>o.signed_on},
 {title:'客户 / 合同编号',render:o=><Pair head={o.name} sub={o.number}/>},
 {title:'运营核对',render:o=><DealProgress match={o.deal?.match}/>},
 {title:'成交销售',render:o=><Pair head={staff(o.owner_id)} sub={o.team}/>},
 {title:'采购产品',render:o=>unique(o.lines.map(l=>l.product)).join('、')},
 {title:'销售额',amount:true,calc:true,render:o=><b>{cash(o.amount)}</b>,sort:o=>o.amount},
 {title:'平台 / 类型',render:o=><Pair head={platform(o)} sub={o.category}/>},
 {title:'',render:()=><ChevronRight size={15}/>,cl:'chev-col'}
 ]} footer={<><td colSpan={7}>合计 · {rows.length} 笔合同</td><td className="num">{cash(sum(rows,o=>o.amount))}</td><td colSpan={2}/></>}
 empty={empty}/>:
 view==='platform'?<Table key="group" id="deal-platform" rows={by} empty={empty} rowKey={r=>r.label} onRow={r=>{setPlatform(r.label);setView('detail')}} columns={[
 {title:'平台 / 店铺',priority:0,render:r=><b>{r.label}</b>},
 {title:'首购笔数',render:r=>r.first,amount:true},{title:'首购金额',render:r=>cash(r.firstSales),amount:true,calc:true},
 {title:'复购笔数',render:r=>r.repeat,amount:true},{title:'复购金额',render:r=>cash(r.repeatSales),amount:true,calc:true},
 {title:'待核类型',render:r=>r.unknown,amount:true},{title:'共计笔数',priority:2,render:r=>r.total,amount:true},
 {title:'含复购销售额',priority:1,amount:true,calc:true,render:r=><b>{cash(r.sales)}</b>},
 {title:'',render:()=><ChevronRight size={15}/>,cl:'chev-col'}]}
 footer={<><td>合计</td>{(['first','firstSales','repeat','repeatSales','unknown','total','sales'] as const).map(k=><td key={k} className="num">{k.toLowerCase().includes('sales')?cash(sum(by,x=>x[k])):sum(by,x=>x[k])}</td>)}<td className="chev-col"/></>}/>:
 <Table key="extra" id="deal-extra" rows={rows} empty={empty} rowKey={o=>o.id} onRow={o=>show('deal',o.id)} columns={[
 {title:'客户 / 合同编号',render:o=><Pair head={o.name} sub={o.number}/>},
 {title:'客户类别',render:o=>o.deal?.extra.client_type||'—'},
 {title:'时间点',render:o=>o.deal?.extra.period_label||'—'},
 {title:'预估利润率',priority:20,render:o=>o.deal?.extra.rate?o.deal.extra.rate+'%':'—',amount:true},
 {title:'预估毛利润',priority:20,render:o=>cash(o.deal?.estimated_gross),amount:true,calc:true},
 {title:'运营核对',render:o=><DealProgress match={o.deal?.match}/>},
 {title:'是否一致',render:o=><Pair head={checkOf(o)} sub={o.deal?.review.basis}/>},
 {title:'',render:()=><ChevronRight size={15}/>,cl:'chev-col'}]}/>}
 </section>
 <div className="footline"><span><Info size={14}/>按签约月统计，每单只计一次。{pending>0?'另有 '+pending+' 笔首复购待核。':''}</span><span>金额单位为元</span></div>
 {!!adjustments.length&&<div className="adjust-note"><Notice>本表显示签约原金额。全月另有合同调整 ¥{cash(sum(adjustments,x=>x.amount))}，已在销售台账按生效月计算。</Notice></div>}
 </>
}

