import {useState} from 'react'
import {ArrowRight,Check,ChevronRight,Link2,RefreshCw} from 'lucide-react'
import {AnyRow,ApiError,DealCandidate,DealFieldsData,DealInfo,DealMatch,Order,asMsg,cash,fresh,useApp,when} from './domain'
import {Btn,Empty,Field,FormSection,Input,KeyValue,Notice,Pair,Select,StateTag} from './ui'
import {Body} from './Panels'
import {DealFields} from './DealFields'
import './deal-match.css'

export function needsChoice(m?:DealMatch){
 return m?.state==='multiple'||m?.state==='stale'
}

export function DealProgress({match:m}:{match?:DealMatch}){
 if(needsChoice(m))return <StateTag tone="amber">待选择询盘</StateTag>
 return m?.verified?<StateTag tone="green">已核对</StateTag>:<StateTag tone="blue">待核对</StateTag>
}

function InquiryChoice({match:m,value,on,editable}:{match:DealMatch;value?:string;on:(candidate?:DealCandidate)=>void;editable:boolean}){
 const {data:d,show,can}=useApp()
 const selected=m.candidates.find(c=>c.id===value)
 const view=can('view_inquiries')&&m.state!=='hidden'
 const automatic=m.state==='auto'&&selected&&m.selected_id===selected.id
 const visible=editable?m.candidates:selected?[selected]:[]
 const choose=editable&&(m.candidates.length>0||needsChoice(m))
 return <FormSection title="历史询盘" extra={view&&selected&&d.inquiries.some(i=>i.id===selected.id)?
  <Btn variant="link" onClick={()=>show('inquiry',selected.id)}>原询盘<ChevronRight size={14}/></Btn>:undefined}>
  {!view?<p className="mini-help">当前权限下不展示询盘，保留原关联。</p>:<>
   {needsChoice(m)&&value===undefined&&<Notice kind="warn">{m.state==='stale'?'原关联有变化，请重新核对。':m.candidates.length>1?'匹配到 '+m.candidates.length+' 条询盘。':'匹配到多条询盘，仅列出可见记录。'}{editable?' 请选择一条或暂不关联。':' 等待运营选择。'}</Notice>}
   {automatic&&<p className="auto-source"><Link2 size={15}/>已自动关联{editable?'，如有误可重新选择':''}</p>}
   {!visible.length&&!needsChoice(m)&&<p className="mini-help">{m.state==='offline'?'线下开发，不计入线上询盘。':m.state==='manual'?'已选择暂不关联。':'未匹配到历史询盘。'}{editable?'可手动补充来源。':''}</p>}
   {(choose||visible.length>0)&&<div role={choose?'radiogroup':'group'} aria-label="关联历史询盘" className="deal-candidates">
    {visible.map(c=><label key={c.id} className={'deal-candidate'+(c.id===value?' selected':'')}>
     {choose&&<input type="radio" name="deal-inquiry" value={c.id} checked={c.id===value} onChange={()=>on(c)}/>}
     <span className="deal-candidate-body">
      <span><b>{c.store||c.platform}</b><time>{c.date}</time></span>
      <small>{[c.store&&c.platform,c.account||'未留用户 ID',c.seller].filter(Boolean).join(' · ')}</small>
      {(c.reason||c.status==='重复')&&<small>{[c.reason,c.status==='重复'?'重复询盘，转化计入有效首询':''].filter(Boolean).join(' · ')}</small>}
     </span>
    </label>)}
    {choose&&<label className={'deal-candidate skip'+(value===''?' selected':'')}>
     <input type="radio" name="deal-inquiry" value="" checked={value===''} onChange={()=>on()}/>暂不关联
    </label>}
   </div>}
  </>}
 </FormSection>
}

export function DealPanel({id}:{id:string}){
 const {data:d,can}=useApp()
 const o=d.contract_orders.find(x=>x.id===id)
 const [revision,reload]=useState(0)
 if(!can('view_contracts')||!o?.deal||o.status!=='已审核')return <Body><Empty title="无权查看或记录已变更"/></Body>
 return <DealEditor key={revision} live={o} reload={()=>reload(n=>n+1)}/>
}

