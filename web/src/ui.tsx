import {Children,useId,isValidElement,useLayoutEffect,useEffect,useRef,useState,ReactNode,InputHTMLAttributes,ButtonHTMLAttributes,Fragment} from 'react'
import {AlertCircle,ArrowDown,ArrowUp,Check,ChevronDown,ChevronLeft,ChevronRight,ChevronsUpDown,CalendarDays,Inbox,LockKeyhole,Search,X,LoaderCircle,ShieldCheck,ListFilter,ArrowUpRight} from 'lucide-react'
import {Choice,DateControl} from './Pickers'
import {AnyRow,Filter,cash,compact,monthCn,shift,useApp,pct,noFilter,unique} from './domain'

export function Mark({size=40}:{size?:number}){
 return <img className="company-mark" src="/junru-logo.png" alt="" aria-hidden="true" width={size} height={size} fetchPriority="high" draggable={false}/>
}
export function AssistantMark({size=21}:{size?:number}){
 return <svg aria-hidden width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round"><path d="M19.6 11.5v3.7a4 4 0 0 1-4 4H10L5.1 22v-3.1A4 4 0 0 1 2.5 15V9a4 4 0 0 1 4-4H11"/><path d="M18 1.8c.6 3 1.3 3.9 4.2 4.5-2.9.6-3.6 1.4-4.2 4.3-.6-2.9-1.4-3.7-4.3-4.3 2.9-.6 3.7-1.5 4.3-4.5Z"/><path d="M7 11h3m-3 3.5h7"/></svg>
}
export function Spin(){return <LoaderCircle size={17} className="spin"/>}
type ActionProps=ButtonHTMLAttributes<HTMLButtonElement>&{reason?:string}
function Explained({why,children}:{why?:string;children:ReactNode}){
 const tip=useRef<HTMLSpanElement>(null)
 const host=useRef<HTMLSpanElement>(null)
 const id=useId()
 if(!why)return children
 function show(){
  const text=tip.current!,anchor=host.current!.getBoundingClientRect()
  text.hidden=false
  if(text.showPopover&&!text.matches(':popover-open'))text.showPopover()
  const top=anchor.top-text.offsetHeight-7
  text.style.top=(top>6?top:anchor.bottom+7)+'px'
  text.style.left=Math.max(8,Math.min(innerWidth-text.offsetWidth-8,anchor.left+(anchor.width-text.offsetWidth)/2))+'px'
 }
 function hide(){
  const text=tip.current
  if(!text)return
  if(text.hidePopover&&text.matches(':popover-open'))text.hidePopover()
  text.hidden=true
 }
 return <span ref={host} className="why-disabled" role="group" tabIndex={0} aria-describedby={id}
   onMouseEnter={show} onFocus={show} onBlur={hide} onMouseLeave={hide}
   onKeyDown={e=>{if(e.key==='Escape'){e.stopPropagation();hide()}}}>
   {children}<span id={id} ref={tip} hidden popover="manual" role="tooltip">{why}</span>
 </span>
}
export function Btn({variant='plain',busy=false,className='',children,reason,...props}:ActionProps&{variant?:'primary'|'ghost'|'danger'|'soft'|'plain'|'link'|'warn';busy?:boolean}){
 return <Explained why={props.disabled&&!busy?reason:undefined}><button type="button" {...props} disabled={props.disabled||busy} className={'btn '+variant+' '+className}>{busy&&<Spin/>}{children}</button></Explained>
}
export function IconBtn({label,children,reason,...props}:ActionProps&{label:string}){
 return <Explained why={props.disabled?reason:undefined}><button type="button" title={label} aria-label={label} {...props} className={'icon-btn '+(props.className||'')}>{children}</button></Explained>
}
export function StateTag({children,tone}:{children:ReactNode;tone?:string}){
 const v=String(children)
 const style=tone||(/已结清|已审核|有效|在用|已确认|已分配|已接收|已签约|已连接|已启用|预算客户/.test(v)&&v!=='非预算客户'?'green':/部分|已联系|跟进|报价|首购|已登记/.test(v)?'blue':/待|未分|未填/.test(v)?'amber':/退回|失败|退款|冲销|超额/.test(v)?'red':'gray')
 return <span className={'tag '+style}><i/>{children}</span>
}
export function Notice({children,kind='info'}:{children:ReactNode;kind?:'info'|'warn'|'error'|'ok'}){
 return <div className={'notice '+kind} role={kind==='error'?'alert':undefined}>{kind==='ok'?<Check size={16}/>:<AlertCircle size={16}/>}<span>{children}</span></div>
}
export function Empty({title='暂无记录',help,action}:{title?:string;help?:string;action?:ReactNode}){
 return <div className="empty"><span><Inbox size={25}/></span><strong>{title}</strong>{help&&<p>{help}</p>}{action}</div>
}
export function Field({label,required,wide,hint,children}:{label:ReactNode;required?:boolean;wide?:boolean;hint?:ReactNode;children:ReactNode}){
 return <label className={'field'+(wide?' wide':'')}><span>{label}{required&&<em> *</em>}</span>{children}{hint&&<small>{hint}</small>}</label>
}
export function Input({value,on, ...props}:Omit<InputHTMLAttributes<HTMLInputElement>,'onChange'>&{on?:(v:string)=>void}){
 if(props.type==='date'||props.type==='month')return <DateControl {...props} value={value} on={on}/>
 return <input autoComplete="off" {...props} className={'control '+(props.className||'')} value={value??''} onChange={e=>on?.(e.target.value)}/>
}
export const Select=Choice
export function Money({value,on,placeholder='0.00',...props}:Omit<InputHTMLAttributes<HTMLInputElement>,'onChange'>&{on:(v:string)=>void}){
 return <div className="money-field"><span>¥</span><Input {...props} inputMode="decimal" placeholder={placeholder} value={value} on={on}/></div>
}
export function Find({value,on,placeholder='搜索'}:{value:string;on:(s:string)=>void;placeholder?:string}){
 return <div className="find"><Search size={15}/><Input aria-label={placeholder} value={value} on={on} placeholder={placeholder}/>{value&&<IconBtn label="清空" onClick={()=>on('')}><X size={13}/></IconBtn>}</div>
}
export function Tabs({items,value,on,small=false}:{items:[string,ReactNode][];value:string;on:(v:string)=>void;small?:boolean}){
 return <div className={small?'switcher':'tabs'} role="tablist">{items.map(([id,title])=><button type="button" key={id} role="tab" aria-selected={id===value} className={id===value?'chosen':''} onClick={()=>on(id)}>{title}</button>)}</div>
}
export function useAway(active:boolean,leave:()=>void){
 const ref=useRef<HTMLDivElement>(null)
 useEffect(()=>{
  if(!active)return
  const handle=(e:PointerEvent)=>{if(!ref.current?.contains(e.target as Node))leave()}
  const esc=(e:KeyboardEvent)=>{if(e.key==='Escape')leave()}
  document.addEventListener('pointerdown',handle);document.addEventListener('keydown',esc)
  return()=>{document.removeEventListener('pointerdown',handle);document.removeEventListener('keydown',esc)}
 },[active,leave])
 return ref
}
export function Period(){
 const {data:d,refresh,guard}=useApp()
 const [open,setOpen]=useState(false),[year,setYear]=useState(+d.month.slice(0,4))
 const ref=useAway(open,()=>setOpen(false))
 const jump=(m:string)=>{setOpen(false);if(m!==d.month)guard(()=>void refresh(m))}
 return <div className="period" ref={ref}>
   <IconBtn label="上个月" onClick={()=>jump(shift(d.month,-1))} disabled={d.month==='1990-01'}><ChevronLeft size={14}/></IconBtn>
   <button className="when-btn" type="button" aria-expanded={open} onClick={()=>{setYear(+d.month.slice(0,4));setOpen(!open)}}><CalendarDays size={15}/>{monthCn(d.month)}<ChevronDown size={13}/></button>
   <IconBtn label="下个月" onClick={()=>jump(shift(d.month,1))} disabled={d.month==='2199-12'}><ChevronRight size={14}/></IconBtn>
   {open&&<div className="popover month-picker">
   <div className="between"><IconBtn label="上一年" disabled={year<=1990} onClick={()=>setYear(year-1)}><ChevronLeft size={15}/></IconBtn><b>{year} 年</b><IconBtn label="下一年" disabled={year>=2199} onClick={()=>setYear(year+1)}><ChevronRight size={15}/></IconBtn></div>
   <div className="month-grid">{Array.from({length:12},(_,i)=>{const m=year+'-'+String(i+1).padStart(2,'0');return <button key={i} type="button" className={m===d.month?'on':''} onClick={()=>jump(m)}>{i+1} 月</button>})}</div>
   <div className="between"><Btn variant="link" onClick={()=>jump(d.today.slice(0,7))}>本月</Btn>{d.workspace.trial&&<Btn variant="link" onClick={()=>jump(d.workspace.show_month)}>样例月</Btn>}</div>
   </div>}
 </div>
}
export function PageTitle({title,period=false,children,sub}:{title:string;period?:boolean;children?:ReactNode;sub?:string}){
 return <div className="page-title"><div className="title-line"><h1>{title}</h1>{period&&<Period/>}{sub&&<span className="title-sub">{sub}</span>}</div><div className="actions">{children}</div></div>
}
export function SmartBtn({kind}:{kind:'order'|'inquiry'|'slip'}){
 const {assistant,data}=useApp()
 if(!data.rights.includes('entry')||!data.rights.includes('draft')||!data.rights.includes(kind))return null
 return <Btn variant="soft" onClick={()=>assistant(kind)}><AssistantMark size={17}/>智能录入</Btn>
}
export function Protected(){return <span className="lock"><ShieldCheck size={15}/>计算列已保护</span>}
export function Locked({children}:{children:ReactNode}){return <span className="locked"><LockKeyhole size={12}/>{children}</span>}
export function Filters(){
 const {data:d,filter:f,refresh,sellers}=useApp()
 const [open,setOpen]=useState(false),ref=useAway(open,()=>setOpen(false))
 const [temp,set]=useState(f)
 const n=Object.values(f).filter(Boolean).length
 function apply(x:Filter){void refresh(d.month,x);setOpen(false)}
 return <div className="rel" ref={ref}><Btn className="sm" variant={n?'soft':'plain'} onClick={()=>{set(f);setOpen(!open)}}><ListFilter size={15}/>筛选{n?' · '+n:''}</Btn>
 {open&&<div className="popover filters">
 <Field label="销售组"><Select value={temp.team} on={team=>set({...temp,team,owner:''})} items={unique([...sellers.map(x=>x.team),...d.orders.map(x=>x.team)])} placeholder="全部分组"/></Field>
 <Field label="成交销售"><Select value={temp.owner} on={owner=>set({...temp,owner})} items={sellers.filter(u=>!temp.team||u.team===temp.team).map(u=>[u.id,u.name])} placeholder="全部销售"/></Field>
 <Field label="主渠道"><Select value={temp.channel} on={channel=>set({...temp,channel})} items={d.order_channels} placeholder="全部渠道"/></Field>
 <div className="between"><Btn variant="link" onClick={()=>apply(noFilter)}>清除条件</Btn><Btn variant="primary" onClick={()=>apply(temp)}>应用筛选</Btn></div></div>}
 </div>
}
export function Applied(){
 const {data,staff,filter:f,refresh}=useApp()
 const tags=[f.team,f.owner&&staff(f.owner),f.channel].filter(Boolean)
 return tags.length?<div className="applied">查看范围 {tags.join(' / ')} <Btn variant="link" onClick={()=>void refresh(data.month,noFilter)}><X size={13}/>清除</Btn></div>:null
}
export function Waves(){return <svg aria-hidden className="waves" viewBox="0 0 195 144" preserveAspectRatio="none" fill="none">{Array.from({length:14},(_,i)=><path key={i} d={'M '+(3+i*6)+' -6 C '+(120+i*5)+' 25 '+(5+i*8)+' '+(84-i)+' '+(90+i*5)+' '+(98-i*3)+' S '+(193-i*4)+' '+(150-i*5)+' 214 '+(129-i*2)} stroke="currentColor" strokeWidth=".8"/>)}</svg>}
export function Metric({title,icon,value,theme='jade',note,stat,progress,onClick,money=true}:{title:string;icon:ReactNode;value:number|null;theme?:string;note?:ReactNode;stat?:ReactNode;progress?:number;onClick?:()=>void;money?:boolean}){
 return <button type="button" disabled={!onClick} onClick={onClick} className={'metric '+theme}>
 {theme==='jade'&&<Waves/>}<div className="metric-title">{icon}{title}<ArrowUpRight size={15}/></div>
 <div className="metric-value">{money&&value!=null&&<small>¥</small>}{money?cash(value):value}</div>
 <div className="metric-foot"><span>{note}</span><strong>{stat}</strong></div>
 {progress!=null&&<div className="track"><i style={{width:Math.max(0,Math.min(100,progress*100))+'%'}}/></div>}
 </button>
}
export type Column<T>={title:ReactNode;render:(r:T,i:number)=>ReactNode;sort?:(r:T)=>string|number|null|undefined;amount?:boolean;calc?:boolean;cl?:string;width?:number;priority?:number}
function titleText(node:ReactNode):string{
 if(typeof node==='string'||typeof node==='number')return String(node)
 if(Array.isArray(node))return node.map(titleText).join('')
 return isValidElement<{children?:ReactNode}>(node)?titleText(node.props.children):''
}
function footCells(footer:ReactNode):ReactNode[]{
 const cells:ReactNode[]=[]
 function add(nodes:ReactNode){
  Children.forEach(nodes,child=>{
   if(!isValidElement<{children?:ReactNode;colSpan?:number}>(child))return
   if(child.type===Fragment)add(child.props.children)
   else{cells.push(child.props.children);for(let n=1;n<(child.props.colSpan??1);n++)cells.push(null)}
  })
 }
 add(footer);return cells
}
function useTableWidth(){
 const ref=useRef<HTMLDivElement>(null)
 const [width,set]=useState(0)
 useLayoutEffect(()=>{
   const el=ref.current!
   function measure(){if(el.clientWidth)set(el.clientWidth)}
   const observer=new ResizeObserver(measure)
   measure();observer.observe(el)
   return ()=>observer.disconnect()
 },[])
 return {ref,width}
}

