import {useEffect,useRef,useState} from 'react'
import {ArrowDownToLine, FileSpreadsheet, FileText, X, Download, Eye} from 'lucide-react'
import {api,useApp,asMsg,type ChartData,type AnyRow,type WorkProduct, noFilter} from './domain'
import {IconBtn,Spin} from './ui'

export function ExportButton({thread}:{thread?:string}){
 const {data,route,filter,notice,tab}=useApp()
 const [loading,setLoading]=useState(false)
 async function save(){
  if(loading)return
  setLoading(true)
  try{
   const f=route==='sales'||route==='insights'?filter:noFilter
   const profile=thread&&tab.startsWith('profile:')?'?profile='+encodeURIComponent(tab.slice(8)):''
   const res=await fetch('/api/work/export'+profile,{method:'POST',headers:{'X-Junru':'workspace','Content-Type':'application/json'},
    cache:'no-store',credentials:'same-origin',body:JSON.stringify({module:route,month:data.month,...f,thread_id:thread})})
   if(!res.ok){const err=await res.json().catch(()=>({}));throw new Error(err.error||'导出未完成，请刷新重试')}
   const blob=await res.blob()
   const link=document.createElement('a')
   const match=res.headers.get('Content-Disposition')?.match(/UTF-8''([^;]+)/i)
   link.download=match?decodeURIComponent(match[1]):data.month+'.xlsx'
   link.href=URL.createObjectURL(blob)
   document.body.append(link);link.click();link.remove()
   window.setTimeout(()=>URL.revokeObjectURL(link.href),30000)
   notice('已生成 '+link.download)
  }catch(e){notice(asMsg(e),true)}finally{setLoading(false)}
 }
 return <button type="button" className={'jr-export'+(thread?' compact-export':'')} aria-label="导出 Excel" disabled={loading}
  title={thread?'导出本次会话':'导出本模块所有已授权表，按业务期间和全局筛选统计'} onClick={save}>
  {loading?<Spin/>:<ArrowDownToLine size={16}/>}<span>{loading?'正在导出':'导出 Excel'}</span></button>
}
const palette=['#087f74','#4575bd','#cc872e','#805daf','#40a2b1','#b55d63','#647689','#75a453']
const number=(n:number)=>n.toLocaleString('zh-CN',{maximumFractionDigits:2})
function axisLabel(label:string,step:number){
 const room=step-8
 let shown='',width=0
 for(const char of label){
  width+=char.charCodeAt(0)<128?7:12
  if(width>room)return Array.from(shown).slice(0,-1).join('')+'…'
  shown+=char
 }
 return shown
}
export function chartValue(x:number,f:string){
 return f==='%'?number(x*100)+'%':f==='¥'?'¥'+number(x):number(x)
}
type ChartRow={sheet:string;row:number;fields:{label:string;value:string|number|null;format:string}[]}
type OnUse=(text:string)=>void

function ChartDetail({file,chart,index,onUse,close}:{
 file:string;chart:ChartData;index:number;onUse?:OnUse;close:()=>void
}){
 const [source,show]=useState<ChartRow>()
 const [error,fail]=useState('')
 const point=chart.points[index]
 useEffect(()=>{
  const controller=new AbortController()
  api<ChartRow>('work/files/'+file+'/chart?point='+index,undefined,controller.signal)
    .then(v=>{if(!controller.signal.aborted)show(v)})
    .catch(e=>{if(!controller.signal.aborted)fail(asMsg(e))})
  return()=>controller.abort()
 },[file,index])
 function follow(){
  if(!source||!onUse)return
  const value=chartValue(point.value,chart.format)
  const label=point.label.replace(/[\r\n]/g,' ')
  onUse('请核对图表「'+chart.title+'」里「'+label+'」的'+chart.y+'（'+value+'），依据是原表第 '+source.row+' 行。')
 }
 return <section aria-label="图表明细" className="jr-point">
  <header>
   <b>{point.label}</b>
   {source&&<small>{source.sheet} · 第 {source.row} 行</small>}
   <IconBtn label="收起图表明细" onClick={close}><X size={15}/></IconBtn>
  </header>
  {error?<p role="alert">{error}</p>:!source?<Spin/>:<>
   <dl>{source.fields.map(({label,value,format},i)=>
    <div key={i}><dt>{label}</dt><dd>{value==null?'—':typeof value==='number'?chartValue(value,format):value}</dd></div>)}</dl>
   {onUse&&<button type="button" className="chat-source" onClick={follow}>追问此项</button>}
  </>}
 </section>
}

