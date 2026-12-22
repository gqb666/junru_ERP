import {useCallback,useEffect,useRef,useState} from 'react'
import {AlertTriangle,CheckCheck,FileCheck2,RotateCcw,ShieldCheck} from 'lucide-react'
import {api,ApiError,asMsg,fresh,noFilter,toCents,type AnyRow,type Role,type Snapshot,type Store} from './domain'
import {Btn,KeyValue} from './ui'

const currency=new Intl.NumberFormat('zh-CN',{minimumFractionDigits:2,maximumFractionDigits:2})
const cash=(cents:number)=>currency.format(cents/100)

type Prompt={
 title:string;help:string;primary:string;secondary:string
 intent:'review'|'leave'|'unknown'|'reload';rows?:[string,string][]
 error?:string;waiting?:boolean
}
function review(d:Snapshot,action:string,v:AnyRow):Prompt|undefined{
 const summary=(title:string,help:string,rows:[string,string][]):Prompt=>({
   title,help,rows,intent:'review',primary:'确认提交',secondary:'返回核对'
 })
 const person=(id:string)=>d.users.find(row=>row.id===id)?.name||'未指定'
 const cents=(n:unknown)=>{
  const value=String(n??'').normalize('NFKC').trim()
  if(!/^(?:\d{1,12}|\d{1,3}(?:,\d{3}){1,3})(?:\.\d{1,2})?$/.test(value))throw Error('请核对金额，最多保留两位小数。')
  return toCents(n)
 }
 const money=(n:unknown)=>n===''||n==null?'未填':'¥ '+cash(cents(n))
 if(action==='permissions'&&d.permissions){
   const levels:Record<string,string>={edit:'可编辑',read:'只读',hidden:'不可见'}
   const rows:[string,string][]=[]
   for(const role of Object.keys(v.roles) as Role[]){
     for(const col of d.permissions.tables){
       const old=d.permissions.roles[role][col.id],next=v.roles[role][col.id]
       if(old!==next)rows.push([d.roles[role]+' · '+col.title,levels[old]+' → '+levels[next]])
     }
   }
   if(rows.length)return summary('核对角色权限','共 '+rows.length+' 处变化。受影响角色的其他登录会话将失效。',rows)
 }
 if(action==='assistant_policy'&&d.assistant_policy){
   const rows:[string,string][]=[]
   const state=(b?:boolean)=>b==null?'跟随角色':b?'允许':'禁止'
   for(const category of ['users','roles'] as const){
     for(const id of Object.keys(v[category]||{})){
       const prev=(d.assistant_policy[category] as Record<string,Record<string,boolean>>)[id]||{}
       for(const f of d.assistant_policy.features){
        const a=prev[f.id],b=v[category][id][f.id]
        if(a!==b)rows.push([(category==='roles'?d.roles[id as Role]:person(id))+' · '+f.title,state(a)+' → '+state(b)])
       }
     }
   }
   if(rows.length){
     for(const [id,n] of Object.entries(v.query_concurrency||{}))rows.push([person(id)+' · 并发查询数',String(n)])
     return summary('核对助手权限','权限立即生效。被调整权限的成员需要重新登录。',rows)
   }
 }
 if(action==='user'&&v.id){
   const previous=d.users.find(r=>r.id===v.id)
   if(previous&&(v.password||previous.role!==v.role||previous.enabled!==v.enabled||previous.team!==v.team||previous.department_id!==v.department_id)){
    const dep=(id:string)=>d.departments.find(row=>row.id===id)?.name||'—'
    const changes:[string,string][]=[['成员',previous.name]]
    if(v.role!==previous.role)changes.push(['角色',d.roles[previous.role]+' → '+d.roles[v.role as Role]])
    if(v.department_id!==previous.department_id)changes.push(['部门',dep(previous.department_id)+' → '+dep(v.department_id)])
    if(v.team!==previous.team)changes.push(['分组',previous.team+' → '+v.team])
    if(v.enabled!==previous.enabled)changes.push(['账号',v.enabled?'重新启用':'停用'])
    if(v.password)changes.push(['密码','重置，下次登录需修改'])
    return summary('核对成员变更','该成员的现有登录会话和 MCP 令牌将失效。',changes)
   }
 }
 if(action==='order')return summary('核对待审订单','提交后进入订单审核，通过后计入签约业绩。',[
   ['合同编号',v.number],['签约日',v.signed_on],['客户',v.name],['成交销售',person(v.owner_id)],
   ...v.lines.map((r:AnyRow):[string,string]=>[r.product,money(r.amount)]),['整单折扣',money(v.discount||0)],['合同净额',money(v.amount)]
 ])
 if(action==='slip')return summary('核对成交报单','报单按落单月份登记，合同业绩仍由审核记录决定。',[
   ['落单日期',v.row.placed_on],['客户',v.row.name],['单号',v.row.number||'待补'],['店铺',v.row.store||v.row.channel],['成交金额',money(v.row.amount)]
 ])
 if(action==='ad_save')return summary('核对'+(v.kind==='ad'?'投放记录':'月度费用计划'),'仅登记在君如协同，平台投放保持不变。',
   v.kind==='ad'?[['店铺',v.store],['期间',v.start+' 至 '+v.end],['投放工具',v.tool],['消耗',money(v.spend)],['点击',String(v.clicks??'—')],['广告询盘',String(v.leads??'—')]]:
   [['店铺',v.store],['月份',v.month],['广告预算',money(v.budget)],['平台基础费',money(v.platform_fee)],['广告减免',money(v.ad_discount)],['平台减免',money(v.platform_discount)]])
 if(action==='budget')return summary('核对月度预算','预算与实际业绩分别统计。',[
   ['客户',d.customer_refs.find(c=>c.id===v.customer_id)?.name||d.customers.find(c=>c.id===v.customer_id)?.name||'—'],['月份',v.month],['预算收入',money(v.sales)],['预算回款',money(v.cash)]
 ])
 if(action==='receipt'||action==='allocate'){
   const original=d.payments.find(r=>r.id===(v.original_id||v.id))
   const assign=action==='allocate',refund=!!v.original_id
   const parts:AnyRow[]=v.splits||[]
   const sum=parts.reduce((n,row)=>n+cents(row.amount),0)
   const amount=assign?sum:cents(v.amount)
   const rows:[string,string][]=[
     ['付款方',v.payer||original?.payer||'—'],['流水号',v.number||original?.number||'—'],
     [assign?'原到账日':refund?'退款日':'到账日',v.posted_on||original?.posted_on||'—'],
     [assign?'分配金额':refund?'退款金额':'到账金额','¥ '+cash(amount)]]
   if(refund)rows.push(['原收款流水',original?.number||'—'])
   for(const part of parts){
     const sale=d.cash_orders.find(o=>o.id===part.sale_id)
     rows.push([sale?.number||'未选合同','¥ '+cash(cents(part.amount))])
   }
   if(!assign&&!refund)rows.push(['待分配','¥ '+cash(amount-sum)])
   if(refund&&v.note)rows.push(['退款原因',v.note])
   return summary(assign?'确认分配收款':refund?'确认登记退款':'确认登记到账',
    assign?'回款将计入这笔流水的原到账月。':refund?'退款将冲减对应合同的回款和本月净到账。':'请核对银行流水和合同分配。入账后需要通过退款冲回。',rows)
 }
 if(action==='review'||action==='change'){
   const order=d.review_orders.find(o=>o.id===v.id)
   if(!order)return
   const rows:[string,string][]=[['客户',order.name],['合同编号',order.number],['签订日',order.signed_on],['合同金额','¥ '+cash(order.amount)]]
   if(action==='change'){
    const now=order.current??order.amount
    rows.push(['调整前','¥ '+cash(now)],[v.direction,'¥ '+cash(cents(v.amount))],['调整后','¥ '+cash(now+(v.direction==='增加'?1:-1)*cents(v.amount))],['生效日',v.effective_on],['调整依据',v.reason])
    return summary('确认调整合同金额','调整计入生效月，原签约记录会保留。',rows)
   }
   if(v.decision==='approve')return summary('确认通过审核','通过后同步到成交表，计入签订月业绩。',rows)
   rows.push(['退回原因',v.reason])
   return summary('确认退回订单','退回后由销售修改并重新提交。',rows)
 }
}

