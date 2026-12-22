import {useState,useEffect,ReactNode} from 'react'
import {BadgeCheck,ChartColumn,ChevronRight,Clock3,FileText,Goal,Info,Plus,SquarePen,Table2,TrendingUp,Wallet} from 'lucide-react'
import {Stats,Order,useApp,asMsg,cash,compact,matchOrder,monthCn,payLabel,pct,sum,isMatch,when} from './domain'
import {Applied,Btn,Empty,Filters,Find,Locked,Metric,PageTitle,Pair,Protected,Select,SmartBtn,StateTag,Table,Tabs,Notice,Column,PendingMonths} from './ui'
import './sales.css'

const salesTabs:[string,ReactNode][]=[
 ['daily',<><FileText size={16}/>每日下单登记</>],
 ['details',<><Table2 size={16}/>汇总明细表</>],
 ['manager',<><ChartColumn size={16}/>艾总看的汇总表</>]
]

function Indicators(){
 const {data:d,show,filter,can}=useApp()
 const s=d.totals
 const drill=(kind:string)=>can('view_orders')&&(kind!=='cash'||can('view_cash'))?()=>show('numbers',kind):undefined
 const open=d.orders.filter(o=>matchOrder(o,filter)&&o.due_end).length
 return <div className="metrics">
 <Metric title={s.changes!==0?"本月业绩（含调整）":"本月签约额"} icon={<TrendingUp size={18}/>} value={s.sales} note={can('view_goals')?'销售目标 '+compact(s.target):'已审核合同'} stat={can('view_goals')?pct(s.sales,s.target):s.approved+' 笔'} progress={can('view_goals')&&s.target?s.sales/s.target:undefined} onClick={drill('sales')}/>
 <Metric title="本月回款" theme="blue" icon={<Wallet size={17}/>} value={s.cash} note={can('view_budgets')?'回款预算 '+compact(s.cash_budget):'按到账月汇总'} stat={can('view_budgets')?pct(s.cash,s.cash_budget):null} progress={can('view_budgets')&&s.cash_budget?s.cash/s.cash_budget:undefined} onClick={drill('cash')}/>
 <Metric title="期末未收" theme="amber" icon={<Clock3 size={17}/>} value={s.due} note={can('view_orders')?'待收订单':'截至当月末'} stat={can('view_orders')?open+' 笔':null} onClick={drill('due')}/>
 </div>
}
export function Sales(){
 const {data:d,can,show,route,tab:requested,setTab,go,filter,guard}=useApp()
 const [q,search]=useState(''),[status,choose]=useState('')
 const tabs=salesTabs.filter(([key])=>['read','edit'].includes(d.access[key]))
 const overview=route==='insights'
 const tab=overview?(can('overview')?'insights':undefined):tabs.find(([key])=>key===requested)?.[0]??tabs[0]?.[0]
 useEffect(()=>{
   if(requested==='pending'&&tab==='daily'){choose('待审核');search('');setTab('daily')}
 },[requested,tab,setTab])
 if(!tab)return <Empty title="暂无可查看的报表"/>
 const s=d.totals
 const title=overview?'经营总览':'销售台账'
 const rows=d.orders.filter(o=>o.signed_on.slice(0,7)===d.month&&matchOrder(o,filter))
 const visible=rows.filter(o=>(status==='全部订单'||(status?payLabel(o)===status:o.status==='已审核'))&&isMatch(q,o.name,o.unit,o.number,o.lines.map(l=>l.product).join('')))
 const others=rows.filter(o=>o.status!=='已审核')
 const cross=s.prior_cash,advance=s.advance_cash
 function selectTab(t:string){if(t!==tab)guard(()=>{setTab(t);search('');choose('')})}
 return <>
 <PageTitle title={title} period sub={d.access[tab]==='read'?'只读':undefined}>
  {tab==='daily'&&can('order')?<><SmartBtn kind="order"/><Btn variant="primary" onClick={()=>show('newOrder')}><Plus size={18}/>登记订单</Btn></>:can('plan')?<Btn variant="primary" onClick={()=>go('plans')}><Goal size={17}/>设置目标</Btn>:null}
 </PageTitle>
 <Applied/><Indicators/>
 <section className={'card ledger ledger-'+tab}>
  <div className="tabbar">
   {overview?<h3>近半年经营趋势</h3>:<Tabs value={tab} on={selectTab} items={tabs}/>}
   <Protected/>
  </div>
  {tab==='daily'&&<>
   <div className="table-tools">
    <div className="inline">
     <Find value={q} on={search} placeholder="客户或合同号"/>
     <Select className="short" value={status} on={choose} placeholder="已审核" aria-label="订单状态" items={['全部订单','部分回款','已结清','待回款','待审核','已退回']}/>
     <Filters/>
    </div>
    {others.length>0&&<button type="button" className="pending-link" onClick={()=>choose((status==='待审核'||status==='已退回')?'':s.pending?'待审核':'已退回')}><span/>{s.pending} 笔待审核{others.length>s.pending?' · '+(others.length-s.pending)+' 笔退回':''}<ChevronRight size={14}/></button>}
   </div>
   {(cross!==0||advance!==0)&&<div className="cash-period-note">
    <Info size={14}/><span>{cross!==0&&<span>本月回款含往期订单 ¥{cash(cross)}</span>}
    {advance!==0&&<span>{cross!==0?'，另有':''}后续签约订单预收 ¥{cash(advance)}</span>}。下表按签约月列单。</span>
   </div>}
   <Daily rows={visible}/>
  </>}
  {tab==='details'&&<>
   <div className="table-tools"><div className="inline"><Find value={q} on={search} placeholder="搜索客户"/><Filters/></div><span className="muted">按客户汇总 · 金额单位为元</span></div>
   <Details q={q}/>
  </>}
  {(tab==='manager'||overview)&&<Manager key={tab} overview={overview}/>}
  {tab!=='daily'&&<MonthlyNote key={tab+d.month} table={tab}/>}
 </section>
 {(tab==='manager'||overview)&&<Channels/>}
 <div className="footline">
 <span><BadgeCheck size={14}/>{tab==='daily'?'按签约月查看，已收截至本月末':'销售按签约月，回款按到账月'}</span>
 <span><span className="compact-protect"><Protected/></span>金额单位为元</span>
 </div>
 {s.changes!==0&&<div className="adjust-note"><Notice>本月签约 ¥{cash(s.sales-s.changes)}，本月调整 ¥{cash(s.changes)}。{can('view_orders')?'点击上方业绩查看明细。':''}</Notice></div>}
 </>
}
function MonthlyNote({table}:{table:string}){
 const {data:d,submit,refresh,guard}=useApp()
 const note=d.notes[table]
 const [draft,edit]=useState<{version:number;text:string}>()
 const [busy,setBusy]=useState(false),[error,fail]=useState('')
 const editable=d.access[table]==='edit'
 const version=note?.version??0
 const start=()=>{edit({version,text:note?.text||''});fail('')}
 async function save(){
  if(!draft||busy||!editable||draft.version!==version)return
  setBusy(true);fail('')
  try{
   await submit('table_note',{table,month:d.month,...draft})
   edit(undefined)
  }catch(e){fail(asMsg(e));void refresh()}finally{setBusy(false)}
 }
 if(!editable&&!note?.text)return null
 return <div className="monthly-note" data-unsaved={!!draft&&draft.text!==(note?.text||'')}>
  <div className="between">
   <div className="inline"><b>月度备注</b>{note?.text&&<span>{note.author} · {when(note.at)}</span>}</div>
   {editable&&!draft&&<Btn variant="link" onClick={start}><SquarePen size={14}/>{note?.text?'编辑备注':'添加备注'}</Btn>}
  </div>
  {draft&&editable?<><textarea className="control" aria-label="月度备注" autoFocus maxLength={400} rows={3} value={draft.text} placeholder="补充本月情况，例如大额调整原因" disabled={busy} onChange={e=>{edit({...draft,text:e.target.value});fail('')}}/>
    {draft.version!==version?<Notice kind="warn">备注已更新，请先复制需要保留的文字。<Btn variant="link" onClick={start}>载入新版</Btn></Notice>:error&&<Notice kind="error">{error}</Notice>}
    <div className="between"><small>{draft.text.length} / 400</small><div className="actions">
      <Btn variant="ghost" disabled={busy} onClick={()=>guard(()=>edit(undefined))}>取消</Btn>
      <Btn variant="primary" busy={busy} disabled={draft.version!==version||draft.text.trim()===(note?.text||'')} reason={draft.version!==version?'备注已被更新，请载入新版':'备注内容尚未更改'} onClick={save}>保存备注</Btn>
    </div></div>
  </>:note?.text&&<p>{note.text}</p>}
 </div>
}
function Daily({rows}:{rows:Order[]}){
 const {show,staff,can}=useApp()
 const good=rows.filter(o=>o.status==='已审核')
 const pending=rows.length-good.length
 const columns:Column<Order>[]=[
  {title:'签约日',render:o=><time title={o.signed_on}>{o.signed_on.slice(5)}</time>,sort:o=>o.signed_on,cl:'date-col'},
  {title:'客户 / 合同编号',render:o=><Pair head={o.name} sub={o.number}/>,sort:o=>o.name,cl:'name-col'},
  {title:'成交销售',render:o=>staff(o.owner_id),cl:'seller-col',sort:o=>staff(o.owner_id)},
  {title:'产品',render:o=><span title={o.lines.map(l=>l.product).join('、')}>{o.lines[0]?.product}{o.lines.length>1?' +'+(o.lines.length-1):''}</span>,cl:'product-col'},
  {title:'合同金额',render:o=><b>{cash(o.amount)}</b>,sort:o=>o.amount,amount:true},
  {title:<Locked>累计已收</Locked>,render:o=>cash(o.status==='已审核'?o.paid_end:null),sort:o=>o.paid_end,calc:true,amount:true},
  {title:<Locked>未收金额</Locked>,render:o=><span className={o.due_end?'orange':'muted'}>{cash(o.due_end)}</span>,sort:o=>o.due_end,amount:true,calc:true},
  {title:'回款状态',render:o=><StateTag>{payLabel(o)}</StateTag>,cl:'status-col'},
  {title:'',render:()=><ChevronRight size={15}/>,cl:'chev-col'}
 ]
 return <Table id="daily2" rows={rows} rowKey={o=>o.id} columns={columns} onRow={o=>show('order',o.id)}
  empty={<Empty title="没有符合条件的订单" help="可以切换月份、清除筛选或查看待审核订单" action={can('order')&&<Btn onClick={()=>show('newOrder')}><Plus size={15}/>登记订单</Btn>}/>}
  footer={<><td>合计</td><td>{rows.length} 笔订单</td><td className="seller-col"></td><td className="product-col"></td>
  <td className="num">{cash(sum(rows,o=>o.amount))}</td><td className="num">{good.length?cash(sum(good,o=>o.paid_end)):'—'}</td><td className="num orange">{good.length?cash(sum(good,o=>o.due_end)):'—'}</td>
  <td className="status-col">{pending>0&&<small>{pending} 笔未计业绩</small>}</td><td className="chev-col"/></>}/>
}
function Details({q}:{q:string}){
 const {data:d,customer,show,can}=useApp()
 const visible=d.details.filter(c=>isMatch(q,customer(c.customer_id)))
 const products=d.products,budgets=can('view_budgets')
 return <Table id="details" rows={visible} rowKey={r=>r.customer_id} onRow={can('view_clients')?r=>show('client',r.customer_id):undefined}
 columns={[
  {title:'客户名称',priority:0,sort:r=>customer(r.customer_id),render:r=><Pair head={customer(r.customer_id)} sub={budgets&&(r.bucket||'本月无预算')}/>},
  ...products.map(p=>({title:p,amount:true,render:(r:Stats)=>cash(r.products[p]),sort:(r:Stats)=>r.products[p]})),
  {title:<Locked>合计</Locked>,priority:1,amount:true,calc:true,render:r=><b>{cash(r.sales)}</b>,sort:r=>r.sales},
  ...(budgets?[{title:'预算回款',amount:true,render:(r:Stats)=>cash(r.cash_budget),sort:(r:Stats)=>r.cash_budget}]:[]),
  {title:<Locked>实际回款</Locked>,priority:2,amount:true,calc:true,render:r=>cash(r.cash),sort:r=>r.cash},
  ...(budgets?[{title:'回款差异',amount:true,calc:true,render:(r:Stats)=><span className={r.cash<(r.cash_budget||0)?'orange':''}>{r.cash_budget==null?'—':cash(r.cash-r.cash_budget)}</span>}]:[]),
  {title:'',render:()=>can('view_clients')&&<ChevronRight size={15}/>,cl:'chev-col'}
 ]}
 footer={<><td>合计 · {visible.length} 家</td>{products.map(p=><td key={p} className="num">{cash(sum(visible,r=>r.products[p]))}</td>)}
 <td className="num">{cash(sum(visible,r=>r.sales))}</td>
 {budgets&&<td className="num">{visible.some(c=>c.cash_budget!=null)?cash(sum(visible,r=>r.cash_budget)):'—'}</td>}
 <td className="num">{cash(sum(visible,r=>r.cash))}</td>
 {budgets&&<td className="num">{visible.every(r=>r.cash_budget!=null)?cash(sum(visible,r=>r.cash-(r.cash_budget||0))):'—'}</td>}<td className="chev-col"/></>}/>
}
function Manager({overview}:{overview:boolean}){
 const {data:d,staff,refresh,show,can}=useApp()
 const [mode,set]=useState(overview?'time':'people')
 const series=overview?d.trend:d.trend.filter(t=>t.sales||t.cash||t.target!=null||t.cash_budget!=null||t.month===d.month)
 const drill=mode==='time'||can('view_orders')
 const items:(Stats&{owner_id?:string;team?:string;month?:string})[]=mode==='people'?d.people:series
 return <>
 <div className="table-tools"><div className="inline">{!overview&&<Tabs small value={mode} on={set} items={[['people','按人员'],['time','按月份']]}/>}<Filters/></div><span className="muted">仅统计已审核合同</span></div>
 <Table key={mode} rows={items} id={'manager-'+mode} rowKey={o=>o.owner_id||o.month!} onRow={drill?r=>r.month?void refresh(r.month):show('numbers','sales',{owner:r.owner_id}):undefined} columns={[
 {title:mode==='people'?'成交销售':'月份',render:r=>r.month?<b>{monthCn(r.month)}</b>:<Pair head={staff(r.owner_id)} sub={r.team}/>},
 ...(can('view_goals')?[{title:'销售目标',amount:true,render:(r:Stats)=>cash(r.target)}]:[]),
 {title:'实际销售额',priority:20,amount:true,calc:true,render:r=><b className="teal">{cash(r.sales)}</b>,sort:r=>r.sales},
 ...(can('view_goals')?[{title:'完成率',amount:true,render:(r:Stats)=>pct(r.sales,r.target)}]:[]),
 ...(can('view_budgets')?[{title:'预算回款',amount:true,render:(r:Stats)=>cash(r.cash_budget)}]:[]),
 {title:'实际回款',priority:20,amount:true,calc:true,render:r=>cash(r.cash),sort:r=>r.cash},
 ...(can('view_budgets')?[{title:'回款预算达成率',amount:true,render:(r:Stats)=>pct(r.cash,r.cash_budget)}]:[]),
 {title:'期末未收',amount:true,render:r=><span className="orange">{cash(r.due)}</span>,sort:r=>r.due},
 {title:'',render:()=>drill&&<ChevronRight size={15}/>,cl:'chev-col'}
 ]}/>
 </>
}
function Channels(){
 const {data:d,show,can}=useApp()
 const rows=d.channels
 const negative=d.products.some(k=>d.totals.products[k]<0)
 const maxChange=Math.max(1,...d.products.map(k=>Math.abs(d.totals.products[k])))
 const adjusted=rows.some(r=>r.changes!==0)
 return <div className="below-grid">
  <section className="card">
   <div className="card-heading"><h3>{adjusted?'渠道业绩':'签约来源'}</h3><span>按主渠道归集</span></div>
   <Table rows={rows} rowKey={r=>r.channel} onRow={can('view_orders')?r=>show('numbers','sales',{channel:r.channel}):undefined} columns={[
    {title:'来源',render:r=><b>{r.channel}</b>},
    ...(can('view_inquiries')?[{title:'有效询盘',amount:true,render:(r:Stats)=>r.effective}]:[]),
    {title:'订单',amount:true,render:r=>r.approved},
    {title:adjusted?'当月业绩':'签约额',amount:true,render:r=>cash(r.sales)},
    {title:adjusted?'其中调整':'销售占比',amount:true,render:r=>adjusted?cash(r.changes):pct(r.sales,d.totals.sales)},
   ]}/>
  </section>
  <section className="card product-breakdown"><div className="card-heading"><h3>产品构成</h3><span>{negative?'左侧为负，右侧为正':'按净额'}</span></div>
   {d.products.map(k=>{
     const n=d.totals.products[k]
     const extent=negative?50*Math.abs(n)/maxChange:Math.min(100,d.totals.sales?100*n/d.totals.sales:0)
     return <div className={'bar-row'+(n<0?' reduction':'')} key={k}>
      <div className="between"><b>{k}</b><span>¥ {cash(n)}</span></div>
      <div className={'track'+(negative?' signed-track':'')}><i style={{width:extent+'%',marginLeft:negative?(n<0?50-extent:50)+'%':0}}/></div>
     </div>
   })}
   <div className="product-foot">{d.totals.approved} 笔已审，含 {d.totals.repeat} 笔复购</div>
  </section>
 </div>
}
export function Approval(){
 const {data:d,show,staff,can}=useApp()
 const [status,set]=useState('待审核'),[q,search]=useState('')
 if(!can('view_approval'))return <Empty title="暂无可查看的订单"/>
 const orders=d.review_orders.filter(r=>r.signed_on.slice(0,7)===d.month)
 const pending=d.review_orders.filter(o=>o.status==='待审核')
 const monthPending=pending.filter(o=>o.signed_on.slice(0,7)===d.month)
 const visible=orders.filter(o=>o.status===status&&isMatch(q,o.name,o.number,o.unit,staff(o.owner_id)))
 const contracts=new Map(d.contract_orders.map(o=>[o.id,o]))
 return <>
 <PageTitle title="订单审核" period sub={can('approve')?undefined:'只读'}/>
 <div className="approval-summary">
  <div><span>本月待审核</span><strong>{monthPending.length} 笔</strong></div>
  <div><span>本月待审金额</span><strong>¥ {cash(sum(monthPending,o=>o.amount))}</strong></div>
  <div><span>全部月份待审</span><strong>{pending.length} 笔</strong></div>
 </div>
 <PendingMonths dates={pending.map(r=>r.signed_on)} label="待审核" onSwitch={()=>{set('待审核');search('')}}/>
 <section className="card"><div className="tabbar"><Tabs value={status} on={set} items={['待审核','已审核','已退回'].map(k=>[k,k+' '+orders.filter(o=>o.status===k).length])}/><Find value={q} on={search} placeholder="搜索订单或销售"/></div>
 <Table id="review" rows={visible} rowKey={o=>o.id} onRow={o=>show('order',o.id)}
 columns={[
 {title:'签约日',render:o=>o.signed_on,sort:o=>o.signed_on},
 {title:'客户 / 合同编号',render:o=><Pair head={o.name} sub={o.number}/>},
 {title:'签约主体',render:o=>o.unit},{title:'成交销售',render:o=>staff(o.owner_id)},
 {title:'合同金额',render:o=><b>{cash(o.amount)}</b>,amount:true,sort:o=>o.amount},
 {title:'审核状态',render:o=><StateTag>{o.status}</StateTag>,cl:'status-col'},
 ...(status==='已审核'&&can('view_contracts')?[{title:'成交表',render:(o:Order)=>{
   const contract=contracts.get(o.id)
   const match=contract?.deal?.match
   return contract?<Btn variant="link" onClick={event=>{event.stopPropagation();show('deal',o.id)}}>{match?.verified?'已核对':match?.state==='multiple'?'待选择询盘':'待运营核对'}<ChevronRight size={14}/></Btn>:'—'
 }}]:[]),
 {title:'',render:()=><ChevronRight size={15}/>,cl:'chev-col'}]}
 empty={<Empty title={q?'未找到匹配的订单':'本月没有'+status+'的订单'} help={q?'请检查合同号、销售姓名或清除搜索。':undefined}/>}/>
 </section>
 <div className="footline"><span><Info size={14}/>审核通过后按合同签订月自动同步到成交表</span><span>{visible.length} 笔 · ¥ {cash(sum(visible,o=>o.amount))}</span></div>
 </>
}
export function Plans(){
 const {data:d,show,sellers,staff,customer,can}=useApp()
 const goals=can('view_goals'),budgets=can('view_budgets')
 if(!goals&&!budgets)return <Empty title="暂无可查看的计划"/>
 const title=goals&&budgets?'目标与预算':goals?'销售目标':'客户月度预算'
 const monthly=d.budgets.filter(b=>b.month===d.month)
 const targets=d.goals.filter(g=>g.month===d.month)
 const refs=d.customer_refs.length?d.customer_refs:d.customers
 const totals=(id:string,key:'sales'|'cash')=>{
  const entries=monthly.filter(b=>b.owner_id===id&&b[key]!=null)
  return entries.length?cash(sum(entries,b=>b[key])):'—'
 }
 const columns:Column<(typeof sellers)[number]>[]=[
  {title:'姓名',priority:0,render:u=><b>{u.name}</b>},{title:'分组',render:u=>u.team},
  {title:'销售目标',priority:1,amount:true,render:u=>cash(targets.find(r=>r.owner_id===u.id)?.target)}
 ]
 if(d.access.manager!=='hidden'||can('overview'))columns.push({title:'实际销售',priority:2,amount:true,calc:true,render:u=>cash(d.people.find(r=>r.owner_id===u.id)?.sales||0)})
 if(budgets)columns.push(
  {title:'预算收入',amount:true,render:u=>totals(u.id,'sales')},
  {title:'预算回款',amount:true,render:u=>totals(u.id,'cash')})
 if(can('plan'))columns.push({title:'',render:()=><ChevronRight size={15}/>,cl:'chev-col'})
 const budgetColumns:Column<(typeof monthly)[number]>[]=[
  {title:'客户',priority:0,render:b=><b>{customer(b.customer_id)}</b>},{title:'销售',render:b=>staff(b.owner_id)},{title:'分类',render:b=><StateTag>{b.bucket}</StateTag>},
  {title:'预算收入',priority:2,amount:true,render:b=>cash(b.sales)},{title:'预算回款',priority:1,amount:true,render:b=>cash(b.cash)}
 ]
 if(can('budget'))budgetColumns.push({title:'',render:b=>refs.some(c=>c.id===b.customer_id&&c.owner_id===b.owner_id)?
  <Btn variant="link" onClick={()=>show('budget',b.customer_id)}>编辑预算</Btn>:<span className="muted">历史记录</span>})
 return <>
 <PageTitle title={title} period>{can('plan')&&<Btn variant="primary" onClick={()=>show('goal')}><Plus size={17}/>设置目标</Btn>}</PageTitle>
 {goals&&<section className="card">
  <div className="card-heading"><h3>销售目标</h3><span>{can('plan')?'点击人员调整当月目标':'只读'}</span></div>
  <Table rows={sellers.filter(u=>u.role!=='owner'||targets.some(g=>g.owner_id===u.id))} rowKey={u=>u.id} onRow={can('plan')?u=>show('goal',u.id):undefined} columns={columns}/>
 </section>}
 {budgets&&<section className={'card'+(goals?' spaced':'')}>
  <div className="card-heading budget-heading"><h3>客户月度预算</h3>{can('budget')?
   <Select aria-label="选择客户填预算" placeholder={refs.length?'选择客户填预算':'暂无可选客户'} value="" disabled={!refs.length}
    items={refs.map(c=>[c.id,c.name+' · '+staff(c.owner_id)])} on={id=>{if(id)show('budget',id)}}/>:<span>只读</span>}</div>
  <Table rows={monthly} rowKey={b=>b.id} columns={budgetColumns}/>
 </section>}
 </>
}