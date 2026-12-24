// Never run report scripts in the application or in its preview frame. Only
// literal data series can become a static comparison. Keep the original download.
type Series = {name?:string; data?:unknown[]}
type Axis = {data?:unknown[]}
type Options = {series?:Series[]; xAxis?:Axis; yAxis?:Axis}
type Point = {name:string; value:number}

function literal(source:string):Options|undefined {
  // Standard report builders also emit unquoted property names. Keep quoted
  // values intact and let JSON.parse reject expressions or function calls.
  const json=source.replace(/"(?:[^"\\]|\\.)*"|([{,]\s*)([a-zA-Z_$][\w$]*)(?=\s*:)/g,
    (raw,sep,key)=>sep?sep+'"'+key+'"':raw)
  try { return JSON.parse(json) } catch { return undefined }
}

function readSeries(options?:Options) {
  const groups=options?.series
  const labels=options?.xAxis?.data||options?.yAxis?.data
  if(!Array.isArray(groups))return []
  const rows:Point[]=[]
  for(const group of groups){
    if(!Array.isArray(group?.data))continue
    group.data.forEach((entry,index)=>{
      const obj=entry!==null&&typeof entry==='object'?entry as Record<string,unknown>:undefined
      const value=typeof entry==='number'?entry:obj?.value
      if(typeof value!=='number'||!Number.isFinite(value))return
      const candidate=obj?.name??labels?.[index]
      const label=typeof candidate==='string'||typeof candidate==='number'?candidate:index+1
      const name=groups.length>1&&typeof group.name==='string'?group.name+' · '+label:String(label)
      rows.push({name,value})
    })
  }
  return rows
}

function staticBars(container:HTMLElement,rows:Point[]){
  container.setAttribute('data-jr-preview','')
  if(!rows.length){
    container.textContent='该图表需要脚本运行，下载原文件后可查看。'
    return
  }
  const max=rows.reduce((m,p)=>Math.max(m,Math.abs(p.value)),0)||1
  const doc=container.ownerDocument
  for(const point of rows.slice(0,24)){
    const row=doc.createElement('div')
    const label=doc.createElement('span')
    const track=doc.createElement('span')
    const fill=doc.createElement('i')
    const value=doc.createElement('strong')
    label.textContent=point.name
    value.textContent=point.value.toLocaleString('zh-CN',{maximumSignificantDigits:15})
    fill.style.width=Math.abs(point.value)/max*100+'%'
    if(point.value<0)fill.className='loss'
    track.append(fill)
    row.append(label,track,value)
    container.append(row)
  }
  if(rows.length>24)container.append('共 '+rows.length+' 项，预览前 24 项。')
}

const previewStyle=`
[data-jr-preview]{height:auto!important;display:grid!important;gap:14px;padding:10px 0}
[data-jr-preview]>div{display:grid;align-items:center;gap:.8em;grid-template-columns:minmax(3em,22%) 1fr auto;font:14px/1.5 system-ui;overflow-wrap:anywhere}
[data-jr-preview]>div>span:nth-child(2){background:rgba(150,160,185,.13);border-radius:4px}
[data-jr-preview] i{display:block;height:12px;border-radius:4px;background:#7985ec}
[data-jr-preview] i.loss{background:#ed9151}
[data-jr-preview] strong{font-variant-numeric:tabular-nums}
`

export function reportPreview(html:string){
  // Template fragments remain inert. Never attach the untrusted nodes to
  // this document. Only the empty-sandbox iframe receives the resulting HTML.
  const template=document.createElement('template')
  template.innerHTML=html
  const dom=template.content
  const charts=new Map<string,Point[]>()
  for(const script of dom.querySelectorAll('script')){
    const body=script.textContent||''
    script.remove()
    if(!body.includes('echarts.init'))continue
    const nodes=new Map<string,string>()
    for(const [,name,id] of body.matchAll(/\b([\w$]+)\s*=\s*echarts\.init\(\s*document\.getElementById\(\s*["']([^"'\n]+)["']/g)){
      nodes.set(name,id)
      charts.set(id,[])
    }
    for(const [,name,options] of body.matchAll(/\b([\w$]+)\.setOption\(\s*(\{[\s\S]*?\})\s*\)\s*;/g)){
      const id=nodes.get(name)
      if(id)charts.set(id,readSeries(literal(options)))
    }
  }
  for(const node of dom.querySelectorAll('meta,base,iframe,object,embed,link'))node.remove()
  for(const link of dom.querySelectorAll('[href]')){
    if(!link.getAttribute('href')?.startsWith('#'))link.removeAttribute('href')
  }
  for(const [id,rows] of charts){
    const container=dom.getElementById(id)
    if(container&&container.childElementCount===0)staticBars(container,rows)
  }
  const policy="default-src 'none'; img-src data:; style-src 'unsafe-inline'; form-action 'none'; base-uri 'none'"
  return '<!doctype html><meta http-equiv="Content-Security-Policy" content="'+policy+'">'+
    template.innerHTML+'<style>'+previewStyle+'</style>'
}
