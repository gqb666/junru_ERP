import {useState} from 'react'
import {ArrowRight,Check,ChevronRight,FileText,Info,MessageSquareText,NotebookPen,ReceiptText,Sheet} from 'lucide-react'
import {AnyRow,Change,Slip,asMsg,cash,fresh,isMatch,origins,sum,toCents,unique,useApp,when} from './domain'
import {Btn,Empty,Field,Find,Input,KeyValue,Metric,Money,Notice,Pair,Select,StateTag,Table,Tabs} from './ui'
import {StoreChoice,changeSlip} from './StoreChoice'
import {Body} from './Panels'
import {sellerOptions,validateRecord} from './Editors'

const blank=()=>({placed_on:'',lead_on:'',name:'',product:'',channel:'待定',category:'待核',store:'',amount:'',number:'',rate:'',address:'',client_type:'',note:'',owner_id:''})
function estimate(v:AnyRow){
 const rate=String(v.rate||'').trim().replace('％','').replace('%','')
 if(!rate||!v.amount||!Number.isFinite(Number(rate))||Math.abs(Number(rate))>100)return '—'
 const n=BigInt(toCents(v.amount))*BigInt(Math.round(Math.abs(Number(rate))*10000))
 return '¥ '+cash(Number((n+500000n)/1000000n)*(Number(rate)<0?-1:1))
}
export function SlipFields({v,on,enabled=true,registered=false}:{v:AnyRow;on:Change;enabled?:boolean;registered?:boolean}){
 const {data:d,sellers,can}=useApp()
 const scoped=d.identity.role==='sales'||d.identity.role==='leader'
 function prop(key:string){return {value:v[key]||'',on:(value:string)=>on(changeSlip(v,key,value))}}
 return <div className="slip-fields">
  <div className="form-grid">
   <Field label="落单日期" required><Input {...prop('placed_on')} type="date"/></Field>
   <Field label="信息获取日期"><Input {...prop('lead_on')} type="date"/></Field>
   <Field label="客户名称 / 公司名称" wide required><Input {...prop('name')} maxLength={240}/></Field>
   <Field label="获客渠道"><Select items={d.order_channels} {...prop('channel')}/></Field>
   <StoreChoice v={v} on={on} enabled={enabled&&can('view_inquiries')&&can('slip')} registered={registered}/>
   <Field label="购买类型"><Select items={['首购','复购','待核']} {...prop('category')}/></Field>
   <Field label="报单销售" required={scoped}><Select {...prop('owner_id')} items={sellerOptions(sellers)} placeholder={scoped?'请选择报单销售':'待确认，可后补'}/></Field>
   <Field label="采购产品" required><Input {...prop('product')} placeholder="保留销售原报产品" maxLength={240}/></Field>
   <Field label="项目地址"><Input {...prop('address')} maxLength={240}/></Field>
   <Field label="成交金额" required><Money {...prop('amount')}/></Field>
   <Field label="预估利润率（%）"><Input {...prop('rate')} inputMode="decimal" placeholder="20 代表 20%"/></Field>
   <Field label="客户类别"><Input {...prop('client_type')} placeholder="如 水箱厂"/></Field>
   <Field label="单号"><Input {...prop('number')} placeholder="未录，可后补" maxLength={100}/></Field>
   <Field label="备注" wide><textarea className="control" value={v.note||''} maxLength={1000} rows={2} placeholder="销售补充的说明" onChange={e=>on({...v,note:e.target.value})}/></Field>
  </div>
  <div className="line-total"><span>预估毛利润</span><b>{estimate(v)}</b></div>
 </div>
}
export function SlipPanel({id}:{id?:string}){
 const {data:d,submit,close,show,can,staff}=useApp()
 const [editing,edit]=useState(!id)
 const item=d.slips.find(x=>x.id===id)
 const scoped=d.identity.role==='sales'||d.identity.role==='leader'
 const [v,change]=useState<AnyRow>(()=>item?.row||{...blank(),owner_id:scoped?d.identity.id:''})
 const [version]=useState(item?.version)
 const [error,setError]=useState(''),[busy,setBusy]=useState(false),[key,renew]=useState(fresh)
 const allowed=can('slip')
 if(!can('view_slips')||(id?!item:!allowed))return <Body><Empty title="无权查看或记录已变更"/></Body>
 const linked=item?.order_id
 const target=linked&&can('view_orders')&&d.orders.some(o=>o.id===linked)?'order':
   linked&&can('view_contracts')&&d.contract_orders.some(o=>o.id===linked)?'deal':undefined
 async function save(){
  if(!allowed||busy)return
  const errs=validateRecord('slip',v,d)
  if(scoped&&!v.owner_id)errs.push('报单销售')
  if(errs.length){setError('请核对'+errs.join('、'));return}
  setBusy(true)
  try{
    await submit('slip',{id,version,row:v,confirmed:true},key);close(true)
  }catch(e){setError(asMsg(e))}finally{setBusy(false)}
 }
 if(item&&(!editing||!allowed)){
  const r=item.row
  return <Body actions={<>
    {r.store_inquiry_id&&d.inquiries.some(i=>i.id===r.store_inquiry_id)&&<Btn onClick={()=>show('inquiry',r.store_inquiry_id)}>查看原询盘<ArrowRight size={14}/></Btn>}
    {target&&<Btn onClick={()=>show(target,linked)}>同号已审合同<ArrowRight size={14}/></Btn>}
    {allowed&&<Btn variant="primary" onClick={()=>edit(true)}>编辑报单</Btn>}
   </>}>
   <div className="detail-hero"><div className="between"><span>{r.number||'单号待补'}</span><StateTag>{item.status}</StateTag></div>
    <h2>{r.name}</h2><strong>¥ {cash(item.amount)}</strong></div>
   <KeyValue rows={[[ '落单日',r.placed_on],['获客日',r.lead_on||'—'],['渠道',r.store||r.channel],['购买类型',r.category],
     ['报单销售',staff(r.owner_id)],['采购产品',r.product],['客户类别',r.client_type||'—'],['项目地址',r.address||'—'],
     ['预估利润率',r.rate?String(r.rate).replace(/[%％]$/,'')+'%':'—'],['预估毛利润',item.gross==null?'—':'¥ '+cash(item.gross)],
     ['录入人',staff(item.actor_id)],['登记时间',when(item.created_at)],['来源',origins[item.origin]],['备注',r.note||'—']]}/>
  </Body>
 }
 return <Body error={error} actions={<><Btn variant="ghost" onClick={()=>close()} disabled={busy}>{allowed?'取消':'关闭'}</Btn>{allowed&&<Btn variant="primary" busy={busy} onClick={save}><Check size={15}/>{id?'保存修改':'确认登记到成交表'}</Btn>}</>}>
 {item&&<div className="context-bar"><Pair head={item.row.name} sub={origins[item.origin]+' · '+when(item.created_at)}/><StateTag>{item.status}</StateTag></div>}
 <Notice>按落单月份登记。单号未录可后补，不自动创建订单、询盘或回款。</Notice>
 <fieldset disabled={!allowed}><SlipFields v={v} enabled={allowed} registered={!!id} on={next=>{change(next);renew(fresh());setError('')}}/></fieldset>
 {target&&<Btn variant="link" onClick={()=>show(target,linked)}>查看同号已审合同<ArrowRight size={14}/></Btn>}
 </Body>
}

