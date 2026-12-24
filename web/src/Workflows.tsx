import {useEffect,useRef,useState} from 'react'
import {ArrowUpRight,CalendarClock,ChevronRight,Clock3,FolderClosed,Pause,Play,Plus,Trash2,X} from 'lucide-react'
import {api,asMsg,fresh,useApp,when} from './domain'
import {Btn,Empty,Field,FormError,IconBtn,Input,Notice,Spin} from './ui'
import {folderPath,type useFolders} from './Folders'
import {WorkDialog} from './Operations'
import './workflows.css'

type Directory=ReturnType<typeof useFolders>
type Channel='chat'|'agent1688'
type Inquiry={owner:string;stores:string[];destination:'draft'|'register'}
type Options={owners:{id:string;name:string;team:string}[];stores:string[];draft:boolean}
const receiptNames={
 auto:'自动',query:'实际查询',compute:'运行计算',file:'生成文件','file/xlsx':'Excel 工作簿',
 'file/png':'PNG 图片','file/html':'HTML 报告',
}
type ReceiptKind=keyof typeof receiptNames
type Spec={name:string;kind:'agent'|'inquiry';cadence:'manual'|'daily'|'weekly';weekday:number;time:string;
 folder:string;profile?:string;channel?:Channel;steps?:string[];receipts?:ReceiptKind[];inquiry?:Inquiry}
type Receipt={thread?:string;summary?:string;drafts?:string[];gaps?:string[];counts?:Record<string,number>}
type Job={id:string;status:string;label:string;progress:number;date:string;updated:string;scheduled:boolean;result:Receipt}
type Flow={id:string;version:number;enabled:boolean;stale:boolean;spec:Spec;runs:Job[];due:string}
type List={items:Flow[];previous:string;inquiry:Options|null}
type Props={folders:Directory;search:string;revision:number;creating:boolean;close:()=>void;
 open:(target:{channel:Channel;thread:string;folder:string;profile:string})=>void}
const days='一二三四五六日'.split('')
const schedule=(x:Spec)=>x.cadence==='manual'?'手动运行':(x.cadence==='daily'?'每天 ':'每周'+days[x.weekday]+' ')+x.time
const running=(r?:Job)=>!!r&&['queued','running'].includes(r.status)