function Confirm({prompt:p,answer}:{prompt:Prompt;answer:(accept:boolean)=>void}){
 const ref=useRef<HTMLDialogElement>(null)
 const locked=p.intent==='unknown'||p.intent==='reload'
 useEffect(()=>{
  const el=ref.current!
  el.showModal()
  return ()=>el.close()
 },[])
 return <dialog ref={ref} className="write-dialog" aria-labelledby="confirm-title" aria-describedby="confirm-help"
   onCancel={e=>{e.preventDefault();if(!locked)answer(false)}}
   onKeyDown={e=>{e.stopPropagation()}}>
  <header>{p.intent==='review'?<FileCheck2 size={21}/>:<AlertTriangle size={20}/>}<h2 id="confirm-title">{p.title}</h2></header>
  <p id="confirm-help">{p.help}</p>
  {p.rows&&<KeyValue rows={p.rows}/>}
  {p.error&&<p className="bad" role="alert">{p.error}</p>}
  <footer>{p.secondary&&<Btn disabled={p.waiting} onClick={()=>answer(false)}>{locked&&<ShieldCheck size={15}/>}{p.secondary}</Btn>}
  <Btn busy={p.waiting} variant={p.intent==='leave'?'danger':'primary'} onClick={()=>answer(true)}>
    {!p.waiting&&(locked?<RotateCcw size={16}/>:p.intent==='review'?<CheckCheck size={16}/>:null)}{p.primary}
  </Btn></footer>
 </dialog>
}

