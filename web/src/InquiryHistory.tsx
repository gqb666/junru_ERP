import {useEffect,useState} from 'react'
import {Check,ChevronLeft,ChevronRight,Copy,MessagesSquare,Package} from 'lucide-react'
import {api,asMsg,copy,type ChatSource} from './domain'
import {Btn,FormError,IconBtn,Input,Select,Spin} from './ui'
import {WorkDialog} from './Operations'
import './store-analytics.css'

type Message={time:string;actor:string;speaker?:string;text:string}
type Conversation={messages:Message[];truncated:boolean;original:boolean;complete:boolean}
type Page={snapshot:string;columns:string[];rows:(string|number|null)[][];more:boolean;note:string}
type Scope={store:string;date:string;buyer?:string}

function MessageText({text}:{text:string}){
 // Preserve the exact platform message. Product metadata is text, never a remote link.
 const payload=text.length<32000&&text.match(/商品[：:]\s*(\{.*\})\s*$/s)
 if(payload){
  try{
   const product=JSON.parse(payload[1])
   const title=product?.商品标题
   if(typeof title==='string'&&title.trim())return <details className="inquiry-product">
    <summary><Package size={16}/><strong>{title}</strong><span>商品卡原文</span></summary>
    <p dir="auto">{text}</p>
   </details>
  }catch{/* Unstructured text stays readable as received. */}
 }
 return <p dir="auto">{text}</p>
}

export function BuyerID({id}:{id:string}){
 const [copied,mark]=useState(false),[failed,fail]=useState(false)
 useEffect(()=>{if(copied){const timer=setTimeout(()=>mark(false),2000);return()=>clearTimeout(timer)}},[copied])
 async function save(){
  try{await copy(id);fail(false);mark(true)}catch{fail(true)}
 }
 return <div className="inquiry-id">
  <span>买家 ID</span><code dir="ltr">{id}</code>
  <IconBtn label={copied?'已复制买家 ID':'复制买家 ID'} onClick={save}>{copied?<Check size={15}/>:<Copy size={15}/>}</IconBtn>
  {failed&&<small>请选中 ID 手动复制</small>}
 </div>
}

export function BuyerMessages({snapshot,buyer}:{snapshot:string;buyer:string}){
 const [body,show]=useState<Conversation>(),[error,fail]=useState(''),[query,search]=useState('')
 useEffect(()=>{
  let active=true
  show(undefined);fail('');search('')
  api<Conversation>('commerce/analytics/conversation',{snapshot,buyer}).then(v=>{if(active)show(v)})
    .catch(e=>{if(active)fail(asMsg(e))})
  return()=>{active=false}
 },[snapshot,buyer])
 const needle=query.trim().toLowerCase()
 const messages=body?.messages.filter(m=>!needle||m.text.toLowerCase().includes(needle))||[]
 return <div className="store-chat-preview">
  <div><strong>询盘对话</strong>{body&&<small>{body.original?'Accio 原文':'已遮挡常见联系方式'} · {needle?messages.length+' / ':''}{body.messages.length} 条</small>}</div>
  {error?<FormError value={error}/>:!body?<Spin/>:<>
   {body.messages.length>8&&<Input type="search" aria-label="搜索聊天内容" placeholder="搜索聊天内容" value={query} on={search}/>}
   {!body.complete&&<small>平台未返回全部对话，以下是已核实的记录。</small>}
   <ol aria-label="询盘对话" tabIndex={0} key={needle}>{messages.map((m,i)=><li key={i} data-side={m.actor}>
    <small>{m.speaker||m.actor}　{m.time}</small><MessageText text={m.text}/>
   </li>)}
   {!messages.length&&<li>没有匹配的消息</li>}</ol>
   {body.truncated&&<small>当前权限仅可查看对话节选。</small>}
  </>}
 </div>
}