function Editor({flow,options,folders,close,done}:{flow?:Flow;options:Options|null;folders:Directory;close:()=>void;done:(id:string)=>void}){
 const {data:d,can,guard}=useApp()
 const form=useRef<HTMLFormElement>(null)
 const spec=flow?.spec
 const [name,rename]=useState(spec?.name||'')
 const [kind,mode]=useState(spec?.kind||'agent')
 const [cadence,frequency]=useState(spec?.cadence||'manual')
 const [weekday,selectDay]=useState(spec?.weekday||0),[time,setTime]=useState(spec?.time||'09:00')
 const [choice,pick]=useState(spec?.profile||spec?.channel||(can('chat')?'chat':'agent1688'))
 const [folder,choose]=useState(spec?.folder??folders.directory)
 const [steps,edit]=useState(spec?.steps||[''])
 const [requirements,requireStep]=useState<ReceiptKind[]>(spec?.receipts||[])
 const [stores,include]=useState(spec?.inquiry?.stores||[])
 const [owner,assign]=useState(spec?.inquiry?.owner||'')
 const [target,setTarget]=useState<Inquiry['destination']>(spec?.inquiry?.destination||'draft')
 const [busy,wait]=useState(false),[error,fail]=useState(''),[changed,dirty]=useState(false)
 const agents=d.personal.filter(a=>a.kind==='agent')
 const chosen=agents.find(a=>a.id===choice)
 const sync=kind==='inquiry',direct=sync&&target==='register'
 const enabled=!!name.trim()&&(sync?
  !!options&&!!owner&&options.owners.some(o=>o.id===owner)&&stores.length>0&&stores.every(k=>options.stores.includes(k))&&(direct||options.draft):
  steps.every(s=>s.trim())&&!!folders.tree.folders.find(f=>(f.parent?f.id:'')===folder)&&!!(chosen||choice==='chat'||choice==='agent1688'))
 function leave(){
  if(busy)return
  guard(close,form.current)
 }
 async function save(e:React.FormEvent){
  e.preventDefault()
  if(!enabled||busy)return
  const spec:Spec={name:name.trim(),kind,cadence,weekday,time:time||'09:00',folder:sync?'':folder}
  if(sync)spec.inquiry={owner,stores,destination:target}
  else{
   Object.assign(spec,{steps,channel:chosen?.channel||choice,profile:chosen?.id||''})
   if(requirements.some(r=>r&&r!=='auto'))spec.receipts=steps.map((_,i)=>requirements[i]||'auto')
  }
  wait(true);fail('')
  try{
   const r=await api('workflows',{action:'save',id:flow?.id,version:flow?.version,spec})
   done(r.id)
  }catch(e){fail(asMsg(e))}finally{wait(false)}
 }
 return <WorkDialog title={flow?'编辑工作流':'新建工作流'} close={leave}>
  <form ref={form} data-unsaved={changed} onSubmit={save} className="dir-form wf-form" onChange={()=>dirty(true)}>
   <Field label="任务名称"><Input autoFocus value={name} on={rename} maxLength={80} placeholder="例如　每天核对昨日询盘"/></Field>
   <div className="wf-options">
    <Field label="任务类型"><select className="control" value={kind} onChange={e=>mode(e.target.value as Spec['kind'])}>
     <option value="agent">智能体按步骤执行</option>
     {(options||sync)&&<option value="inquiry">1688 询盘采集</option>}
    </select></Field>
    <Field label="运行频率"><select className="control" value={cadence} onChange={e=>frequency(e.target.value as Spec['cadence'])}>
     <option value="manual">仅手动运行</option><option value="daily">每天</option><option value="weekly">每周</option>
    </select></Field>
   </div>
   {cadence!=='manual'&&<div className="wf-options">
    {cadence==='weekly'&&<Field label="运行日"><select className="control" value={weekday} onChange={e=>selectDay(Number(e.target.value))}>
     {days.map((s,i)=><option key={s} value={i}>星期{s}</option>)}</select></Field>}
    <Field label="运行时间（北京时间）"><Input required type="time" value={time} on={setTime}/></Field>
   </div>}
   {sync?<>{options?<><div className="wf-stores"><strong>选择店铺</strong>
    {options.stores.map(store=><label key={store}><input type="checkbox" checked={stores.includes(store)}
     onChange={e=>include(e.target.checked?[...stores,store]:stores.filter(x=>x!==store))}/>{store}</label>)}
    {!options.stores.length&&<small>暂无已授权店铺</small>}
    {stores.some(k=>!options.stores.includes(k))&&<Btn className="sm" onClick={()=>include(stores.filter(k=>options.stores.includes(k)))}>移除不可用店铺</Btn>}
   </div>
   <div className="wf-options">
    <Field label="跟进人员"><select className="control" value={owner} onChange={e=>assign(e.target.value)}>
     <option value="">请选择</option>{options.owners.map(m=><option key={m.id} value={m.id}>{m.name} · {m.team}</option>)}
    </select></Field>
    <Field label="保存方式"><select className="control" value={target} onChange={e=>setTarget(e.target.value as Inquiry['destination'])}>
     <option value="draft" disabled={!options.draft}>先存录入草稿</option><option value="register">直接登记到询盘表</option>
    </select></Field>
   </div>
   <Notice kind={direct?'warn':'info'}>{cadence==='manual'?'按所选日期':'定时采集前一天'}汇总对话与 CRM 中的买家。按店铺、日期和账号去重。
    {direct?'运行时直接分配给所选人员，冲突项转待核。':'核对草稿后再登记。'}</Notice>
   </>:<Notice kind="warn">询盘权限已变更，请先联系管理员。</Notice>}</>:<>
    <div className="wf-options">
     <Field label="执行智能体"><select className="control" value={choice} onChange={e=>pick(e.target.value)}>
      {can('chat')&&<option value="chat">业务聊天</option>}{can('shop_chat')&&<option value="agent1688">1688 智能体</option>}
      {agents.map(p=><option key={p.id} value={p.id}>{p.name}</option>)}
     </select></Field>
     <Field label="成果工作区"><select className="control" value={folder} onChange={e=>choose(e.target.value)}>
      {folders.tree.folders.map(f=><option value={f.parent?f.id:''} key={f.id}>{folderPath(folders.tree,f.id)}</option>)}
     </select></Field>
    </div>
    <div className="wf-steps">{steps.map((step,i)=><div key={i}>
     <Field label={'步骤 '+(i+1)}><textarea className="control" rows={2} maxLength={12000} value={step}
      onChange={e=>edit(steps.map((s,j)=>i===j?e.target.value:s))}
      placeholder={i?'继续描述接下来要做的事':'例如　按 {业务日期} 核对三家店的询盘情况。'}/></Field>
     {steps.length>1&&<IconBtn label={'移除步骤 '+(i+1)} onClick={()=>{dirty(true);edit(steps.filter((_,j)=>j!==i));requireStep(steps.map((_,j)=>requirements[j]||'auto').filter((_,j)=>j!==i))}}><X size={14}/></IconBtn>}
    </div>)}</div>
    <div className="wf-add-step"><Btn variant="link" className="sm" onClick={()=>{dirty(true);edit([...steps,''])}} disabled={steps.length>=60}><Plus size={14}/>增加步骤</Btn>
     <small>{'{业务日期}'} 默认是昨天，可用 {'{今天}'} 指定当天。</small>
    </div>
    <details className="wf-requirements">
     <summary>交付检查{requirements.some(r=>r&&r!=='auto')?' · 已设置':'（可选）'}</summary>
     <small>指定要求后，只有拿到相应结果才会继续下一步。文件需通过回读检查。</small>
     <div className="wf-options">{steps.map((_,i)=>
      <Field key={i} label={'第 '+(i+1)+' 步交付'}>
       <select className="control" value={requirements[i]||'auto'}
        onChange={e=>requireStep(steps.map((_,j)=>i===j?e.target.value as ReceiptKind:requirements[j]||'auto'))}>
        {Object.entries(receiptNames).map(([v,label])=><option key={v} value={v}>{label}</option>)}
       </select>
      </Field>)}</div>
    </details>
    <small>每次运行开启一段对话，按顺序查数、计算或生成文件。后台不会操作外部系统或修改业务表。</small>
   </>}
   <FormError value={error}/>
   <div className="jr-form-buttons"><Btn disabled={busy} onClick={leave}>取消</Btn>
    <Btn type="submit" variant="primary" busy={busy} disabled={!enabled}>{cadence==='manual'?'保存工作流':direct?'启用定时登记':'保存并启用'}</Btn></div>
  </form>
 </WorkDialog>
}

