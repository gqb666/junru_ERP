import {useEffect,useState} from 'react'
import {ArrowLeft,BookOpen,ChevronRight,MessageSquarePlus} from 'lucide-react'
import {useApp,api,asMsg,isMatch} from './domain'
import {Btn,Empty,Find,PageTitle,Select,Spin,Table,FormError,Notice,StateTag} from './ui'
import {WorkDialog} from './Operations'
import {hasProgram,NativeTask} from './NativeTask'
import {WorkbookCheck} from './WorkDesk'

type Mode='guide'|'mapped'|'dependency'
const modes:Record<Mode|'program',string>={program:'可直接运行',guide:'文字方法',mapped:'已对接部分工具',dependency:'需外部环境'}
type Guide={id:string;title:string;summary:string;category:string;guide?:string;mode:Mode;tools:string[]}
const kind=(item:Guide)=>hasProgram(item.tools)?'program':item.mode
export function Playbooks({back}:{back:()=>void}){
 const {data,can,go,submit,notice}=useApp()
 const [items,set]=useState<Guide[]>(),[q,search]=useState(''),[filter,group]=useState(''),[mode,select]=useState('')
 const [selected,open]=useState<Guide>(),[err,fail]=useState(''),[busy,wait]=useState(false)
 const tools=new Map(data.skill_tools.map(t=>[t.id,t.title]))
 const available=(items||[]).filter(x=>(!filter||x.category===filter)&&(!mode||mode===kind(x))&&isMatch(q,x.title,x.id,x.summary)).sort((a,b)=>Number(hasProgram(b.tools))-Number(hasProgram(a.tools)))
 useEffect(()=>{let stale=false;api<{items:Guide[]}>('work/playbooks').then(d=>{if(!stale)set(d.items)}).catch(e=>fail(asMsg(e)));return()=>{stale=true}},[])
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
  <PageTitle title="Accio Work 技能" sub={items?items.length+' 项':''}><Btn onClick={back}><ArrowLeft size={15}/>返回技能库</Btn></PageTitle>
  {!selected&&<FormError value={err}/>}
  {items?<section className="card">
   <div className="table-tools jr-skill-tools">
    <Find value={q} on={search} placeholder="搜索名称、用途或技能 ID"/>
    <div className="actions">
     <Select aria-label="技能分类" items={[...new Set(items.map(x=>x.category))]} value={filter} on={group} placeholder="全部分类"/>
     <Select aria-label="接入情况" items={Object.entries(modes).map(([k,label])=>[k,label+' · '+n(k)])} value={mode} on={select} placeholder="全部状态"/>
    </div>
   </div>
   <Table rows={available} rowKey={r=>r.id} id="guide-list" limit={30} onRow={r=>void peek(r)} empty={<Empty title={items.length?'没有匹配的技能':'当前环境还没有扩展技能'}/>} columns={[
     {title:'技能',render:r=><div className="jr-guide-title"><strong>{r.title}</strong><small>{r.id}</small></div>},
     {title:'分类',render:r=>r.category},
     {title:'可用范围',render:r=><StateTag tone={r.mode==='mapped'?'green':r.mode==='guide'?'blue':'gray'}>{modes[kind(r)]}</StateTag>},
     {title:'用途',render:r=><div className="jr-guide-summary">{r.summary}</div>},
     {title:'操作',render:r=><Btn variant="link" className="sm" onClick={e=>{e.stopPropagation();void peek(r)}}>{hasProgram(r.tools)?'运行':'查看'}<ChevronRight size={13}/></Btn>}
   ]}/>
  </section>:!err&&<Spin/>}
  {selected&&<WorkDialog title={selected.title} close={()=>{open(undefined);fail('')}}>
   {selected.tools.includes('accio_workbook_check')?<WorkbookCheck/>:hasProgram(selected.tools)?<NativeTask tools={selected.tools}/>:<>
    <p className="jr-footnote">{selected.id} · {modes[selected.mode]}</p>
    {selected.mode!=='guide'&&<Notice>{selected.mode==='mapped'?'已对接的工具按你的表权限提供数据。其他平台操作仍需原有授权。':'可参考操作方法。外部应用、账号或专用脚本未接入，当前不会自动执行。'}</Notice>}
    {selected.tools.length>0&&<div className="skill-tool-tags">{selected.tools.map(k=><span key={k}>{tools.get(k)||k}</span>)}</div>}
   </>}
   <details className="jr-instructions" open={!hasProgram(selected.tools)}>
    <summary>查看使用说明</summary>
    <pre className="jr-content jr-guide-preview">{selected.guide}</pre>
   </details>
   <FormError value={err}/>
   <div className="jr-form-buttons">
    {can('skill_create')&&<Btn busy={busy} onClick={()=>void draft(selected)}><BookOpen size={15}/>转为企业技能草稿</Btn>}
    {can('chat')&&<Btn variant={hasProgram(selected.tools)?'plain':'primary'} onClick={()=>go('chat','guide:'+selected.id)}><MessageSquarePlus size={15}/>{selected.mode==='dependency'?'参考方法提问':'在聊天中使用'}</Btn>}
   </div>
  </WorkDialog>}
 </div>
}