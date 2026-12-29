import {useEffect,useRef,useState} from 'react'
import {ArrowUpRight,BookOpen,CalendarClock,Check,ChevronRight,Clock3,FolderClosed,ListChecks,Pause,Play,Plus,RefreshCw,Trash2} from 'lucide-react'
import {api,asMsg,useApp,when} from './domain'
import {Btn,Empty,Field,Find,FormError,IconBtn,Spin} from './ui'
import {rememberFolder,folderPath,useFolders} from './Folders'
import {WorkDialog} from './Operations'
import {readReply,useConversation} from './useConversation'
import {WorkspaceTitle,useWorkspace} from './Workspace'
import './task-center.css'
import {StudioDialog} from './Studio'
import {Workflows} from './Workflows'

type Channel='chat'|'agent1688'
type Run={id:string;title:string;updated:string;created:string;channel:Channel;status:string;label:string;
 folder:string;thread:string;profile:string;version:number;progress:{recipe?:{actions:string[];versions:string[];outputs:string[]};stage?:string;calls?:number;requests?:number;plan?:{title:string;done:boolean}[]}}
type Memo={id:string;text:string;updated:string;version:number;channel:Channel;profile:string;folder:string;enabled:boolean;stale?:boolean}
type Directory=ReturnType<typeof useFolders>
type Section='runs'|'memory'|'workflows'
const labels={chat:'业务聊天',agent1688:'1688 智能体'}
type Approval={approval_id:string;tool_name:string;reason:string;arguments:Record<string,unknown>;diff?:{summary?:string;count?:number;counts?:Record<string,number>;changes?:Record<string,unknown>[]}}
const unfinished=['paused','approval','image','blocked','incomplete','advanced']

function EditMemory({item,folders,close,refresh}:{item?:Memo;folders:Directory;close:()=>void;refresh:()=>void}){
 const {can,data:d}=useApp()
 const [text,edit]=useState(item?.text||'')
 const [folder,locate]=useState(item?.folder||(!item?folders.directory:''))
 const [choice,pick]=useState(item?.profile||item?.channel||(can('chat')?'chat':'agent1688'))
 const [error,fail]=useState(''),[busy,wait]=useState(false)
 const profiles=d.personal.filter(p=>p.kind==='agent')
 async function save(e:React.FormEvent){
  e.preventDefault()
  if(busy||!text.trim())return
  wait(true);fail('')
  const selected=profiles.find(p=>p.id===choice)
  try{
   await api('memory',{action:'save',text,profile:selected?.id,channel:selected?.channel||choice,folder,id:item?.id,version:item?.version})
   refresh();close()
  }catch(e){fail(asMsg(e))}finally{wait(false)}
 }
 return <WorkDialog title={item?'编辑个人记忆':'新增个人记忆'} close={()=>{if(!busy)close()}}>
  <form onSubmit={save} className="dir-form">
   <Field label="智能体"><select className="control" value={choice} onChange={e=>pick(e.target.value)} disabled={!!item}>
    {can('chat')&&<option value="chat">业务聊天</option>}{can('shop_chat')&&<option value="agent1688">1688 智能体</option>}
    {profiles.map(p=><option key={p.id} value={p.id}>{p.name}</option>)}</select></Field>
   <Field label="工作区"><select className="control" value={folder} onChange={e=>locate(e.target.value)} disabled={!!item}>
    {folders.tree.folders.map(f=><option value={f.parent?f.id:''} key={f.id}>{folderPath(folders.tree,f.id)}</option>)}</select></Field>
   <Field label="希望智能体记住的内容"><textarea className="control" rows={5} maxLength={1000} value={text}
    onChange={e=>edit(e.target.value)} autoFocus placeholder="例如　每次做周报时先列异常项目，再列全部明细。"/></Field>
   <small>仅在所选工作区和智能体中供本人使用。不要填写密码、密钥或客户联系方式。</small>
   <FormError value={error}/><div className="jr-form-buttons"><Btn disabled={busy} onClick={close}>取消</Btn>
    <Btn variant="primary" type="submit" busy={busy} disabled={!text.trim()}>保存记忆</Btn></div>
  </form>
 </WorkDialog>
}

