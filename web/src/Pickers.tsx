import {useEffect,useId,useLayoutEffect,useRef,useState,type InputHTMLAttributes,type KeyboardEvent,type SelectHTMLAttributes} from 'react'
import {CalendarDays,Check,ChevronDown,ChevronLeft,ChevronRight,Search} from 'lucide-react'

// The top layer keeps a picker usable inside a scrolling table, a drawer or a native dialog.
function usePopup(){
 const host=useRef<HTMLSpanElement>(null)
 const layer=useRef<HTMLSpanElement>(null)
 const [open,set]=useState(false)
 const id=useId()
 function dismiss(focus=false){
  set(false)
  if(focus)host.current?.querySelector<HTMLElement>(':scope > input,:scope > select')?.focus({preventScroll:true})
 }
 useLayoutEffect(()=>{
  const anchor=host.current,box=layer.current
  if(!open||!anchor||!box)return
  if(box.showPopover&&!box.matches(':popover-open'))box.showPopover()
  const place=()=>{
    const a=anchor.getBoundingClientRect()
    const win=window.visualViewport,top=win?.offsetTop??0,bottom=top+(win?.height??innerHeight)
    const above=a.top-top,below=bottom-a.bottom
    if(a.bottom<top||a.top>bottom){set(false);return}
    const up=below<box.offsetHeight+14&&above>below
    box.style.maxHeight=Math.max(108,(up?above:below)-14)+'px'
    box.style.left=Math.max(9,Math.min(a.left,document.documentElement.clientWidth-box.offsetWidth-9))+'px'
    box.style.top=Math.max(top+6,Math.min(bottom-box.offsetHeight-6,up?a.top-box.offsetHeight-6:a.bottom+6))+'px'
  }
  const outside=(e:Event)=>{if(!anchor.contains(e.target as Node))set(false)}
  const escape=(e:globalThis.KeyboardEvent)=>{
    if(e.key==='Escape'){e.preventDefault();e.stopPropagation();dismiss(true)}
  }
  place()
  const watch=new ResizeObserver(place);watch.observe(anchor);watch.observe(box)
  window.addEventListener('resize',place)
  window.visualViewport?.addEventListener('resize',place)
  window.addEventListener('scroll',place,true)
  document.addEventListener('pointerdown',outside,true)
  document.addEventListener('focusin',outside,true)
  document.addEventListener('keydown',escape,true)
  return ()=>{
    watch.disconnect()
    window.removeEventListener('resize',place)
    window.visualViewport?.removeEventListener('resize',place)
    window.removeEventListener('scroll',place,true)
    document.removeEventListener('pointerdown',outside,true)
    document.removeEventListener('focusin',outside,true)
    document.removeEventListener('keydown',escape,true)
    if(box.isConnected&&box.hidePopover&&box.matches(':popover-open'))box.hidePopover()
  }
 },[open])
 function changed(){
  const page=host.current?.closest<HTMLElement>('.panel-page')
  if(page&&!host.current?.closest('[data-filter],form[data-unsaved]'))page.dataset.unsaved='true'
 }
 return {host,layer,id,open,set,dismiss,changed}
}
const pad=(n:number)=>String(n).padStart(2,'0')
function iso(d:Date){return d.getFullYear()+'-'+pad(d.getMonth()+1)+'-'+pad(d.getDate())}
function isDay(value:string,monthly:boolean){
 const full=monthly?value+'-01':value
 if(!/^\d{4}-\d\d-\d\d$/.test(full))return false
 const d=new Date(full+'T12:00')
 return Number.isFinite(d.getTime())&&iso(d)===full
}
type InputProps=Omit<InputHTMLAttributes<HTMLInputElement>,'onChange'>&{on?:(v:string)=>void}

