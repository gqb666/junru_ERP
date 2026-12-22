import {memo,useEffect,useId,useState,type ReactNode} from 'react'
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

// The request is already on its way. Use only topic labels here, never echo
// the prompt or infer tool calls before the server has actually started one.
function openingLine(question:string){
 if(/询盘/.test(question)&&/店铺|家店|三店/.test(question))return '先确认要分析的店铺和询盘范围。'
 if(/订单|合同|签约/.test(question)&&/回款|到账|收款/.test(question))return '先确认订单和回款的统计范围。'
 if(/广告|投放/.test(question))return '先梳理要看的投放指标和时间范围。'
 if(/聊天记录|对话记录|客服/.test(question))return '先确认要查看的对话范围。'
 return '正在梳理这次提问的重点。'
}

function Branch({show,id,children}:{show:boolean;id?:string;children:ReactNode}){
 const reduce=useReducedMotion()
 return <AnimatePresence>
  {show&&<motion.span className="agent-branch" id={id} key="note"
   initial={reduce?false:{height:0,opacity:0}} animate={{height:'auto',opacity:1}}
   exit={{height:0,opacity:0}} transition={{duration:reduce?0:.19,ease:[.22,.7,.28,1]}}>
   <span className="agent-step-note">{children}</span>
  </motion.span>}
 </AnimatePresence>
}

type State={live:boolean;stopped:boolean;answering:boolean}
const Stage=memo(function Stage({step:s,opening,context,live,stopped,answering}:State&{step?:ChatStep;opening?:string;context?:string}){
 const id=useId()
 const running=live&&(!s||s.status==='running')
 const interrupted=stopped&&(!s||s.status==='running')
 const error=s?.status==='error'
 const phase=running?'running':interrupted?'stopped':error?'error':'done'
 const [choice,setChoice]=useState<{phase:string;open:boolean}>()
 // A manual choice applies to this stage only, until its status changes.
 const open=choice?.phase===phase?choice.open:running
 const Icon=error?CircleAlert:interrupted?Square:running?Sparkles:Check
 const reply=answering&&s?.status==='running'&&!stopped
 const title=opening?'理解问题':s?.title&&s.title!=='阅读问题'?s.title:'整理答复'
 const caption=s?.caption
 const fallback=opening||s?.purpose||(s?.title==='确认查询范围'?'核对匹配到的对象和查询条件。':'正在整理本轮返回的信息。')
 const note=caption||(error?'这一步没有完成。':interrupted?'已停止处理。':reply?'正在输出答复。':fallback)
 return <li className={'agent-row'+(running?' running':'')+(error?' step-error':'')} data-stage={opening?'question':'review'} data-status={phase}>
  <button className="agent-stage agent-tool-line" type="button" aria-expanded={open} aria-controls={open?id:undefined}
    onClick={()=>setChoice({phase,open:!open})}>
   <span className="agent-line-icon"><Icon size={14}/></span>
   <span className="agent-line-title">{title}</span>
   {(error||interrupted)&&<span className="agent-outcome">{interrupted?'已停止':'未完成'}</span>}
   <ChevronRight size={13} className="agent-more"/>
  </button>
  <Branch show={open} id={id}>
   <span className="agent-note-text">{caption&&running?
     Array.from(caption,(char,i)=><span className="agent-char" key={i} style={{animationDelay:Math.min(i*12,84)+'ms'}}>{char}</span>):
     note}</span>
   {context&&(!running||context!=='会话权限已确认')&&<span className="agent-context">{context}</span>}
  </Branch>
 </li>
})

function ToolIcon({name}:{name:string}){
 if(name==='find_subjects'||name==='search_customers')return <Search size={14}/>
 if(['list_payments','cash_summary','get_payment'].includes(name))return <Wallet size={14}/>
 return <FileSearch size={14}/>
}

// Keep the count visible on narrow screens. Expanded rows retain the exact
// source range, including both years when the dates span a year boundary.
function Outcome({text}:{text:string}){
 const compact=text.replace(/(\d{4})-(\d\d)-(\d\d) 至 \1-(\d\d)-(\d\d)/,
  (_,y,m,d,m2,d2)=>y+'/'+m+'/'+d+'–'+(m===m2?'':m2+'/')+d2).replace(/ 条记录$/,' 条')
 if(compact===text)return <span className="agent-outcome">{text}</span>
 const cut=compact.lastIndexOf(' · ')
 return <span className="agent-outcome" title={text}>
  <span className="agent-full">{text}</span>
  <span className="agent-brief">{cut<0?compact:<><span>{compact.slice(0,cut)}</span><span>{compact.slice(cut)}</span></>}</span>
 </span>
}

