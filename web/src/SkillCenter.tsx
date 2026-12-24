import {useEffect,useRef,useState,type FormEvent,type ReactNode} from 'react'
import {BookOpen,FileCode2,KeyRound,Plus,RefreshCw,Settings2} from 'lucide-react'
import {api,asMsg,useApp,type Asset} from './domain'
import {Btn,Empty,Field,Find,Input,Notice,PageTitle,Spin,StateTag,Tabs} from './ui'
import {WorkDialog} from './Operations'
import './skills.css'

type HubItem={
 id:string;name:string;description:string;source:'official_1688'|'local'|'custom'
 status:'ready'|'needs_config'|'disabled';missing:string[];access:'readonly'|'write_confirm'
 managed?:boolean;executable?:boolean;restricted?:boolean;personal?:boolean
}
type Hub={
 items:HubItem[];can_sync:boolean;can_configure:boolean;stores:string[];credentials:Record<string,boolean>
 sync?:{phase:'fetching'|'idle'|'done'|'failed';done:number;total:number}
}
type Props={
 onCreate:()=>void;onImport?:()=>void;refreshKey?:number
 actions:(item:Asset)=>ReactNode;onView:(item:Asset)=>void
}
const categories=['全部','1688经营','文档与通用','自定义']
const credentialFields=[
 ['ALI_1688_AK','1688 商家 AK'],['JST_APP_KEY','聚水潭 App Key'],
 ['JST_APP_SECRET','聚水潭 App Secret'],['JST_ACCESS_TOKEN','聚水潭 Access Token']
]

function custom(item:Asset):HubItem{
 return {id:item.id,name:item.name,description:item.description||item.content?.slice(0,300)||'',
  source:'custom',personal:true,status:item.status==='已停用'?'disabled':'ready',
  missing:[],access:'readonly'}
}

