import {useEffect,useState} from 'react'
import {ArrowLeft,BookOpen,ChevronRight,MessageSquarePlus,RefreshCw,CloudDownload} from 'lucide-react'
import {useApp,api,asMsg,isMatch,when} from './domain'
import {Btn,Empty,Find,PageTitle,Select,Spin,Table,FormError,Notice,StateTag} from './ui'
import {WorkDialog} from './Operations'
import {hasProgram,NativeTask} from './NativeTask'
import {WorkbookCheck} from './WorkDesk'

type Progress={phase:string;total?:number;completed?:number;changed?:number;checked?:string;message?:string}
type Catalog={items:Guide[];installed:number;cloud:number;overlap:number;can_sync:boolean;sources:Record<string,{version:string;origin:string;scripts:boolean}>;sync:Progress}
type Mode='guide'|'mapped'|'dependency'
const modes:Record<Mode|'program',string>={program:'可直接运行',guide:'文字方法',mapped:'已对接部分工具',dependency:'需外部环境'}
type Method={name:string;title:string;mode:'read'|'review';scoped:boolean}
function ProviderMethods({rows}:{rows:Method[]}){
 const [term,filter]=useState('')
 const visible=rows.filter(x=>isMatch(term,x.name,x.title))
 const groups=[['read','直接查询'],['review','需超级管理员确认']] as const
 return <details className="jr-instructions">
   <summary>关联的平台工具 · {rows.length} 项</summary>
   <div className="jr-guide-methods">
    {rows.length>8&&<Find value={term} on={filter} placeholder="搜索工具名称或用途"/>}
    {groups.map(([mode,title])=>{
      const methods=visible.filter(x=>x.mode===mode)
      return methods.length>0&&<section key={mode}>
       <h4>{title}<span>{methods.length}</span></h4>
       {methods.map(x=><div key={x.name} className="jr-method-row">
        <div>{x.title&&x.title!==x.name&&<p>{x.title}</p>}<code>{x.name}</code></div>
        {x.scoped&&<small>按店铺</small>}
       </div>)}
      </section>
    })}
    {!visible.length&&<Empty title="没有匹配的工具"/>}
   </div>
 </details>
}
type Guide={method_details?:Method[];id:string;title:string;summary:string;category:string;guide?:string;manual?:string;shortened?:boolean;provider_tools?:string[];mode:Mode;tools:string[]}
const kind=(item:Guide)=>hasProgram(item.tools)?'program':item.mode
export function Playbooks({back,copy}:{back:()=>void;copy?:(seed:{name:string;description:string;content:string})=>void}){
 const {data,can,go,submit,notice}=useApp()
 const [items,set]=useState<Guide[]>(),[q,search]=useState(''),[filter,group]=useState(''),[mode,select]=useState('')
 const [selected,open]=useState<Guide>(),[err,fail]=useState(''),[busy,wait]=useState(false)
 const [catalog,meta]=useState<Catalog>(),[origin,choose]=useState('')
 const [sync,check]=useState<Progress>(),[pending,working]=useState(false)
 function accept(d:Catalog){set(d.items);meta(d);check(d.sync)}
 useEffect(()=>{const request=new AbortController();let stale=false;api<Catalog>('work/playbooks',undefined,request.signal).then(d=>{if(!stale){accept(d);if(d.can_sync&&['fetching','downloading'].includes(d.sync?.phase))working(true)}}).catch(e=>{if(!stale)fail(asMsg(e))});return()=>{stale=true;request.abort()}},[])
 useEffect(()=>{
  if(!pending)return
  const request=new AbortController()
  let active=true,timer=0
  async function poll(){
   try{
    const r=await api<Progress>('work/skill-sync',undefined,request.signal)
    if(!active)return
    check(r)
    if(r.phase==='ready'){
      const d=await api<Catalog>('work/playbooks',undefined,request.signal)
      if(!active)return
      accept(d);working(false);notice('已同步 '+d.cloud+' 个官方技能，更新 '+(r.changed??0)+' 项')
    }else if(r.phase==='failed'){working(false);fail(r.message||'同步未完成，已保留原有技能。')}
    else timer=window.setTimeout(poll,1400)
   }catch(e){if(active){working(false);fail(asMsg(e))}}
  }
  timer=window.setTimeout(poll,700)
  return()=>{active=false;request.abort();window.clearTimeout(timer)}
 },[pending])
 async function syncNow(){
  if(pending||busy)return
  wait(true);fail('')
  try{check(await api<Progress>('work/skill-sync',{}));working(true)}
  catch(e){fail(asMsg(e))}finally{wait(false)}
 }
 const tools=new Map(data.skill_tools.map(t=>[t.id,t.title]))
 const available=(items||[]).filter(x=>(!origin||catalog?.sources[x.id]?.origin===origin||catalog?.sources[x.id]?.origin==='both')&&(!filter||x.category===filter)&&(!mode||mode===kind(x))&&isMatch(q,x.title,x.id,x.summary)).sort((a,b)=>Number(hasProgram(b.tools))-Number(hasProgram(a.tools)))

 async function peek(g:Guide){
  if(busy)return
  try{wait(true);fail('');open(await api<Guide>('work/playbooks/'+g.id))}
  catch(e){fail(asMsg(e))}finally{wait(false)}
 }
 async function draft(item:Guide){
  try{
   wait(true);fail('')
   await submit('skill_create',{name:item.title.replace(/[\\/]/g,' ').slice(0,50),description:item.summary.slice(0,230),content:item.guide,tools:item.tools})
   notice('已保存为企业技能草稿');open(undefined);back()
  }catch(e){fail(asMsg(e))}finally{wait(false)}
 }
 const n=(k:string)=>(items||[]).filter(x=>kind(x)===k).length
 return <div className="skill-library">
  <PageTitle title="扩展技能" sub={items?items.length+' 项':''}>{catalog?.can_sync&&<Btn disabled={busy} busy={pending} onClick={()=>void syncNow()}>{!pending&&<RefreshCw size={15}/>}
     {pending?sync?.total?'正在同步 '+sync.completed+' / '+sync.total:'读取目录…':'同步官方技能'}</Btn>}<Btn onClick={back}><ArrowLeft size={15}/>返回技能库</Btn></PageTitle>
  {!selected&&<FormError value={err}/>}
  {items?<section className="card">
   {catalog&&<div className="jr-origin-stats">
      <span><CloudDownload size={16}/>官方云端 {catalog.cloud} 项</span><span>已导入 {catalog.installed} 项</span>
      {catalog.overlap>0&&<span>同名合并 {catalog.overlap} 项</span>}
      {sync?.checked&&<time>上次同步 {when(sync.checked)}</time>}
    </div>}
   <div className="table-tools jr-skill-tools">
    <Find value={q} on={search} placeholder="搜索名称、用途或技能 ID"/>
    <div className="actions">
     <Select aria-label="技能来源" items={[[ 'official','官方云端'],['installed','已导入']]} value={origin} on={choose} placeholder="全部来源"/>
     <Select aria-label="技能分类" items={[...new Set(items.map(x=>x.category))]} value={filter} on={group} placeholder="全部分类"/>
     <Select aria-label="接入情况" items={Object.entries(modes).map(([k,label])=>[k,label+' · '+n(k)])} value={mode} on={select} placeholder="全部状态"/>
    </div>
   </div>
   <Table rows={available} rowKey={r=>r.id} id="guide-list" limit={30} onRow={r=>void peek(r)} empty={<Empty title={items.length?'没有匹配的技能':'当前环境还没有扩展技能'}/>} columns={[
     {title:'技能',render:r=><div className="jr-guide-title"><strong>{r.title}</strong><small>{catalog?.sources[r.id]?.origin==='builtin'?'系统内置':['both','official'].includes(catalog?.sources[r.id]?.origin||'')?'云端技能':'已导入'}</small></div>},
     {title:'分类',render:r=>r.category},
     {title:'可用范围',render:r=><StateTag tone={r.mode==='mapped'?'green':r.mode==='guide'?'blue':'gray'}>{modes[kind(r)]}</StateTag>},
     {title:'用途',render:r=><div className="jr-guide-summary">{r.summary}</div>},
     {title:'操作',render:r=><Btn variant="link" className="sm" onClick={e=>{e.stopPropagation();void peek(r)}}>{hasProgram(r.tools)?'运行':'查看'}<ChevronRight size={13}/></Btn>}
   ]}/>
  </section>:!err&&<Spin/>}
  {selected&&<WorkDialog title={selected.title} close={()=>{open(undefined);fail('')}}>
   {selected.id==='xlsx'&&selected.tools.includes('create_workbook')&&<div className="jr-method-summary">
    在聊天里直接说想做什么表，也可以上传样图或输入 /Excel。每张工作表都能单独排版。
    {copy&&can('personal')&&selected.manual&&<Btn variant="link" className="sm" onClick={()=>copy({
     name:'我的 Excel 工作簿',description:selected.summary,content:selected.manual!
    })}>复制为我的技能</Btn>}
   </div>}
   {selected.tools.includes('accio_workbook_check')?<WorkbookCheck/>:hasProgram(selected.tools)?<NativeTask tools={selected.tools}/>:<>
    <p className="jr-method-summary">{selected.summary}</p>
    {selected.mode==='dependency'&&<Notice>这项技能需要其他应用或账号。你可以先在聊天中准备资料、核对步骤。</Notice>}
    {selected.method_details?.some(m=>m.mode==='review')&&<Notice>{selected.id==='1688-ai-product-publish'?'保存草稿和正式上架要分别确认。':'涉及外部平台的操作，需由超级管理员逐次确认。'}</Notice>}
    {selected.tools.length>0&&<details className="jr-instructions"><summary>可用的业务工具 · {selected.tools.length} 项</summary>
     <div className="skill-tool-tags">{selected.tools.map(k=><span key={k}>{tools.get(k)||k}</span>)}</div>
    </details>}
   </>}
   {!!selected.method_details?.length&&<ProviderMethods rows={selected.method_details}/>}
   <details className="jr-instructions">
    <summary>{selected.shortened?'使用说明（节选）':'使用说明'}</summary>
    <code>{selected.id}</code>
    <pre className="jr-content jr-guide-preview">{selected.manual||selected.summary}</pre>
   </details>
   <FormError value={err}/>
   <div className="jr-form-buttons">
    {can('skill_create')&&<Btn busy={busy} onClick={()=>void draft(selected)}><BookOpen size={15}/>转为企业技能草稿</Btn>}
    {selected.id==='xlsx'&&can('shop_chat')&&selected.tools.includes('create_workbook')&&
     <Btn variant="primary" onClick={()=>go('agent1688','guide:xlsx')}><MessageSquarePlus size={15}/>在 1688 智能体中使用</Btn>}
    {can('shop_chat')&&selected.category==='1688'&&selected.id.startsWith('1688-')?
     <Btn variant="primary" onClick={()=>go('agent1688','guide:'+selected.id)}><MessageSquarePlus size={15}/>在 1688 智能体中使用</Btn>:
     can('chat')&&(selected.id!=='xlsx'||selected.tools.includes('create_workbook'))&&<Btn variant={hasProgram(selected.tools)?'plain':'primary'} onClick={()=>go('chat','guide:'+selected.id)}><MessageSquarePlus size={15}/>{selected.mode==='dependency'?'参考方法提问':'在聊天中使用'}</Btn>}
   </div>
  </WorkDialog>}
 </div>
}
