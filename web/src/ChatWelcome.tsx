import {memo, useEffect, useMemo, useState} from 'react'
import Welcome from '@ant-design/x/es/welcome'
import {Mark} from './ui'
import {monthCn, useApp, type Snapshot} from './domain'

const lastKey='junru:chat:last-greeting'

function pickGreeting(shop:boolean){
 const hour=Number(new Intl.DateTimeFormat('zh-CN',{timeZone:'Asia/Shanghai',hour:'2-digit',hourCycle:'h23'}).format(new Date()))
 const period=hour<5?'夜深了':hour<11?'早上好':hour<14?'中午好':hour<18?'下午好':'晚上好'
 const greetings=shop?[
  period+'，先看看店铺？',
  '今天想看哪家店？',
  '想先看询盘，还是流量？',
  '今天的店铺表现怎么样？',
 ]:[
  period+'，先看点什么？',
  period+'，有什么新进展？',
  '今天想了解什么？',
  '今天从哪里开始？',
  '你好，想先聊点什么？',
  '今天有什么想问的？',
  '想先看看哪件事？',
 ]
 let last=''
 try{last=sessionStorage.getItem(lastKey)||''}catch{}
 const pool=greetings.filter(line=>line!==last)
 return pool[Math.floor(Math.random()*pool.length)]
}

// Every glyph occupies its final space before it fades in. Reading order and
// line breaks stay stable, and assistive technology gets one continuous label.
function line(text:string,start:number,interval:number){
 let delay=start
 const glyphs=Array.from(text,(char,index)=>{
  const node=<span key={index} style={{animationDelay:delay+'ms'}}>{char}</span>
  delay+=interval+('，。！？'.includes(char)?interval*2:0)
  return node
 })
 return {end:delay,content:<span className="chat-greeting">
  <span className="greeting-label">{text}</span>
  <span className="greeting-line" aria-hidden="true">{glyphs}</span>
 </span>}
}

// Show one actionable item from the same authorized rows as the workspace.
// Chat can open on a different month from the last report.
function welcomeLine(d:Snapshot,month:string){
 const has=(right:Snapshot['rights'][number])=>d.rights.includes(right)
 const context=[d.workspace.name,monthCn(month)].filter(Boolean).join(' · ')
 if(!has('query'))return context
 const current=month===d.today.slice(0,7)
 const when=current?'本月':monthCn(month)
 if(has('approve')&&has('view_approval')&&has('view_orders')){
  const pending=d.review_orders.filter(o=>o.signed_on.startsWith(month)&&o.status==='待审核').length
  if(pending)return when+'有 '+pending+' 笔订单待审核'
 }
 if(has('verify_contracts')&&has('view_contracts')){
  const pending=d.contract_orders.filter(o=>o.signed_on.startsWith(month)&&o.status==='已审核'&&o.deal&&!o.deal.match?.verified).length
  if(pending)return when+'有 '+pending+' 笔成交待核对'
 }
 if(has('inquiry_review')&&has('view_inquiries')){
  const pending=d.inquiries.filter(i=>i.date.startsWith(month)&&i.status==='待核').length
  if(pending)return when+'有 '+pending+' 条询盘待核实'
 }
 if(has('receipt')&&has('view_cash')){
  const pending=d.payments.filter(p=>p.posted_on.startsWith(month)&&p.available>0).length
  if(pending)return when+'有 '+pending+' 笔回款待分配'
 }
 if(current&&has('customer')&&has('view_clients')){
  const mine=d.customers.filter(c=>c.owner_id===d.identity.id)
  const due=mine.filter(c=>c.next_on===d.today&&c.stage!=='待接收'&&c.stage!=='暂停跟进').length
  if(due)return '今天有 '+due+' 位客户需要跟进'
  const incoming=mine.filter(c=>c.stage==='待接收').length
  if(incoming)return '有 '+incoming+' 位新客户待接收'
 }
 if(has('order')&&has('view_orders')){
  const returned=d.orders.filter(o=>o.owner_id===d.identity.id&&o.signed_on.startsWith(month)&&o.status==='已退回').length
  if(returned)return when+'有 '+returned+' 笔退回订单待修改'
 }
 return context
}

export const ChatWelcome=memo(function ChatWelcome(){
 const {data,chatMonth,route}=useApp()
 const shop=route==='agent1688'
 const description=useMemo(()=>{
   if(!shop)return welcomeLine(data,chatMonth)
   const names=data.work.stores.filter(x=>x.connected&&x.shared).map(x=>x.store.replace(/^1688/,''))
   return names.length?'Accio  ·  '+names.join('  /  '):'暂无已开放的店铺，请联系超级管理员'
 },[data,chatMonth,shop])
 const [greeting]=useState(()=>pickGreeting(shop))
 useEffect(()=>{try{sessionStorage.setItem(lastKey,greeting)}catch{}},[greeting])
 const title=line(greeting,50,62)
 const hint=line(description,title.end+25,23)
 return <Welcome variant="borderless" className="jr-welcome chat-intro"
  classNames={{title:'jr-welcome-title',description:'jr-welcome-description'}}
  icon={<Mark size={48}/>} title={title.content} description={hint.content}/>
})