export function SkillCenter({onCreate,onImport,actions,onView,refreshKey=0}:Props){
 const {data:app,notice}=useApp()
 const [data,set]=useState<Hub>()
 const [error,fail]=useState(''),[q,search]=useState(''),[tab,choose]=useState('全部')
 const [busy,wait]=useState(false),[credentialsOpen,show]=useState(false)
 const [draft,setDraft]=useState<Record<string,string>>({}),[store,selectStore]=useState('')
 const [version,refresh]=useState(0)
 const seq=useRef(0)
 const fetchHub=(target:string,signal?:AbortSignal)=>api<Hub>(
  'work/skill-center'+(target?'?store='+encodeURIComponent(target):''),undefined,signal)
 useEffect(()=>{
  const id=++seq.current,controller=new AbortController()
  let timer=0
  async function reload(){
   try{
    const result=await fetchHub(store,controller.signal)
    if(seq.current!==id||controller.signal.aborted)return
    set(result);fail('')
    if(result.sync?.phase==='fetching')timer=window.setTimeout(reload,1700)
   }catch(e){if(!controller.signal.aborted)fail(asMsg(e))}
  }
  void reload()
  return()=>{controller.abort();window.clearTimeout(timer)}
 },[refreshKey,store,version])
 const [recycled,setRecycled]=useState(false)
 useEffect(()=>{
  if(!refreshKey)return
  choose('自定义');search('');setRecycled(false)
 },[refreshKey])
 const all=app.personal.filter(i=>i.kind==='skill')
 const items=new Map(all.map(s=>[s.id,s]))
 const removed=all.filter(i=>i.status==='回收站'&&i.mine)
 const personal=all.filter(i=>i.status!=='回收站').map(custom)
 const merged=recycled?removed.map(custom):
  personal.concat((data?.items||[]).filter(i=>i.source!=='custom'||!items.has(i.id)))
 const rows=merged.filter(i=>!q||[i.name,i.id,i.description].join(' ').toLowerCase().includes(q.toLowerCase()))
  .filter(i=>tab==='全部'||tab==='1688经营'&&i.source==='official_1688'||
             tab==='文档与通用'&&i.source==='local'||tab==='自定义'&&i.source==='custom')
 const syncing=data?.sync?.phase==='fetching'
 async function action(url:string,payload:object,success:string){
  if(busy)return
  wait(true);fail('')
  try{
   await api('work/'+url,payload)
   notice(success)
   refresh(n=>n+1)
   return true
  }catch(e){fail(asMsg(e));return false}
  finally{wait(false)}
 }
 function credentials(open:boolean){setDraft({});show(open);fail('')}
 async function saveCredentials(e:FormEvent){
  e.preventDefault()
  const changes=Object.fromEntries(Object.entries(draft).filter(([,v])=>v.trim()))
  if(await action('skill-credentials',{...changes,store},'凭据已更新'))credentials(false)
 }
 function switchStore(value:string){
  setDraft({});selectStore(value);set(undefined)
 }
 return <div className="skill-library">
  <PageTitle title="技能中心">
   {data?.can_configure&&<Btn onClick={()=>credentials(true)}><KeyRound size={15}/>凭据配置</Btn>}
   {data?.can_sync&&<Btn onClick={()=>void action('skill-hub-sync',{},'已开始同步')} disabled={busy||syncing}>
    <RefreshCw size={15}/>{syncing?'同步中 '+data.sync?.done:'从 GitHub 同步'}</Btn>}
   <Btn variant="primary" onClick={onCreate}><Plus size={15}/>新建技能</Btn>
  </PageTitle>
  {error&&!credentialsOpen&&<Notice kind="error">{error}</Notice>}
  {data?.sync?.phase==='failed'&&data.can_sync&&<Notice kind="warn">同步未完成，仍沿用原有目录。请检查仓库访问和技能包。</Notice>}
  {data?.sync?.phase==='done'&&data.can_sync&&<Notice kind="ok">已同步 {data.sync.done} 项技能。</Notice>}
  <section className="card skill-toolbar">
   <Tabs items={categories.map(x=>[x,x])} value={tab} on={v=>{choose(v);setRecycled(false)}}/>
   <div className="skill-toolbar-actions">
    {tab==='自定义'&&(recycled||removed.length>0)&&<Btn className="sm" aria-pressed={recycled}
     onClick={()=>{setRecycled(!recycled);search('')}}>{recycled?'返回自定义':'回收站'}</Btn>}
    {tab==='自定义'&&onImport&&<Btn className="sm" onClick={onImport}>导入 SKILL.md</Btn>}
    {!!data?.stores?.length&&<select className="control" aria-label="查看凭据范围" value={store} onChange={e=>switchStore(e.target.value)}>
     <option value="">工作区默认</option>
     {data.stores.map(s=><option key={s}>{s}</option>)}
    </select>}
    <Find value={q} on={search} placeholder="搜索技能"/>
   </div>
  </section>
  {!data&&!error?<Spin/>:!rows.length?<Empty title="没有匹配的技能"/>:
   <div className="skill-grid">{rows.map(item=>{
    const asset=item.personal?items.get(item.id):undefined
    const ready=item.status==='ready'&&asset?.included!==false
    const Icon=item.personal?Settings2:item.executable?FileCode2:BookOpen
    return <article className={'card skill-card'+(asset?' studio-card':'')} data-item-id={item.id} key={item.id}>
     <div className="skill-card-heading">
      <span className={'skill-badge '+item.source}><Icon size={20}/></span>
      <div className="skill-identity"><h2>{asset?<button type="button" onClick={()=>onView(asset)}>{item.name}</button>:item.name}</h2>
       <small>{asset?'自定义技能 · '+(asset.global_item?'全局':asset.mine?asset.status:asset.author+' 分享'):
        item.source==='official_1688'?'next-1688 官方技能':item.source==='custom'?'自定义技能':'本地技能'}</small>
      </div>
      <StateTag tone={ready&&!recycled?'green':item.status==='needs_config'?'amber':'gray'}>
       {recycled?'回收站':ready?'已就绪':item.status==='needs_config'?'需配置':item.restricted||asset?.included===false?'未授权':'已停用'}
      </StateTag>
     </div>
     <p className="skill-desc">{item.description}</p>
     {!!item.missing.length&&<small className="hub-missing">缺少 {item.missing.join('、')}</small>}
     {asset?<div className="skill-card-footer">{actions(asset)}</div>:<div className="skill-actions">
      <small>{item.access==='write_confirm'?'写入前需确认':item.executable?'可执行脚本':'技能指南'}</small>
      {item.status==='needs_config'&&data?.can_configure&&<Btn className="sm" onClick={()=>credentials(true)}>去配置凭据</Btn>}
      {item.managed&&data?.can_sync&&!item.restricted&&<Btn className="sm" variant="link" disabled={busy}
       onClick={()=>void action('skill-hub-state',{id:item.id,enabled:item.status==='disabled'},'技能状态已更新')}>
       {item.status==='disabled'?'启用':'停用'}</Btn>}
     </div>}
    </article>
   })}</div>}
  {credentialsOpen&&<WorkDialog title="配置技能凭据" close={()=>{if(!busy)credentials(false)}}>
   <form className="skill-form skill-body" onSubmit={saveCredentials}>
    {error&&<Notice kind="error">{error}</Notice>}
    <Field label="使用范围"><select className="control" aria-label="配置范围" disabled={busy||!data} value={store} onChange={e=>switchStore(e.target.value)}>
     <option value="">工作区默认</option>
     {(data?.stores||[]).map(s=><option key={s}>{s}</option>)}
     {!data&&store&&<option>{store}</option>}
    </select></Field>
    <Notice>店铺优先使用单独配置，未填写的项目沿用工作区默认值。留空不修改。</Notice>
    {credentialFields.map(([key,label])=><Field key={key} label={label}>
     <Input type="password" value={draft[key]||''} on={v=>setDraft(old=>({...old,[key]:v}))}
      placeholder={data?.credentials?.[key]?'已配置 · 留空不修改':'输入后加密保存'} autoComplete="new-password"/>
    </Field>)}
    <div className="skill-footer-buttons">
     <Btn onClick={()=>credentials(false)} disabled={busy}>取消</Btn>
     <Btn type="submit" variant="primary" disabled={!data||!Object.values(draft).some(v=>v.trim())} busy={busy}>保存凭据</Btn>
    </div>
   </form>
  </WorkDialog>}
 </div>
}
