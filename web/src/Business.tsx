import {useState} from 'react'
import {ArrowDownLeft,ArrowRight,ArrowUpRight,BadgeCheck,CheckCheck,ChevronRight,Clock3,FileInput,Inbox,Info,ListChecks,MessageCircle,Plus,ReceiptText,UsersRound,Wallet} from 'lucide-react'
import {useApp,unique,cash,sum,isMatch,pct,when,origins} from './domain'
import {Btn,Empty,Find,Metric,PageTitle,Pair,Protected,Select,SmartBtn,StateTag,Table,Tabs,Notice,AssistantMark,PendingMonths} from './ui'
import {inquiryPlatforms} from './Editors'
import {WorkspaceTitle} from './Workspace'

export function Inquiries(){
 const {data:d,show,can,staff}=useApp()
 const [status,set]=useState(''),[q,search]=useState(''),[platform,source]=useState('')
 const rows=d.inquiries.filter(i=>i.date.slice(0,7)===d.month)
 const s=d.totals
 const waiting=rows.filter(i=>i.assigned==='待接收'&&i.status!=='无效')
 const visible=(status==='待接收'?waiting:rows).filter(i=>(!status||status==='待接收'||i.status===status)&&(!platform||i.platform===platform||i.store===platform)&&isMatch(q,i.account,staff(i.owner_id),i.team,i.phone_mask,i.store,i.platform))
 return <>
 <PageTitle title="运营询盘" period sub={can('inquiry')?undefined:'只读'}>
 {can('inquiry')&&<><SmartBtn kind="inquiry"/><Btn variant="primary" onClick={()=>show('newInquiry')}><Plus size={17}/>登记询盘</Btn></>}
 </PageTitle>
 <div className="metrics">
  <Metric money={false} title="线上询盘" value={s.inquiries} icon={<MessageCircle size={18}/>} note="重复询盘" stat={s.duplicates+' 条'} onClick={()=>set('')}/>
  <Metric money={false} title="有效询盘" theme="blue" value={s.effective} icon={<BadgeCheck size={17}/>} note="有效占比" stat={pct(s.effective,s.inquiries)} progress={s.inquiries?s.effective/s.inquiries:0} onClick={()=>set('有效')}/>
  <Metric money={false} title="待核实" theme="amber" value={s.uncertain} icon={<Clock3 size={17}/>} note="账号或归属待核" stat={s.uncertain?'查看记录':'已处理完'} onClick={()=>set('待核')}/>
 </div>
 <PendingMonths dates={d.inquiries.filter(i=>i.status==='待核').map(i=>i.date)} label="待核实" onSwitch={()=>{set('待核');search('');source('')}}/>
 <section className="card">
 <div className="tabbar"><Tabs value={status} on={set} items={[['','全部'],...['有效','重复','待核','无效'].map<[string,string]>(k=>[k,k+' '+rows.filter(i=>i.status===k).length]),['待接收','待接收 '+waiting.length]]}/><Protected/></div>
 <div className="table-tools"><div className="inline"><Find value={q} on={search} placeholder="用户 ID / 跟进人 / 店铺"/><Select aria-label="获取平台筛选" value={platform} on={source} placeholder="全部平台" items={Array.from(inquiryPlatforms(d).keys())}/></div><span className="muted">共 {visible.length} 条</span></div>
 <Table id="inquiries" rows={visible} rowKey={r=>r.id} onRow={r=>show('inquiry',r.id)} columns={[
 {title:'日期',sort:i=>i.date,render:i=><time>{i.date.slice(5)}</time>},
 {title:'用户 ID',sort:i=>i.account,render:i=><b>{i.account||'暂缺'}</b>},
 {title:'获取平台',render:i=>i.store?<Pair head={i.store} sub={i.platform}/>:i.platform,sort:i=>i.platform+(i.store||'')},{title:'分组',render:i=>i.team},
 {title:'跟进人员',render:i=>staff(i.owner_id),sort:i=>staff(i.owner_id)},
 {title:'联系电话',render:i=>i.phone_mask||<span className="muted">未留</span>},
 {title:'判定',calc:true,render:i=><StateTag>{i.status}</StateTag>},
 {title:'派单',render:i=><StateTag>{i.assigned}</StateTag>},
 {title:'',render:()=><ChevronRight size={15}/>,cl:'chev-col'}]}
 empty={<Empty title="当前没有询盘" help="可切换月份或筛选条件"/>}/>
 </section>
 <div className="footline"><span><Info size={14}/>重复询盘保留记录，不计入有效询盘</span><span>本批已关联成交 {s.converted} 人 · {pct(s.converted,s.effective)}</span></div>
 </>
}

