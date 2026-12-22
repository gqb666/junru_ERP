import {useEffect,useState} from 'react'
import {Check,ChevronRight,Eye,EyeOff,LockKeyhole,PencilLine,RotateCcw,ShieldCheck} from 'lucide-react'
import {ApiError,asMsg,Level,Role,Snapshot,useApp} from './domain'
import {Btn,Empty,PageTitle,Select} from './ui'
import './permissions.css'

type Policy=NonNullable<Snapshot['permissions']>
type Row=Record<string,Level>
type Changes={base:Policy,rows:Partial<Record<Role,Row>>}
const levels=[
 {id:'hidden',label:'不可见',Icon:EyeOff},
 {id:'read',label:'只读',Icon:Eye},
 {id:'edit',label:'可编辑',Icon:PencilLine}
] as const

function differences(base:Policy,role:Role,row:Row){
 return base.tables.filter(t=>row[t.id]!==base.roles[role][t.id])
}

function setRow(changes:Changes,role:Role,row:Row):Changes|null{
 const rows={...changes.rows}
 if(differences(changes.base,role,row).length)rows[role]=row
 else delete rows[role]
 return Object.keys(rows).length?{base:changes.base,rows}:null
}

export function Permissions(){
 const {data:d,submit,notice,refresh}=useApp()
 const live=d.permissions
 const [selected,choose]=useState<Role>('sales')
 const [changes,setChanges]=useState<Changes|null>(null)
 const [saving,setSaving]=useState(false)
 useEffect(()=>{
  if(!changes)return
  const warn=(event:BeforeUnloadEvent)=>{event.preventDefault();event.returnValue=true}
  window.addEventListener('beforeunload',warn)
  return()=>window.removeEventListener('beforeunload',warn)
 },[changes])
 if(!live)return <Empty title="暂时无法查看角色权限"/>
 const base=changes?.base??live
 const roles=(Object.keys(d.roles) as Role[]).filter(id=>base.roles[id])
 const role=roles.includes(selected)?selected:roles[0]
 const stale=base.version!==live.version&&!saving
 const editable=live.manageable.includes(role)
 const scope=role==='sales'?'仅限本人负责的业务。':role==='leader'?'仅限本组业务。':role==='ops'?'询盘和报单限本人录入，其他业务表覆盖全工作区。':'业务表覆盖全工作区，录入草稿仅本人可见。'
 const disabled=!editable||saving||stale
 const row=changes?.rows[role]??base.roles[role]
 const pending=roles.filter(id=>changes?.rows[id])
 const count=pending.reduce((n,id)=>n+differences(base,id,changes!.rows[id]!).length,0)
 const members=(id:Role)=>d.users.filter(u=>u.enabled&&u.role===id).length
 const groups=Array.from(new Set(base.tables.map(t=>t.group)))
 const atDefault=base.tables.every(t=>row[t.id]===base.defaults[role]?.[t.id])

 function change(next:Row){
  if(!disabled)setChanges(setRow(changes??{base,rows:{}},role,next))
 }
 function bulk(value:string){
  const level=levels.find(x=>x.id===value)
  if(level)change(Object.fromEntries(base.tables.map(t=>[t.id,level.id])))
 }
 function reconcile(){
  if(!changes||!live)return
  // Carry only explicitly edited cells forward. Unrelated changes from another admin survive.
  let next:Changes|null=null
  for(const id of pending){
   if(!live.manageable.includes(id))continue
   const updated={...live.roles[id]}
   const draft=changes.rows[id]!
   for(const t of differences(base,id,draft))if(t.id in updated)updated[t.id]=draft[t.id]
   next=setRow(next??{base:live,rows:{}},id,updated)
  }
  setChanges(next)
  notice(next?'已载入最新权限，请核对标记的修改后再保存':'已同步最新权限')
 }
 async function save(){
  if(!changes||saving||stale)return
  setSaving(true)
  try{
   await submit('permissions',{version:changes.base.version,roles:changes.rows})
   setChanges(null)
  }catch(error){
   if(error instanceof ApiError&&error.status===409)await refresh()
   notice(asMsg(error),true)
  }finally{setSaving(false)}
 }

 return <>
  <PageTitle title="角色权限"><span className="lock"><ShieldCheck size={15}/>计算列始终受保护</span></PageTitle>
  <div className="perm-layout" data-unsaved={!!changes}>
   <section className="card perm-roles" aria-label="角色列表">
    <div className="perm-caption"><h3>角色</h3><small>启用人数</small></div>
    {roles.map(id=><button key={id} type="button" data-role={id} aria-pressed={role===id} onClick={()=>choose(id)}>
     {d.roles[id]}
     {changes?.rows[id]&&<i className="perm-dot" role="img" aria-label="有修改"/>}
     <small>{members(id)}</small>
     {live.manageable.includes(id)?<ChevronRight size={15}/>:<LockKeyhole size={14}/>}
    </button>)}
   </section>
   <section className="card perm-board" aria-label="表权限">
    <div className="perm-heading">
     <div>
      <h2>{d.roles[role]}<small>{members(role)} 人</small></h2>
      <Select className="perm-picker" aria-label="选择角色" value={role} on={id=>choose(id as Role)}
       items={roles.map(id=>[id,d.roles[id]+' · '+members(id)+' 人'+(changes?.rows[id]?'（有修改）':'')])}/>
      <p>{editable?scope:'该角色的权限仅超级管理员可修改。'}</p>
     </div>
     {editable&&<div className="perm-actions">
      <Select aria-label="批量设置" value="" placeholder="批量设置" disabled={disabled} on={bulk} items={levels.map(l=>[l.id,'全部'+l.label])}/>
      <Btn className="sm" onClick={()=>change(base.defaults[role])} disabled={disabled||atDefault} reason={atDefault?'当前角色已使用默认权限':'当前角色不可编辑'}><RotateCcw size={14}/>恢复默认</Btn>
     </div>}
    </div>
    {groups.map(group=><div className="perm-group" key={group}>
     <h3>{group}</h3>
     {base.tables.filter(t=>t.group===group).map(t=>{
      const previous=base.roles[role][t.id]
      const changed=row[t.id]!==previous
      return <div className="perm-row" key={t.id} data-table={t.id} data-changed={changed}>
       <div className="perm-name">
        <b>{t.title}</b>
        {changed&&<span>原为{levels.find(l=>l.id===previous)?.label}</span>}
        {t.help&&<small>{t.help}</small>}
       </div>
       <div role="radiogroup" aria-label={t.title} className="perm-levels">
        {levels.map(({id,label,Icon})=><label key={id} data-level={id}>
         <input type="radio" name={'perm-'+t.id} value={id} disabled={disabled}
          checked={row[t.id]===id} onChange={()=>change({...row,[t.id]:id})}/>
         <span><Icon size={14}/>{label}</span>
        </label>)}
       </div>
      </div>
     })}
    </div>)}
    <div className="perm-footer">
     <div aria-live="polite" className="perm-message">
      {stale?<b>权限已有更新，请重新核对修改</b>:changes?
       <b>{pending.length} 个角色 · {count} 处未保存</b>:
       <span><Check size={16}/>已同步</span>}
     </div>
     <div className="perm-actions">
      {changes&&<Btn variant="ghost" disabled={saving} onClick={()=>setChanges(null)}>撤销全部</Btn>}
      {stale?<Btn variant="primary" onClick={reconcile}>重新核对</Btn>:
       <Btn variant="primary" disabled={!changes} reason="没有需要保存的权限修改" busy={saving} onClick={save}>保存更改</Btn>}
     </div>
    </div>
   </section>
  </div>
 </>
}