export function SlipLedger(){
 const {data:d,show,staff}=useApp()
 const [q,search]=useState(''),[type,choose]=useState(''),[platform,filter]=useState(''),[view,set]=useState('rows')
 const monthRows=d.slips.filter(i=>i.row.placed_on.startsWith(d.month))
 const rows=monthRows.filter(i=>(!platform||platform===i.row.channel)&&
  isMatch(q,i.row.name,i.row.number,i.row.product,staff(i.row.owner_id),i.row.address,i.row.store))
 const visible=rows.filter(i=>!type||(type==='待补单号'?i.status===type:i.row.category===type))
 const pending=rows.filter(r=>r.status==='待补单号')
 const amounts=(a:Slip[])=>sum(a,r=>r.amount)
 const platforms=unique(visible.map(i=>i.row.store||i.row.channel)).map(name=>{
   const entries=visible.filter(i=>(i.row.store||i.row.channel)===name)
   const first=entries.filter(i=>i.row.category==='首购')
   const repeat=entries.filter(i=>i.row.category==='复购')
   return {name,first:first.length,firstAmount:amounts(first),repeat:repeat.length,repeatAmount:amounts(repeat),
     any:entries.length-first.length-repeat.length,count:entries.length,amount:amounts(entries)}
 })
 const sumGross=rows.filter(r=>r.gross!=null)
 return <>
  <div className="metrics">
   <Metric title="本月报单金额" icon={<MessageSquareText size={18}/>} value={amounts(rows)} note="按落单日" stat={rows.length+' 条'} onClick={()=>{set('rows');choose('')}}/>
   <Metric title="预估毛利润" theme="blue" value={sumGross.length?sum(sumGross,r=>r.gross):null} icon={<ReceiptText size={17}/>} note="已填利润率" stat={sumGross.length+' / '+rows.length+' 条'} onClick={()=>{set('rows');choose('')}}/>
   <Metric title="待补单号" theme="amber" value={pending.length} money={false} icon={<NotebookPen size={17}/>} note="涉及报单金额" stat={'¥ '+cash(amounts(pending))} onClick={()=>{set('rows');choose('待补单号')}}/>
  </div>
  <section className="card slip-grid">
  <div className="tabbar"><Tabs value={view} on={set} items={[['rows',<><FileText size={16}/>成交报单</>],['sources',<><Sheet size={16}/>来源汇总</>]]}/><span className="muted">按落单月 · 共 {visible.length} 条</span></div>
  <div className="table-tools"><div className="inline"><Find value={q} on={search} placeholder="客户、单号或产品"/><Select aria-label="报单渠道" value={platform} on={filter} placeholder="全部渠道" items={unique(monthRows.map(i=>i.row.channel))}/><Select aria-label="报单筛选" value={type} on={choose} placeholder="全部报单" items={['首购','复购','待核','待补单号']}/></div></div>
  {view==='rows'?<Table id="slip" rows={visible} rowKey={r=>r.id} onRow={r=>show('slip',r.id)} columns={[
   {title:'落单日',render:i=><time>{i.row.placed_on.slice(5)}</time>,sort:i=>i.row.placed_on},
   {title:'客户 / 单号',priority:0,render:i=><Pair head={i.row.name} sub={i.row.number||'单号未录'}/>},
   {title:'获客日',render:i=>i.row.lead_on||'—',sort:i=>i.row.lead_on},
   {title:'获客渠道',render:i=><Pair head={i.row.store||i.row.channel} sub={i.row.category}/>},
   {title:'采购产品',render:i=><Pair head={i.row.product} sub={i.row.address}/>},
   {title:'销售',render:i=>i.row.owner_id?staff(i.row.owner_id):<small>待确认</small>},
   {title:'成交金额',priority:1,render:i=><b>{cash(i.amount)}</b>,amount:true,sort:i=>i.amount},
   {title:'预估毛利',calc:true,amount:true,render:i=>cash(i.gross),sort:i=>i.gross},
   {title:'状态',priority:2,render:i=><StateTag tone={i.status.includes('差异')?'red':i.status==='同号同额'?'green':undefined}>{i.status}</StateTag>},
   {title:'',cl:'chev-col',render:()=><ChevronRight size={15}/>}
  ]} empty={<Empty title={monthRows.length?'没有符合条件的报单':'本月尚无销售群报单'} help="运营登记后，按落单日归入对应月份。"/>}/>:
  <Table key="slip-platform" rows={platforms} rowKey={r=>r.name} columns={[
   {title:'来源',render:r=><b>{r.name}</b>},{title:'首购笔数',amount:true,render:r=>r.first},
   {title:'首购金额',amount:true,render:r=>cash(r.firstAmount)},{title:'复购笔数',amount:true,render:r=>r.repeat},
   {title:'复购金额',amount:true,render:r=>cash(r.repeatAmount)},{title:'类型待核',amount:true,render:r=>r.any},
   {title:'总笔数',amount:true,render:r=>r.count},{title:'总金额',calc:true,amount:true,render:r=>cash(r.amount)}
  ]}/>}
  </section>
  <div className="footline"><span><Info size={14}/>群报单独立统计。合同业绩仍按审核通过的签约金额计算。</span><span>金额单位为元</span></div>
 </>
}