export function Workflows({folders,search,revision,creating,close,open}:Props){
 const {data:d,assistant,notice,can}=useApp()
 const [data,display]=useState<List>(),[editing,edit]=useState<Flow>(),[confirm,remove]=useState<Flow>()
 const [selected,show]=useState(''),[error,fail]=useState(''),[busy,wait]=useState(''),[rev,reset]=useState(0)
 const [dates,setDates]=useState<Record<string,string>>({})
 const refresh=()=>reset(n=>n+1)
 useEffect(()=>{
  const ac=new AbortController()
  let timer=0
  async function load(){
   try{
    const r=await api<List>('workflows',undefined,ac.signal)
    if(ac.signal.aborted)return
    display(r)
    if(r.items.some(f=>f.runs.some(running)))timer=window.setTimeout(load,2200)
   }catch(e){if(!ac.signal.aborted)fail(asMsg(e))}
  }
  void load()
  return()=>{ac.abort();clearTimeout(timer)}
 },[revision,rev,d.identity.id])
 function cancel(){close();edit(undefined)}
 async function action(row:Flow,op:string){
  if(busy)return
  wait(row.id);fail('')
  try{
   await api('workflows',{id:row.id,version:row.version,action:op,
    ...(op==='run'?{key:fresh(),date:dates[row.id]||data?.previous}:{})})
   if(op==='run'){show(row.id);notice('已加入执行队列')}
   remove(undefined)
  }catch(e){fail(asMsg(e))}
  finally{refresh();wait('')}
 }
 const rows=(data?.items||[]).filter(row=>row.spec.name.toLowerCase().includes(search))
 return <>
  <FormError value={error}/>
  {!data&&!error&&<div className="tasks-wait"><Spin/></div>}
  {rows.map(row=>{
   const spec=row.spec
   const expanded=row.id===selected
   const recent=row.runs[0]
   const active=row.runs.some(running)
   const target=spec.inquiry?(spec.inquiry.destination==='register'?'询盘表':'录入草稿'):
    (d.personal.find(a=>a.id===spec.profile)?.name||(spec.channel==='chat'?'业务聊天':'1688 智能体'))
   const state=row.stale?'需更新':active?'执行中':!row.enabled?'已暂停':recent?.label||'待运行'
   return <article key={row.id} className="task-row wf-row">
    <div className="task-summary">
     <button className="task-open" type="button" aria-expanded={expanded} onClick={()=>show(expanded?'':row.id)}>
      <ChevronRight size={15}/><span>{spec.name}</span></button>
     <div className="task-meta"><span><CalendarClock size={14}/>{schedule(spec)}</span>
      <span>{target} · {spec.inquiry?spec.inquiry.stores.length+' 家店':spec.steps?.length+' 步'}</span>
      {!spec.inquiry&&<span><FolderClosed size={13}/>{folderPath(folders.tree,spec.folder)}</span>}
      {row.enabled&&!row.stale&&row.due&&<span><Clock3 size={13}/>下次 {when(row.due)}</span>}</div>
    </div>
    <span className="task-status" data-tone={row.stale?'blocked':active?'running':!row.enabled?'paused':recent?.status}>{state}</span>
    <div className="task-actions">
     {!row.stale&&row.enabled&&!active&&<Btn variant="soft" className="sm" busy={busy===row.id}
      onClick={()=>spec.inquiry&&!expanded?show(row.id):void action(row,'run')}>
       <Play size={13}/>{spec.inquiry&&!expanded?'选择日期':'立即运行'}</Btn>}
     {!active&&<Btn variant="link" className="sm" onClick={()=>edit(row)}>编辑</Btn>}
     {(row.enabled||!row.stale)&&<Btn variant="ghost" className="sm" disabled={!!busy} onClick={()=>void action(row,row.enabled?'pause':'enable')}>
      {row.enabled?<><Pause size={14}/>暂停</>:'启用'}</Btn>}
     <IconBtn label="删除工作流" onClick={()=>remove(row)}><Trash2 size={15}/></IconBtn>
    </div>
    {expanded&&<section className="task-details wf-summary">
     {row.stale?<Notice kind="warn">账号、授权或配置有变动。请核对并重新保存。</Notice>:<>
      {spec.inquiry?<div className="wf-date"><span>{spec.inquiry.stores.join('、')} → {target}</span>
       {row.enabled&&!active&&<Field label="采集日期"><Input type="date" max={d.today} value={dates[row.id]||data?.previous||''}
        on={v=>setDates(prev=>({...prev,[row.id]:v}))}/></Field>}</div>:
       <ol>{spec.steps?.map((s,i)=><li key={i}>{s}{spec.receipts?.[i]&&spec.receipts[i]!=='auto'&&<small> · {receiptNames[spec.receipts[i]]}</small>}</li>)}</ol>}
      {!!row.runs.length&&<strong>最近运行</strong>}
      {row.runs.map(run=><div key={run.id} className="wf-history">
       <small>{when(run.updated)} · {run.scheduled?'定时':'手动'} · {run.label}</small>
       <span>{run.result.summary||(running(run)?'处理中':'')}
        {run.result.gaps?.length?'（'+run.result.gaps.join('、')+'）':''}
        {run.result.counts&&Object.entries(run.result.counts).map(([k,n])=><span key={k}>　{k} {n}</span>)}</span>
       {run.result.thread&&spec.channel&&<Btn variant="link" className="sm"
         onClick={()=>open({channel:spec.channel!,folder:spec.folder,profile:spec.profile||'',thread:run.result.thread!})}>
        查看对话<ArrowUpRight size={13}/></Btn>}
       {can('entry')&&run.result.drafts?.map((id,i)=><Btn key={id} variant="link" className="sm" onClick={()=>assistant('inquiry',id)}>
        查看草稿{(run.result.drafts?.length||0)>1?' '+(i+1):''}<ArrowUpRight size={13}/></Btn>)}
      </div>)}
     </>}
    </section>}
   </article>
  })}
  {data&&!rows.length&&<Empty title={search?'没有匹配的工作流':'暂无工作流'} help="把常用的任务写成步骤，手动执行或按时间运行。"/>}
  {data&&(creating||editing)&&<Editor flow={editing} folders={folders} options={data.inquiry} close={cancel} done={id=>{
    cancel();show(id);refresh();notice('工作流已保存')
  }}/>}
  {confirm&&<WorkDialog title="删除工作流" close={()=>remove(undefined)}>
   <p>删除「{confirm.spec.name}」后将停止后续运行。已生成的文件、对话和业务记录会保留。</p>
   <div className="jr-form-buttons"><Btn onClick={()=>remove(undefined)}>取消</Btn>
    <Btn variant="danger" busy={!!busy} onClick={()=>void action(confirm,'remove')}>确认删除</Btn></div>
  </WorkDialog>}
 </>
}