export function Clients(){
 const {data:d,show,staff,can}=useApp()
 const [q,search]=useState(''),[stage,pick]=useState(''),[scope,select]=useState('all'),[bucket,group]=useState('')
 const unassigned=d.customers.filter(i=>i.stage==='待接收')
 const reminder=d.customers.filter(i=>i.stage!=='待接收'&&i.next_on&&i.next_on<=d.today&&i.stage!=='暂停跟进')
 const filtered=(scope==='all'?d.customers:scope==='new'?unassigned:reminder)
 const visible=filtered.filter(c=>(!stage||stage===c.stage)&&(!bucket||bucket===c.bucket)&&isMatch(q,c.name,c.contact,c.source,staff(c.owner_id))).sort((a,b)=>b.acquired_on.localeCompare(a.acquired_on))
 return <>
 <PageTitle title="客户跟进" sub={can('customer')?undefined:'只读'}>{can('customer')&&<Btn variant="primary" onClick={()=>show('newClient')}><Plus size={17}/>线下建档</Btn>}</PageTitle>
 <section className="card"><div className="tabbar"><Tabs value={scope} on={v=>{select(v);pick('')}} items={[
 ['all','全部客户 '+d.customers.length],['new','待接收 '+unassigned.length],['remind','到期跟进 '+reminder.length]]}/><span className="muted">按当前负责人查看</span></div>
 <div className="table-tools"><div className="inline">
 <Find value={q} on={search} placeholder="搜索客户 / 联系人"/>
 <Select value={stage} on={pick} items={d.stages} placeholder="全部状态" aria-label="跟进状态"/>
 <Select value={bucket} on={group} items={d.buckets} placeholder="全部分类" aria-label="预算分类"/>
 </div><span className="muted">{visible.length} 家客户</span></div>
 <Table id="clients" rows={visible} rowKey={r=>r.id} onRow={r=>show('client',r.id)}
 columns={[
 {title:'客户 / 联系人',sort:r=>r.name,render:r=><Pair head={r.name} sub={r.contact||r.phone_mask||'未补联系人'}/>},
 {title:'来源',render:r=>r.source},{title:'跟进人',sort:r=>staff(r.owner_id),render:r=>staff(r.owner_id)},
 {title:'预算分类',render:r=>r.bucket},{title:'最近联系',render:r=>d.follows.find(i=>i.customer_id===r.id)?.date||'—'},
 {title:'下次跟进',sort:r=>r.next_on,render:r=><span className={r.next_on&&r.next_on<=d.today?'orange':''}>{r.next_on||'—'}</span>},
 {title:'状态',render:r=><StateTag>{r.stage}</StateTag>},
 {title:'',render:()=><ChevronRight size={15}/>,cl:'chev-col'}]}
 empty={<Empty title="当前没有对应客户" help="可切换分类或搜索其他联系人"/>}/>
 </section><div className="footline"><span><Info size={14}/>线上客户由运营分配，线下建档不增加询盘</span></div>
 </>
}

