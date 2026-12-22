// Data and geometry are synthetic. This function also runs inside Chromium.
function drawSamples(){
 function picture(widths,heights,regions){
  const c=document.createElement('canvas'),g=c.getContext('2d')
  const starts=a=>a.map((_,i)=>a.slice(0,i).reduce((s,v)=>s+v,0))
  const x=starts(widths),y=starts(heights)
  c.width=1+widths.reduce((s,v)=>s+v); c.height=1+heights.reduce((s,v)=>s+v)
  g.fillStyle='#fff';g.fillRect(0,0,c.width,c.height)
  g.textAlign='center';g.textBaseline='middle'
  for(const [col,row,n,m,text,bg='#FFFFFF',color='#163243',size=16] of regions){
   const l=x[col],t=y[row],w=widths.slice(col,col+n).reduce((s,v)=>s+v),h=heights.slice(row,row+m).reduce((s,v)=>s+v)
   g.fillStyle=bg;g.fillRect(l,t,w,h);g.strokeStyle='#464C50';g.strokeRect(l+.5,t+.5,w,h)
   g.font=(size>16?'bold ':'')+size+'px "Microsoft YaHei",sans-serif'
   g.fillStyle=color;g.fillText(text,l+w/2,t+h/2)
  }
  return c.toDataURL('image/png').split(',')[1]
 }
 const head='#DDEBF7',sub='#EDF4FC',tot='#E2EFDA'
 const cells=[
  [0,0,7,1,'到货验收单','#173B60','#FFFFFF',22],
  [0,1,1,2,'物料编码',head],[1,1,1,2,'物料名称',head],
  [2,1,3,1,'采购',head],[5,1,2,1,'验收',head],
  ...['订购数','单价（元）','金额（元）','实收数','到货率'].map((s,j)=>[j+2,2,1,1,s,sub]),
  ...[['0017','直管','8','12.50','','6',''],['0042','弯头','6','18.25','','6',''],['0100','密封圈','0','2.50','','0','']]
      .flatMap((row,i)=>row.map((v,j)=>[j,i+3,1,1,v])),
  [0,6,2,1,'合计',tot],...[2,3,4,5,6].map(j=>[j,6,1,1,'',tot]),
  [0,7,2,1,'收货人签字'],[2,7,5,1,'']
 ]
 const card=[[0,0,1,1,'库区'],[1,0,1,1,'库位'],[0,1,1,2,'甲区'],[1,1,1,1,'A-01'],
             [1,2,1,1,'A-02'],[0,3,1,1,'乙区'],[1,3,1,1,'B-02']]
 const movement=[['物料编码','仓库','结存'],['0017','一号仓','21'],['0042','二号仓','16']]
 return [picture([128,156,108,136,148,104,116],[56,40,38,39,39,39,42,58],cells),
         picture([134,230],[47,52,52,52],card),
         picture([136,220,102],[40,38,38],movement.flatMap((row,i)=>row.map((v,j)=>[j,i,1,1,v])))]
}
module.exports=drawSamples
