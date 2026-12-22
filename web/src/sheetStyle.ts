// Read only geometric hints from a rectangular, coloured table. Text, dates and
// business meaning belong to the vision model and the authorized data tools.
export type SheetStyle={
 header_fill:string
 title_fill?:string
 total_fill?:string
 total_label_only?:boolean
 grid:'labels'|'full'|'light'
 widths:number[]
 heights?:number[]
}

type RGB=[number,number,number]
const contrast=([r,g,b]:RGB)=>Math.max(r,g,b)-Math.min(r,g,b)
const distance=(a:RGB,b:RGB)=>Math.max(...a.map((v,i)=>Math.abs(v-b[i])))
function hex(rgb:RGB){
 // Undo small colour shifts introduced by screenshot and JPEG compression.
 const palette:RGB[]=[[255,255,0],[252,228,214],[255,242,204],[226,239,218],[221,235,247]]
 const color=palette.find(c=>distance(c,rgb)<=(c[2]===0?14:9))??rgb
 return '#'+color.map(n=>n.toString(16).padStart(2,'0')).join('').toUpperCase()
}

function peaks(start:number,end:number,score:(n:number)=>number){
 const lines:{pos:number;weight:number}[]=[]
 for(let i=start;i<end;i++){
  const weight=score(i)
  if(weight<=0)continue
  const prev=lines.at(-1)
  if(!prev||i-prev.pos>3)lines.push({pos:i,weight})
  else if(weight>prev.weight)Object.assign(prev,{pos:i,weight})
 }
 return lines
}

export function sheetStyle({data,width:w,height:h}:ImageData):SheetStyle|undefined{
 if(w<120||h<30)return
 const light=(x:number,y:number)=>data[(y*w+x)*4+1]
 function band(y:number,start=0,end=w){
  const bins=new Map<number,number[]>()
  let common=[0,0,0,0]
  for(let x=start;x<end;x++){
   const p=(y*w+x)*4,r=data[p],g=data[p+1],b=data[p+2]
   const key=(r>>5)*64+(g>>5)*8+(b>>5)
   let bin=bins.get(key)
   if(!bin){bin=[0,0,0,0];bins.set(key,bin)}
   bin[0]++;bin[1]+=r;bin[2]+=g;bin[3]+=b
   if(bin[0]>common[0])common=bin
  }
  const color=common.slice(1).map(c=>Math.round(c/common[0])) as RGB
  return {color,share:common[0]/(end-start)}
 }
 const top=Array.from({length:Math.ceil(h*.45)},(_,y)=>band(y))
 const strength=({color,share}:typeof top[number])=>share<.45?0:contrast(color)*Math.sqrt(share)
 const row=top.reduce((best,item,i)=>strength(item)>strength(top[best])?i:best,0)
 if(strength(top[row])<18)return
 const base=top[row].color
 let a=row,b=row
 while(a>0&&distance(top[a-1].color,base)<58)a--
 while(b+1<top.length&&distance(top[b+1].color,base)<58)b++
 const step=b-a+1
 if(step<3||b+2*step>=h)return
 const bottom=h-step
 // A cell edge must run through much of the body. Isolated text strokes
 // and coloured banners without a table are discarded.
 function edge(n:number,start:number,end:number,vertical:boolean){
  let count=0,sum=0
  for(let i=start;i<end;i++){
   const at=(d:number)=>vertical?light(n+d,i):light(i,n+d)
   const diff=(at(-3)+at(3))/2-at(0)
   if(diff>=5){count++;sum+=diff}
  }
  return count>(end-start)*(vertical ? .65 : .5)?sum/(end-start):0
 }
 const lines=peaks(5,w-5,x=>edge(x,b+2,bottom-1,true))
 if(lines.length<2||lines.length>=40)return
 const borders=[0,...lines.map(l=>l.pos),w]
 const widths=borders.slice(1).map((x,i)=>x-borders[i])
 if(Math.min(...widths)<w*.012)return
 const dark=lines.filter(l=>l.weight>=32).length
 const style:SheetStyle={header_fill:hex(base),widths,grid:dark>lines.length/2?'full':dark?'labels':'light'}
 const title=a>=4&&band(Math.floor(a/2))
 if(title&&title.share>.4&&contrast(title.color)>12)style.title_fill=hex(title.color)
 const y=h-1-Math.floor(step/2)
 const label=band(y,borders[1],borders[2])
 const values=band(y,borders[2],w)
 if(label.share>.35&&contrast(label.color)>12){
  style.total_fill=hex(label.color)
  style.total_label_only=distance(label.color,values.color)>18
 }
 const ys=peaks(b+1,h-3,y=>edge(y,borders[1],w-2,false)).map(line=>line.pos)
 if(ys.length>=2&&ys.length<=100){
  if(ys[0]-b>step*.55)ys.unshift(b+1)
  const heights=ys.map((y,i)=>(ys[i+1]??h)-y)
  if(heights.every(n=>n>=step*.5))style.heights=heights
 }
 return style
}