export function DateControl({value,on,type,min,max,className,...props}:InputProps){
 const {host,layer,id,open,set,dismiss,changed}=usePopup()
 const input=useRef<HTMLInputElement>(null)
 const monthly=type==='month'
 const today=iso(new Date()).slice(0,monthly?7:10)
 const lo=String(min||'1990-01'+(monthly?'':'-01')),hi=String(max||'2199-12'+(monthly?'':'-31'))
 const text=String(value??'')
 const [cursor,jump]=useState(today)
 const [months,pickMonth]=useState(monthly)
 const year=Number(cursor.slice(0,4)),month=Number(cursor.slice(5,7))
 const valid=(v:string)=>isDay(v,monthly)&&v>=lo&&v<=hi
 const current=(v:string)=>new Date(Number(v.slice(0,4)),Number(v.slice(5,7))-1,Number(v.slice(8))||1)
 const shift=(n:number)=>iso(new Date(year,month-1+n,1)).slice(0,7)
 const within=(m:string)=>m>=lo.slice(0,7)&&m<=hi.slice(0,7)
 const invalid=!!text&&!valid(text)
 const error=invalid?monthly?'请输入有效月份，如 2027-09':'请核对日期，格式为年-月-日':''
 useLayoutEffect(()=>{input.current?.setCustomValidity(error)},[error])
 function show(){
  if(props.disabled||props.readOnly)return
  const next=valid(text)?text:today>hi?hi:today<lo?lo:today
  jump(next);pickMonth(monthly);set(true)
 }
 function choose(v:string){
  if(v&&!valid(v))return
  if(text!==v){on?.(v);changed()}
  dismiss(true)
 }
 function move(n:number){
   const m=shift(n)
   const next=months?m: m+'-'+pad(Math.min(Number(cursor.slice(8))||1,new Date(year,month+n,0).getDate()))
   jump(next)
 }
 const first=new Date(year,month-1,1)
 const offset=(first.getDay()+6)%7
 const cells=Array.from({length:42},(_,i)=>iso(new Date(year,month-1,i-offset+1)))
 const keyboard=useRef(false)
 const focus=()=>{keyboard.current=true}
 useLayoutEffect(()=>{
   if(open&&keyboard.current){
    layer.current?.querySelector<HTMLElement>('[data-cursor=true]:not(:disabled)')?.focus({preventScroll:true})
    keyboard.current=false
   }
 },[cursor,months,open,layer])
 function key(e:KeyboardEvent){
  if(e.key==='Tab')return
  if(!open){
   if(e.key==='ArrowDown'||e.key==='F4'){e.preventDefault();show();focus()}
   return
  }
  const step=({ArrowLeft:-1,ArrowRight:1,ArrowUp:months?-3:-7,ArrowDown:months?3:7} as Record<string,number>)[e.key]
  if(step){
   e.preventDefault()
   const date=current(cursor)
   if(months)date.setMonth(date.getMonth()+step,1)
   else date.setDate(date.getDate()+step)
   const next=iso(date).slice(0,months?7:10)
   if(months?within(next):valid(next)){jump(next);focus()}
  }else if(e.key==='PageUp'||e.key==='PageDown'){
   e.preventDefault()
   const n=(e.key==='PageUp'?-1:1)*(months||e.shiftKey?12:1)
   if(within(shift(n))){move(n);focus()}
  }
 }
 const step=months?12:1
 const canMove=(n:number)=>months?(year+n/12>=Number(lo.slice(0,4))&&year+n/12<=Number(hi.slice(0,4))):within(shift(n))
 if(props.disabled||props.readOnly)return <time className="date-value" dateTime={text}>{text||'—'}</time>
 return <span className="date-field" ref={host} onKeyDown={key}>
   <input ref={input} type="text" autoComplete="off" {...props} maxLength={monthly?7:10} value={text}
    className={'control '+(className||'')} placeholder={props.placeholder||(monthly?'年-月':'年-月-日')}
    aria-invalid={invalid||undefined} aria-haspopup="dialog" aria-controls={open?id:undefined} aria-expanded={open}
    onClick={e=>{props.onClick?.(e);if(!e.defaultPrevented&&!open)show()}}
    onChange={e=>on?.(e.target.value.replace(/[./]/g,'-'))}/>
   <button type="button" className="date-trigger" aria-label={monthly?'打开月份选择器':'打开日期选择器'} onClick={()=>open?dismiss(true):show()}><CalendarDays size={15}/></button>
   {open&&<span className="jr-picker calendar" popover="manual" role="dialog" aria-label={monthly?'选择月份':'选择日期'} ref={layer} id={id} data-filter>
    <span className="cal-top">
     <button type="button" aria-label={months?'上一年':'上一月'} disabled={!canMove(-step)} onClick={()=>move(-step)}><ChevronLeft size={17}/></button>
     {months?<b aria-live="polite">{year} 年</b>:<button type="button" aria-live="polite" onClick={()=>pickMonth(true)}>{year} 年 {month} 月 <ChevronDown size={14}/></button>}
     <button type="button" aria-label={months?'下一年':'下一月'} disabled={!canMove(step)} onClick={()=>move(step)}><ChevronRight size={17}/></button>
    </span>
    {months?<span className="cal-grid cal-months">
     {Array.from({length:12},(_,i)=>{
       const m=year+'-'+pad(i+1)
       return <button type="button" key={m} data-cursor={m===cursor.slice(0,7)} disabled={!within(m)} aria-pressed={m===text.slice(0,7)}
        onClick={()=>{if(monthly)choose(m);else{jump(m+'-01');pickMonth(false);focus()}}}>{i+1} 月</button>
     })}
    </span>:<span className="cal-grid">
     {'一二三四五六日'.split('').map(w=><small key={w}>{w}</small>)}
     {cells.map(day=><button type="button" key={day} aria-label={day} data-cursor={cursor===day} data-other={day.slice(5,7)!==pad(month)}
       aria-pressed={day===text} aria-current={day===today?'date':undefined} disabled={!valid(day)} tabIndex={day===cursor?0:-1}
       onClick={()=>choose(day)}>{Number(day.slice(-2))}</button>)}
    </span>}
    <span className="cal-actions">
     <button type="button" disabled={!text||!!props.required} onClick={()=>choose('')}>清空</button>
     <button type="button" disabled={!valid(today)} onClick={()=>choose(today)}>{monthly?'本月':'今天'}</button>
    </span>
   </span>}
 </span>
}

