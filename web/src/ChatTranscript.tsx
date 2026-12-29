import {lazy,Suspense,useRef,useState} from 'react'
import {MessageBody} from './ReplyMarkdown'
import Bubble from '@ant-design/x/es/bubble/Bubble'
import {ArrowUpRight,ChevronDown,Copy,FilePenLine,Globe2,PanelsTopLeft,RotateCcw,Table2} from 'lucide-react'
import {FileCard} from './WorkChart'
import {copy,noFilter,useApp,type ChatSource} from './domain'
import {Btn,Mark,Notice} from './ui'
import {pages} from './Shell'
import AgentSteps from './AgentSteps'
import {FileStrip} from './Attachments'
import {InquiryHistory} from './InquiryHistory'
import type {Attempt,Message} from './useConversation'

const AnswerEditor=lazy(()=>import('./AnswerEditor'))
const ResultTables=lazy(()=>import('./ResultTables'))

function approvalSummary(value:Attempt['approval']):string{
 if(!value)return ''
 const rows=Object.entries(value.arguments||{}).map(([key,raw])=>{
  if(/token|secret|password|authorization|cookie|key/i.test(key))return key+'=[已隐藏]'
  const text=typeof raw==='string'?raw:JSON.stringify(raw)
  return key+'='+String(text??'').slice(0,180)
 })
 return rows.slice(0,6).join('，')||'无参数'
}

function approvalDiff(value:Attempt['approval']){
 const diff=value?.diff
 if(!diff)return null
 const counts=diff.counts?Object.entries(diff.counts).map(([k,n])=>k+' '+n).join(' · '):''
 const sample=(diff.changes||[]).slice(0,4).map((row,i)=>{
  const after=row.after as Record<string,unknown>|undefined
  return <li key={i}>{row.status==='unchanged'?'沿用已有记录':'新增记录'}{after?.store?' · '+String(after.store):''}{after?.start?' · '+String(after.start):''}{after?.tool?' · '+String(after.tool):''}</li>
 })
 return <div className="confirmation-diff" aria-label="写入前差异预览">
  <b>写入前差异预览</b><span>{diff.summary||counts||'已生成变更预览'}</span>
  {sample.length>0&&<ul>{sample}</ul>}
  {(diff.changes?.length||0)>sample.length&&<small>另有 {(diff.changes?.length||0)-sample.length} 行，提交后仍按服务端校验。</small>}
 </div>
}

function SourceLink({source:s}:{source:ChatSource}){
 const {data:d,refresh,show,go,can}=useApp()
 if(s.url){
  try{
   const page=new URL(s.url)
   if(['http:','https:'].includes(page.protocol)&&!page.username&&!page.password){
    const subtitle=[page.hostname,s.published_at?.slice(0,10)].filter(Boolean).join(' · ')
    return <a className="chat-source web-source" href={page.href} title={s.title} target="_blank" rel="noopener noreferrer" referrerPolicy="no-referrer">
     <Globe2 size={15}/><span>{s.title}<small>{subtitle}</small>{s.excerpt&&<small className="source-excerpt">{s.excerpt}</small>}</span><ArrowUpRight size={14}/>
    </a>
   }
  }catch{/* A malformed legacy link stays inert. */}
 }
 const route=s.route&&pages.some(p=>p.id===s.route&&can(p.right))?s.route:undefined
 const direct=s.id&&s.kind&&(
  s.kind==='order'&&can('view_orders')&&d.orders.some(row=>row.id===s.id)||
  s.kind==='inquiry'&&can('view_inquiries')&&d.inquiries.some(row=>row.id===s.id)||
  s.kind==='client'&&can('view_clients')&&d.customers.some(row=>row.id===s.id)||
  s.kind==='deal'&&can('view_contracts')&&d.contract_orders.some(row=>row.id===s.id)||
  s.kind==='receipt'&&can('view_cash')&&d.payments.some(row=>row.id===s.id))
 async function open(){
  if(direct&&s.kind){show(s.kind,s.id);return}
  if(route){
   if(route!=='stores'&&s.month&&/^\d{4}-\d{2}$/.test(s.month))await refresh(s.month,noFilter)
   go(route,s.tab)
  }
 }
 const title=[s.title,s.tool==='find_subjects'?'':s.period||s.month].filter(Boolean).join(' · ')
 return <button type="button" className="chat-source" disabled={!direct&&!route} onClick={open} title={s.tool}>
  <Table2 size={14}/><span>{title}</span>{(direct||route)&&<ArrowUpRight size={14}/>}
 </button>
}



