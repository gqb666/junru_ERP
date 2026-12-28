import {useEffect,useRef,useState,type FormEvent,type ReactNode} from 'react'
import {ArrowUpRight,BookOpen,FileArchive,FileCode2,FileSpreadsheet,FileText,KeyRound,Plus,Presentation,RefreshCw,Settings2,Terminal} from 'lucide-react'
import {api,asMsg,useApp,type Asset} from './domain'
import {Btn,Empty,Field,Find,Input,Notice,Spin,StateTag,Tabs} from './ui'
import {WorkDialog} from './Operations'
import {WorkspaceTitle,useWorkspace} from './Workspace'
import {useConversation} from './useConversation'
import {Playbooks} from './Playbooks'
import './skills.css'

type HubItem={
 id:string;name:string;description:string;source:'official_1688'|'local'|'custom'|'builtin'
 status:'ready'|'needs_config'|'disabled';missing:string[];access:'readonly'|'write_confirm'
 office?:string;managed?:boolean;executable?:boolean;restricted?:boolean;personal?:boolean
 builtin?:boolean;playbook?:boolean;channel?:'chat'|'agent1688'|'all';mode?:'mapped'|'guide'|'dependency'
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
 const {data:app,notice,can,refresh:refreshApp}=useApp()
 const chat=useConversation()
 const {pickSkill}=useWorkspace()
 const [expanded,expand]=useState('')
 const [data,set]=useState<Hub>()
 const [error,fail]=useState(''),[q,search]=useState(''),[tab,choose]=useState('全部')
 const [busy,wait]=useState(false),[credentialsOpen,show]=useState(false)
 const [draft,setDraft]=useState<Record<string,string>>({}),[store,selectStore]=useState('')
 const [version,refresh]=useState(0)
 const [extensions,openExtensions]=useState(false)
 const [cliOpen,setCliOpen]=useState(false)
 const [cliData,setCliData]=useState<{summary?:string;packages?:Record<string,string>;commands?:string[];output?:string}>()
 const [cliBusy,setCliBusy]=useState(false)
 const [cliErr,setCliErr]=useState('')
 const [cliEco,setCliEco]=useState<'python'|'node'>('python')
 const [cliPkg,setCliPkg]=useState('')
 const [cliVer,setCliVer]=useState('')
 async function loadCli(){
  setCliBusy(true);setCliErr('')
  try{setCliData(await api('work/cli'))}
  catch(e){setCliErr(asMsg(e))}
  finally{setCliBusy(false)}
 }
 async function installCli(e:FormEvent){
  e.preventDefault()
  if(!cliPkg.trim()||cliBusy)return
  setCliBusy(true);setCliErr('')
  try{
   const res=await api<{summary?:string;output?:string}>('work/cli/install',{
    ecosystem:cliEco,package:cliPkg.trim(),...(cliVer.trim()?{version:cliVer.trim()}:{})
   })
   notice(res.summary||'CLI 安装完成')
   setCliPkg('');setCliVer('')
   await loadCli()
  }catch(e){setCliErr(asMsg(e))}
  finally{setCliBusy(false)}
 }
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
 const shared=new Map(app.skills.filter(s=>s.usable).map(s=>[s.id,s]))
 const items=new Map(all.map(s=>[s.id,s]))
 const removed=all.filter(i=>i.status==='回收站'&&i.mine)
 const personal=all.filter(i=>i.status!=='回收站').map(custom)
 const merged=recycled?removed.map(custom):
  personal.concat((data?.items||[]).filter(i=>i.source!=='custom'||!items.has(i.id)))
 const rows=merged.filter(i=>!q||[i.name,i.id,i.description].join(' ').toLowerCase().includes(q.toLowerCase()))
  .filter(i=>{
   const builtin1688=i.source==='builtin'&&(i.channel==='agent1688'||i.id==='marketing'||i.id==='shop_report')
   return tab==='全部'||tab==='1688经营'&&(i.source==='official_1688'||builtin1688)||
    tab==='文档与通用'&&(i.source==='local'||i.source==='builtin'&&!builtin1688)||
    tab==='自定义'&&i.source==='custom'
  })
 const syncing=data?.sync?.phase==='fetching'
 async function action(url:string,payload:object,success:string){
  if(busy)return
  wait(true);fail('')
  try{
   await api('work/'+url,payload)
   if(url==='skill-hub-state')await refreshApp()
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
 if(extensions)return <Playbooks back={()=>openExtensions(false)}/>
 return <div className="skill-library">
  <WorkspaceTitle title="技能库">
   {can('playbooks')&&<Btn onClick={()=>openExtensions(true)}>扩展技能</Btn>}
   {data?.can_configure&&<Btn onClick={()=>credentials(true)}><KeyRound size={15}/>凭据配置</Btn>}
   {data?.can_sync&&<Btn onClick={()=>void action('skill-hub-sync',{},'已开始同步')} disabled={busy||syncing}>
    <RefreshCw size={15}/>{syncing?'同步中 '+data.sync?.done:'从 GitHub 同步'}</Btn>}
   <Btn onClick={()=>{setCliOpen(true);void loadCli()}}><Terminal size={15}/>CLI 工具</Btn>
   {onImport&&<Btn onClick={onImport}><FileArchive size={15}/>导入技能包</Btn>}
    <Btn variant="primary" onClick={onCreate}><Plus size={15}/>新建技能</Btn>
  </WorkspaceTitle>
  <div className="directory-body">
  {error&&!credentialsOpen&&<Notice kind="error">{error}</Notice>}
  {data?.sync?.phase==='failed'&&data.can_sync&&<Notice kind="warn">同步未完成，仍沿用原有目录。请检查仓库访问和技能包。</Notice>}
  {data?.sync?.phase==='done'&&data.can_sync&&<Notice kind="ok">已同步 {data.sync.done} 项技能。</Notice>}
  <section className="directory-tools">
   <Tabs items={categories.map(x=>[x,x])} value={tab} on={v=>{choose(v);setRecycled(false)}}/>
   <div className="directory-options">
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
   <section className="resource-list" aria-label="技能列表">{rows.map(item=>{
    const asset=item.personal?items.get(item.id):undefined
    const ready=item.status==='ready'&&asset?.included!==false
    const Icon=item.office==='create_document'?FileText:item.office==='create_presentation'?Presentation:
     item.office==='create_workbook'?FileSpreadsheet:item.personal?Settings2:item.executable?FileCode2:BookOpen
    const active=expanded===item.id
    const guide=shared.get(item.id)
    const permit=!!chat.assistant&&ready&&can('library')&&(item.managed?
     can('query')&&(item.office?can('files'):can('playbooks')):
     item.playbook?can('shop_chat'):!!guide&&can(guide.channel==='agent1688'?'shop_chat':'chat'))
    const source=asset?asset.global_item?'全局技能':asset.mine?'我创建的':asset.author+' 分享':
     item.office?'MiniMax · MIT':item.source==='official_1688'?'1688 官方':item.source==='custom'?'自定义技能':
     item.source==='builtin'?'系统内置':'本地技能'
    const status=recycled?'回收站':ready?'已就绪':item.status==='needs_config'?'需配置':item.restricted||asset?.included===false?'未授权':'已停用'
    return <article className={'resource-row'+(asset?' studio-card':'')+(active?' expanded':'')} data-item-id={item.id} key={item.id}>
     <div className={'resource-icon '+item.source+(item.office?' office-'+item.office:'')}><Icon size={18}/></div>
     <div className="resource-info">
      <h2><button className="resource-name" aria-expanded={asset?undefined:active}
        onClick={()=>asset?onView(asset):expand(active?'':item.id)}>{item.name}</button>
       <StateTag tone={ready&&!recycled?'green':item.status==='needs_config'?'amber':'gray'}>{status}</StateTag>
      </h2>
       <p>{item.description}</p>
       {item.playbook&&<p className="skill-mode">{item.mode==='mapped'?'已接入店铺工具，可直接查询'
        :item.mode==='dependency'?'文字方法，所需的外部环境尚未接入':'文字方法'}</p>}
      <div className="resource-meta">
       <span>{source}</span>
       <span>{asset?(asset.channel==='agent1688'?'1688 经营助手':'通用助手'):
        item.office?'可直接生成文件':item.access==='write_confirm'?'写入默认需确认':item.executable?'可执行脚本':'技能指南'}</span>
       {asset&&!recycled&&<span>{asset.status}</span>}
       {!!asset?.resources?.length&&<span>{asset.resources.length} 个配套文件</span>}
       {!!item.missing.length&&<span className="orange">缺少 {item.missing.join('、')}</span>}
      </div>
     </div>
     <div className="resource-actions">
      {asset?actions(asset):<>
       {item.managed&&data?.can_sync&&!item.restricted&&<Btn className="sm" variant="ghost" disabled={busy}
        onClick={()=>void action('skill-hub-state',{id:item.id,enabled:item.status==='disabled'},'技能状态已更新')}>
        {item.status==='disabled'?'启用':'停用'}</Btn>}
       {item.status==='needs_config'&&data?.can_configure&&<Btn className="sm" onClick={()=>credentials(true)}>去配置凭据</Btn>}
       {permit&&<Btn className="sm" variant="soft" onClick={()=>pickSkill(
        item.playbook?'guide:'+item.id:item.managed?'hub:'+item.id:item.id,item.name,
        item.playbook?'agent1688':item.managed?undefined:guide?.channel||'chat'
       )}>立即使用<ArrowUpRight size={14}/></Btn>}
      </>}
     </div>
     {!asset&&active&&<div className="resource-detail">
      <p>{item.description}</p>
      <small>技能编号　<code>{item.id}</code></small>
     </div>}
    </article>
   })}</section>}
  </div>
  {cliOpen&&<WorkDialog title="工作区 CLI 工具箱" close={()=>{if(!cliBusy)setCliOpen(false)}}>
   <div className="skill-form skill-body">
    {cliErr&&<Notice kind="error">{cliErr}</Notice>}
    <form onSubmit={installCli} style={{display:'flex',gap:8,flexWrap:'wrap',alignItems:'flex-end'}}>
     <Field label="生态"><select className="control" value={cliEco} disabled={cliBusy} onChange={e=>setCliEco(e.target.value as 'python'|'node')}>
      <option value="python">Python (pip)</option>
      <option value="node">Node.js (npm)</option>
     </select></Field>
     <Field label="包名"><Input value={cliPkg} on={setCliPkg} disabled={cliBusy} placeholder="例如 markitdown / yt-dlp / csvkit"/></Field>
     <Field label="版本（可选）"><Input value={cliVer} on={setCliVer} disabled={cliBusy} placeholder="留空取最新"/></Field>
     <Btn type="submit" variant="primary" busy={cliBusy} disabled={!cliPkg.trim()}>一键安装</Btn>
    </form>
    <div style={{marginTop:12}}>
     <div style={{display:'flex',justifyContent:'space-between',alignItems:'center',marginBottom:6}}>
      <strong>已安装命令与依赖</strong>
      <Btn className="sm" disabled={cliBusy} onClick={()=>void loadCli()}><RefreshCw size={14}/>刷新</Btn>
     </div>
     {cliBusy&&!cliData?<Spin/>:<>
      {cliData?.summary&&<p className="skill-detail-desc">{cliData.summary}</p>}
      {cliData?.output&&<pre style={{maxHeight:220,overflow:'auto',fontSize:12,padding:10,borderRadius:8,background:'rgba(148,163,184,.1)'}}>{cliData.output}</pre>}
     </>}
    </div>
   </div>
  </WorkDialog>}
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