function DealEditor({live,reload}:{live:Order;reload:()=>void}){
 const {data:d,show,staff,submit,close,can,refresh}=useApp()
 // Keep the chosen inquiry and the server's candidate token from the same snapshot.
 const [o]=useState(live)
 const deal=o.deal as DealInfo,match=deal.match
 const write=can('edit_contracts')
 const supplement=write&&d.identity.role!=='ops'
 const approve=supplement&&can('approve')
 const verify=write&&can('verify_contracts')&&!!match
 const choose=verify&&match?.state!=='hidden'&&can('view_inquiries')
 const initial=needsChoice(match)?undefined:match?.selected_id||''
 const [selected,setSelected]=useState<string|undefined>(initial)
 const [channel,setChannel]=useState(o.channel||'待定')
 const [v,set]=useState<DealFieldsData>(deal.extra)
 const [status,setStatus]=useState(deal.review.status||'待核')
 const [category,setCategory]=useState(o.category||'待核')
 const [basis,annotate]=useState(deal.review.basis||''),[key,next]=useState(fresh)
 const [err,fail]=useState(''),[busy,loading]=useState(''),[conflict,setConflict]=useState(false)
 const stale=conflict||live.version!==o.version||live.deal?.match?.token!==match?.token
 const candidate=match?.candidates.find(i=>i.id===selected)
 const lead=choose?candidate?.date:deal.lead_linked?deal.lead_on:undefined
 const unresolved=choose&&selected===undefined
 const reviewChanged=approve&&((deal.review.status||'待核')!==status||(deal.review.basis||'')!==basis)
 const sourceChanged=choose&&(selected!==initial||channel!==(o.channel||'待定'))
 const blocked=!!busy||stale
 const active=verify||supplement
 function touch(){next(fresh());fail('')}
 function pick(c?:DealCandidate){
   touch()
   setSelected(c?.id||'')
   setChannel(c?.platform||o.channel||'待定')
   const original=c&&c.id===match?.selected_id
   set({...v,store:original?deal.extra.store||c.store:c?.store||'',lead_on:c?undefined:deal.extra.lead_on})
 }
 async function save(confirm:boolean){
   if(blocked||!active)return
   const attrs:AnyRow={id:o.id,version:o.version,extra:v}
   if(confirm){
    if(!verify||!match||reviewChanged||unresolved)return
    attrs.match_token=match.token
    attrs.category=category
    if(choose){attrs.inquiry_id=selected;attrs.channel=channel}
   }else{
    if(!supplement||sourceChanged)return
    if(approve)attrs.category=category
    if(reviewChanged){attrs.check=status;attrs.basis=basis}
   }
   const action=confirm?'verify_deal':'deal'
   loading(action);fail('')
   try{await submit(action,attrs,key);close()}
   catch(e){
    if(e instanceof ApiError&&e.status===409){setConflict(true);await refresh()}
    else fail(asMsg(e))
   }finally{loading('')}
 }
 const currentReview=match?.verified&&<span className="verified-by">{[match.actor&&staff(match.actor),match.at&&when(match.at)].filter(Boolean).join(' · ')}</span>
 return <Body error={err} actions={<>
  {stale&&!busy?<><span className="deal-conflict">合同或询盘已更新，请重新核对。</span><Btn onClick={async()=>{await refresh();reload()}}><RefreshCw size={15}/>载入新版</Btn></>:
   <div className="deal-actions">
    <Btn variant="ghost" onClick={()=>close()} disabled={!!busy}>{active?'取消':'关闭'}</Btn>
    {supplement&&<Btn variant={verify?'plain':'primary'} busy={busy==='deal'} disabled={blocked||sourceChanged} reason={sourceChanged?'已调整询盘来源，请用「确认核对」保存':'正在处理成交资料'} onClick={()=>save(false)}>保存成交资料</Btn>}
    {verify&&<Btn variant="primary" busy={busy==='verify_deal'} disabled={blocked||reviewChanged||unresolved} reason={unresolved?'请先选择本次成交对应的询盘':reviewChanged?'请先保存人工核对结果':'正在处理成交资料'} onClick={()=>save(true)}><Check size={16}/>确认核对</Btn>}
   </div>}
 </>}>
  <div className="context-bar"><Pair head={o.name} sub={o.number}/><b>¥ {cash(o.amount)}</b></div>
  <FormSection title="已审合同" extra={can('view_orders')&&d.orders.some(row=>row.id===o.id)&&<Btn variant="link" onClick={()=>show('order',o.id)}>原订单<ArrowRight size={14}/></Btn>}>
   <div className="deal-facts">
    <Pair head={o.signed_on} sub="签约日"/><Pair head={staff(o.owner_id)} sub={o.team}/>
    <Pair head={o.lines.map(i=>i.product+' ¥'+cash(i.net)).join('、')} sub="采购产品"/>
    <Pair head={<DealProgress match={match}/>} sub={currentReview||'运营核对'}/>
    <Pair head={deal.days==null?'—':deal.days+' 天'} sub="获客至成交"/>
    <Pair head={deal.estimated_gross==null?'—':'¥ '+cash(deal.estimated_gross)} sub="预估毛利润"/>
   </div>
  </FormSection>
  <fieldset className="deal-editor" disabled={blocked}>
   {match&&<InquiryChoice match={match} editable={choose&&!reviewChanged} value={selected} on={pick}/>}
   <FormSection title="成交客户信息">
    {!active?<KeyValue rows={[[ '获客渠道',channel],['店铺',v.store||candidate?.store||'—'],['购买类型',category],['获客日',lead||v.lead_on||'—'],
     ['成交日期',v.won_on||o.signed_on],['客户类别',v.client_type||'—'],['项目地址',v.address||'—'],['预估利润率',v.rate?String(v.rate).replace(/[%％]$/,'')+'%':'—'],['统计期',v.period_label||'—']]}/>:<>
    <div className="form-grid">
     <Field label="获客渠道"><Select items={d.order_channels} value={channel} disabled={!choose||selected!==''||reviewChanged}
      on={x=>{touch();setChannel(x);if(x!==channel)set({...v,store:''})}}/></Field>
     <Field label="首购 / 复购"><Select value={category} disabled={!approve&&!verify} on={x=>{setCategory(x);touch()}} items={['首购','复购','待核']}/></Field>
    </div>
    <DealFields value={v} on={val=>{touch();set(val)}} channel={channel} lead={lead}/></>}
    {candidate?.store&&candidate.store!==v.store&&<p className="mini-help">仅修改本次成交的店铺。<Btn variant="link" onClick={()=>{touch();set({...v,store:candidate.store})}}>恢复为{candidate.store}</Btn></p>}
   </FormSection>
   {(d.identity.role!=='ops'||deal.review.status)&&<FormSection title="人工核对" extra={<small>未连接金蝶</small>}>
    {approve?<fieldset className="form-grid" disabled={sourceChanged}>
     <Field label="是否一致" wide><Select value={status} on={x=>{setStatus(x);touch()}} items={['待核','一致','有差异']}/></Field>
     <Field label="核对依据" wide required={status!=='待核'}><Input value={basis} on={s=>{annotate(s);touch()}} placeholder="核对来源、差异说明或凭证号" maxLength={250}/></Field>
    </fieldset>:<KeyValue rows={[['是否一致',deal.review.status||'待核'],['核对依据',deal.review.basis||'—']]}/>}
    {deal.review.actor&&<p className="mini-help">{staff(deal.review.actor)} · {when(deal.review.at)}</p>}
    {reviewChanged&&verify&&<p className="mini-help">请先用「保存成交资料」保存人工核对结果。</p>}
   </FormSection>}
  </fieldset>
  <p className="mini-help">补充资料不改变合同金额、签约月份或回款。</p>
 </Body>
}