export function Cash(){
 const {data:d,show,staff,can}=useApp()
 const [q,search]=useState(''),[tab,set]=useState('all')
 const rows=d.payments.filter(p=>p.posted_on.slice(0,7)===d.month)
 const [mode,period]=useState('current'),history=tab==='pool'&&mode==='closing'
 const current=tab==='pool'?d.payments.filter(p=>(history?p.closing_available||0:p.available)>0):rows.filter(p=>tab==='all'||(tab==='refund'?p.amount<0:p.amount>0))
 const contracts=new Map(d.cash_orders.map(o=>[o.id,o]))
 const visible=current.filter(p=>isMatch(q,p.number,p.payer,...p.splits.flatMap(a=>{
  const o=contracts.get(a.sale_id);return [o?.number,o?.unit,o?.name]
 })))
 const s=d.totals
 const balances=d.cash_balance
 const balance=balances?.current??sum(d.payments,p=>p.available)
 return <>
 <PageTitle title="财务回款" period sub={can('receipt')?undefined:'只读'}>{can('receipt')&&<Btn variant="primary" onClick={()=>show('newReceipt')}><Plus size={17}/>登记到账</Btn>}</PageTitle>
 <div className="metrics">
  <Metric title="本月净到账" value={s.net_received} icon={<Wallet size={17}/>} note="含本月退款" stat={'¥ '+cash(-sum(rows.filter(p=>p.amount<0),r=>r.amount))} onClick={()=>set('all')}/>
  <Metric title="本月已分配" theme="blue" value={s.allocated} icon={<ListChecks size={17}/>} note="本月未分配净额" stat={'¥ '+cash(s.unassigned)} onClick={()=>set('all')}/>
  <Metric title="当前待分配余额" theme="amber" value={balance} icon={<Clock3 size={17}/>} note="全部月份" stat={d.payments.filter(p=>p.available>0).length+' 笔'} onClick={()=>{period('current');set('pool')}}/>
 </div>
 <section className="card"><div className="tabbar"><Tabs value={tab} on={set} items={[['all','全部流水'],['cash','收款'],['refund','退款'],['pool','跨月待分配']]}/><Protected/></div>
 {tab==='pool'&&balances&&<div className="cash-balance-panel">
   <div className="balance-equation" aria-label="跨月余额核对">
    <span>期初余额<b>¥ {cash(balances.opening)}</b></span>
    <i>{balances.movement<0?'−':'+'}</i>
    <span>本月净{balances.movement<0?'减少':'增加'}<b>¥ {cash(Math.abs(balances.movement))}</b></span>
    <i>=</i>
    <span>月末待分配<b>¥ {cash(balances.closing)}</b></span>
   </div>
   <Tabs small value={mode} on={period} items={[['current','当前 '+balances.current_count+' 笔'],['closing',d.month+' 月末 '+balances.closing_count+' 笔']]}/>
  </div>}
 <div className="table-tools cash-search"><Find value={q} on={search} placeholder="付款方、客户、流水号或合同号"/><span className="muted">{visible.length} 笔流水</span></div>
 {history&&<div className="cash-balance-note">按所选月末查看。后续月份的退款会改变当前余额，实际可分配金额以流水详情为准。</div>}
 <Table id="payments" rows={visible} rowKey={p=>p.id} onRow={p=>show('receipt',p.id)} columns={[
  {title:'到账日',render:p=><time>{p.posted_on}</time>,sort:p=>p.posted_on},
  {title:'付款方 / 流水号',render:p=><Pair head={p.payer} sub={<><span className="mobile-cash-date">{p.posted_on.slice(5)} · </span>{p.number}</>}/>},
  {title:'关联合同',render:p=>p.splits.length?(contracts.get(p.splits[0].sale_id)?.number||'—')+(p.splits.length>1?' 等 '+p.splits.length+' 笔':''):'—'},
  {title:tab==='pool'?history?'月末待分配':'当前待分配':'流水金额',amount:true,sort:p=>tab==='pool'?history?p.closing_available||0:p.available:p.amount,
   render:p=><b className={p.amount<0?'orange':''}>{cash(tab==='pool'?history?p.closing_available||0:p.available:p.amount)}</b>},
  {title:tab==='pool'?'原收款':'已分配',amount:true,calc:true,render:p=>cash(tab==='pool'?p.amount:sum(p.splits,a=>a.amount))},
  {title:tab==='pool'?(history?'当前待分配':'月末待分配'):'可分配',amount:true,calc:true,render:p=>cash(tab==='pool'&&!history?p.closing_available||0:p.available)},
  {title:history?'当前状态':'状态',cl:'status-col',render:p=><StateTag>{p.amount<0?'退款':p.available?'待分配':p.refundable===0?'已退清':'已分配'}</StateTag>},
  {title:'',render:()=><ChevronRight size={15}/>,cl:'chev-col'}]}
 empty={<Empty title={tab==='pool'?(history?'所选月末没有待分配的收款':'当前没有待分配的收款'):'当前月份没有匹配的流水'}/>}/>
 </section><div className="footline"><span><Info size={14}/>按到账日统计，选择原流水可以登记退款</span><span>金额单位为元</span></div>
 </>
}
export function Drafts(){
 const {data:d,show,assistant,can}=useApp()
 const [tab,set]=useState("待确认")
 const visible=d.drafts.filter(i=>i.status===tab)
 return <>
 <WorkspaceTitle title="录入草稿">
  {!can('draft')&&<small>只读</small>}
  {can('entry')&&<Btn variant="primary" onClick={()=>assistant('auto')}><AssistantMark size={18}/>智能录入</Btn>}
 </WorkspaceTitle>
 <div className="directory-body">
 <section className="draft-list"><div className="tabbar"><Tabs value={tab} on={set} items={['待确认','已确认','已放弃'].map(s=>[s,s+' '+d.drafts.filter(i=>i.status===s).length])}/><span className="muted">仅本人可见</span></div>
 <Table rows={visible} rowKey={r=>r.id} onRow={r=>{
  if(r.status==='已确认'&&r.result)show(r.kind,r.result.ids[0])
  else assistant(r.kind,r.id)
 }}
 columns={[{title:'创建时间',render:r=>when(r.created_at),sort:r=>r.created_at},
 {title:'业务类型',render:r=><b>{r.kind==='slip'?'成交报单':r.kind==='order'?'登记订单':'线上询盘'}</b>},
 {title:'记录',render:r=>r.count+' 条'},{title:'来源',render:r=>origins[r.origin]},
 {title:'解析方式',render:r=>r.model_name},{title:'状态',render:r=><StateTag>{r.status}</StateTag>},
 {title:'',render:r=><ChevronRight size={15}/>,cl:'chev-col'}]} empty={<Empty title={'没有'+tab+'的草稿'} help="解析结果可在这里继续核对"/>}/>
 </section><div className="footline"><span><Info size={14}/>只保留提取字段。未确认的草稿不计入任何报表。</span></div></div></>
}