export function Table<T>({rows,columns,rowKey,onRow,empty,footer,id,limit=60}:{rows:T[];columns:Column<T>[];rowKey:(r:T)=>string;onRow?:(r:T)=>void;empty?:ReactNode;footer?:ReactNode;id?:string;limit?:number}){
 const [sort,setSort]=useState<[number,number]>([-1,1]),[max,setMax]=useState(limit)
 const [widths,setWidths]=useState<Record<number,number>>(()=>{try{return id?JSON.parse(localStorage.getItem('width.'+id)||'{}'):{}}catch{return {}}})
 const {ref,width}=useTableWidth()
 const [expanded,toggle]=useState<string[]>([])
 const visible=columns.map((c,j)=>({c,j,title:titleText(c.title)}))
 const dedicated=['daily2','payments','clients','review','inquiries','deal-rows']
 const manual=Object.keys(widths).length>0
 const mobile=width>0&&width<=688
 const capacity=Math.max(2,Math.floor((width-46)/(width<500?103:width<900||id?.startsWith('online-')?119:101)))
 const budget=columns.reduce((n,c)=>n+(c.cl==='chev-col'?34:c.width||Math.max(98,titleText(c.title).length*14+47)),0)
 const fold=width>0&&(!manual||mobile)&&(!id||!dedicated.includes(id))&&visible.filter(x=>x.c.cl!=='chev-col').length>capacity&&
   (budget>width||columns.length>capacity+1)&&columns.length>=3
 const priorities=visible.filter(x=>x.c.cl!=='chev-col').sort((a,b)=>(a.c.priority??a.j+20)-(b.c.priority??b.j+20))
 const keep=new Set(priorities.slice(0,capacity).map(x=>x.j))
 const shown=fold?visible.filter(x=>keep.has(x.j)):visible
 const extra=fold?visible.filter(x=>!keep.has(x.j)&&x.c.cl!=='chev-col'):[]
 const switches=extra.length>0
 const cells=footer&&switches?footCells(footer):[]
 const expand=(key:string)=>toggle(list=>list.includes(key)?list.filter(v=>v!==key):[...list,key])
 const by=columns[sort[0]]?.sort
 const sorted=by?[...rows].sort((a,b)=>{
  const x=by(a)??'',y=by(b)??''
  return (typeof x==='number'&&typeof y==='number'?x-y:String(x).localeCompare(String(y),'zh-CN',{numeric:true}))*sort[1]
 }):rows
 const cl=(c:Column<T>)=>(c.cl||'')+(c.amount?' num':'')+(c.calc?' calc':'')
 function resize(e:React.PointerEvent<HTMLElement>,i:number){
   e.stopPropagation();e.preventDefault()
   const start=e.clientX,sz=e.currentTarget.parentElement!.getBoundingClientRect().width
   let n=sz
   const move=(ev:PointerEvent)=>{n=Math.max(65,Math.min(580,sz+ev.clientX-start));setWidths({...widths,[i]:n})}
   const end=()=>{window.removeEventListener('pointermove',move);window.removeEventListener('pointerup',end);if(id)localStorage.setItem('width.'+id,JSON.stringify({...widths,[i]:n}))}
   window.addEventListener('pointermove',move);window.addEventListener('pointerup',end)
 }
 function changeSort(i:number){setSort([i,i===sort[0]?-sort[1]:1])}
 function more(key:string,label:string){
  return <td className="grid-toggle"><button type="button" aria-label={(expanded.includes(key)?'收起':'展开')+label+'的其余指标'} aria-expanded={expanded.includes(key)}
   onClick={e=>{e.stopPropagation();expand(key)}}><ChevronDown size={16}/></button></td>
 }
 function details(key:string,value:(c:Column<T>,j:number)=>ReactNode){
  return expanded.includes(key)&&<tr className="grid-extra"><td colSpan={shown.length+1}><dl>
   {extra.map(({c,j})=><div key={j}><dt>{c.title||'操作'}</dt><dd>{value(c,j)}</dd></div>)}
  </dl></td></tr>
 }
 return <div className="grid-scroll" ref={ref}>
 {manual&&!mobile&&<div className="grid-restore"><Btn variant="link" onClick={()=>{setWidths({});if(id)localStorage.removeItem('width.'+id)}}>恢复自适应列宽</Btn></div>}
 {switches&&by&&extra.some(c=>c.j===sort[0])&&<button className="grid-sorted" onClick={()=>changeSort(sort[0])}>{columns[sort[0]].title}{sort[1]===1?' ↑':' ↓'}</button>}
 <table className={'grid-table '+(onRow?'interactive ':'')+(id||'')+(switches?' adaptive':'')}>
 <thead><tr>
 {shown.map(({c,j:i})=><th scope="col" key={i} className={cl(c)} aria-sort={sort[0]===i?sort[1]>0?'ascending':'descending':undefined}
  style={switches?undefined:{minWidth:widths[i]||c.width,width:widths[i]||c.width}}>
  {c.sort?<button type="button" onClick={()=>changeSort(i)}>{c.title}{i===sort[0]?sort[1]===1?<ArrowUp size={12}/>:<ArrowDown size={12}/>:<ChevronsUpDown size={11}/>}</button>:c.title}
  {id&&!switches&&i<columns.length-1&&<i className="resize" onPointerDown={e=>resize(e,i)}/>}</th>)}
 {switches&&<th className="grid-toggle">{extra.some(x=>x.c.sort)?<label className="grid-sort"><ListFilter size={15}/>
   <select value="" onChange={e=>changeSort(Number(e.target.value))} aria-label="按更多指标排序">
    <option disabled value="">排序指标</option>{extra.filter(x=>x.c.sort).map(x=><option key={x.j} value={x.j}>{x.title}</option>)}
   </select></label>:'更多'}</th>}
 </tr></thead>
 <tbody>{sorted.slice(0,max).map((row,i)=>{
  const key=rowKey(row)
  return <Fragment key={key}><tr tabIndex={onRow?0:undefined} onClick={()=>{if(!window.getSelection()?.toString())onRow?.(row)}} onKeyDown={e=>{if(e.key==='Enter'&&e.target===e.currentTarget)onRow?.(row)}}>
  {shown.map(({c,j})=><td key={j} className={cl(c)}>{c.render(row,i)}</td>)}
  {switches&&more(key,'第'+(i+1)+'行')}</tr>
  {switches&&details(key,c=>c.render(row,i))}</Fragment>
 })}</tbody>
 {rows.length>0&&footer&&<tfoot>{switches?<><tr>{shown.map(({c,j})=><td className={cl(c)} key={j}>{cells[j]}</td>)}{more('__totals','合计')}</tr>
 {details('__totals',(_,j)=>cells[j])}</>:<tr>{footer}</tr>}</tfoot>}</table>
 {!rows.length&&(empty||<Empty/>)}
 {rows.length>max&&<div className="load-more"><Btn onClick={()=>setMax(max+limit)}>再显示 {Math.min(rows.length-max,limit)} 行</Btn></div>}</div>
}
export function Pair({head,sub}:{head:ReactNode;sub?:ReactNode}){return <div className="pair"><strong>{head}</strong>{sub&&<small>{sub}</small>}</div>}
export function KeyValue({rows}:{rows:[ReactNode,ReactNode][]}){
 return <dl className="key-value">{rows.map(([label,value],i)=><Fragment key={i}><dt>{label}</dt><dd>{value??'—'}</dd></Fragment>)}</dl>
}
export function FormSection({title,extra,children}:{title:string;extra?:ReactNode;children:ReactNode}){
 return <section className="form-section"><div className="between"><h3>{title}</h3>{extra}</div>{children}</section>
}
export function FormError({value}:{value:string}){return value?<Notice kind="error">{value}</Notice>:null}

export function PendingMonths({dates,label,onSwitch}:{dates:string[];label:string;onSwitch:()=>void}){
 const {data,refresh,busy}=useApp()
 const counts=new Map<string,number>()
 for(const value of dates){
  const m=value.slice(0,7)
  if(m!==data.month)counts.set(m,(counts.get(m)||0)+1)
 }
 if(!counts.size)return null
 return <div className="other-months" aria-label={'跨月'+label}>
  <span>其他月份{label}</span>
  <div>{[...counts].sort(([a],[b])=>a.localeCompare(b)).map(([m,n])=>
   <button type="button" key={m} disabled={busy} onClick={async()=>{await refresh(m);onSwitch()}}>
    {monthCn(m)}<b>{n}</b><ChevronRight size={13}/>
   </button>)}</div>
 </div>
}