function skillDraft(run:Run){
 const {actions,versions,outputs}=run.progress.recipe!
 const name=actions[0].slice(0,35)+'流程'
 const content=[
  '开始前确认本次对象、日期和交付要求。仅使用当前成员已获授权的资料和工具。',
  '', '执行步骤',
  ...actions.map((action,i)=>(i+1)+'. '+action),
  ...(versions.length?['','上次验证的项目依赖',versions.join('，')]:[]),
  '', '验收用例',
  '更换成员、对象或日期后重新查询，逐项核对范围和来源。缺少授权或结果时单独列出，不能沿用上次的数据。',
  ...(outputs.length?['生成 '+outputs.map(k=>k.toUpperCase()).join('、')+' 文件，逐份打开并核对内容、行数与合计。']:[]),
  '模拟某一步骤失败，只补未完成的项目。已有业务写入回执时不得重复提交。'
 ].join('\n')
 return {name,description:'按本次范围完成'+actions.slice(0,3).join('、')+'并逐项验收。',content,channel:run.channel}
}

export function TaskCenter(){
 const [source,makeSkill]=useState<Run>()
 const {data:d,notice,can}=useApp()
 const chat=useConversation()
 const {visit}=useWorkspace()
 const [section,pick]=useState<Section>('runs'),[runs,setRuns]=useState<Run[]>([])
 const [memories,setMemory]=useState<Memo[]>([]),[editor,edit]=useState<{item?:Memo}>()
 const [revision,revise]=useState(0),[busy,wait]=useState(false),[error,fail]=useState('')
 const [search,filter]=useState(''),[status,choose]=useState('all'),[confirm,ask]=useState<Memo>()
 const [live,run]=useState(''),[step,update]=useState('')
 const [creating,create]=useState(false)
 const [details,expand]=useState('')
 const [proposal,showProposal]=useState<{id:string;version:number;value:Approval}>()
 const controller=useRef<AbortController|null>(null)
 const folders=useFolders(false)
 const refresh=()=>revise(i=>i+1)
 useEffect(()=>{
  const abort=new AbortController()
  fail('')
  let timer=0
  async function load(){
   try{
    if(section==='runs'){
     const r=await api<{items:Run[]}>('tasks',undefined,abort.signal)
     if(abort.signal.aborted)return
     setRuns(r.items)
     if(r.items.some(t=>t.status==='running'))timer=window.setTimeout(load,4000)
    }else if(section==='memory'){
     const r=await api<{items:Memo[]}>('memory',undefined,abort.signal)
     if(!abort.signal.aborted)setMemory(r.items)
    }
   }catch(e){if(!abort.signal.aborted)fail(asMsg(e))}
   finally{if(!abort.signal.aborted)wait(false)}
  }
  wait(true);void load()
  return()=>{abort.abort();clearTimeout(timer)}
 },[section,revision,d.identity.id])
 function open(item:Pick<Run,'channel'|'thread'|'folder'|'profile'>){
  const current=chat.index.find(t=>t.id===item.thread&&t.channel===item.channel&&t.profile===item.profile)
  if(!current?.running)rememberFolder(d.identity.id,item.folder)
  visit(current||{id:item.thread,channel:item.channel,profile:item.profile,title:'',updated_at:'',pinned_at:''})
 }
 async function showAction(item:Run){
  try{
   const detail=await api<{version:number;approval?:Approval}>('tasks/'+item.id+'/detail')
   if(!detail.approval||detail.version!==item.version){refresh();return}
   showProposal({id:item.id,version:item.version,value:detail.approval})
   expand(item.id)
  }catch(e){fail(asMsg(e))}
 }
 async function resume(item:Run,approval_id?:string){
  if(controller.current)return
  const ac=new AbortController()
  controller.current=ac
  run(item.id);update('正在恢复上次进度');fail('')
  try{
   await readReply('tasks/'+item.id+'/',{version:item.version,approval_id},ac.signal,event=>{
    if(event.type==='step')update(event.step.caption||event.step.title)
   },'resume')
   if(!ac.signal.aborted)notice('任务已处理，可打开原对话查看。')
  }catch(e){if(!ac.signal.aborted)fail(asMsg(e))}
  finally{controller.current=null;run('');refresh();chat.refreshIndex()}
 }
 async function archive(item:Run){
  try{await api('tasks/'+item.id+'/cancel',{version:item.version});refresh();chat.refreshIndex()}
  catch(e){fail(asMsg(e))}
 }
 async function adjust(item:Memo,action:string){
  try{await api('memory',{id:item.id,version:item.version,action});refresh();ask(undefined)}
  catch(e){fail(asMsg(e));ask(undefined)}
 }
 const name=(r:Run|Memo)=>d.personal.find(p=>p.kind==='agent'&&p.id===r.profile)?.name||labels[r.channel]||'已失效'
 const location=(r:Run|Memo)=>folderPath(folders.tree,r.folder)||'原工作区不可用'
 const terms=search.trim().toLowerCase()
 const visible=runs.filter(r=>(status==='all'||(status==='unfinished'?unfinished.includes(r.status):r.status===status))
    &&[r.title,name(r),location(r)].join(' ').toLowerCase().includes(terms))
 const matches=memories.filter(m=>[m.text,name(m)].join(' ').toLowerCase().includes(terms))
 const count=runs.filter(r=>r.status==='paused'||r.status==='approval').length
 return <>
  <WorkspaceTitle title="任务中心">
   <IconBtn label="刷新任务" onClick={refresh}><RefreshCw size={16}/></IconBtn>
   {section==='workflows'&&<Btn variant="primary" onClick={()=>create(true)}><Plus size={16}/>新建工作流</Btn>}
   {section==='memory'&&(can('chat')||can('shop_chat'))&&<Btn variant="primary" onClick={()=>edit({})}><Plus size={16}/>新增记忆</Btn>}
  </WorkspaceTitle>
  <div className="directory-body tasks-board">
   <div className="tasks-top">
    <div className="tasks-tabs">
     <button aria-pressed={section==='runs'} onClick={()=>{pick('runs');filter('')}}><ListChecks size={16}/>任务记录{!!count&&<span>{count}</span>}</button>
     <button aria-pressed={section==='workflows'} onClick={()=>{pick('workflows');filter('')}}><CalendarClock size={16}/>工作流</button>
     <button aria-pressed={section==='memory'} onClick={()=>{pick('memory');filter('')}}><BookOpen size={16}/>个人记忆</button>
    </div>
    <div className="tasks-filters">
     {section==='runs'&&<select aria-label="任务状态" className="control" value={status} onChange={e=>choose(e.target.value)}>
      <option value="all">全部状态</option><option value="running">进行中</option><option value="unfinished">需要处理</option>
      <option value="done">已完成</option><option value="cancelled">已取消</option></select>}
     <Find value={search} on={filter} placeholder={section==='memory'?'搜索个人记忆':section==='workflows'?'搜索工作流':'搜索任务或工作区'}/>
    </div>
   </div>
   <FormError value={error}/>
   {section==='workflows'?<Workflows folders={folders} search={terms} revision={revision} creating={creating} close={()=>create(false)} open={open}/>:busy?<div className="tasks-wait"><Spin/></div>:section==='runs'?<>
    {visible.map(r=>{
     const active=live===r.id
     const full=details===r.id
     const action=r.status==='approval'&&proposal?.id===r.id&&proposal.version===r.version?proposal.value:null
     return <article className="task-row" key={r.id}>
      <div className="task-summary">
       <button className="task-open" type="button" aria-expanded={full} onClick={()=>expand(full?'':r.id)}>
        <ChevronRight size={15}/><span>{r.title}</span></button>
       <div className="task-meta"><span>{name(r)}</span><span><FolderClosed size={13}/>{location(r)}</span>
        <span><Clock3 size={13}/>{when(r.updated)}</span></div>
      </div>
      <span className="task-status" data-tone={active?'running':r.status}>{active?'恢复中':r.label}</span>
      <div className="task-actions">
       {r.status==='approval'&&!active&&<Btn className="sm" variant="soft" disabled={!!live} onClick={()=>void showAction(r)}>查看待确认操作</Btn>}
       {r.status==='paused'&&<Btn variant="soft" className="sm" busy={active} disabled={!!live} onClick={()=>void resume(r)}><Play size={14}/>继续执行</Btn>}
       {active&&<Btn className="sm" onClick={()=>controller.current?.abort()}><Pause size={14}/>暂停</Btn>}
       {['done','incomplete','running','advanced'].includes(r.status)&&<Btn variant="link" className="sm" onClick={()=>open(r)}>查看对话<ArrowUpRight size={14}/></Btn>}
       {unfinished.includes(r.status)&&!active&&<Btn variant="ghost" className="sm" onClick={()=>void archive(r)}>{r.status==='approval'?'取消操作':'归档'}</Btn>}
      </div>
      {(active||full)&&<div className="task-details">
       <p>{active?step:r.status==='blocked'?'上次写入缺少回执，请先核对业务记录，系统不会自动重试。':r.status==='image'?'原图只供当轮读取。继续时请在原智能体重新附图。':r.progress.stage||'等待开始'}</p>
       {action&&!active&&<div className="task-approval">
        <b>{action.tool_name}</b> · {action.reason}
        <p><code>{JSON.stringify(action.arguments)}</code></p>
         {action.diff&&<div className="task-approval-diff"><strong>写入前差异</strong><span>{action.diff.summary||'已生成变更预览'}</span>
          {!!action.diff.changes?.length&&<small>预览 {action.diff.changes.length} 行，提交时仍会重新校验版本。</small>}</div>}
        <Btn variant="warn" className="sm" disabled={!!live} onClick={()=>void resume(r,action.approval_id)}>确认并继续</Btn>
       </div>}
       {(r.progress.plan||[]).map((i,k)=><p key={k}>{i.done?<Check size={14}/>:'○'} {i.title}</p>)}
       {r.status==='done'&&!!r.progress.recipe?.actions.length&&can('library')&&
        <Btn className="sm" variant="soft" onClick={()=>makeSkill(r)}><BookOpen size={14}/>存为个人技能</Btn>}
       <small>已完成 {r.progress.calls||0} 项操作 · 会话 {r.thread}</small>
      </div>}
     </article>
    })}
    {!visible.length&&<Empty title={terms?'没有匹配的任务':'暂无任务记录'} help="在智能体中发起任务后，可以在这里查看进度、恢复中断的任务。"/>}
   </>:<>
     {matches.map(m=><article key={m.id} className="task-row">
       <div className="task-summary"><p className="task-memo">{m.text}</p><div className="task-meta"><span>{name(m)}</span>
        {!m.stale&&<><span><FolderClosed size={13}/>{location(m)}</span><span>{when(m.updated)}</span></>}</div></div>
       <span className="task-status" data-tone={m.enabled?'done':'cancelled'}>{m.enabled?'使用中':'已停用'}</span>
       <div className="task-actions">
        {!m.stale&&<><Btn variant="link" className="sm" onClick={()=>edit({item:m})}>编辑</Btn>
         <Btn variant="ghost" className="sm" onClick={()=>void adjust(m,m.enabled?'pause':'enable')}>{m.enabled?'停用':'启用'}</Btn></>}
        <IconBtn label="删除记忆" onClick={()=>ask(m)}><Trash2 size={15}/></IconBtn>
       </div>
      </article>)}
     {!matches.length&&<Empty title={terms?'没有匹配的记忆':'暂无个人记忆'} help="告诉智能体需要记住的偏好，或在这里按工作区和智能体添加。"/>}
   </>}
  </div>
  {source&&<StudioDialog kind="skill" picked={{mode:'new',seed:skillDraft(source)}}
   done={changed=>{makeSkill(undefined);if(changed)notice('已保存，可在技能库中编辑和共享')}}/>}
  {editor&&<EditMemory item={editor.item} folders={folders} close={()=>edit(undefined)} refresh={refresh}/>}
  {confirm&&<WorkDialog title="删除记忆" close={()=>ask(undefined)}><p>删除后，智能体将不再从个人记忆中读取这条内容。原会话记录会保留。</p>
   <div className="jr-form-buttons"><Btn onClick={()=>ask(undefined)}>取消</Btn><Btn variant="danger" onClick={()=>void adjust(confirm,'remove')}>确认删除</Btn></div></WorkDialog>}
 </>
}
