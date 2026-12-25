const PptxGenJS = require('pptxgenjs')
const FONT = '微软雅黑'
const WIDTH = 13.333
const measures = s=>Array.from(String(s??'')).reduce((n,c)=>n+(c.codePointAt(0)>255?1:.55),0)

function boxSize(text,width,height,preferred) {
  for(let size=preferred;size>=12;size--){
    const lines=String(text).split('\n').reduce((sum,part)=>
      sum+Math.max(1,Math.ceil(measures(part)*size*1.04/(width*72))),0)
    if(lines*size*1.28<=height*72)return size
  }
  return 12
}

function chart(slide, data, p, y, height) {
  const types={bar:'bar',column:'bar',line:'line',pie:'pie'}
  const values=data.series.map(series=>({
    name:series.name, labels:[...data.categories], values:[...series.values]
  }))
  const all=values.flatMap(item=>item.values)
  const format=all.every(Number.isInteger)?'#,##0':all.some(n=>n!==0&&Math.abs(n)<0.01)?'General':'#,##0.00'
  const colors=[p.accent,p.secondary,'D99838','8760B7','4D6182','AC5468']
  slide.addChart(types[data.kind],values,{
    x:.85,y,w:11.55,h:height,
    chartColors:colors,showBorder:false,
    showLegend:data.kind==='pie'||values.length>1,
    legendPos:'b',legendFontFace:FONT,legendFontSize:13,legendColor:p.ink,
    catAxisLabelColor:p.note,catAxisLabelFontFace:FONT,catAxisLabelFontSize:12,
    valAxisLabelColor:p.note,valAxisLabelFontFace:FONT,valAxisLabelFontSize:12,
    valGridLine:{color:'D7E1EB',width:.6},catAxisLineColor:'D7E1EB',
    showValue:data.categories.length<=10&&values.length<=2,
    dataLabelColor:p.ink,dataLabelFormatCode:format,dataLabelFormatBold:true,
    dataLabelFormatFontFace:FONT,dataLabelFormatFontSize:12,
    barDir:data.kind==='bar'?'bar':'col',
    barGrouping:'clustered',showTitle:false,showMarker:true,lineSize:3,
    showCatName:data.kind==='pie',objectName:'数据图表'
  })
}

function table(slide, data, p, y, height) {
  const rows=[data.columns,...data.rows]
  const weights=data.columns.map((label,i)=>Math.min(24,Math.max(6,...rows.map(r=>measures(r[i])+1))))
  const sum=weights.reduce((a,b)=>a+b,0)
  const widths=weights.map(n=>11.55*n/sum)
  const numeric=data.columns.map((_,i)=>data.rows.every(row=>row[i]===null||typeof row[i]==='number'))
  const totalLines=rows.reduce((n,row)=>n+Math.max(...row.map((v,j)=>Math.ceil(measures(v)*14/((widths[j]-.25)*72))),1),0)
  if(totalLines*.245+rows.length*.13>height)throw Error('dense table')
  const fontSize=rows.length>7||data.columns.length>5?14:16
  const cells=rows.map((row,i)=>row.map((v,j)=>({
    text:String(v??''),
    options:{
      color:i?p.ink:'FFFFFF',bold:!i,fontFace:FONT,
      fill:{color:!i?p.ink:i%2?'F0F5F8':'FFFFFF'},
      align:numeric[j]?'right':'left'
    }
  })))
  slide.addTable(cells,{
    x:.89,y,w:11.55,colW:widths,rowH:Math.min(.66,height/rows.length),
    border:{pt:.5,color:'DAE3EA'},autoPage:false,valign:'middle',margin:[.06,.12,.06,.12],
    fontSize,objectName:'对比表'
  })
}

async function deck(data,p) {
  const pptx = new PptxGenJS()
  pptx.layout='LAYOUT_WIDE'
  pptx.author='君如协同'
  pptx.title=data.title
  pptx.theme={headFontFace:FONT,bodyFontFace:FONT,lang:'zh-CN'}
  for(const [index,part] of data.slides.entries()){
    const slide=pptx.addSlide()
    const cover=part.layout==='cover'
    const divider=part.layout==='section'
    slide.background={color:cover?p.ink:divider?p.pale:'FFFFFF'}
    const text=(value,name,x,y,w,h,size,options={})=>{
      if(value)slide.addText(value,{
        x,y,w,h,fontFace:FONT,fontSize:boxSize(value,w,h,size),objectName:name,lang:'zh-CN',margin:0,fit:'shrink',
        valign:'middle',align:'left',color:p.ink,paraSpaceAfter:0,paraSpaceBefore:0,
        ...options
      })
    }
    if(cover||divider){
      const size=measures(part.title)>20?34:43
      text(part.title,'Title',.95,2.02,11.4,1.8,size,{bold:true,color:cover?'FFFFFF':p.ink})
      text(part.body,'Subtitle',.97,4.02,11.2,1.3,20,{color:cover?'CBE8E5':p.accent,valign:'top'})
    }else{
      const titleSize=measures(part.title)>26?24:30
      text(part.title,'Title',.88,.51,11.56,.88,titleSize,{bold:true})
      const exhibit=part.chart||part.table
      const only=!exhibit&&!part.points?.length
      const bodySize=only?24:17
      text(part.body,'Subtitle',.91,only?1.9:1.53,11.45,only?4.4:.87,bodySize,
        {valign:'top',color:only?p.ink:p.note})
      const y=part.body?2.56:1.78
      const height=6.65-y
      if(part.chart)chart(slide,part.chart,p,y,height)
      else if(part.table)table(slide,part.table,p,y,height)
      else if(part.points){
        const gap=Math.min(1.2,height/part.points.length)
        const size=part.points.length>4?17:20
        part.points.forEach((point,n)=>{
          const top=y+gap*n
          text(String(n+1).padStart(2,'0'),'序号 '+(n+1),.93,top,.63,gap-.05,size,{bold:true,color:p.accent})
          text(point,'要点 '+(n+1),1.77,top,10.46,gap-.05,size)
        })
      }
    }
    if(!cover)text(String(index+1).padStart(2,'0'),'页码',WIDTH-1.76,6.86,.9,.3,11,{align:'right',color:p.note})
    if(part.notes)slide.addNotes(part.notes)
  }
  return pptx.write({outputType:'nodebuffer',compression:true})
}
module.exports={deck}
