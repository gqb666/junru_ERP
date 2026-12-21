import {useState,type ReactNode} from 'react'
import type {Root,Element,ElementContent,RootContent} from 'hast'
import {Maximize2} from 'lucide-react'
import {WorkDialog} from './Operations'

const isTag=(x:RootContent):x is Element=>x.type==='element'
const text=(node:ElementContent):string=>node.type==='text'?node.value:isTag(node)?node.children.map(text).join(''):''
const amount=/^[¥￥]?\s*-?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?\s*(?:元|万元|%|笔|条|次|个)?$/
const missing=/^(?:—|–|-|未返回|暂无|无数据)?$/
const sum=/^(?:各店|三店|全店|全站|本页)?(?:合计|小计|总计|汇总)$/
const dimension=/^(?:店铺|店名|店铺名称|计划|计划名称|投放计划|推广计划|关键词|商品|商品名称|日期)$/
const normalize=(label:string)=>label.replace(/\s/g,'').replace(/[（(](?:元|条|次|笔|%)[）)]$/,'')

// Only condense single-dimension ad comparisons. A second identifier or
// the availability of a shop cannot be treated as a secondary metric.
function priorities(labels:string[]){
 const names=labels.map(normalize)
 const spend=names.findIndex(k=>/^(?:消耗|总消耗|广告消耗|花费|广告花费)$/.test(k))
 const count=names.findIndex(k=>/^(?:广告)?询盘(?:数|量|条数)?$/.test(k))
 const cost=names.findIndex(k=>/^(?:平均|单条|单次|单个|广告)?询盘成本$/.test(k))
 if(!dimension.test(names[0])||spend<0||count<0||cost<0)return
 if(names.slice(1).some(k=>dimension.test(k)||/状态|授权|预算档位|^旺旺账号$/.test(k)))return
 const core=new Set([0,spend,count,cost])
 const next=names.map((_,i)=>i).filter(i=>!core.has(i))
 const important=['店铺','计划','计划名称','成交','成交笔数','成交金额','点击','点击量','点击次数','询盘转化率','点击率','展现','展现量']
 const rank=(i:number)=>important.includes(names[i])?important.indexOf(names[i]):important.length
 next.sort((a,b)=>rank(a)-rank(b))
 const order=[...core,...next]
 return {spend,levels:names.map((_,i)=>order.indexOf(i)+1)}
}

function tableLayout(table:Element){
 const head=table.children.filter(isTag).find(el=>el.tagName==='thead')
 const body=table.children.filter(isTag).find(el=>el.tagName==='tbody')
 const cells=head?.children.filter(isTag)[0]?.children.filter(isTag)||[]
 if(!body||!cells.length)return
 const labels=cells.map(cell=>text(cell).trim())
 const records=body.children.filter(isTag)
 if(records.some(r=>r.children.filter(isTag).length!==cells.length))return
 const rows=records.map(row=>{
  const values=row.children.filter(isTag)
  const total=sum.test(text(values[0]).trim())
  if(total)row.properties.dataTotal='yes'
  return {values,total}
 })
 const keys=rows.filter(row=>!row.total).map(row=>text(row.values[0]).trim())
 const plan=keys.length===new Set(keys).size?priorities(labels):undefined
 table.properties.dataSize=cells.length
 if(plan)table.properties.dataCompare='yes'
 cells.forEach((cell,i)=>{
  const column=rows.map(row=>row.values[i])
  const values=column.map(td=>text(td).trim())
  const numeric=values.some(v=>amount.test(v))&&values.every(v=>amount.test(v)||missing.test(v))
  for(const item of [cell,...column]){
   if(numeric)item.properties.dataNumber='yes'
   if(plan)item.properties.dataRank=Math.min(8,plan.levels[i])
   if(item!==cell)item.properties.dataLabel=labels[i]
  }
  // A single visual scale for comparable amounts, never a computed business metric.
  if(!plan||i!==plan.spend||!numeric)return
  const parsed=values.map((v,j)=>rows[j].total||missing.test(v)?null:
   /^[¥￥]?\s*[0-9,.]+\s*元?$/.test(v)?Number(v.replace(/[¥￥,\s元]/g,'')):NaN)
  const amounts=parsed.filter((v):v is number=>v!==null)
  const max=Math.max(...amounts)
  if(amounts.length<2||!Number.isFinite(max)||max<=0)return
  const digits=Math.max(...values.map((v,j)=>parsed[j]===null?0:v.length))
  parsed.forEach((v,j)=>{
   if(v===null)return
   column[j].properties.dataBar=Math.round(100*v/max)
   column[j].properties.dataDigits=digits
  })
 })
}

// A short Markdown title and the related view control share a single line.
// Keep rich headings, links, code and body paragraphs intact.
export function replyTables(){
 function visit(node:Root|Element){
  const moved=new Set<Element>()
  let previous:Element|undefined
  for(const child of node.children){
   if(!isTag(child)){if(child.type==='text'&&child.value.trim())previous=undefined;continue}
   if(child.tagName==='table'){
    tableLayout(child)
    if(previous){
     const bold=previous.tagName==='p'&&previous.children.length===1&&previous.children[0]
     const label=bold&&isTag(bold)&&bold.tagName==='strong'&&/对比|明细|核对|统计|汇总|一览|清单|概览|排名|详情|排行/.test(text(bold))?bold:previous
     const title=text(label).trim()
     if((/^h[1-6]$/.test(label.tagName)||label!==previous)&&label.children.every(n=>n.type==='text')&&title&&title.length<=48){
      child.properties.dataTitle=title
      moved.add(previous)
     }
    }
   }else visit(child)
   previous=child
  }
  if(moved.size)node.children=node.children.filter(c=>!isTag(c)||!moved.has(c))
 }
 return (tree:Root)=>{
  visit(tree)
  const first=tree.children.find(isTag)
  if(first?.tagName==='p'&&first.children.length===1){
   const lead=first.children[0]
   if(isTag(lead)&&lead.tagName==='strong'&&text(lead).length<=60)first.properties.className=['reply-lead']
  }
 }
}

export function ReplyTable({children,node}:{children?:ReactNode;node?:Element}){
 const [open,view]=useState(false)
 const props=node?.properties
 const count=Number(props?.dataSize||0)
 const compare=props?.dataCompare==='yes'
 const title=String(props?.dataTitle||'')
 const compact=compare&&count>4
 const expand=compact||count>6
 const table=(full=false)=><div className="chat-table" tabIndex={0}>
  <table aria-label={title||undefined} data-stack={count>=4&&(!compare||full)?'yes':undefined}>{children}</table>
 </div>
 return <div className="reply-table" data-compare={compare||undefined} data-columns={count}>
  {(title||expand)&&<div className="reply-caption">
   {title&&<h3>{title}</h3>}
   {expand&&<button type="button" className="reply-expand" aria-haspopup="dialog" onClick={()=>view(true)}>
    <Maximize2 size={14}/>{compact?'全部 '+count+' 列':'放大表格'}
   </button>}
  </div>}
  {table()}
  {open&&<WorkDialog title={title||'完整表格'} close={()=>view(false)}>{table(true)}</WorkDialog>}
 </div>
}