const Activity=memo(function Activity({step:s,live,stopped}:State&{step:ChatStep}){
 const [expanded,expand]=useState(false)
 const reduce=useReducedMotion()
 const running=live&&s.status==='running'
 const interrupted=stopped&&s.status==='running'
 const error=s.status==='error'&&!s.recovered
 const Icon=error?CircleAlert:interrupted?Square:s.title==='核对会话权限'?ShieldCheck:running?Sparkles:Check
 const icon=s.tool&&!error&&!interrupted?<ToolIcon name={s.tool}/>:<Icon size={14}/>
 const hint=s.recovered?'已通过重试恢复':running?s.summary:s.summary?.split('，')[0]||s.detail
 return <li className={'agent-row'+(running?' running':'')+(error?' step-error':'')} data-tool={s.tool} data-status={interrupted?'stopped':s.status}>
  {s.tool?
   <details className="agent-tool" onToggle={e=>expand(e.currentTarget.open)}>
    <summary>
     <span className="agent-tool-line">
      <span className="agent-line-icon">{icon}</span>
      <span className="agent-line-title">{interrupted?'已停止':error?s.title:s.caption||s.title}</span>
      {!interrupted&&hint&&<Outcome text={hint}/>}
      <ChevronRight size={13} className="agent-more"/>
     </span>
     <Branch show={(running||expanded)&&!interrupted&&!error&&!!(s.purpose||s.finding)}>
      {s.purpose&&<span className="agent-purpose">{s.purpose}</span>}
      {s.finding&&<span className="agent-finding">{s.finding}</span>}
     </Branch>
    </summary>
    {expanded&&<motion.div className="agent-tool-info" initial={reduce?false:{height:0,opacity:0}}
      animate={{height:'auto',opacity:1}} transition={{duration:reduce?0:.2,ease:[.25,.72,.22,1]}}>
     <ToolInspection step={s} stopped={interrupted} time={timing(s.duration_ms)}/>
    </motion.div>}
   </details>:
   <div className="agent-note">
    <span className="agent-line-icon">{icon}</span>
    <span className="agent-note-text">{interrupted?'已停止':s.detail||s.title}</span>
   </div>}
 </li>
})

type Props=State&{waiting?:boolean;steps:ChatStep[];question:string;error:boolean;startedAt?:number;replyMs?:number}
const AgentSteps=memo(function AgentSteps({waiting,steps,question,live,answering,stopped,error,startedAt,replyMs}:Props){
 const id=useId()
 const reduce=useReducedMotion()
 const [manual,setManual]=useState<{live:boolean;open:boolean}>()
 const failed=error||steps.some(s=>s.status==='error'&&!s.recovered)
 // Manual toggles last for the current phase. The first answer token changes
 // phase and folds the live log, even if a user inspected it while waiting.
 const open=manual?.live===live?manual.open:live
 const tools=steps.filter(s=>s.tool).length
 // Keep the same first row from submit through the first model event.
 // Permission checks stay available inside it without shifting the timeline.
 const check=steps[0]?.title==='核对会话权限'?steps[0]:undefined
 const first=steps[check?1:0]
 const intro=!!first?.model_step&&first.title==='阅读问题'
 const initial=intro||(!first&&live&&check?.status!=='error')
 const context=check?.status==='done'?(check.detail==='新问题'?'会话权限已确认':check.detail):undefined
 const rows=initial?steps.slice((check?1:0)+(intro?1:0)):steps
 const elapsed=replyMs??steps.find(s=>s.reply_ms!==undefined)?.reply_ms??steps.reduce((n,s)=>n+(s.duration_ms||0),0)
 const replying=answering&&startedAt!==undefined&&!stopped&&!error
 const concurrent=steps.filter(s=>s.tool&&s.status==='running').length
 const heading=live&&waiting?'等待你确认外部调用':live?(concurrent>1?concurrent+' 项并行查询':'思考中'):stopped?'已停止':failed?'查看执行记录':replying?'正在回复':'已完成'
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
    {/* A fast reopen during the closing animation must start with folded rows. */}
    <ol key={live?'live':'history'} className="agent-timeline" aria-label="执行过程" aria-live={live?'polite':'off'} aria-relevant="additions text">
     {initial&&<Stage opening={openingLine(question)} context={context} step={intro?first:undefined} live={live} answering={answering} stopped={stopped}/>}
     {rows.map(s=>s.model_step?
       <Stage key={s.id} step={s} live={live} answering={answering} stopped={stopped}/>:
       <Activity key={s.id} step={s} live={live} answering={answering} stopped={stopped}/>)}
    </ol>
   </motion.div>}
  </AnimatePresence>
 </div>
})
export default AgentSteps
