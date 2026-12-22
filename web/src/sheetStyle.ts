// Read only geometric hints from a rectangular table. Text, dates and
// business meaning belong to the vision model and the authorized data tools.
export type SheetStyle={
 header_fill:string
 title_fill?:string
 total_fill?:string
 total_label_only?:boolean
 grid:'labels'|'full'|'light'
 widths:number[]
 heights?:number[]
 header_row?:number
 row_heights?:number[]
 spans?:string[]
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

const letter=(i:number)=>i<26?String.fromCharCode(65+i):'A'+String.fromCharCode(65+i-26)
function edges(positions:number[]){
 return positions.slice(1).map((v,i)=>v-positions[i])
}

// A genuine grid has contiguous strokes in both directions. The first line
// may be a full-width title, so find the cells before looking at their colour.
function geometry(w:number,h:number,light:(x:number,y:number)=>number,ink:(x:number,y:number)=>boolean){
 function stroke(axis:'x'|'y',at:number,start:number,end:number,local=false){
  let count=0,sum=0,longest=0,run=0
  for(let p=start;p<end;p++){
   const tone=(d:number)=>axis==='x'?light(at+d,p):light(p,at+d)
   const contrast=(tone(-3)+tone(3))/2-tone(0)
   if(contrast>=5){
    count++;sum+=contrast;run++
    longest=Math.max(run,longest)
   }else run=0
  }
  const length=end-start
  return length>0&&count>=length*(local ? .70 : .42)&&longest>=Math.min(12,length*.3)?sum/length:0
 }
 const vertical=peaks(4,w-4,x=>stroke('x',x,0,h))
 const horizontal=peaks(4,h-4,y=>stroke('y',y,0,w))
 if(!vertical.length||vertical.length>41||!horizontal.length)return
 function cuts(axis:'x'|'y',marks:typeof vertical,other:typeof vertical,extent:number){
  const positions=marks.map(v=>v.pos)
  // A vertically merged date or full-width heading has no internal rules.
  // Crop an outside strip only when it actually looks like whitespace.
  function blank(a:number,b:number){
   if(marks.length<3||b-a<5||other.some(e=>stroke(axis,e.pos,a,b)>0))return false
   const span=axis==='x'?w:h
   let marked=0
   for(let i=a;i<b;i++)for(let j=0;j<span;j++){
    if(axis==='x'?ink(j,i):ink(i,j))marked++
   }
   return marked<(b-a)*span*.005
  }
  if(!blank(0,positions[0]-2))positions.unshift(0)
  if(!blank(positions.at(-1)!+2,extent))positions.push(extent)
  return positions
 }
 const xs=cuts('y',vertical,horizontal,w),ys=cuts('x',horizontal,vertical,h)
 const cols=xs.length-1,rows=ys.length-1
 if(cols<2||cols>40||rows<2||Math.min(...edges(xs))<5||Math.min(...edges(ys))<4)return
 // Shadows along navigation panels create parallel rules a few pixels apart.
 // Count crossings over actual cell interiors rather than the shadows.
 const usable=edges(xs).filter(n=>n>=(xs.at(-1)!-xs[0])*.012)
 if(usable.length<cols*.8)return
 const labels=(x:number,end:number,y:number,next:number)=>{
  let dark=0
  for(let a=x+2;a<end-2;a++)for(let b=y+2;b<next-2;b++)if(light(a,b)<155)dark++
  return dark>Math.max(4,(end-x)*(next-y)*.025)
 }
 const boxes:{x:number;y:number;right:number;bottom:number}[]=[]
 let prior=new Map<number,typeof boxes[number]>()
 let seams=0
 for(let j=0;j<rows;j++){
  const current=new Map<number,typeof boxes[number]>()
  let left=0
  for(let i=1;i<=cols;i++){
   if(i<cols&&!stroke('x',xs[i],ys[j]+1,ys[j+1]-1,true))continue
   if(i<cols)seams++
   const prev=prior.get(left)
   const divided=prev&&prev.right===i-1&&(
    [-1,0,1].some(d=>stroke('y',ys[j]+d,xs[left]+1,xs[i]-1))||
    prev.y===j-1&&labels(xs[left],xs[i],ys[j-1],ys[j])&&labels(xs[left],xs[i],ys[j],ys[j+1]))
   if(prev&&prev.right===i-1&&!divided){
    prev.bottom=j
    current.set(left,prev)
   }else{
    const box={x:left,y:j,right:i-1,bottom:j}
    boxes.push(box)
    current.set(left,box)
   }
   left=i
  }
  prior=current
 }
 const crossings=ys.slice(1,-1).filter(y=>xs.slice(1,-1).some(x=>
  stroke('x',x,Math.max(0,y-6),Math.min(h,y+7))&&stroke('y',y,Math.max(0,x-6),Math.min(w,x+7))))
 if(seams<rows*(cols-1)*.45||crossings.length<(rows-1)*.45)return
 const spans=boxes.filter(b=>b.right!==b.x||b.bottom!==b.y)
  .map(b=>letter(b.x)+(b.y+1)+':'+letter(b.right)+(b.bottom+1))
 const title=boxes[0].right===cols-1&&boxes[0].bottom===0&&rows>2
 const weights=vertical.map(v=>v.weight)
 const dark=weights.filter(v=>v>30).length
 const grid:SheetStyle['grid']=dark>weights.length/2?'full':dark?'labels':'light'
 return {xs,ys,grid,title,spans}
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
 const shape=geometry(w,h,light,(x,y)=>{
  const p=(y*w+x)*4
  return Math.min(data[p],data[p+1],data[p+2])<235
 })
 if(shape){
  const {xs,ys,grid,title,spans}=shape
  const widths=edges(xs)
  const row_heights=edges(ys)
  const header_row=title?2:1
  const sample=(i:number,start=xs[0],end=xs.at(-1)!)=>{
   const y=ys[i],height=ys[i+1]-y
   // Sample the interior, away from borders and centred lettering.
   const bands=[.32,.4,.5,.6,.68].map(p=>band(y+Math.floor(height*p),start,end))
   const color=[0,1,2].map(i=>bands.map(b=>b.color[i]).sort((a,b)=>a-b)[2]) as RGB
   return {color,share:Math.max(...bands.map(b=>b.share))}
  }
  const header=sample(header_row-1)
  const style:SheetStyle={widths,row_heights,header_row,header_fill:hex(header.color),grid}
  if(spans.length&&spans.length<=2000)style.spans=spans
  if(row_heights.length>header_row)style.heights=row_heights.slice(header_row)
  if(title)style.title_fill=hex(sample(0).color)
  const last=row_heights.length-1
  const label=sample(last,xs[1]+1,xs[2]-1),rest=sample(last)
  if(contrast(label.color)>12&&label.share>.3){
   style.total_fill=hex(label.color)
   style.total_label_only=distance(label.color,rest.color)>18
  }
  return style
 }
 // Some screenshots have very faint or absent horizontal rules. A clear
 // coloured header plus repeated vertical boundaries can still give widths.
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