export function Chart({chart,file,onUse}:{chart:ChartData;file?:string;onUse?:OnUse}){
 const {kind,points,format}=chart
 const [hover,focus]=useState<number|null>(null)
 const [pin,select]=useState<number|null>(null)
 const highlight=hover??pin
 const total=points.reduce((n,p)=>n+p.value,0)
 const peak=Math.max(0,...points.map(p=>p.value))
 const base=Math.min(0,...points.map(p=>p.value))
 const range=peak-base||1
 const plot=useRef<HTMLDivElement>(null)
 const [room,measure]=useState(480)
 useEffect(()=>{
  const el=plot.current
  if(!el)return
  const observer=new ResizeObserver(results=>measure(Math.floor(results[0].contentRect.width)))
  observer.observe(el)
  return()=>observer.disconnect()
 },[kind])
 const width=Math.max(312,room,points.length*76+92)
 const horizontal=kind==='bar'&&base===0&&width>room&&points.length>=3&&points.length<=12
 const step=(width-110)/Math.max(1,points.length)
 const x=(i:number)=>82+(i+.5)*step
 const y=(n:number)=>22+154*(peak-n)/range
 function toggle(i:number){if(file)select(v=>v===i?null:i)}
 const at=(i:number)=>({
  onMouseEnter:()=>focus(i),onFocus:()=>focus(i),onBlur:()=>focus(null),onClick:()=>toggle(i),
  onKeyDown:(event:React.KeyboardEvent)=>{
   if(!file)return
   if(event.key==='Escape')select(null)
   if(event.key==='Enter'||event.key===' '){event.preventDefault();toggle(i)}
  },
  tabIndex:0,role:file?'button':'img','aria-pressed':file?pin===i:undefined,
  'aria-label':points[i].label+' '+chartValue(points[i].value,format)
 })
 const selected=highlight!=null?points[highlight]:undefined
 let from=0
 const stops=points.map((p,i)=>{const a=from;from+=p.value/total*100;return palette[i%palette.length]+' '+a+'% '+from+'%'}).join(',')
 return <div className="jr-chart" onMouseLeave={()=>focus(null)}>
  <div className="jr-chart-head"><b>{chart.title}</b><span>{selected?selected.label+' · '+chartValue(selected.value,format):chart.y}</span></div>
  {kind==='pie'?<div className="jr-donut-wrap">
    <div className="jr-donut" style={{background:'conic-gradient('+stops+')'}}><strong>{selected?number(selected.value/total*100)+'%':chartValue(total,format)}</strong></div>
    <div>{points.map((p,i)=><div className="jr-legend" key={i} {...at(i)}><i style={{background:palette[i%palette.length]}}/>{p.label}<b>{chartValue(p.value,format)}</b></div>)}</div>
  </div>:<div className="jr-plot" ref={plot}>
   {horizontal?<div className="jr-bar-rows" role="group" aria-label={chart.title}>
    {points.map((p,i)=><div key={i} {...at(i)}>
     <span>{p.label}</span><b>{chartValue(p.value,format)}</b>
     <i aria-hidden="true"><span style={{width:(100*p.value/range)+'%'}}/></i>
    </div>)}
   </div>:<svg role="group" aria-label={chart.title} viewBox={'0 0 '+width+' 222'} style={{minWidth:width,display:'block'}} width="100%" height="230">
    {Array.from({length:peak===base?1:5},(_,i)=>{const val=peak-i*range/4;const pos=y(val)
      return <g key={i}><line x1={77} y1={pos} x2={width-13} y2={pos} stroke="var(--soft-line)" strokeDasharray="3 3"/><text x={68} y={pos+4} textAnchor="end">{Math.abs(val)>9999?number(val/10000)+'万':chartValue(val,format)}</text></g>})}
    <line x1={77} x2={width-13} y1={y(0)} y2={y(0)} stroke="var(--line)"/>
    {kind==='line'&&<polyline fill="none" stroke="var(--teal)" strokeWidth={2.8} strokeLinejoin="round" points={points.map((p,i)=>x(i)+','+y(p.value)).join(' ')}/>}
    {points.map((p,i)=>{const bar=Math.min(step*.58,56)
     return <g key={i} {...at(i)}><title>{p.label} · {chartValue(p.value,format)}</title>
      <rect x={x(i)-step/2} y={14} width={step} height={184} fill={i===highlight?'#0784770c':'transparent'}/>
      {kind==='line'?<circle cx={x(i)} cy={y(p.value)} r={i===highlight?5:3.7} stroke="var(--panel)" strokeWidth="1.5" fill="var(--teal)"/>:
       <rect x={x(i)-bar/2} y={Math.min(y(0),y(p.value))} width={bar} rx={4} height={Math.max(1,Math.abs(y(p.value)-y(0)))} fill={i===highlight?'var(--teal-dark)':p.value<0?'var(--orange)':'var(--chart-bar)'}/>}
      {step>72&&<text x={x(i)} y={y(p.value)-9} textAnchor="middle" className="jr-plot-value">{Math.abs(p.value)>9999?number(p.value/10000)+'万':chartValue(p.value,format)}</text>}
      <text x={x(i)} y={203} textAnchor="middle">{axisLabel(p.label,step)}</text>
     </g>})}
   </svg>}
  </div>}
  {file&&pin!=null&&points[pin]&&<ChartDetail key={pin} file={file} chart={chart} index={pin}
   onUse={onUse} close={()=>select(null)}/>}
 </div>
}

