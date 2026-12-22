import {memo,useEffect,useId,useState} from 'react'
import {AnimatePresence,motion,useReducedMotion} from 'motion/react'
import {Check,ChevronRight,CircleAlert,FileSearch,Search,ShieldCheck,Sparkles,Square,Wallet} from 'lucide-react'
import {type ChatStep} from './domain'
import {ToolInspection} from './ToolInspection'

const duration=(n:number)=>(Math.max(100,n)/1000).toFixed(1)+' 秒'
const timing=(ms?:number)=>ms===undefined?'':ms<1000?ms+' 毫秒':duration(ms)

function LiveClock({start}:{start:number}){
 const [t,tick]=useState(()=>performance.now()-start)
 useEffect(()=>{
  const id=window.setInterval(()=>tick(performance.now()-start),200)
  return()=>window.clearInterval(id)
 },[start])
 return <span aria-hidden="true" className="agent-time">{duration(t)}</span>
}

function stepText(s:ChatStep,active:boolean){
 if(s.status==='error')return s.tool?s.title:s.detail||s.title
 if(s.caption)return s.status==='done'&&s.reply_ms?s.caption.replace(/^正在/,'已'):s.caption
 if(s.tool)return s.title
 if(s.title==='核对会话权限'){
  if(active)return '核对会话权限'
  return s.detail&&s.detail!=='新问题'?s.detail:'会话权限已确认'
 }
 if(active)return ({'阅读问题':'正在理解问题','确认查询范围':'正在核对查询范围','整理查询结果':'正在整理查询结果'} as Record<string,string>)[s.title]||s.title
 if(s.detail?.startsWith('模型选择 · '))return '准备查询'+s.detail.slice(7).replace('查询对象','业务对象')
 if(s.detail==='已根据本轮查询作答'||s.detail==='已回复')return '已整理答复'
 return s.detail||s.title
}

function ToolIcon({name}:{name:string}){
 if(name==='find_subjects'||name==='search_customers')return <Search size={14}/>
 if(['list_payments','cash_summary','get_payment'].includes(name))return <Wallet size={14}/>
 return <FileSearch size={14}/>
}

const Activity=memo(function Activity({step:s,live,answering,stopped}:{step:ChatStep;live:boolean;answering:boolean;stopped:boolean}){
 const [expanded,expand]=useState(false)
 const reduce=useReducedMotion()
 const running=live&&s.status==='running'
 const interrupted=stopped&&s.status==='running'
 const title=interrupted?'已停止':stepText(s,running)
 const error=s.status==='error'
 const Icon=error?CircleAlert:interrupted?Square:s.title==='核对会话权限'?ShieldCheck:running?Sparkles:Check
 const icon=s.tool&&!error&&!interrupted?<ToolIcon name={s.tool}/>:<Icon size={14}/>
 const resolved=answering&&s.status==='running'&&!stopped
 const lead=resolved?'正在输出答复':title
 const hint=running?s.summary:s.summary?.split('，')[0]||s.detail
 return <li className={'agent-row'+(running?' running':'')+(error?' step-error':'')} data-tool={s.tool} data-status={interrupted?'stopped':resolved?'answer':s.status}>
  {s.tool?
   <details className="agent-tool" onToggle={e=>expand(e.currentTarget.open)}>
    <summary>
     <span className="agent-tool-line">
      <span className="agent-line-icon">{icon}</span>
      <span className="agent-line-title">{lead}</span>
      {!interrupted&&hint&&<span className="agent-outcome">{hint}</span>}
      <ChevronRight size={13} className="agent-more"/>
     </span>
     {!interrupted&&!error&&(s.purpose||s.finding)&&<span className="agent-step-note">
      {s.purpose&&<span className="agent-purpose">{s.purpose}</span>}
      {s.finding&&<span className="agent-finding">{s.finding}</span>}
     </span>}
    </summary>
    {expanded&&<motion.div className="agent-tool-info" initial={reduce?false:{height:0,opacity:0}}
      animate={{height:'auto',opacity:1}} transition={{duration:reduce?0:.2,ease:[.25,.72,.22,1]}}>
     <ToolInspection step={s} stopped={interrupted} time={timing(s.duration_ms)}/>
    </motion.div>}
   </details>:
   <div className="agent-note">
    <span className="agent-line-icon">{icon}</span>
    <span className="agent-note-text">{running&&s.caption?
     Array.from(lead,(char,i)=><span className="agent-char" key={i} style={{animationDelay:Math.min(i*13,90)+'ms'}}>{char}</span>):lead}</span>
   </div>}
 </li>
})