export function Answer({message:m,attempt,locked,retry,approveSession,recheck,decline,onUse,profile}:{message:Message;attempt?:Attempt;locked:boolean;retry?:()=>void;approveSession?:()=>void;recheck?:()=>void;decline?:()=>void;onUse?:(text:string)=>void;profile?:string}){
 const [editing,edit]=useState(false)
 const {can,assistant,notice,go,route}=useApp()
 const fresh=useRef(!!attempt)
 const streaming=!!attempt&&!attempt.stopped&&!attempt.error
 const sources=can('query')?m.sources.filter(s=>!s.file_id&&!s.draft_id):[]
 const inquiry=sources.find(s=>s.route==='stores'&&s.tab?.startsWith('inquiry:'))
 const [selectedBuyer,openBuyer]=useState('')
 const historyEnabled=!!inquiry&&route==='agent1688'&&can('shop')&&can('view_inquiries')
 const details=sources.filter(s=>s.tool==='shop_1688_inquiry_details')
 const detailTabs=new Set(details.map(s=>s.tab))
 const buyers=historyEnabled&&!streaming&&detailTabs.size===1?details.flatMap(s=>s.buyers||[]):undefined
 const products=can('files')&&can('query')?m.sources.filter(s=>s.file_id):[]
 async function copyText(){
  try{await copy(m.answer);notice('已复制')}catch{notice('复制失败，请选中回复手动复制',true)}
 }
 const steps=m.steps||[]
 const answering=!!m.answer.trim()
 return <article className="chat-turn">
  {!!m.attachments?.length&&<FileStrip files={m.attachments}/>}
  <Bubble placement="end" content={m.question} className="chat-question" variant="filled" shape="corner"
    classNames={{content:'jr-question-text'}}/>
  <Bubble placement="start" variant="borderless" className="chat-answer" streaming={streaming} typing={false}
   classNames={{avatar:'jr-answer-avatar',body:'jr-answer-body',content:'jr-answer-content'}} avatar={<Mark size={29}/>}
   content={m.answer} contentRender={()=><div className={'chat-reply'+(fresh.current?' chat-fresh':'')}>
    {streaming&&attempt.transfer?<span role="status" className="photo-transfer">{attempt.transfer}</span>:
     (streaming||!!steps.length)&&<AgentSteps steps={steps} delivery={m.delivery} usage={m.usage} limits={m.limits} waiting={!!attempt?.approval} question={m.question} live={streaming&&!answering} answering={answering}
      startedAt={attempt?.startedAt} replyMs={attempt?.replyMs} stopped={!!attempt?.stopped} error={!!attempt?.error}/>}
    {m.answer&&<MessageBody text={m.answer} media={m.media} streaming={streaming} buyers={buyers} onBuyer={buyers?.length?openBuyer:undefined}/>}
    {m.details&&can('query')&&(m.details.books?can('files'):route==='agent1688'&&can('shop'))&&<Suspense fallback={null}><ResultTables key={m.details.turn} details={m.details}/></Suspense>}
    {m.incomplete&&!streaming&&!m.answer.includes(m.incomplete)&&<Notice kind="warn">{m.incomplete}</Notice>}
    {products.map(s=><FileCard key={s.file_id} onUse={onUse} item={{file_id:s.file_id!,name:s.title,kind:s.file_kind||'txt',size:0}}/>)}
    {attempt?.approval?<section className="confirmation-review" aria-label="待确认操作">
      <div><strong>{attempt.approval.tool_label||attempt.approval.tool_name}</strong>
       {attempt.approval.tool_label&&<code>{attempt.approval.tool_name}</code>}</div>
      <p>{approvalSummary(attempt.approval)}</p>
      {approvalDiff(attempt.approval)}
      <small>{attempt.approval.reason||'确认后才会执行此操作。'}</small>
     </section>:attempt?.error&&<Notice kind="error">{attempt.error}</Notice>}
    {attempt?.recovery==='checking'&&<small role="status">正在核对已执行的操作…</small>}
    {attempt?.stopped&&!attempt.recovery&&<small>{attempt.resume?'已保留执行记录，可从上次进度继续。':'已停止生成'}</small>}
    {!streaming&&<div className="chat-meta">
     {inquiry&&can('shop')&&can('view_inquiries')&&<button type="button" className="chat-source" onClick={()=>go('stores',inquiry.tab)}><Table2 size={14}/>查看询盘明细<ArrowUpRight size={13}/></button>}
     {historyEnabled&&<InquiryHistory sources={sources} selectedBuyer={selectedBuyer} reset={()=>openBuyer('')}/>}
     {sources.length>0&&<details className="chat-references">
      <summary>{sources.length} 条来源 <ChevronDown size={13}/></summary>
      <div className="chat-sources">{sources.map((s,i)=><SourceLink source={s} key={i}/>)}</div>
     </details>}
     {can('entry')&&m.sources.filter(s=>s.draft_id).map(s=><Btn key={s.draft_id} variant="soft" className="sm" onClick={()=>assistant('auto',s.draft_id)}>
      <FilePenLine size={14}/>查看录入草稿</Btn>)}
     {attempt?.resume&&decline&&<Btn className="sm" variant="ghost" disabled={locked} onClick={decline}>{attempt.approval?'取消操作':'归档任务'}</Btn>}
     {attempt?.recovery==='review'&&recheck&&<Btn className="sm" variant="soft" disabled={locked} onClick={recheck}>重新核对任务</Btn>}
     {retry&&!attempt?.recovery&&<Btn className="sm" variant={attempt?.approval?'warn':'link'} disabled={locked} onClick={retry}><RotateCcw size={14}/>{attempt?.approval?'确认并继续':attempt?.resume?'继续执行':m.retryable?'重新查询':'重试'}</Btn>}
     {attempt?.approval&&approveSession&&!attempt.recovery&&<Btn className="sm" variant="soft" disabled={locked} onClick={approveSession}>本对话自动允许</Btn>}
     {m.answer&&!m.retryable&&<button type="button" className="chat-mini" aria-label="复制 Markdown" title="复制回答" onClick={copyText}><Copy size={14}/></button>}
     {m.turn_id&&m.answer&&!m.retryable&&!streaming&&onUse&&<button type="button" className="chat-mini" aria-label="编辑答复" title="编辑、预览和对比版本" onClick={()=>edit(true)}><PanelsTopLeft size={15}/></button>}
     {route==='chat'&&can('entry')&&m.answer&&!m.retryable&&<button type="button" className="chat-mini" aria-label="转到录单助手" title="把原问题带到录单助手" disabled={locked}
       onClick={()=>assistant('auto',undefined,false,m.question)}><FilePenLine size={15}/></button>}
    </div>}
   </div>}/>
  {editing&&onUse&&<Suspense fallback={null}><AnswerEditor message={m} profile={profile||''} onUse={onUse} close={()=>edit(false)}/></Suspense>}
 </article>
}
