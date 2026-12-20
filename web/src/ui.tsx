import {useEffect,useRef,useState,ReactNode,InputHTMLAttributes,ButtonHTMLAttributes,SelectHTMLAttributes,Fragment} from 'react'
import {AlertCircle,ArrowDown,ArrowUp,Check,ChevronDown,ChevronLeft,ChevronRight,ChevronsUpDown,CalendarDays,Inbox,LockKeyhole,Search,X,LoaderCircle,ShieldCheck,ListFilter,ArrowUpRight} from 'lucide-react'
import {AnyRow,Filter,cash,compact,monthCn,shift,useApp,pct,noFilter,unique} from './domain'

export function Mark({size=40}:{size?:number}){
 return <img className="company-mark" src="/junru-logo.png" alt="" aria-hidden="true" width={size} height={size} fetchPriority="high" draggable={false}/>
}
export function AssistantMark({size=21}:{size?:number}){
 return <svg aria-hidden width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round"><path d="M19.6 11.5v3.7a4 4 0 0 1-4 4H10L5.1 22v-3.1A4 4 0 0 1 2.5 15V9a4 4 0 0 1 4-4H11"/><path d="M18 1.8c.6 3 1.3 3.9 4.2 4.5-2.9.6-3.6 1.4-4.2 4.3-.6-2.9-1.4-3.7-4.3-4.3 2.9-.6 3.7-1.5 4.3-4.5Z"/><path d="M7 11h3m-3 3.5h7"/></svg>
}
export function Spin(){return <LoaderCircle size={17} className="spin"/>}
export function Btn({variant='plain',busy=false,className='',children,...props}:ButtonHTMLAttributes<HTMLButtonElement>&{variant?:'primary'|'ghost'|'danger'|'soft'|'plain'|'link'|'warn';busy?:boolean}){
 return <button type="button" {...props} disabled={props.disabled||busy} className={'btn '+variant+' '+className}>{busy&&<Spin/>}{children}</button>
}
export function IconBtn({label,children,...props}:ButtonHTMLAttributes<HTMLButtonElement>&{label:string}){
 return <button type="button" title={label} aria-label={label} {...props} className={'icon-btn '+(props.className||'')}>{children}</button>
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
 return <input autoComplete="off" {...props} className={'control '+(props.className||'')} value={value??''} onChange={e=>on?.(e.target.value)}/>
}
type Option=string|[string,string]
export function Select({value,on,items,placeholder,...props}:Omit<SelectHTMLAttributes<HTMLSelectElement>,'onChange'>&{on:(v:string)=>void;items:Option[];placeholder?:string}){
 return <span className={'select '+(props.className||'')}><select {...props} className={'control'+(!value?' placeholder':'')} value={value??''} onChange={e=>on(e.target.value)}>
 {placeholder!=null&&<option value="">{placeholder}</option>}{items.map(o=>typeof o==='string'?<option key={o} value={o}>{o}</option>:<option key={o[0]} value={o[0]}>{o[1]}</option>)}
 </select><ChevronDown size={14}/></span>
}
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
 const {data:d,refresh}=useApp()
 const [open,setOpen]=useState(false),[year,setYear]=useState(+d.month.slice(0,4))
 const ref=useAway(open,()=>setOpen(false))
 const jump=(m:string)=>{void refresh(m);setOpen(false)}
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
export type Column<T>={title:ReactNode;render:(r:T,i:number)=>ReactNode;sort?:(r:T)=>string|number|null|undefined;amount?:boolean;calc?:boolean;cl?:string;width?:number}
export function Table<T>({rows,columns,rowKey,onRow,empty,footer,id,limit=60}:{rows:T[];columns:Column<T>[];rowKey:(r:T)=>string;onRow?:(r:T)=>void;empty?:ReactNode;footer?:ReactNode;id?:string;limit?:number}){
 const [sort,setSort]=useState<[number,number]>([-1,1]),[max,setMax]=useState(limit)
 const [widths,setWidths]=useState<Record<number,number>>(()=>{try{return id?JSON.parse(localStorage.getItem('width.'+id)||'{}'):{}}catch{return {}}})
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
 return <div className="grid-scroll"><table className={'grid-table '+(onRow?'interactive ':'')+(id||'')}><thead><tr>
 {columns.map((c,i)=><th key={i} className={cl(c)} style={{minWidth:widths[i]||c.width,width:widths[i]||c.width}}>
  {c.sort?<button type="button" onClick={()=>setSort([i,i===sort[0]?-sort[1]:1])}>{c.title}{i===sort[0]?sort[1]===1?<ArrowUp size={12}/>:<ArrowDown size={12}/>:<ChevronsUpDown size={11}/>}</button>:c.title}
  {id&&i<columns.length-1&&<i className="resize" onPointerDown={e=>resize(e,i)}/>}</th>)}</tr></thead>
 <tbody>{sorted.slice(0,max).map((row,i)=><tr key={rowKey(row)} tabIndex={onRow?0:undefined} onClick={()=>{if(!window.getSelection()?.toString())onRow?.(row)}} onKeyDown={e=>{if(e.key==='Enter'&&e.target===e.currentTarget)onRow?.(row)}}>
 {columns.map((c,j)=><td key={j} className={cl(c)}>{c.render(row,i)}</td>)}</tr>)}</tbody>
 {rows.length>0&&footer&&<tfoot><tr>{footer}</tr></tfoot>}</table>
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