type Props={steps:ChatStep[];live:boolean;answering:boolean;stopped:boolean;error:boolean;startedAt?:number;replyMs?:number}
const AgentSteps=memo(function AgentSteps({steps,live,answering,stopped,error,startedAt,replyMs}:Props){
 const id=useId()
 const reduce=useReducedMotion()
 const [manual,setManual]=useState<{live:boolean;open:boolean}>()
 const failed=error||steps.some(s=>s.status==='error')
 // Manual toggles last for the current phase. The first answer token changes
 // phase and folds the live log, even if a user inspected it while waiting.
 const open=manual?.live===live?manual.open:live
 const tools=steps.filter(s=>s.tool).length
 // When a model provides no public note, its tool choice and the next tool
 // row describe the same action. Keep just the tool row once it exists.
 const rows=steps.filter((s,i)=>!(s.model_step&&!s.caption&&s.status==='done'&&
   s.detail?.startsWith('模型选择 · ')&&steps[i+1]?.tool))
 const elapsed=replyMs??steps.find(s=>s.reply_ms!==undefined)?.reply_ms??steps.reduce((n,s)=>n+(s.duration_ms||0),0)
 const replying=answering&&startedAt!==undefined&&!stopped&&!error
 const concurrent=steps.filter(s=>s.tool&&s.status==='running').length
 const heading=live?(concurrent>1?concurrent+' 项并行查询':'思考中'):stopped?'已停止':failed?'查看执行记录':replying?'正在回复':'已完成'
 const summary=tools&&!(live&&concurrent>1&&concurrent===tools)?tools+' 次查询':''
 return <div className={'agent-steps'+(live?' is-live':'')+(failed?' has-error':'')} data-phase={live?'processing':stopped?'stopped':failed?'failed':replying?'replying':'complete'}>
  <button type="button" className="agent-toggle" aria-expanded={open} aria-controls={id} title={open?'收起执行过程':'查看执行过程'}
   onClick={()=>setManual({live,open:!open})}>
   {failed&&!live&&<CircleAlert size={14}/>}
   <span className="agent-heading" role="status">{heading}</span>
   {summary&&<span className="agent-count">{summary}</span>}
   {live&&startedAt!==undefined?<LiveClock start={startedAt}/>:elapsed>0&&<span className="agent-time">{duration(elapsed)}</span>}
   <ChevronRight size={14} className="agent-chevron"/>
  </button>
  <AnimatePresence initial={false}>
   {open&&<motion.div id={id} className="agent-fold" key="process"
     initial={{height:0,opacity:0}} animate={{height:'auto',opacity:1}} exit={{height:0,opacity:0}}
     transition={reduce?{duration:0}:{height:{duration:.2,ease:[.25,.72,.22,1]},opacity:{duration:.12}}}>
    <ol className="agent-timeline" aria-label="执行过程" aria-live={live?'polite':'off'} aria-relevant="additions text">
     {!steps.length&&<li className="agent-row running"><div className="agent-note"><span className="agent-line-icon"><Sparkles size={14}/></span><span className="agent-note-text">正在连接模型</span></div></li>}
     {rows.map(s=><Activity key={(live?'live-':'reply-')+s.id} step={s} live={live} answering={answering} stopped={stopped}/>)}
    </ol>
   </motion.div>}
  </AnimatePresence>
 </div>
})
export default AgentSteps