type Option=string|[string,string]
export type SelectProps=Omit<SelectHTMLAttributes<HTMLSelectElement>,'onChange'>&{
 on:(v:string)=>void;items:Option[];placeholder?:string;searchable?:boolean
}
export function Choice({value,on,items,placeholder,searchable,...props}:SelectProps){
 const {host,layer,id,open,set,dismiss,changed}=usePopup()
 const [query,type]=useState(''),[active,index]=useState(0)
 const enabled=!props.disabled&&(searchable??items.length>=6)
 const input=useRef<HTMLInputElement>(null)
 const options=items.map(item=>typeof item==='string'?[item,item]:item)
 if(placeholder!=null)options.unshift(['',placeholder])
 const filter=query.trim().normalize('NFKC').toLowerCase()
 const matches=options.filter(([key,title])=>!filter||[key,title].some(v=>String(v).normalize('NFKC').toLowerCase().includes(filter)))
 useLayoutEffect(()=>{if(open)input.current?.focus({preventScroll:true})},[open])
 useEffect(()=>{if(open)layer.current?.querySelector('[aria-current="true"]')?.scrollIntoView({block:'nearest'})},[open,active,query,layer])
 function start(text=''){
  if(!enabled)return
  type(text);index(text?0:Math.max(0,options.findIndex(t=>t[0]===value)));set(true)
 }
 function pick(v:string){
  if(value!==v){on(v);changed()}
  dismiss(true)
 }
 function key(e:KeyboardEvent<HTMLInputElement>){
   if(e.nativeEvent.isComposing)return
   if(['Enter','ArrowUp','ArrowDown','Home','End'].includes(e.key)){
     e.preventDefault()
     if(e.key==='Enter'){if(matches[active])pick(matches[active][0]);return}
     index(e.key==='Home'?0:e.key==='End'?matches.length-1:Math.max(0,Math.min(matches.length-1,active+(e.key==='ArrowUp'?-1:1))))
   }
 }
 return <span ref={host} className={'select '+(props.className||'')}>
  <select {...props} aria-expanded={enabled?open:undefined} aria-controls={open?id:undefined} className={'control'+(!value?' placeholder':'')} value={value??''}
    onChange={e=>on(e.target.value)}
    onPointerDown={e=>{props.onPointerDown?.(e);if(enabled&&!e.defaultPrevented&&e.button===0){e.preventDefault();if(!open)start()}}}
    onKeyDown={e=>{
      props.onKeyDown?.(e)
      if(!enabled||e.altKey||e.metaKey||e.ctrlKey||e.defaultPrevented)return
      if(['ArrowDown','ArrowUp','Enter',' '].includes(e.key)){e.preventDefault();start()}
      else if(e.key.length===1){e.preventDefault();start(e.key)}
    }}>
    {options.map(([key,title])=><option key={key} value={key}>{title}</option>)}
  </select>
  <ChevronDown size={14}/>
  {open&&<span className="jr-picker option-picker" popover="manual" ref={layer} id={id} data-filter
      style={{width:Math.max(240,host.current?.offsetWidth||0)}} onClick={e=>{e.stopPropagation()}}>
    <span className="picker-search"><Search size={15}/>
      <input ref={input} role="combobox" aria-label="搜索选项" autoComplete="off" placeholder="输入关键词查找"
       aria-controls={id+'-list'} aria-expanded="true" aria-activedescendant={matches.length?id+'-'+active:undefined}
       value={query} onKeyDown={key} onChange={e=>{type(e.target.value);index(0)}}/>
    </span>
    <span className="picker-list" role="listbox" id={id+'-list'}>
     {matches.map(([key,title],i)=><button type="button" tabIndex={-1} key={key} id={id+'-'+i} role="option"
       aria-selected={key===value} aria-current={i===active} onPointerMove={()=>index(i)} onClick={()=>pick(key)}>
        {title}{key===value&&<Check size={15}/>}</button>)}
     {!matches.length&&<small role="status">没有匹配选项</small>}
    </span>
  </span>}
 </span>
}