const savedKey=(actor:string)=>'junru:unresolved:'+actor
function receipt(actor:string,key?:string){
 // Keep only an opaque reference across reloads. Even password changes never put form data in web storage.
 try{
   if(key===undefined)return sessionStorage.getItem(savedKey(actor))
   if(!key)sessionStorage.removeItem(savedKey(actor))
   else sessionStorage.setItem(savedKey(actor),key)
 }catch{/* A blocked storage area still allows recovery while the document is open. */}
}
function unsaved(root:ParentNode=document){
 return (root instanceof HTMLElement&&root.dataset.unsaved==='true')||!!root.querySelector('[data-unsaved="true"]')
}
export function savedForm(){
 document.querySelector<HTMLElement>('.panel-page:not([hidden])')?.removeAttribute('data-unsaved')
}
export function useWriteGuard(data:Snapshot|undefined,refresh:(...args:Parameters<Store['refresh']>)=>Promise<number>,notice:Store['notice']){
 const actor=data?.identity.id
 const [prompt,set]=useState<Prompt>()
 const choice=useRef<((yes:boolean)=>void)|undefined>(undefined)
 const writing=useRef(false),generation=useRef(0)
 const released=useRef(new Set<string>())
 const afterSave=useRef<(()=>void)|undefined>(undefined)
 const ask=useCallback((value:Prompt)=>new Promise<boolean>(resolve=>{
   choice.current=resolve;set(value)
 }),[])
 function answer(yes:boolean){
  const resolve=choice.current
  if(!resolve)return
  choice.current=undefined
  if(prompt?.intent==='unknown'||prompt?.intent==='reload')set({...prompt,waiting:true})
  else set(undefined)
  resolve(yes)
 }
 const guard=useCallback((leave:()=>void,scope?:HTMLElement|null)=>{
   if(choice.current)return
   if(writing.current){if(scope===undefined)afterSave.current=leave;return}
   if(!unsaved(scope??document)){leave();return}
   void ask({intent:'leave',title:'放弃未保存的修改？',help:'离开后，本次修改将丢失。',primary:'放弃修改',secondary:'继续编辑'}).then(ok=>{
     if(ok)leave()
   })
 },[ask])
 useEffect(()=>{
  const warn=(e:BeforeUnloadEvent)=>{if(writing.current||unsaved()){e.preventDefault();e.returnValue=true}}
  window.addEventListener('beforeunload',warn)
  return ()=>window.removeEventListener('beforeunload',warn)
 },[])
 async function verify(actor:string,key:string){
  const result=await api('command/resolve',{key},undefined,{actor,key})
  if(result.key!==key||!['committed','released'].includes(result.state))throw new Error('核对未完成，请重试。')
  return result.state==='committed'
 }
 useEffect(()=>{
  const id=++generation.current
  const key=actor&&receipt(actor)
  if(actor&&key){
   writing.current=true
   void (async()=>{
    let error=''
    while(id===generation.current){
     await ask({intent:'reload',title:'有一笔提交待核对',help:'上次离开时还没有收到回执。核对后会刷新列表，未入账的旧请求将关闭。',primary:'核对提交状态',secondary:'',error})
     if(id!==generation.current)return
     try{
       const committed=await verify(actor,key)
       if(id!==generation.current)return
       receipt(actor,'')
       await refresh()
       if(id!==generation.current)return
       notice(committed?'上次提交已保存，请勿重复登记。':'上次提交未保存，旧请求已关闭。',!committed)
       set(undefined);writing.current=false;return
     }catch(e){error=asMsg(e)}
    }
   })()
  }
  return ()=>{
   generation.current++;writing.current=false
   choice.current?.(false);choice.current=undefined
   released.current.clear();afterSave.current=undefined;set(undefined)
  }
 },[actor,ask,notice,refresh])
 const submit:Store['submit']=async(action,values,source=fresh())=>{
  if(!actor||!data||writing.current||choice.current)throw Error('已有操作正在处理，请稍候。')
  const id=generation.current
  const key=released.current.has(source)?fresh():source
  const payload={action,key,data:JSON.parse(JSON.stringify(values))}
  const receiptInfo={actor,key,revision:0}
  writing.current=true
  const form=document.querySelector<HTMLElement>('.panel-page:not([hidden])')
  const stale=()=>id!==generation.current
  try{
   const summary=review(data,action,payload.data)
   if(summary&&!(await ask(summary)))throw Error('')
   if(stale())throw Error('')
   receipt(actor,key)
   let uncertain=false,checking=false,closed=false,known=false,result:AnyRow
   for(;;){
     try{
       if(checking&&!(await verify(actor,key))){
         if(stale())throw Error('')
         closed=true;released.current.add(source);receipt(actor,'')
         throw Error('这笔提交未保存，旧请求已关闭。请核对内容后重新提交。')
       }
       if(stale())throw Error('')
       if(checking)known=true
       result=await api('command',payload,undefined,receiptInfo)
       break
     }catch(e){
       if(stale())throw Error('')
       if(closed)throw e
       const status=e instanceof ApiError?e.status:0
       if(status===401||status===428){if(!uncertain)receipt(actor,'');throw e}
       if(status>=400&&status<500&&status!==408){
         if(!uncertain){receipt(actor,'');throw e}
         if(known){
           // The record exists, but permissions to see it have since changed.
           receipt(actor,'')
           await refresh()
           throw Error('原提交已保存，当前无权查看详情。请勿再次登记。')
         }
       }
       // A failed retry is not proof that the first attempt failed. Never mint a new key here.
       uncertain=true
       checking=!(await ask({intent:'unknown',title:'还没收到提交回执',
         help:'内容已锁定。可以按原请求重试，或核对是否已保存并关闭未入账的旧请求。',
         rows:[['请求号',key]],primary:'原样重试',secondary:'核对提交状态',
         error:checking?'暂时无法核对，请检查网络后重试。':''}))
       if(stale())throw Error('')
     }
   }
   if(stale())throw Error('')
   receipt(actor,'')
   form?.removeAttribute('data-unsaved')
   form?.querySelectorAll('[data-unsaved]').forEach(e=>e.removeAttribute('data-unsaved'))
   const version=await refresh(result.date?.slice(0,7),['order','inquiry','slip','draft_confirm'].includes(action)?noFilter:undefined)
   if(stale())throw Error('')
   const follow=afterSave.current
   if(follow)window.setTimeout(()=>{if(!stale())follow()},0)
   if(version<receiptInfo.revision)notice('已保存，列表还未更新。请刷新查看，无需再次提交。',true)
   else notice(result.replayed?'已核对，原提交已保存。':result.message||'已保存')
   return result
  }finally{
    if(!stale()){writing.current=false;afterSave.current=undefined;set(undefined)}
  }
 }
 return {submit,guard,overlay:prompt&&<Confirm prompt={prompt} answer={answer}/>}
}
