import {DealFields} from './DealFields'
import {useState,useEffect} from 'react'
import {AlertTriangle,ChevronDown,CircleCheck,CornerDownLeft,FileCheck,Plus,Trash2,X} from 'lucide-react'
import {AnyRow,Change,DraftKind,Store,Order,Staff,Snapshot,inputMoney,toCents,cash,sum,unique,useApp,monthCn} from './domain'
import {Btn,Field,FormSection,IconBtn,Input,Locked,Money,Notice,Select,Tabs,useAway} from './ui'
export const sellerOptions=(users:Staff[]):[string,string][]=>users.map(s=>[s.id,s.name+' · '+s.team])
export function defaultPerson({data,sellers}:Store){
 const u=data.identity
 return u.role==='sales'||u.role==='leader'?u.id:sellers.length===1?sellers[0].id:''
}
// Leave attribution to the approval workflow. Even an exact customer can have several historical inquiries.
function initialChannel(d:Snapshot,c?:{id:string;source?:string}){
 if(c?.source==='线下开发'&&!d.inquiries.some(i=>i.customer_id===c.id&&['有效','重复'].includes(i.status)))return '线下开发'
 return '待定'
}
export function seedOrder(ctx:Store,customerId?:string,old?:Order):AnyRow{
 const c=(ctx.can('view_clients')?ctx.data.customers:ctx.data.customer_refs).find(c=>c.id===(old?.customer_id||customerId))
 const linked=old?.inquiry_id&&ctx.data.inquiries.some(i=>i.id===old.inquiry_id&&i.status==='有效'&&i.customer_id===c?.id&&i.platform===old.channel)
 const paid=ctx.data.orders.some(o=>o.customer_id===c?.id&&o.status==='已审核')
 return {
   deal:ctx.can('edit_contracts')?old?.deal?.extra||{}:{},number:old?.number||'',signed_on:old?.signed_on||'',owner_id:old?.owner_id||c?.owner_id||defaultPerson(ctx),
   name:old?.name||c?.name||'',unit:old?.unit||c?.name||'',customer_id:c?.id||'',channel:old?.channel||initialChannel(ctx.data,c),
   inquiry_id:linked?old.inquiry_id:'',category:old?.category||(paid?'复购':'待核'),
   lines:old?.lines.map(l=>({product:l.product,amount:inputMoney(l.gross)}))||[{product:'',amount:''}],
   discount:inputMoney(old?.discount||null),amount:inputMoney(old?.amount),payment_terms:old?.payment_terms||'',note:old?.note||'',
   ...(old?{edit_id:old.id,version:old.version}:{})
 }
}
export function seedInquiry(ctx:Store):AnyRow{
 const id=defaultPerson(ctx)
 return {date:ctx.data.today,account:'',platform:'1688',team:ctx.sellers.find(i=>i.id===id)?.team||'',owner_id:id,phone:''}
}
// Preserve a single input for both broad platforms and known shops. Online account
// deduplication always uses the platform, even when two different shops were selected.
export function inquiryPlatforms(d:Snapshot){
 const options=new Map<string,string>()
 for(const platform of d.platforms){
   options.set(platform,platform)
   for(const store of d.deal_sources[platform]||[]){
     if(store&&!d.platforms.includes(store)&&!options.has(store))options.set(store,platform)
   }
 }
 return options
}
export function validateRecord(kind:DraftKind,v:AnyRow,d:Snapshot){
 if(kind==='slip'){
   const missing:string[]=[]
   if(!v.placed_on)missing.push('落单日期')
   if(v.lead_on&&v.placed_on&&v.lead_on>v.placed_on)missing.push('信息获取日期晚于落单日期')
   if(!v.name?.trim())missing.push('客户名称')
   if(!v.product?.trim())missing.push('采购产品')
   if(!toCents(v.amount))missing.push('成交金额')
   return missing
 }
 const owner=d.users.find(i=>i.id===v.owner_id&&i.enabled)
 const reasons:string[]=[]
 if(kind==='inquiry'){
  if(!v.date)reasons.push('询盘日期')
  if(!v.account?.trim()&&!v.phone?.trim())reasons.push('用户 ID 或电话')
  if(!inquiryPlatforms(d).has(v.platform))reasons.push('获取平台')
  if(!v.team)reasons.push('分组')
  if(!owner)reasons.push('跟进人员')
  else if(owner.team!==v.team)reasons.push('分组与跟进人员需一致')
  if(v.phone&&!/^\d{5,24}$/.test(v.phone.normalize('NFKC').replace(/[() +\-]/g,'')))reasons.push('联系电话格式')
 }else{
  if(!v.number?.trim())reasons.push('合同编号')
  else if(d.orders.some(o=>o.id!==v.edit_id&&o.number.toUpperCase()===v.number.toUpperCase().trim()))reasons.push('合同编号已存在')
  if(!v.signed_on)reasons.push('签约日')
  if(!owner)reasons.push('成交销售')
  if(!v.name?.trim()&&!v.customer_id)reasons.push('客户')
  if(!v.lines?.length||v.lines.some((l:AnyRow)=>!d.products.includes(l.product)||!toCents(l.amount)))reasons.push('产品及金额')
  const n=sum<AnyRow>(v.lines||[],l=>toCents(l.amount))-toCents(v.discount)
  if(!toCents(v.amount))reasons.push('合同金额')
  else if(n!==toCents(v.amount))reasons.push('产品合计与合同金额不一致')
 }
 return reasons
}
function CustomerField({v,patch}:{v:AnyRow;patch:Change}){
 const {data:d,staff}=useApp()
 const [open,set]=useState(false),ref=useAway(open,()=>set(false))
 const options=d.rights.includes('view_clients')?d.customers:d.customer_refs
 const found=options.filter(c=>(!v.owner_id||v.owner_id===c.owner_id)&&(!v.name||c.name.toLowerCase().includes(v.name.toLowerCase()))).slice(0,20)
 function select(id:string){
  const c=options.find(x=>x.id===id)!
  if(id===v.customer_id){set(false);return}
  const paid=d.orders.some(o=>o.customer_id===id&&o.status==='已审核')
  patch({name:c.name,customer_id:id,unit:!v.unit||v.unit===v.name?c.name:v.unit,owner_id:c.owner_id,
    channel:!v.customer_id&&v.channel&&v.channel!=='待定'?v.channel:initialChannel(d,c),inquiry_id:'',category:paid?'复购':v.category})
  set(false)
 }
 return <div className="field wide" ref={ref}>
 <span>客户名称 <em>*</em>{v.customer_id&&<small className="teal">　已关联客户</small>}</span>
 <div className="rel"><Input value={v.name} aria-label="客户名称" autoComplete="off" onFocus={()=>set(true)}
  on={name=>{patch({name,customer_id:'',inquiry_id:'',unit:v.name===v.unit?'':v.unit,...(v.customer_id?{channel:'待定',category:'待核'}:{})});set(true)}} placeholder="输入新客户，或选择已有档案"/>
 {v.name&&<IconBtn label="清空客户" className="clear-customer" onClick={()=>patch({name:'',unit:'',customer_id:'',inquiry_id:'',channel:'待定',category:'待核'})}><X size={15}/></IconBtn>}
 {open&&found.length>0&&<div className="popover customer-matches">
  {found.map(c=><button type="button" key={c.id} onClick={()=>select(c.id)}><strong>{c.name}</strong><small>{[c.contact,staff(c.owner_id),c.source].filter(Boolean).join(' · ')}</small></button>)}
 </div>}
 </div></div>
}
export function OrderFields({v,on,compact=false}:{v:AnyRow;on:Change;compact?:boolean}){
 const {data:d,sellers}=useApp()
 const [more,setMore]=useState(!compact||!!(v.note||v.payment_terms))
 const [dealOpen,expand]=useState(!!Object.keys(v.deal||{}).length)
 const lines:AnyRow[]=v.lines
 const gross=sum(lines,i=>toCents(i.amount))
 const target=gross-toCents(v.discount)
 function patch(x:AnyRow){on({...v,...x})}
 function update(next:AnyRow[],discount=v.discount){
 const n=sum(next,i=>toCents(i.amount))-toCents(discount)
 patch({lines:next,discount,...(!v.amount||toCents(v.amount)===target?{amount:n>0?inputMoney(n):''}:{})})
 }
 const linked=v.inquiry_id?d.inquiries.find(i=>i.id===v.inquiry_id):undefined
 const mismatch=!!v.amount&&target!==toCents(v.amount)
 return <div className="order-fields">
 <div className="form-grid">
  <Field label="合同编号" required><Input value={v.number} on={number=>patch({number})} placeholder="合同原编号" maxLength={100}/></Field>
  <Field label="签约日" required><Input type="date" value={v.signed_on} on={signed_on=>patch({signed_on})}/></Field>
  <CustomerField v={v} patch={patch}/>
  <Field label="签约主体"><Input value={v.unit} on={unit=>patch({unit})} placeholder={v.name||'默认同客户'}/></Field>
  <Field label="成交销售" required><Select items={sellerOptions(sellers)} disabled={!!v.edit_id} value={v.owner_id} placeholder="请选择"
    on={owner_id=>patch({owner_id,...(v.customer_id&&owner_id!==v.owner_id?{customer_id:'',inquiry_id:'',name:'',unit:'',channel:'待定',category:'待核'}:{})})}/></Field>
 </div>
 <FormSection title="产品明细" extra={<Btn variant="link" disabled={lines.length>=32} reason="单份合同最多登记 32 项产品" onClick={()=>update([...lines,{product:'',amount:''}])}><Plus size={15}/>添加产品</Btn>}>
 <div className="line-items">{lines.map((l,i)=><div className="line-item" key={i}>
  <Select aria-label={'第'+(i+1)+'项产品'} items={d.products} value={l.product} placeholder="产品分类" on={product=>update(lines.map((r,j)=>j===i?{...r,product}:r))}/>
  <Money aria-label={'第'+(i+1)+'项金额'} value={l.amount} on={amount=>update(lines.map((r,j)=>j===i?{...r,amount}:r))}/>
  <IconBtn label={'删除产品 '+(i+1)} disabled={lines.length===1} reason="至少保留一项产品" onClick={()=>update(lines.filter((_,j)=>j!==i))}><Trash2 size={15}/></IconBtn>
 </div>)}</div>
 <div className="form-grid money-row">
 <Field label="整单折扣"><Money value={v.discount} on={discount=>update(lines,discount)} placeholder="0.00"/></Field>
 <Field label="合同净额" required><Money value={v.amount} on={amount=>patch({amount})} className={mismatch?'bad-input':''}/></Field>
 </div>
 <div className={'line-total'+(mismatch?' mismatch':'')}><span>产品合计 ¥{cash(gross)}</span>
 {mismatch?<button type="button" onClick={()=>patch({amount:inputMoney(Math.max(0,target))})}>使用计算净额 ¥{cash(target)}</button>:<strong><Locked>净额 ¥{cash(target)}</Locked></strong>}</div>
 </FormSection>
 <div className="form-grid">
 <Field label="主渠道"><Select items={d.order_channels} value={v.channel} on={channel=>patch({channel,inquiry_id:''})}/></Field>
 <Field label="购买类型"><Select items={['首购','复购','待核']} value={v.category} on={category=>patch({category})}/></Field>
 </div>
 <p className="mini-help">{v.channel==='线下开发'?'线下开发不计线上询盘。':linked?'已保留原询盘关联，运营可在成交表核对。':'审核通过后自动匹配历史询盘，匹配到多条由运营选择。'}</p>
 {d.rights.includes('edit_contracts')&&<><button type="button" className={'more-btn'+(dealOpen?' opened':'')} onClick={()=>expand(!dealOpen)}>成交资料 · 选填<ChevronDown size={15}/></button>
 {dealOpen&&<DealFields value={v.deal||{}} on={deal=>patch({deal})} channel={v.channel} lead={linked?.date}/>}</>}
 <button type="button" className={'more-btn'+(more?' opened':'')} onClick={()=>setMore(!more)}>付款方式和备注<ChevronDown size={15}/></button>
 {more&&<div className="form-grid">
 <Field label="付款方式"><Input value={v.payment_terms} on={payment_terms=>patch({payment_terms})} placeholder="如 分期付款"/></Field>
 <Field label="备注" wide><textarea className="control" value={v.note||''} onChange={e=>patch({note:e.target.value})} placeholder="选填" maxLength={1000}/></Field>
 </div>}
 </div>
}
export function InquiryFields({v,on}:{v:AnyRow;on:Change}){
 const {data:d,sellers}=useApp()
 const groups=unique(sellers.map(i=>i.team))
 const usable=sellers.filter(i=>!v.team||i.team===v.team)
 const platforms=inquiryPlatforms(d)
 const channel=platforms.get(v.platform)
 function patch(x:AnyRow){on({...v,...x})}
 const existing=v.account&&d.inquiries.find(i=>i.account.normalize('NFKC').toLowerCase()===v.account.trim().normalize('NFKC').toLowerCase()&&i.platform===channel&&i.status==='有效')
 return <>
 <div className="form-grid">
 <Field required label="日期"><Input type="date" value={v.date} on={date=>patch({date})}/></Field>
 <Field label="用户 ID"><Input value={v.account} on={account=>patch({account})} placeholder="保留开头的 0" maxLength={128}/></Field>
 <Field required label="获取平台" hint="已知店铺时可直接选店铺"><Select items={Array.from(platforms.keys())} value={v.platform} on={platform=>patch({platform})} placeholder="选择平台或店铺"/></Field>
 <Field required label="分组"><Select items={groups} value={v.team} on={team=>patch({team,owner_id:sellers.find(u=>u.id===v.owner_id)?.team===team?v.owner_id:''})} placeholder="选择分组"/></Field>
 <Field required label="跟进人员"><Select items={sellerOptions(usable)} value={v.owner_id} placeholder="分配给销售"
 on={owner_id=>patch({owner_id,team:sellers.find(a=>a.id===owner_id)?.team||v.team})}/></Field>
 <Field label="联系电话"><Input type="tel" value={v.phone} on={phone=>patch({phone})} placeholder="手机或座机，可暂缺" maxLength={38}/></Field>
 </div>
 {existing?<Notice kind="warn">该账号已于 {existing.date} 登记。再次询盘会保留，并自动判重或转待核。</Notice>:<p className="mini-help">用户 ID 和联系电话至少填一项，确认后自动分配。</p>}
 </>
}
