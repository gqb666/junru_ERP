import {useRef,useState} from 'react'
import {AlertCircle,Check,ChevronDown,Plus,Trash2} from 'lucide-react'
import {AnyRow,Change,Panel,Store,cash,fresh,inputMoney,monthCn,sum,toCents,useApp,asMsg,Payment,unique,isMatch} from './domain'
import {Btn,Field,FormSection,IconBtn,Input,KeyValue,Money,Notice,Pair,Select,SmartBtn,StateTag} from './ui'
import {defaultPerson,seedOrder,seedInquiry,sellerOptions,OrderFields,InquiryFields,validateRecord} from './Editors'
import {Body} from './Panels'

function make(ctx:Store,p:Panel){
 const {data:d}=ctx
 const c=d.customers.find(i=>i.id===p.id)
 const ref=c||d.customer_refs.find(i=>i.id===p.id)
 const o=(p.kind==='change'?d.review_orders:d.orders).find(i=>i.id===p.id)
 const i=d.inquiries.find(i=>i.id===p.id)
 const b=d.budgets.find(b=>b.customer_id===p.id&&b.owner_id===ref?.owner_id&&b.month===d.month)
 const receipt=d.payments.find(r=>r.id===p.id)
 const goal=d.goals.find(g=>g.owner_id===p.id&&g.month===d.month)
 switch(p.kind){
 case 'newInquiry':return seedInquiry(ctx)
 case 'newOrder':return seedOrder(ctx,p.payload?.customer,p.payload?.edit?o:undefined)
 case 'newClient':return {date:d.today,name:'',contact:'',phone:'',bucket:'待评估',owner_id:defaultPerson(ctx)}
 case 'follow':return {customer_id:c?.id,version:c?.version,name:c?.name,contact:c?.contact,phone:'',bucket:c?.bucket,next_on:c?.next_on||'',date:d.today,stage:c?.stage==='待接收'?'待跟进':c?.stage,content:''}
 case 'assign':return {customer_id:c?.id,version:c?.version,owner_id:'',reason:'',agreed:false}
 case 'budget':return {customer_id:ref?.id,version:ref?.version,bucket:b?.bucket||ref?.bucket,month:d.month,sales:inputMoney(b?.sales),cash:inputMoney(b?.cash)}
 case 'goal':return {owner_id:p.id||'',version:goal?.version,month:d.month,target:inputMoney(goal?.target)}
 case 'reviewInquiry':return {id:p.id,version:i?.version,status:i?.status==='待核'?'有效':i?.status,reason:'',first_id:i?.first_id||''}
 case 'change':return {id:p.id,version:o?.version,effective_on:d.today,direction:'减少',amount:'',reason:''}
 case 'newReceipt':
   if(receipt&&!p.payload?.refund)return {id:receipt.id,version:receipt.version,splits:[{sale_id:'',amount:''}]}
   return {number:'',payer:receipt?.payer||'',posted_on:d.today,amount:'',note:'',original_id:receipt?.id||'',splits:[]}
 default:return {}
 }
}
const command:Record<string,string>={newInquiry:'inquiry',newOrder:'order',newClient:'customer',reviewInquiry:'inquiry_review',newReceipt:'receipt'}
const labels:Record<string,string>={newInquiry:'确认分配',newOrder:'登记并提交审核',newClient:'保存客户',reviewInquiry:'确认判定',newReceipt:'确认到账',assign:'确认转派',budget:'保存预算',goal:'保存目标',follow:'保存跟进',change:'确认审核调整'}
export function BusinessForm({panel:p}:{panel:Panel}){
 const ctx=useApp(),{data:d,sellers,submit,close,go,show,staff}=ctx
 const [v,set]=useState<AnyRow>(()=>make(ctx,p)),[error,fail]=useState(''),[busy,start]=useState(false)
 const [key,renew]=useState(fresh)
 const initial=useRef(v)
 const c=d.customers.find(i=>i.id===p.id)
 const ref=c||d.customer_refs.find(i=>i.id===p.id)
 const i=d.inquiries.find(i=>i.id===p.id)
 const o=(p.kind==='change'?d.review_orders:d.orders).find(i=>i.id===p.id)
 const k=p.kind
 const allocating=k==='newReceipt'&&p.id&&!p.payload?.refund
 const refund=k==='newReceipt'&&p.payload?.refund
 const action=allocating?'allocate':command[k]||k
 const label=allocating?'确认分配':refund?'确认退款':labels[k]
 const put=(row:AnyRow)=>{set(row);renew(fresh());fail('')}
 const patch=(x:AnyRow)=>put({...v,...x})
 const prop=(name:string)=>({value:v[name]||'',on:(val:string)=>patch({[name]:val})})
 function changeGoal(owner_id:string,month:string){
  const current=d.goals.find(g=>g.owner_id===owner_id&&g.month===month)
  patch({version:current?.version,owner_id,month,target:inputMoney(current?.target)})
 }
 async function save(e:React.FormEvent){
  e.preventDefault()
  if(busy)return
  if(action==='order'||action==='inquiry'){
    const list=validateRecord(action,v,d)
    if(list.length){fail('请核对'+list.join('、'));return}
  }
  start(true);fail('')
  try{
   const result=await submit(action,v,key)
   close(true)
   if(action==='order')show('order',result.id)
   if(action==='customer')show('client',result.id)
   if(c&&(action==='follow'||action==='budget'))show('client',c!.id)
   if(action==='inquiry')show('inquiry',result.id)
   if(action==='allocate'||action==='receipt')show('receipt',result.id)
  }catch(e){fail(asMsg(e))}finally{start(false)}
 }
 return <form className="panel-form" data-unsaved={JSON.stringify(initial.current)!==JSON.stringify(v)} inert={busy} aria-busy={busy} onSubmit={save}>
 <Body error={error} actions={<><Btn variant="ghost" disabled={busy} onClick={()=>close()}>取消</Btn><Btn type="submit" busy={busy} variant={refund||k==='change'?'warn':'primary'}><Check size={16}/>{label}</Btn></>}>
 {k==='newOrder'&&<>
  {o?.review_note&&<Notice kind="warn">上次退回原因　{o.review_note}</Notice>}
  <OrderFields v={v} on={put}/>

 </>}
 {k==='newInquiry'&&<><InquiryFields v={v} on={put}/><Notice>微信续聊请写在客户跟进里，线下客户单独建档。</Notice></>}
 {k==='newClient'&&<>
 <div className="form-grid">
 <Field label="客户名称" required wide><Input {...prop('name')} placeholder="输入公司或客户名称"/></Field>
 <Field label="建档日期" required><Input type="date" {...prop('date')}/></Field><Field label="跟进人" required><Select items={sellerOptions(sellers)} {...prop('owner_id')} placeholder="选择销售"/></Field>
 <Field label="联系人"><Input {...prop('contact')}/></Field><Field label="联系电话"><Input {...prop('phone')} type="tel"/></Field>
 <Field label="预算分类"><Select items={d.buckets} {...prop('bucket')}/></Field>
 </div><Notice>线下建档不生成线上询盘。</Notice></>}
 {k==='follow'&&c&&<>
 <div className="form-grid"><Field label="客户名称" required wide><Input {...prop('name')}/></Field>
 <Field label="联系人"><Input {...prop('contact')}/></Field><Field label="联系电话"><Input {...prop('phone')} type="tel" placeholder={c.phone_mask?c.phone_mask+' · 留空不变':'填写电话'}/></Field>
 <Field label="跟进状态"><Select items={d.stages.filter(s=>s!=='待接收'&&(s!=='已签约'||c.stage==='已签约'))} {...prop('stage')}/></Field>
 <Field label="预算分类"><Select items={d.buckets} {...prop('bucket')}/></Field>
 <Field label="联系日期"><Input type="date" {...prop('date')}/></Field>
 <Field label="下次跟进"><Input type="date" {...prop('next_on')}/></Field>
 <Field label="跟进内容" required={c.stage!=='待接收'} wide><textarea className="control" value={v.content} onChange={e=>patch({content:e.target.value})} rows={5} placeholder="本次进展、客户需求或下一步安排" maxLength={1000}/></Field>
 </div></>}
 {k==='assign'&&c&&<>
 <KeyValue rows={[['客户',c.name],['当前跟进人',staff(c.owner_id)+' · '+c.team]]}/>
 <div className="form-grid"><Field label="交给谁" required wide><Select {...prop('owner_id')} items={sellerOptions(sellers.filter(s=>s.id!==c.owner_id))} placeholder="选择新负责人"/></Field>
 <Field label="转派原因" required wide><Input {...prop('reason')} placeholder="说明转派原因"/></Field></div>
 {v.owner_id&&d.users.find(s=>s.id===v.owner_id)?.team!==c.team&&<label className="checkbox"><input type="checkbox" checked={v.agreed} onChange={e=>patch({agreed:e.target.checked})}/>已取得原组和接收组确认</label>}
 <Notice>转派只变更后续跟进人员，历史合同和业绩不变。</Notice></>}
 {k==='budget'&&ref&&<>
 <div className="context-bar"><Pair head={ref.name} sub={staff(ref.owner_id)}/><b>{monthCn(v.month)}</b></div>
 <div className="form-grid">
 <Field label="当月分类" wide><Select {...prop('bucket')} items={d.buckets}/></Field>
 <Field label="预算收入"><Money {...prop('sales')} placeholder="未填"/></Field>
 <Field label="预算回款"><Money {...prop('cash')} placeholder="未填"/></Field></div>
 </>}
 {k==='goal'&&<>
 <div className="form-grid">
 <Field label="销售人员" required><Select items={sellerOptions(sellers)} value={v.owner_id} on={id=>changeGoal(id,v.month)} placeholder="选择成员"/></Field>
 <Field label="目标月份" required><Input type="month" value={v.month} on={month=>changeGoal(v.owner_id,month)}/></Field>
 <Field label="签约目标" wide required><Money {...prop('target')}/></Field></div>
 </>}
 {k==='reviewInquiry'&&i&&<>
 <KeyValue rows={[['用户 ID',i.account],['平台',i.platform],['跟进人',staff(i.owner_id)],['当前判定',<StateTag>{i.status}</StateTag>],['提示',i.reason||'—']]}/>
 <div className="form-grid">
 <Field label="判定结果" required wide><Select items={['有效','重复','无效']} {...prop('status')}/></Field>
 {v.status==='重复'&&<Field label="关联首次有效询盘" wide required><Select items={d.inquiries.filter(a=>a.id!==i.id&&a.status==='有效'&&a.date<=i.date).map(a=>[a.id,[a.date,a.account,a.platform,staff(a.owner_id)].join(' · ')])} placeholder="选择同一自然人的首次询盘" {...prop('first_id')}/></Field>}
 <Field label="判断依据" required wide><Input {...prop('reason')} placeholder="例如 同一采购换渠道再次咨询"/></Field></div></>}
 {k==='change'&&o&&<>
 <KeyValue rows={[['合同编号',o.number],['当前净额','¥ '+cash(o.current)],['已收','¥ '+cash(o.paid)]]}/>
 <div className="form-grid"><Field label="调整方向"><Select items={['增加','减少']} {...prop('direction')}/></Field>
 <Field label="生效日期" required><Input type="date" {...prop('effective_on')}/></Field>
 <Field label="调整金额" required wide><Money {...prop('amount')}/></Field>
 <Field label="审核依据" wide required><Input {...prop('reason')} placeholder="退货、改价或撤销的凭证和原因"/></Field></div>
 <Notice kind="warn">确认后直接计入生效月，并按产品分摊。涉及实际退款的，财务仍需单独登记退款。</Notice></>}
 {k==='newReceipt'&&<ReceiptFields v={v} patch={patch} id={p.id} refund={!!refund}/>}
 </Body></form>
}
function ReceiptFields({v,patch,id,refund}:{v:AnyRow;patch:Change;id?:string;refund:boolean}){
 const {data:d}=useApp()
 const [contractTerm,searchContract]=useState('')
 const orig=d.payments.find(p=>p.id===id)
 const allocate=orig&&!refund
 const amount=allocate?orig.available:toCents(v.amount)
 const left=amount-sum<AnyRow>(v.splits,s=>toCents(s.amount))
 const rows:AnyRow[]=v.splits
 const prop=(k:string)=>({value:v[k],on:(s:string)=>patch({[k]:s})})
 const available=(sale:string)=>{
  if(!orig||!refund)return d.cash_orders.find(o=>o.id===sale)?.open||0
  const allocations=[orig,...d.payments.filter(p=>p.original_id===id)].flatMap(p=>p.splits)
  return sum(allocations.filter(r=>r.sale_id===sale),r=>r.amount)
 }
 const items=d.cash_orders.filter(o=>o.status==='已审核'&&available(o.id)>0)
 const matches=items.filter(o=>isMatch(contractTerm,o.number,o.name,o.unit))
 function change(idx:number,x:AnyRow){
  patch({splits:rows.map((r,i)=>i===idx?{...r,...x}:r)})
 }
 return <>
 {orig&&<KeyValue rows={[['原流水',orig.number],['原到账日',orig.posted_on],[refund?'可退金额':'可分配金额','¥ '+cash(refund?orig.refundable:orig.available)]]}/>}
 {!allocate&&<div className="form-grid">
 <Field label={refund?'退款流水号':'外部流水号'} required><Input {...prop('number')} placeholder="原始凭证编号"/></Field>
 <Field label={refund?'退款日':'实际到账日'} required><Input type="date" {...prop('posted_on')}/></Field>
 <Field label={refund?'退款对方':'付款方'} required><Input {...prop('payer')} placeholder="实际付款主体"/></Field>
 <Field label={refund?'退款金额':'到账金额'} required><Money {...prop('amount')}/></Field>
 <Field label={refund?'退款原因':'收款账户 / 备注'} wide required={refund}><Input {...prop('note')} placeholder={refund?'必填':'选填'}/></Field>
 </div>}
 <FormSection title={refund?'退款对应合同':'分配至合同'} extra={<Btn variant="link" disabled={items.length<=rows.length} reason={items.length?'已添加全部可分配合同':refund?'这笔收款没有可退款的合同':'暂无已审核且有未收余额的合同'} onClick={()=>patch({splits:[...rows,{sale_id:'',amount:''}]})}><Plus size={15}/>选择合同</Btn>}>
 {rows.length>0&&items.length>1&&<div className="allocation-search" data-filter><Input type="search" aria-label="搜索可分配合同" value={contractTerm} on={searchContract} placeholder="按合同号、客户或签约主体查找"/><small>{matches.length} 笔</small></div>}
 {rows.length>0?<div className="line-items">{rows.map((r,i)=><div className="line-item allocate-item" key={i}>
 <Select value={r.sale_id} on={sale_id=>{const n=Math.max(0,Math.min(available(sale_id),left+toCents(r.amount)));change(i,{sale_id,amount:n?inputMoney(n):''});searchContract('')}} placeholder="选择已审核合同" aria-label="分配合同"
 items={items.filter(o=>o.id===r.sale_id||matches.includes(o)&&!rows.some(y=>y.sale_id===o.id)).map(o=>[o.id,o.number+' · '+o.unit+' · ¥'+cash(available(o.id))])}/>
 <Money value={r.amount} on={amount=>change(i,{amount})} aria-label="分配金额"/>
 <IconBtn label="移除分配行" onClick={()=>patch({splits:rows.filter((_,j)=>j!==i)})}><Trash2 size={15}/></IconBtn>
 </div>)}</div>:<p className="mini-help">{refund?'原收款已分配的部分，退款时要选对应合同。':'暂不指定合同时，整笔进入待分配。'}</p>}
 <div className={'line-total'+(left<0?' mismatch':'')}><span>已指定 ¥{cash(amount-left)}</span><b>{refund?'从待分配中退回':'剩余待分配'} ¥{cash(left)}</b></div>
 </FormSection><Notice>按实际到账日统计，分配不会改变到账月份。</Notice>
 </>
}