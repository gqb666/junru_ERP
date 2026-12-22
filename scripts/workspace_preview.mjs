// Bundle in memory. Neither API cookies nor the installed workspace's database are inputs.
import fs from 'node:fs'
import {createRequire} from 'node:module'
const require=createRequire(new URL('../web/package.json',import.meta.url))
const {build}=require('esbuild')
const data=JSON.parse(fs.readFileSync(0,'utf8'))
const file=process.argv[2]
const blob=(name,type)=>'data:'+type+';base64,'+fs.readFileSync('web/public/'+name).toString('base64')
const bundle=await build({
 entryPoints:['web/src/main.tsx'],write:false,bundle:true,platform:'browser',format:'iife',jsx:'automatic',
 outdir:'preview',define:{'process.env.NODE_ENV':'"production"'},minify:true,target:'es2022',legalComments:'inline',
 plugins:[{name:'sample-only',setup(b){
  b.onLoad({filter:/[\\/]src[\\/]main\.tsx$/},({path})=>{
   const code=fs.readFileSync(path,'utf8').replace("...d.assistant_rights,'personal'","...d.assistant_rights")
   return {contents:code,loader:'tsx'}
  })
 }}]
})
const read=ext=>bundle.outputFiles.find(f=>f.path.endsWith(ext)).text
const js=read('.js').replaceAll('/junru-logo.png',blob('junru-logo.png','image/png')).replaceAll('/plant.svg',blob('plant.svg','image/svg+xml'))
const css=read('.css')
function demo(views){
 const root=document.querySelector('#as')
 let actor='U0'
 try{actor=sessionStorage.getItem('jr-demo-actor')||actor}catch{}
 if(!Object.hasOwn(views,actor))actor='U0'
 for(const [id,view] of Object.entries(views)){
  const a=view['2027-09']
  root.add(new Option(a.roles[a.identity.role],id,false,id===actor))
 }
 root.onchange=()=>{
  try{sessionStorage.setItem('jr-demo-actor',root.value)}catch{}
  location.reload()
 }
 if(!location.hash)history.replaceState(null,'','#approval')
 const states=views[actor],sample=states['2027-09']
 const response=(obj,status=200)=>Promise.resolve(new Response(JSON.stringify(obj),{status,headers:{'content-type':'application/json'}}))
 window.fetch=(input,options={})=>{
   const url=new URL(String(input),'https://demo.invalid/')
   if(url.pathname==='/api/state'){
     const filters=['team','owner','channel'].some(field=>url.searchParams.get(field))
     const month=url.searchParams.get('month')||'2027-09'
     if(!states[month]||filters)return response({error:'离线预览提供 2027 年 8 至 10 月的未筛选样例。'},422)
     return response(states[month])
   }
   if(url.pathname==='/api/revision')return response({identity:actor,revision:sample.revision})
   return response({error:'离线预览仅供体验，不会保存、导出或访问外部服务。'},422)
 }
 window.open=()=>null
}
const markup='<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'+
 '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; img-src data: blob:; style-src \'unsafe-inline\'; script-src \'unsafe-inline\'; connect-src \'none\'; form-action \'none\'; base-uri \'none\'">'+
 '<title>君如协同 · 离线预览</title><style>'+css+
 '#demo{height:36px;display:flex;justify-content:center;align-items:center;gap:12px;padding:0 8px;font-size:12px;background:var(--teal-lit);color:var(--teal-dark)}#demo select{border:1px solid var(--accent-line);border-radius:6px;background:var(--panel);height:26px}#root{height:calc(100% - 36px)}.status-dot,.profile,.tools .jr-export{display:none}</style></head>'+
 '<body><header id="demo"><b>离线预览</b><span>模拟数据 · 操作不保存</span><select id="as" aria-label="演示角色"></select></header><div id="root"></div><script>'+
 ('('+demo.toString()+')('+JSON.stringify(data)+');\n'+js).replace(/<\/script/gi,'<\\/script')+'</script></body></html>'
fs.writeFileSync(file,markup)