function HtmlReport({item}:{item:WorkProduct}){
 const ref=useRef<HTMLDialogElement>(null)
 const [view,setView]=useState<string>()
 const [error,setError]=useState('')
 const request=useRef<AbortController|null>(null)
 useEffect(()=>()=>request.current?.abort(),[item.file_id])
 async function open(){
  if(!ref.current)return
  ref.current.showModal()
  const active=request.current=new AbortController()
  setView(undefined);setError('')
  try{
   const res=await fetch('/api/work/files/'+item.file_id,{credentials:'same-origin',signal:active.signal,
    headers:{'X-Junru':'workspace'}})
   if(!res.ok)throw new Error('文件已移除或没有查看权限。')
   const html=await res.text()
   if(active.signal.aborted)return
   const policy="default-src 'none'; img-src data:; style-src 'unsafe-inline'; form-action 'none'; base-uri 'none'"
   setView('<meta http-equiv="Content-Security-Policy" content="'+policy+'">'+html)
  }catch(e){if(!active.signal.aborted)setError(asMsg(e))}
 }
 return <>
  <button type="button" onClick={()=>void open()} className="chat-toolbtn preview-report"><Eye size={15}/>预览报告</button>
  <dialog ref={ref} className="report-view" aria-label="报告预览"
   onClose={()=>{request.current?.abort();setView(undefined)}}>
   <header><strong>{item.name}</strong><IconBtn label="关闭预览" onClick={()=>ref.current?.close()}><X size={18}/></IconBtn></header>
   {view?<iframe srcDoc={view} title={item.name} sandbox="" referrerPolicy="no-referrer"/>:error?<p>{error}</p>:<Spin/>}
   <small>静态预览 · 交互内容请下载后查看</small>
  </dialog>
 </>
}

export function FileCard({item,onUse}:{item:WorkProduct;onUse?:OnUse}){
 const [chart,set]=useState<ChartData>(),[missing,fail]=useState(false)
 useEffect(()=>{
  let stale=false
  if(item.kind==='xlsx')void api<AnyRow>('work/files/'+item.file_id+'/chart').then(v=>{if(!stale)set(v.chart)}).catch(()=>{if(!stale)fail(true)})
  return()=>{stale=true}
 },[item.file_id,item.kind])
 return <div className="jr-product">
  {chart&&<Chart chart={chart} file={item.file_id} onUse={onUse}/>}
  {item.kind==='html'&&<HtmlReport item={item}/>}
  {item.kind==='png'&&!missing&&<img className="dir-output-image" alt={item.name} src={'/api/work/files/'+item.file_id+'/image'} onError={()=>fail(true)}/>}
  {missing?<small>文件已移除或权限已变更</small>:<a className="jr-download" href={'/api/work/files/'+item.file_id} download={item.name}>
   {item.kind==='xlsx'?<FileSpreadsheet size={21}/>:<FileText size={19}/>}<span>{item.name}</span><Download size={16}/></a>}
 </div>
}
