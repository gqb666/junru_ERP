import {memo,useRef,useState} from 'react'
import Markdown from 'react-markdown'
import type {Root,Element,ElementContent} from 'hast'
import remarkGfm from 'remark-gfm'
import Bubble from '@ant-design/x/es/bubble/Bubble'
import {ArrowUpRight,ChevronDown,Copy,FilePenLine,RotateCcw,Table2} from 'lucide-react'
import {FileCard} from './WorkChart'
import {copy,noFilter,useApp,type ChatSource} from './domain'
import {Btn,Mark,Notice} from './ui'
import {pages} from './Shell'
import AgentSteps from './AgentSteps'
import {InquiryHistory} from './InquiryHistory'
import type {Attempt,Message} from './useConversation'

const mdTags=['p','h1','h2','h3','h4','h5','h6','ul','ol','li','strong','em','del','br','hr',
 'code','pre','blockquote','table','thead','tbody','tr','th','td']
const mdPlugins=[remarkGfm]
// Preserve each heading on its value when a wide Markdown table stacks on a phone.
function tableLabels(){
 const isTag=(x:ElementContent):x is Element=>x.type==='element'
 const text=(node:ElementContent):string=>node.type==='text'?node.value:node.type==='element'?node.children.map(text).join(''):''
 function visit(node:Root|Element){
  for(const child of node.children){
   if(child.type!=='element')continue
   if(child.tagName!=='table'){visit(child);continue}
   const head=child.children.filter(isTag).find(el=>el.tagName==='thead')
   const body=child.children.filter(isTag).find(el=>el.tagName==='tbody')
   const labels=head?.children.filter(isTag)[0]?.children.filter(isTag).map(text)||[]
   if(!body||labels.length<4)continue
   child.properties.dataStack='yes'
   for(const row of body.children.filter(isTag)){
    row.children.filter(isTag).forEach((td,i)=>{td.properties.dataLabel=labels[i]||''})
   }
  }
 }
 return (tree:Root)=>visit(tree)
}
const htmlPlugins=[tableLabels]
const MessageBody=memo(function MessageBody({text,streaming,onBuyer,buyers}:{text:string;streaming:boolean;buyers?:string[];onBuyer?:(id:string)=>void}){
 // Keep a partially received table row out of the rendered table.
 const lastLine=text.lastIndexOf('\n')+1
 const markdown=streaming&&text.slice(lastLine).trimStart().startsWith('|')?text.slice(0,lastLine):text
 return <div className="chat-markdown">
  <Markdown skipHtml allowedElements={mdTags} unwrapDisallowed remarkPlugins={mdPlugins} rehypePlugins={htmlPlugins}
   components={{
    code:({children})=>onBuyer&&typeof children==='string'&&buyers?.includes(children)?
     <button type="button" className="inquiry-id-link" title="查看这位买家的聊天记录" onClick={()=>onBuyer(children)}><code>{children}</code></button>:<code>{children}</code>,
    table:({children,node})=><div className="chat-table" tabIndex={0}><table data-stack={node?.properties.dataStack==='yes'?'yes':undefined}>{children}</table></div>
   }}>
   {markdown}
  </Markdown>
 </div>
})

function SourceLink({source:s}:{source:ChatSource}){
 const {data:d,refresh,show,go,can}=useApp()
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



export function Answer({message:m,attempt,locked,retry}:{message:Message;attempt?:Attempt;locked:boolean;retry?:()=>void}){
 const {can,assistant,notice,go,route}=useApp()
 const fresh=useRef(!!attempt)
 const streaming=!!attempt&&!attempt.stopped&&!attempt.error
 const sources=can('query')?m.sources.filter(s=>!s.file_id):[]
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
  <Bubble placement="end" content={m.question} className="chat-question" variant="filled" shape="corner"
    classNames={{content:'jr-question-text'}}/>
  <Bubble placement="start" variant="borderless" className="chat-answer" streaming={streaming} typing={false}
   classNames={{body:'jr-answer-body',content:'jr-answer-content'}} avatar={<Mark size={29}/>}
   content={m.answer} contentRender={()=><div className={'chat-reply'+(fresh.current?' chat-fresh':'')}>
    {(streaming||!!steps.length)&&<AgentSteps steps={steps} live={streaming&&!answering} answering={answering}
      startedAt={attempt?.startedAt} replyMs={attempt?.replyMs} stopped={!!attempt?.stopped} error={!!attempt?.error}/>}
    {m.answer&&<MessageBody text={m.answer} streaming={streaming} buyers={buyers} onBuyer={buyers?.length?openBuyer:undefined}/>}
    {products.map(s=><FileCard key={s.file_id} item={{file_id:s.file_id!,name:s.title,kind:s.file_kind||'txt',size:0}}/>)}
    {attempt?.error&&<Notice kind="error">{attempt.error}</Notice>}
    {attempt?.stopped&&<small>已停止生成</small>}
    {!streaming&&<div className="chat-meta">
     {inquiry&&can('shop')&&can('view_inquiries')&&<button type="button" className="chat-source" onClick={()=>go('stores',inquiry.tab)}><Table2 size={14}/>查看询盘明细<ArrowUpRight size={13}/></button>}
     {historyEnabled&&<InquiryHistory sources={sources} selectedBuyer={selectedBuyer} reset={()=>openBuyer('')}/>}
     {sources.length>0&&<details className="chat-references">
      <summary>{sources.length} 条来源 <ChevronDown size={13}/></summary>
      <div className="chat-sources">{sources.map((s,i)=><SourceLink source={s} key={i}/>)}</div>
     </details>}
     {retry&&<Btn className="sm" variant="link" disabled={locked} onClick={retry}><RotateCcw size={14}/>{m.retryable?'重新查询':'重试'}</Btn>}
     {m.answer&&!m.retryable&&<button type="button" className="chat-mini" aria-label="复制 Markdown" title="复制回答" onClick={copyText}><Copy size={14}/></button>}
     {route!=='agent1688'&&can('entry')&&m.answer&&!m.retryable&&<button type="button" className="chat-mini" aria-label="转到录单助手" title="把原问题带到录单助手" disabled={locked}
       onClick={()=>assistant('auto',undefined,false,m.question)}><FilePenLine size={15}/></button>}
    </div>}
   </div>}/>
 </article>
}
