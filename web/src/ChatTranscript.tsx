import {lazy,Suspense,useRef,useState} from 'react'
import {MessageBody} from './ReplyMarkdown'
import Bubble from '@ant-design/x/es/bubble/Bubble'
import {ArrowUpRight,ChevronDown,Copy,FilePenLine,Globe2,RotateCcw,Table2} from 'lucide-react'
import {FileCard} from './WorkChart'
import {copy,noFilter,useApp,type ChatSource} from './domain'
import {Btn,Mark,Notice} from './ui'
import {pages} from './Shell'
import AgentSteps from './AgentSteps'
import {FileStrip} from './Attachments'
import {InquiryHistory} from './InquiryHistory'
import type {Attempt,Message} from './useConversation'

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

function SourceLink({source:s}:{source:ChatSource}){
 const {data:d,refresh,show,go,can}=useApp()
 if(s.url){
  try{
   const page=new URL(s.url)
   if(['http:','https:'].includes(page.protocol)&&!page.username&&!page.password){
    const subtitle=[page.hostname,s.published_at?.slice(0,10)].filter(Boolean).join(' · ')
    return <a className="chat-source web-source" href={page.href} title={s.title} target="_blank" rel="noopener noreferrer" referrerPolicy="no-referrer">
     <Globe2 size={15}/><span>{s.title}<small>{subtitle}</small></span><ArrowUpRight size={14}/>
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



export function Answer({message:m,attempt,locked,retry,decline}:{message:Message;attempt?:Attempt;locked:boolean;retry?:()=>void;decline?:()=>void}){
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
     (streaming||!!steps.length)&&<AgentSteps steps={steps} delivery={m.delivery} question={m.question} live={streaming&&!answering} answering={answering}
      startedAt={attempt?.startedAt} replyMs={attempt?.replyMs} stopped={!!attempt?.stopped} error={!!attempt?.error}/>}
    {m.answer&&<MessageBody text={m.answer} media={m.media} streaming={streaming} buyers={buyers} onBuyer={buyers?.length?openBuyer:undefined}/>}
    {m.details&&can('query')&&(m.details.books?can('files'):route==='agent1688'&&can('shop'))&&<Suspense fallback={null}><ResultTables key={m.details.turn} details={m.details}/></Suspense>}
    {m.incomplete&&!streaming&&!m.answer.includes(m.incomplete)&&<Notice kind="warn">{m.incomplete}</Notice>}
    {products.map(s=><FileCard key={s.file_id} item={{file_id:s.file_id!,name:s.title,kind:s.file_kind||'txt',size:0}}/>)}
    {attempt?.error&&<Notice kind={attempt.approval?'warn':'error'}>{attempt.approval?<>这项操作需要确认。工具：<b>{attempt.approval.tool_name}</b>。参数：<code>{approvalSummary(attempt.approval)}</code>{attempt.approval.reason&&<span>（{attempt.approval.reason}）</span>}</>:attempt.error}</Notice>}
    {attempt?.stopped&&<small>已停止生成</small>}
    {!streaming&&<div className="chat-meta">
     {inquiry&&can('shop')&&can('view_inquiries')&&<button type="button" className="chat-source" onClick={()=>go('stores',inquiry.tab)}><Table2 size={14}/>查看询盘明细<ArrowUpRight size={13}/></button>}
     {historyEnabled&&<InquiryHistory sources={sources} selectedBuyer={selectedBuyer} reset={()=>openBuyer('')}/>}
     {sources.length>0&&<details className="chat-references">
      <summary>{sources.length} 条来源 <ChevronDown size={13}/></summary>
      <div className="chat-sources">{sources.map((s,i)=><SourceLink source={s} key={i}/>)}</div>
     </details>}
     {can('entry')&&m.sources.filter(s=>s.draft_id).map(s=><Btn key={s.draft_id} variant="soft" className="sm" onClick={()=>assistant('auto',s.draft_id)}>
      <FilePenLine size={14}/>查看录入草稿</Btn>)}
     {attempt?.approval?.task_id&&decline&&<Btn className="sm" variant="ghost" disabled={locked} onClick={decline}>取消操作</Btn>}
     {retry&&<Btn className="sm" variant={attempt?.approval?'warn':'link'} disabled={locked} onClick={retry}><RotateCcw size={14}/>{attempt?.approval?'确认并继续':m.retryable?'重新查询':'重试'}</Btn>}
     {m.answer&&!m.retryable&&<button type="button" className="chat-mini" aria-label="复制 Markdown" title="复制回答" onClick={copyText}><Copy size={14}/></button>}
     {route==='chat'&&can('entry')&&m.answer&&!m.retryable&&<button type="button" className="chat-mini" aria-label="转到录单助手" title="把原问题带到录单助手" disabled={locked}
       onClick={()=>assistant('auto',undefined,false,m.question)}><FilePenLine size={15}/></button>}
    </div>}
   </div>}/>
 </article>
}