function ShopConversations({scope}:{scope:Scope}){
 const [record,show]=useState<{snapshot:string;ids:string[];times:string[];note:string}>()
 const [error,fail]=useState(''),[buyer,pick]=useState(scope.buyer||'')
 const [retry,reload]=useState(0)
 useEffect(()=>{
  let active=true
  fail('');show(undefined)
  async function load(){
   const args={date:scope.date,store:scope.store}
   let page=await api<Page>('commerce/analytics',{action:'inquiry_details',args,limit:50})
   const ids:string[]=[],times:string[]=[]
   let offset=0
   while(active){
    if(page.columns[0]!=='买家ID')throw Error('当前账号未开放原文，请刷新后核对权限。')
    for(const row of page.rows)if(row[page.columns.indexOf('来源')]!=='仅 CRM'){
     ids.push(String(row[0]))
     const first=row[page.columns.indexOf('首条消息')]
     times.push(first?'首条消息 '+first:'店铺消息')
    }
    if(!page.more||!page.rows.length)break
    offset+=page.rows.length
    page=await api<Page>('commerce/analytics',{snapshot:page.snapshot,offset,limit:50})
   }
   if(!active)return
   if(scope.buyer&&!ids.includes(scope.buyer))throw Error('这位买家在该店当天没有可核对的聊天记录。')
   pick(scope.buyer||ids[0]||'')
   show({snapshot:page.snapshot,ids,times,note:page.note})
  }
  load().catch(e=>{if(active)fail(asMsg(e))})
  return()=>{active=false}
 },[scope.store,scope.date,scope.buyer,retry])
 if(error)return <><FormError value={error}/><Btn onClick={()=>reload(i=>i+1)}>重新查询</Btn></>
 if(!record)return <div className="inquiry-wait"><Spin/>正在读取店铺对话…</div>
 if(!record.ids.length)return <p className="inquiry-wait">{record.note.includes('对话不全')?'平台未完整返回当天对话，请稍后重试。':'当天没有可查看的聊天记录。'}</p>
 const i=record.ids.indexOf(buyer)
 return <>
  {record.ids.length>1&&<div className="inquiry-switch">
   <IconBtn label="上一位买家" disabled={i<=0} onClick={()=>pick(record.ids[i-1])}><ChevronLeft size={16}/></IconBtn>
   <Select aria-label="切换买家" value={buyer} on={pick} items={record.ids.map((id,j)=>[id,(j+1)+' / '+record.ids.length+'　'+record.times[j]+(id===buyer?'':'　'+id)])}/>
   <IconBtn label="下一位买家" disabled={i+1>=record.ids.length} onClick={()=>pick(record.ids[i+1])}><ChevronRight size={16}/></IconBtn>
  </div>}
  <BuyerID key={buyer} id={buyer}/>
  <BuyerMessages key={record.snapshot+buyer} snapshot={record.snapshot} buyer={buyer}/>
 </>
}

export function InquiryHistory({sources,selectedBuyer,reset}:{sources:ChatSource[];selectedBuyer:string;reset:()=>void}){
 const [current,select]=useState<number>()
 const scopes:Scope[]=[]
 for(const source of sources){
  if(selectedBuyer&&source.tool!=='shop_1688_inquiry_details')continue
  if(!source.tab?.startsWith('inquiry:')||!source.period)continue
  for(const store of source.stores||[source.tab.split(':')[2]]){
   if(!store)continue
   const entry=scopes.find(s=>s.store===store&&s.date===source.period)
   if(entry){if(source.buyer)entry.buyer=source.buyer}
   else scopes.push({store,date:source.period,buyer:source.buyer})
  }
 }
 if(!scopes.length)return null
 const scope=selectedBuyer?{...scopes[0],buyer:selectedBuyer}:current===undefined?undefined:scopes[current]
 const label=(s:Scope)=>s.store+' · '+s.date
 return <>
  <button type="button" className="chat-source" onClick={()=>select(Math.max(0,scopes.findIndex(x=>!!x.buyer)))}>
   <MessagesSquare size={14}/>查看聊天记录
  </button>
  {scope&&<WorkDialog title="询盘聊天记录" close={()=>{select(undefined);reset()}}>
   {scopes.length>1?<Select aria-label="切换店铺和日期" value={String(current)} items={scopes.map((s,i)=>[String(i),label(s)])} on={v=>select(Number(v))}/>:<p className="store-row-context">{label(scope)}</p>}
   <ShopConversations key={current} scope={scope}/>
  </WorkDialog>}
 </>
}
