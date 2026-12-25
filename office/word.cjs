const {
  AlignmentType, BorderStyle, Document, Footer, HeadingLevel, Packer,
  PageNumber, Paragraph, ShadingType, Table, TableCell, TableLayoutType,
  TableRow, TextRun, VerticalAlign, WidthType
} = require('docx')

const latin = 'Calibri'
const font = eastAsia => ({ascii:latin, hAnsi:latin, eastAsia, cs:latin})
const headingFont = font('微软雅黑')
const bodyFont = font('宋体')
const run = (value, options={})=>new TextRun({text:String(value??''),...options})

function columnWidths(columns, rows, total) {
  const length = s=>Array.from(String(s??'')).reduce((n,c)=>n+(c.charCodeAt(0)>255?2:1),0)
  const weights=columns.map((c,i)=>Math.min(46,Math.max(10,length(c)+3,...rows.map(r=>length(r[i])+1))))
  const sum=weights.reduce((s,w)=>s+w,0)
  const widths=weights.map(w=>Math.floor(w*total/sum))
  widths[0]+=total-widths.reduce((s,w)=>s+w,0)
  return widths
}

function table({columns,rows}, p) {
  const widths = columnWidths(columns,rows,9506)
  const border = {style:BorderStyle.SINGLE, size:4, color:'D6DEE4'}
  const numeric = columns.map((_,col)=>rows.some(r=>typeof r[col]==='number') &&
    rows.every(r=>r[col]==null || typeof r[col]==='number'))
  return new Table({
    columnWidths: widths,
    width:{size:9506,type:WidthType.DXA},
    layout:TableLayoutType.FIXED,
    margins:{left:105,right:105,top:76,bottom:76},
    borders:{top:border,bottom:border,left:border,right:border,insideHorizontal:border,insideVertical:border},
    rows:[columns,...rows].map((values,i)=>new TableRow({
      tableHeader:i===0,
      cantSplit:i===0,
      children:values.map((v,col)=>new TableCell({
        width:{size:widths[col],type:WidthType.DXA},verticalAlign:VerticalAlign.CENTER,
        shading:{type:ShadingType.CLEAR,fill:i===0?p.ink:i%2?'FFFFFF':'F1F6F8'},
        children:String(v??'').split('\n').map(line=>new Paragraph({
          keepNext:!i,
          alignment:numeric[col]?AlignmentType.RIGHT:AlignmentType.LEFT,
          spacing:{before:0,after:0,line:288},
          children:[run(line,{size:21,color:i===0?'FFFFFF':p.ink,font:headingFont,bold:i===0})]
        }))
      }))
    }))
  })
}

async function word(data, p) {
  const children = [new Paragraph({heading:HeadingLevel.TITLE,keepNext:true,
    children:[run(data.title,{size:38,color:p.ink,font:headingFont,bold:true})],
    spacing:{before:0,after:140}})]
  if(data.subtitle)children.push(new Paragraph({keepNext:true,
    children:[run(data.subtitle,{size:21,color:p.note,font:headingFont})],spacing:{after:210}}))
  for(const part of data.sections){
    if(part.heading)children.push(new Paragraph({
      heading:part.level===2?HeadingLevel.HEADING_2:HeadingLevel.HEADING_1,
      keepNext:true,pageBreakBefore:part.page_break===true,spacing:{before:235,after:112},
      children:[run(part.heading,{bold:true,color:part.level===2?p.ink:p.accent,size:part.level===2?26:30,font:headingFont})]
    }))
    for(const value of part.paragraphs||[]){
      for(const text of value.split(/\r?\n/))children.push(new Paragraph({
        children:[run(text)],widowControl:true,spacing:{after:114,line:354}
      }))
    }
    for(const item of part.bullets||[])children.push(new Paragraph({
      bullet:{level:0},children:[run(item)],widowControl:true,spacing:{after:84,line:326}
    }))
    if(part.table)children.push(table(part.table,p))
  }
  const footer = new Footer({children:[new Paragraph({alignment:AlignmentType.RIGHT,
    children:[new TextRun({children:[PageNumber.CURRENT],size:18,font:headingFont,color:p.note})]})]})
  const doc = new Document({
    creator:'君如协同',title:data.title,
    styles:{default:{document:{run:{font:bodyFont,size:24,color:'202D38'}}}},
    sections:[{properties:{page:{
      size:{width:11906,height:16838},
      margin:{top:1190,right:1200,bottom:1240,left:1200,header:650,footer:630}
    }},footers:{default:footer},children}]
  })
  return Packer.toBuffer(doc)
}
module.exports={word}
