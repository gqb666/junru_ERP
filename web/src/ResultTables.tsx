import {useEffect,useRef,useState} from 'react'
import {ChevronLeft,ChevronRight,Copy,Search,Table2} from 'lucide-react'
import {api,asMsg,copy,useApp,type ResultDetails} from './domain'
import {WorkDialog} from './Operations'
import {IconBtn,Spin} from './ui'
import './result-tables.css'

type Cell=string|number|null
type Page={tables:{title:string;count:number}[];columns:string[];formats:string[];rows:Cell[][]
 offset:number;page_size:number;total:number;incomplete:number}

const percent=new Intl.NumberFormat('zh-CN',{style:'percent',minimumFractionDigits:2,maximumFractionDigits:2})
function display(value:Cell,fmt:string){
 if(value==null||value==='')return '—'
 if(typeof value==='number'){
  if(fmt==='%')return percent.format(value)
  if(fmt==='¥')return value.toFixed(2)
 }
 return String(value)
}

function CellText({value}:{value:string}){
 const lines=value.split(/\n|、/).filter(Boolean)
 if(lines.length<=3&&value.length<=140)return <span>{value}</span>
 const label=lines.length>3?lines.slice(0,2).join('、')+' … 共 '+lines.length+' 项':value.slice(0,70)+'…'
 return <details className="result-text"><summary>{label}</summary><div>{value}</div></details>
}

function Reader({details}:{details:ResultDetails}){
 const {notice,route}=useApp()
 const [book,pickBook]=useState(0)
 const [index,choose]=useState(details.index)
 const [search,filter]=useState('')
 const [page,go]=useState(0)
 const [tables,list]=useState<Page['tables']>([])
 const [data,set]=useState<Page>()
 const [error,fail]=useState(''),[attempt,retry]=useState(0)
 const viewport=useRef<HTMLDivElement>(null)
 useEffect(()=>{
  const ac=new AbortController()
  fail('');set(undefined)
  const timer=setTimeout(()=>{
   const profile=details.profile?'?profile='+encodeURIComponent(details.profile):''
   const path=route==='agent1688'?'chat/1688/table':'chat/table'
   api<Page>(path+profile,{turn:details.turn,index,page,search,book:details.books?book:undefined},ac.signal)
    .then(v=>{if(!ac.signal.aborted){set(v);list(v.tables);viewport.current?.scrollTo(0,0)}})
    .catch(e=>{if(!ac.signal.aborted)fail(asMsg(e))})
  },search?180:0)
  return ()=>{clearTimeout(timer);ac.abort()}
 },[details.turn,details.profile,details.books,book,index,page,search,attempt,route])
 const buyer=data?.columns.indexOf('旺旺账号')??-1
 async function copyBuyer(id:string){
  try{await copy(id);notice('已复制旺旺账号')}catch{notice('请选中账号手动复制',true)}
 }
 return <>
  <div className="result-filters">
   {details.books&&details.books.length>1&&<select aria-label="选择文件" value={book} onChange={e=>{pickBook(Number(e.target.value));choose(0);filter('');go(0);list([])}}>
    {details.books.map((t,i)=><option key={i} value={i}>{t}</option>)}
   </select>}
   <select aria-label="选择工作表" value={index} disabled={tables.length<2} onChange={e=>{choose(Number(e.target.value));filter('');go(0)}}>
    {tables.map((t,i)=><option key={i} value={i}>{t.title} · {t.count} 行</option>)}
   </select>
   <label><Search size={15}/><input type="search" maxLength={200} aria-label="搜索整张表" placeholder={buyer>=0?'搜索账号或日期':'搜索整张表'} value={search} onChange={e=>{filter(e.target.value);go(0)}}/></label>
  </div>
  <div className="result-viewport" ref={viewport} tabIndex={0} aria-busy={!data&&!error}>
   {error?<div className="result-empty">{error}<button type="button" onClick={()=>retry(v=>v+1)}>重新读取</button></div>:
    !data?<div className="result-empty"><Spin/>读取明细中</div>:
    !data.total?<div className="result-empty">{search?'没有匹配记录':'这张表没有记录'}</div>:
    <table aria-label={tables[index]?.title}>
     <thead><tr>{data.columns.map((c,j)=><th scope="col" key={j}>{c}</th>)}</tr></thead>
     <tbody>{data.rows.map((row,i)=><tr key={data.offset+i}>{row.map((v,j)=>
      <td key={j} data-name={data.columns[j]} className={buyer===j?'result-id':''}>
       <CellText value={display(v,data.formats[j])}/>
       {j===buyer&&typeof v==='string'&&v&&<IconBtn label="复制旺旺账号" onClick={()=>void copyBuyer(v)}><Copy size={13}/></IconBtn>}
      </td>)}</tr>)}</tbody>
    </table>}
  </div>
  <div className="result-pages">
   <span aria-live="polite">{data&&(data.total?(data.offset+1)+'–'+(data.offset+data.rows.length)+' / '+data.total+' 行':'0 行')}</span>
   {data&&data.incomplete>0&&<span className="result-gap">部分来源不全 · 仅已核样本</span>}
   {data&&data.total>data.page_size&&<div>
    <IconBtn label="上一页" disabled={!page} onClick={()=>go(page-1)}><ChevronLeft size={16}/></IconBtn>
    <IconBtn label="下一页" disabled={data.offset+data.rows.length>=data.total} onClick={()=>go(page+1)}><ChevronRight size={16}/></IconBtn>
   </div>}
  </div>
 </>
}

export default function ResultTables({details}:{details:ResultDetails}){
 const [open,show]=useState(false)
 return <div className="result-tables">
  <button type="button" className="result-open" aria-haspopup="dialog" onClick={()=>show(true)}>
   <Table2 size={16}/>查看{details.title} {details.count!=null&&<span>{details.count} 行</span>}<ChevronRight size={14}/>
  </button>
  {open&&<WorkDialog title="报表明细" close={()=>show(false)}><Reader details={details}/></WorkDialog>}
 </div>
}
