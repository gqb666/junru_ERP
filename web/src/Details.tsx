import {useState} from 'react'
import {ArrowLeftRight,ArrowRight,Check,ChevronRight,Clipboard,Eye,EyeOff,FileCheck2,History,MessageCircle,Phone,Plus,SquarePen,Trash2,UserRoundCheck,Wallet,X} from 'lucide-react'
import {useApp,Panel,cash,asMsg,api,matchOrder,monthCn,origins,payLabel,when,sum,fresh,Order,Payment,Inquiry} from './domain'
import {Body} from './Panels'
import {Btn,Empty,Field,FormSection,IconBtn,KeyValue,Notice,Pair,Select,StateTag} from './ui'
import {inquiryPlatforms} from './Editors'
function PhoneValue({id,mask,kind}:{id:string;mask?:string;kind:string}){
 const {notice,data:d}=useApp(),[number,set]=useState(''),[busy,start]=useState(false)
 if(!mask)return <>未留</>
 const canSee=kind==='customer'?d.rights.includes('customer'):!['finance','admin','manager'].includes(d.identity.role)
 async function toggle(){
   if(number){set('');return}
   start(true)
   try{const r=await api('contact',{id,kind});set(r.phone);setTimeout(()=>set(''),30000)}catch(e){notice(asMsg(e),true)}finally{start(false)}
 }
 return <span className="inline phone">{number||mask}{canSee&&<IconBtn disabled={busy} label={number?'隐藏电话':'查看电话'} onClick={toggle}>{number?<EyeOff size={15}/>:<Eye size={15}/>}</IconBtn>}</span>
}
function Missing(){return <Body><Empty title="记录已变更或不在当前权限内" help="关闭此面板后刷新数据"/></Body>}
export function OrderPanel({id}:{id:string}){
 const {data:d,staff,show,submit,can,close}=useApp()
 const [reject,set]=useState(false),[reason,type]=useState(''),[busy,start]=useState(false),[error,fail]=useState(''),[key,renew]=useState(fresh)
 const o=d.orders.find(o=>o.id===id)||d.review_orders.find(o=>o.id===id)
 if(!o)return <Missing/>
 const approved=o.status==='已审核',approve=can('approve')&&o.status==='待审核'
 const contract=approved&&can('view_contracts')?d.contract_orders.find(row=>row.id===id):undefined
 const match=contract?.deal?.match
 const c=d.customers.find(c=>c.id===o.customer_id)
 const iq=d.inquiries.find(i=>i.id===(match?match.selected_id:o.inquiry_id))
 async function review(decision:string){
  if(!o||busy)return
  if(decision==='reject'&&!reason.trim()){fail('请填写退回原因');return}
  start(true);fail('')
  try{await submit('review',{id,version:o.version,decision,reason:decision==='reject'?reason:''},key);close()}
  catch(e){fail(asMsg(e))}finally{start(false)}
 }
 return <Body error={error} actions={approve?reject?<><Btn variant="ghost" disabled={busy} onClick={()=>{set(false);fail('')}}>取消</Btn><Btn variant="danger" busy={busy} onClick={()=>review('reject')}>确定退回</Btn></>:
 <><Btn disabled={busy} onClick={()=>set(true)}>退回修改</Btn><Btn variant="primary" busy={busy} onClick={()=>review('approve')}><Check size={17}/>审核通过</Btn></>:
 o.status==='已退回'&&can('order')?<Btn variant="primary" onClick={()=>show('newOrder',id,{edit:true})}>修改后重新提交</Btn>:
 approved&&can('approve')?<Btn onClick={()=>show('change',id)}>登记合同调整</Btn>:undefined}>
 <div className="order-layout"><div className="doc-primary">
 <div className="detail-hero">
  <div className="between"><span>{o.number}</span><StateTag>{o.status}</StateTag></div>
  <h2>{o.name}</h2>
  <strong>¥ {cash(o.current)}</strong>
  {approved&&<div className="detail-sums"><span>累计已收 <b>¥ {cash(o.paid)}</b></span><span>当前未收 <b>¥ {cash(o.open)}</b></span></div>}
 </div>
 {contract&&<div className="between">
  <StateTag tone={match?.verified?'green':'amber'}>{match?.verified?'已核对':match?.state==='multiple'?'待选择询盘':'待运营核对'}</StateTag>
  <Btn variant="link" onClick={()=>show('deal',id)}>查看成交资料<ChevronRight size={15}/></Btn>
 </div>}
 {o.status==='已退回'&&<Notice kind="warn">退回原因　{o.review_note}</Notice>}
 {approve&&reject&&<Field label="退回原因" required><textarea autoFocus value={reason} maxLength={250} onChange={e=>type(e.target.value)} className="control" rows={3} placeholder="说明需要补充或更正的内容"/></Field>}
 <FormSection title="合同信息" extra={c&&<Btn variant="link" onClick={()=>show('client',c.id)}>客户档案<ArrowRight size={14}/></Btn>}>
 <KeyValue rows={[
  ['合同签订日',o.signed_on],...(o.entered_at?[['首次录入',when(o.entered_at)] as [string,string]]:[]),
  ['签约主体',o.unit],['成交销售',staff(o.owner_id)+' · '+o.team],['付款方式',o.payment_terms||'—'],
  ...(o.channel?([['主渠道 / 类型',o.channel+' · '+o.category],['来源',origins[o.origin||'']||'—']] as [string,string][]):[]),
  ...(iq?([['关联询盘',<Btn variant="link" onClick={()=>show('inquiry',iq.id)}>{iq.account} · {iq.date}</Btn>]] as [string,React.ReactNode][]):[]),
  ...(o.note?[['备注',o.note] as [string,string]]:[])]}/>
 </FormSection>
 <FormSection title="产品明细" extra={<small>折前 / 净额</small>}>
 <div className="detail-lines">{o.lines.map((l,i)=><div key={i}><span>{l.product}</span><span>¥ {cash(l.gross)}</span><b>¥ {cash(l.net)}</b></div>)}
 <div className="total"><span>合同金额</span><span>{o.discount?'折扣 ¥ '+cash(o.discount):''}</span><b>¥ {cash(o.amount)}</b></div></div>
 </FormSection>
 {!!o.changes.length&&<FormSection title="合同调整">
 {o.changes.map(a=><div className="context-bar" key={a.id}><Pair head={a.reason} sub={a.effective_on+' · '+staff(a.actor_id)}/><b>¥ {cash(a.amount)}</b></div>)}</FormSection>}
 </div><div className="doc-related">
 {approved?can('view_cash')&&<FormSection title="已分配回款" extra={<StateTag>{o.open===0?'已结清':o.paid?'部分回款':'待回款'}</StateTag>}>
 {o.payments.length?<div className="preview-list">{o.payments.map((p,i)=><button key={i} disabled={!p.payment_id} onClick={()=>show('receipt',p.payment_id)}><Pair head={p.posted_on} sub={p.number}/><b>¥ {cash(p.amount)}</b>{p.payment_id&&<ChevronRight size={15}/>}</button>)}</div>:<p className="mini-help">暂无回款记录</p>}
 {o.paid>o.current&&<Notice kind="warn">已收超过调整后净额 ¥{cash(o.paid-o.current)}，请财务核对退款。</Notice>}</FormSection>:null}
 <FormSection title="审核进度">
  <ol className="doc-progress">
   <li><b>登记订单</b><span>{staff(o.owner_id)} · {o.entered_at?when(o.entered_at):'签约日 '+o.signed_on}</span></li>
   <li data-stage={o.status}><b>{approved?'审核通过':o.status}</b><span>{o.reviewed_at?staff(o.reviewed_by)+' · '+when(o.reviewed_at):'等待审核人处理'}</span></li>
   {approved&&<li><b>已同步成交表</b><span>签约归属 {monthCn(o.signed_on.slice(0,7))}</span></li>}
   {o.changes.map(a=><li key={a.id}><b>合同调整　¥ {cash(a.amount)}</b><span>{a.effective_on} · {staff(a.actor_id)}</span></li>)}
  </ol>
  {!approved&&<p className="mini-help">审核通过后计入 {monthCn(o.signed_on.slice(0,7))} 的业绩。</p>}
 </FormSection>
 </div></div>
 </Body>
}
function InquiryStore({i,returnAfterStore}:{i:Inquiry;returnAfterStore?:boolean}){
 const {data:d,submit,close}=useApp()
 const [store,setStore]=useState(i.store||''),[busy,setBusy]=useState(false),[error,setError]=useState('')
 const options=Array.from(inquiryPlatforms(d)).filter(([name,channel])=>channel===i.platform&&name!==channel).map(([name])=>name)
 if(!options.length)return null
 async function save(){
  if(busy||store===(i.store||''))return
  setBusy(true);setError('')
  try{await submit('inquiry_store',{id:i.id,version:i.version,store});if(returnAfterStore)close()}
  catch(e){setError(asMsg(e))}finally{setBusy(false)}
 }
 return <FormSection title="店铺 / 来源细分">
  <div className="between">
   <div style={{flex:1,minWidth:0}}><Select aria-label="询盘店铺" value={store} on={value=>{setStore(value);setError('')}} disabled={busy} items={options} placeholder="未记录店铺"/></div>
   <Btn variant="soft" busy={busy} disabled={store===(i.store||'')} reason="尚未更改店铺" onClick={save}>保存店铺</Btn>
  </div>
  {error?<Notice kind="error">{error}</Notice>:<p className="mini-help">登记店铺后，运营核对群报单时可从历史询盘带出。</p>}
 </FormSection>
}
export function InquiryPanel({id,returnAfterStore}:{id:string;returnAfterStore?:boolean}){
 const {data:d,staff,show,can}=useApp()
 const i=d.inquiries.find(i=>i.id===id)
 if(!i)return <Missing/>
 const parent=d.inquiries.find(a=>a.id===i.first_id)
 const customer=d.customers.find(c=>c.id===i.customer_id)
 const canEdit=can('inquiry_review')
 return <Body actions={(can('inquiry_review')||can('inquiry'))?<>{can('inquiry_review')&&<Btn onClick={()=>show('reviewInquiry',id)}>核对判定</Btn>}{can('inquiry')&&<Btn variant="primary" onClick={()=>show('newInquiry')}><Plus size={15}/>继续登记</Btn>}</>:undefined}>
 <div className="context-bar"><Pair head={i.account||'未留用户 ID'} sub={(i.store||i.platform)+' · '+i.date}/><StateTag>{i.status}</StateTag></div>
 {canEdit&&<InquiryStore key={i.id+'-'+i.version} i={i} returnAfterStore={returnAfterStore}/>}
 {i.reason&&<Notice kind={i.status==='待核'?'warn':'info'}>{i.reason}</Notice>}
 <KeyValue rows={[['获取平台',i.platform],['询盘日期',i.date],['用户 ID',i.account||'暂缺'],['联系电话',<PhoneValue kind="inquiry" mask={i.phone_mask} id={id}/>],
 ['分组',i.team],['跟进人员',staff(i.owner_id)],['接收状态',<StateTag>{i.assigned}</StateTag>],['录入方式',origins[i.origin]],['询盘号',i.id]]}/>
 {parent&&<FormSection title="关联首询"><div className="preview-list"><button onClick={()=>show('inquiry',parent.id)}><Pair head={parent.account} sub={(parent.store||parent.platform)+' · '+parent.date}/><ChevronRight size={15}/></button></div></FormSection>}
 {customer&&<FormSection title="跟进档案"><div className="preview-list"><button onClick={()=>show('client',customer.id)}><Pair head={customer.name} sub={customer.stage+' · '+staff(customer.owner_id)}/><ChevronRight size={15}/></button></div></FormSection>}
 </Body>
}
export function ClientPanel({id}:{id:string}){
 const {data:d,staff,show,can,notice,submit}=useApp(),[busy,start]=useState(false)
 const c=d.customers.find(c=>c.id===id)
 const orders=d.orders.filter(o=>o.customer_id===id)
 const budget=d.budgets.find(b=>b.month===d.month&&b.customer_id===id&&(!c||c.owner_id===b.owner_id))
 const inquiries=d.inquiries.filter(i=>i.customer_id===id)
 const notes=d.follows.filter(i=>i.customer_id===id)
 const edit=!!c&&can('customer')
 async function accept(){
   start(true)
   try{await submit('follow',{customer_id:id,version:c?.version,stage:'待跟进',content:'已接收客户',date:d.today})}catch(e){notice(asMsg(e),true)}finally{start(false)}
 }
 if(!c&&!orders.length)return <Missing/>
 return <Body actions={edit?<>{can('assign')&&<Btn variant="ghost" onClick={()=>show('assign',id)}>转派</Btn>}
 {can('order')&&<Btn onClick={()=>show('newOrder',undefined,{customer:id})}><Plus size={15}/>登记订单</Btn>}
 {c.stage==='待接收'?<Btn variant="primary" busy={busy} onClick={accept}><UserRoundCheck size={16}/>接收客户</Btn>:<Btn variant="primary" onClick={()=>show('follow',id)}><MessageCircle size={16}/>写跟进</Btn>}</>:undefined}>
 <div className="context-bar"><Pair head={c?.name||orders[0]?.name} sub={c?staff(c.owner_id)+' · '+c.team:'历史订单'}/>{c&&<StateTag>{c.stage}</StateTag>}</div>
 {c&&<KeyValue rows={[['联系人',c.contact||'未补充'],['联系电话',<PhoneValue id={id} kind="customer" mask={c.phone_mask}/>],['来源',c.source],['获取日期',c.acquired_on],['下次联系',c.next_on||'未安排']]}/>}
 {can('view_budgets')&&<FormSection title={monthCn(d.month)+'预算'} extra={c&&can('budget')&&<Btn variant="link" onClick={()=>show('budget',id)}><SquarePen size={14}/>填预算</Btn>}>
 <KeyValue rows={[['分类',budget?.bucket||c?.bucket||'待评估'],['预算收入',cash(budget?.sales)],['预算回款',cash(budget?.cash)]]}/></FormSection>}
 {inquiries.length>0&&<FormSection title="关联询盘"><div className="preview-list">{inquiries.map(i=><button key={i.id} onClick={()=>show('inquiry',i.id)}><Pair head={i.account||i.platform} sub={(i.store||i.platform)+' · '+i.date}/><StateTag>{i.status}</StateTag><ChevronRight size={15}/></button>)}</div></FormSection>}
 {orders.length>0&&<FormSection title="历史订单"><OrderList rows={orders}/></FormSection>}
 {c&&<FormSection title="跟进记录" extra={edit&&<Btn variant="link" onClick={()=>show('follow',id)}><Plus size={14}/>添加</Btn>}>
 {notes.length?<div className="timeline">{notes.map(n=><article key={n.id}><b>{n.date} · {staff(n.actor_id)}</b><p>{n.content}</p><small>{n.stage}</small></article>)}</div>:<p className="mini-help">还没有跟进记录。</p>}</FormSection>}
 </Body>
}
export function PaymentPanel({id}:{id:string}){
 const {data:d,show,can}=useApp()
 const p=d.payments.find(p=>p.id===id)
 if(!p)return <Missing/>
 return <Body actions={p.refundable>0&&can('receipt')?<><Btn onClick={()=>show('newReceipt',id,{refund:true})}>登记退款</Btn>{p.available>0&&<Btn variant="primary" onClick={()=>show('newReceipt',id)}>分配至合同</Btn>}</>:undefined}>
 <div className="detail-hero"><div className="between"><span>{p.number}</span><StateTag>{p.amount<0?'退款':p.available?'待分配':'已分配'}</StateTag></div><h2>{p.payer}</h2><strong>¥ {cash(p.amount)}</strong></div>
 <KeyValue rows={[['到账日期',p.posted_on],['流水号',p.number],['已指定合同',cash(sum(p.splits,a=>a.amount))],['可分配',cash(p.available)],['备注',p.note||'—']]}/>
 {p.original_id&&<Btn onClick={()=>show('receipt',p.original_id)}>查看原流水<ArrowRight size={15}/></Btn>}
 <FormSection title="分配明细">
 {p.splits.length?<div className="preview-list">{p.splits.map((a,i)=>{const o=d.cash_orders.find(o=>o.id===a.sale_id);return <button key={i} disabled={!can('view_orders')} onClick={()=>show('order',a.sale_id)}><Pair head={o?.unit} sub={o?.number}/><b>¥ {cash(a.amount)}</b>{can('view_orders')&&<ChevronRight size={14}/>}</button>})}</div>:<p className="mini-help">未指定合同。</p>}</FormSection>
 {!!p.refunds.length&&<FormSection title="关联退款"><div className="preview-list">{p.refunds.map(pid=>{const r=d.payments.find(a=>a.id===pid)!;return <button key={pid} onClick={()=>show('receipt',pid)}><Pair head={r.number} sub={r.posted_on}/><b>{cash(r.amount)}</b><ChevronRight size={15}/></button>})}</div></FormSection>}
 </Body>
}
function OrderList({rows}:{rows:Order[]}){
 const {show}=useApp()
 return <div className="preview-list">{rows.map(o=><button key={o.id} onClick={()=>show('order',o.id)}><Pair head={o.name} sub={o.number+' · '+o.status}/><b>¥ {cash(o.current)}</b><ChevronRight size={15}/></button>)}</div>
}
export function Numbers({panel:p}:{panel:Panel}){
 const {data:d,filter,show,staff}=useApp()
 const kind=p.id,month=d.month,f={...filter,...p.payload}
 if(kind==='receipts'&&d.rights.includes('view_cash')){
 const rows=d.payments.filter(i=>i.posted_on.startsWith(month))
 return <Body><div className="context-bar"><b>{monthCn(month)} · {rows.length} 笔</b><b>¥ {cash(sum(rows,r=>r.amount))}</b></div>
 <div className="preview-list">{rows.map(i=><button key={i.id} onClick={()=>show('receipt',i.id)}><Pair head={i.payer} sub={i.posted_on+' · '+i.number}/><b>¥ {cash(i.amount)}</b><ChevronRight size={15}/></button>)}</div></Body>
 }
 if(['inquiries','effective','duplicates'].includes(kind||'')){
 const rows=d.inquiries.filter(i=>i.date.startsWith(month)&&(!f.team||i.team===f.team)&&(!f.owner||i.owner_id===f.owner)&&(!f.channel||i.platform===f.channel)&&(kind==='inquiries'||i.status===(kind==='effective'?'有效':'重复')))
 return <Body><div className="context-bar"><b>{monthCn(month)}</b><b>{rows.length} 条</b></div><div className="preview-list">{rows.map(i=><button key={i.id} onClick={()=>show('inquiry',i.id)}><Pair head={i.account||'待核'} sub={i.date+' · '+(i.store||i.platform)}/><StateTag>{i.status}</StateTag><ChevronRight size={14}/></button>)}</div></Body>
 }
 const rows:{o:Order;amount:number;label:string;date:string}[]=[]
 for(const o of d.orders.filter(o=>matchOrder(o,f)&&o.status==='已审核')){
   if(kind==='cash')o.payments.filter(a=>a.posted_on.startsWith(month)).forEach(a=>rows.push({o,amount:a.amount,label:o.signed_on.startsWith(month)?'本月合同':'跨月合同',date:a.posted_on}))
   if(kind==='due'&&o.due_end)rows.push({o,amount:o.due_end,label:'仍未收',date:o.signed_on})
   if(kind==='sales'){
     if(o.signed_on.startsWith(month))rows.push({o,amount:o.amount,label:'已审核',date:o.signed_on})
     o.changes.filter(a=>a.effective_on.startsWith(month)).forEach(a=>rows.push({o,amount:a.amount,label:'合同调整',date:a.effective_on}))
   }
 }
 rows.sort((a,b)=>b.date.localeCompare(a.date))
 return <Body>
 <div className="context-bar"><Pair head={monthCn(month)+' · '+rows.length+' 笔'} sub={[f.team,f.owner&&staff(f.owner),f.channel].filter(Boolean).join(' / ')}/><b>¥ {cash(sum(rows,r=>r.amount))}</b></div>
 <Notice>{kind==='cash'?'按实际到账日汇总已分配金额，包含往期合同。':kind==='due'?'逐单计算截至月末已确认销售与已分配回款的差额，只累加正数。':'按签约月统计已审核合同，调整计入生效月。'}</Notice>
 {rows.length?<div className="preview-list">{rows.map((r,i)=><button key={i} onClick={()=>show('order',r.o.id)}><Pair head={r.o.name} sub={r.date+' · '+r.o.number}/><span className="list-amount"><b>¥{cash(r.amount)}</b><small>{r.label}</small></span><ChevronRight size={15}/></button>)}</div>:<Empty title="这个月没有对应明细"/>}
 </Body>
}