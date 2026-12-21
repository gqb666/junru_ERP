import {useEffect,useLayoutEffect,useRef,useState} from 'react'
import {Check,ChevronLeft,ChevronRight,Copy,Image as ImageIcon,MessagesSquare,Package} from 'lucide-react'
import {api,asMsg,copy,useApp,type ChatSource} from './domain'
import {Btn,FormError,IconBtn,Input,Select,Spin} from './ui'
import {WorkDialog} from './Operations'
import './store-analytics.css'

type Message={time:string;actor:string;speaker?:string;text:string;image_index?:number}
type Conversation={messages:Message[];truncated:boolean;original:boolean;complete:boolean}
type Page={snapshot:string;columns:string[];rows:(string|number|null)[][];more:boolean;note:string}
type Scope={store:string;date:string;buyer?:string}

function InquiryImage({snapshot,buyer,index,text}:{snapshot:string;buyer:string;index:number;text:string}){
 const [src,show]=useState(''),[loading,wait]=useState(false),[error,fail]=useState(''),[large,expand]=useState(false)
 function reveal(element:HTMLElement){
  const message=element.closest('li'),list=message?.closest('ol')
  if(!message||!list)return
  const top=message.getBoundingClientRect().top-list.getBoundingClientRect().top-8
  const overflow=message.offsetHeight+top+16-list.clientHeight
  if(overflow>0&&top>0)list.scrollTop+=Math.min(top,overflow)
 }
 async function open(){
  if(loading)return
  if(src){expand(v=>!v);return}
  wait(true);fail('')
  try{
   const image=await api<{mime:string;base64:string}>('commerce/analytics/conversation/image',{snapshot,buyer,index})
   show('data:'+image.mime+';base64,'+image.base64)
  }catch(e){fail(asMsg(e))}finally{wait(false)}
 }
 return <div className="inquiry-photo">
  <button type="button" className="inquiry-photo-open" disabled={loading} onClick={open}
   aria-label={src?(large?'缩小图片':'放大图片'):'查看图片'}>
   {src?<img className={large?'large':''} alt="询盘聊天图片" src={src} onLoad={e=>reveal(e.currentTarget)}
    onError={()=>{show('');fail('无法显示这张图片，请核对原始链接。')}}/>:
    <>{loading?<Spin/>:<ImageIcon size={17}/>} {loading?'读取中…':error?'重新读取':'查看图片'}</>}
  </button>
  {error&&<small role="status">{error}</small>}
  <details onToggle={e=>{if(e.currentTarget.open)reveal(e.currentTarget)}}><summary>原始链接</summary><p dir="ltr">{text}</p></details>
 </div>
}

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

const starredMobile=/(?:^|\D)1[3-9]\d\*{4}\d{4}(?!\d)/

export function BuyerMessages({snapshot,buyer,messageTime}:{snapshot:string;buyer:string;messageTime?:string}){
 const list=useRef<HTMLOListElement>(null)
 const {newVersion}=useApp()
 const [body,show]=useState<Conversation>(),[error,fail]=useState(''),[query,search]=useState('')
 useEffect(()=>{
  let active=true
  show(undefined);fail('');search('')
  api<Conversation>('commerce/analytics/conversation',{snapshot,buyer}).then(v=>{if(active)show(v)})
    .catch(e=>{if(active)fail(asMsg(e))})
  return()=>{active=false}
 },[snapshot,buyer])
 const needle=query.trim().toLowerCase()
 const messages=body?.messages.filter(m=>!needle||[m.text,m.time,m.actor,m.speaker].some(s=>s?.toLowerCase().includes(needle)))||[]
 const locate=body?.original&&!needle?messageTime:undefined
 useLayoutEffect(()=>{
  const box=list.current,target=box?.querySelector<HTMLElement>('[data-located]')
  if(!box||!target)return
  // Scroll only the message list, keeping the buyer ID and search in view.
  box.scrollTop+=target.getBoundingClientRect().top-box.getBoundingClientRect().top-Math.max(0,(box.clientHeight-target.offsetHeight)/2)
 },[body,locate])
 return <div className="store-chat-preview">
  <div><strong>询盘对话</strong>{body&&<small>{body.original?'Accio 原文':'已遮挡常见联系方式'} · {needle?messages.length+' / ':''}{body.messages.length} 条</small>}</div>
  {newVersion&&<div className="ui-update" role="status">当前对话来自旧版页面。<Btn variant="link" onClick={()=>location.reload()}>刷新到新版</Btn></div>}
  {error?<FormError value={error}/>:!body?<Spin/>:<>
   {body.messages.length>8&&<Input type="search" aria-label="搜索聊天内容" placeholder="搜索内容、发言人或时间" value={query} on={search}/>}
   {!body.complete&&<small>平台未返回全部对话，以下是已核实的记录。</small>}
   {locate&&!messages.some(m=>m.time===locate)&&<small role="status">未找到 {locate} 的消息，已显示本次查询的全部记录。</small>}
   <ol ref={list} aria-label="询盘对话" tabIndex={0} key={needle}>{messages.map((m,i)=><li key={i} data-side={m.actor} data-located={locate===m.time||undefined}>
    <small>{m.speaker||m.actor}　{m.time}</small>
    {body.original&&m.image_index!==undefined?
     <InquiryImage snapshot={snapshot} buyer={buyer} index={m.image_index} text={m.text}/>:<MessageText text={m.text}/>}
    {body.original&&starredMobile.test(m.text)&&<small className="inquiry-source-note">平台原文含星号</small>}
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
