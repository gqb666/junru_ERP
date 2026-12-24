import {useEffect,useState,type FormEvent} from 'react'
import {KeyRound,Plus,RefreshCw,Settings2,Save} from 'lucide-react'
import {api,asMsg,useApp,type Asset} from './domain'
import {Btn,Field,Find,Input,Notice,PageTitle,StateTag,Tabs,Spin} from './ui'
import {WorkDialog} from './Operations'
import './skills.css'

type HubItem={id:string;name:string;description:string;source:'official_1688'|'local'|'custom';status:'ready'|'needs_config'|'disabled';missing:string[];access:'readonly'|'write_confirm'}
type Hub={items:HubItem[];can_sync:boolean;credentials?:Record<string,boolean>}
type SkillCenterProps={onCreate:()=>void;onImport?:()=>void;onEdit?:(id:string)=>void;refreshKey?:number}

export function SkillCenter({onCreate,onImport,onEdit,refreshKey=0}:SkillCenterProps){
 const {data:app}=useApp();const [data,set]=useState<Hub>();const [error,fail]=useState('');const [q,search]=useState('');const [tab,choose]=useState('全部');const [busy,wait]=useState(false);const [credentialsOpen,openCredentials]=useState(false);const [draft,setDraft]=useState<Record<string,string>>({})
 const load=()=>{wait(true);void api<Hub>('work/skill-center').then(set).catch(e=>fail(asMsg(e))).finally(()=>wait(false))}
 useEffect(load,[refreshKey])
 const categories=['全部','1688经营','文档与通用','自定义']
 const personal=app.personal.filter((item:Asset)=>item.kind==='skill'&&item.status!=='回收站').map(item=>({
  id:item.id,name:item.name,description:item.description||item.content?.slice(0,300)||'',source:'custom' as const,
  status:item.status==='已停用'?'disabled' as const:'ready' as const,missing:[],access:item.tools?.length?'write_confirm' as const:'readonly' as const
 }))
 const personalIds=new Set(personal.map(item=>item.id))
 const merged=(data?.items||[]).filter(item=>item.source!=='custom'||!personalIds.has(item.id)).concat(personal)
 const rows=merged.filter(x=>!q||[x.name,x.description,x.id].join(' ').toLowerCase().includes(q.toLowerCase())).filter(x=>tab==='全部'||tab==='自定义'&&x.source==='custom'||tab==='1688经营'&&x.source==='official_1688'||tab==='文档与通用'&&x.source==='local')
 async function sync(){wait(true);try{await api('work/skill-hub-sync',{});load()}catch(e){fail(asMsg(e));wait(false)}}
 async function saveCredentials(e:FormEvent){e.preventDefault();wait(true);try{await api('work/skill-credentials',Object.fromEntries(Object.entries(draft).filter(([,value])=>value.trim())));openCredentials(false);setDraft({});load()}catch(e){fail(asMsg(e));wait(false)}}
 const credentialFields=[['ALI_1688_AK','1688 商家 AK'],['JST_APP_KEY','聚水潭 App Key'],['JST_APP_SECRET','聚水潭 App Secret'],['JST_ACCESS_TOKEN','聚水潭 Access Token']]
 return <div className="skill-library">
  <PageTitle title="技能中心"><Btn onClick={()=>openCredentials(true)}><KeyRound size={15}/>凭据配置</Btn>{data?.can_sync&&<Btn variant="primary" onClick={()=>void sync()} disabled={busy}><RefreshCw size={15}/>从 GitHub 同步</Btn>}<Btn variant="primary" onClick={onCreate}><Plus size={15}/>新建技能</Btn></PageTitle>
  {error&&<Notice kind="error">{error}</Notice>}{busy&&!data?<Spin/>:<>
   <section className="card skill-toolbar"><Tabs items={categories.map(x=>[x,x])} value={tab} on={choose}/><div className="skill-toolbar-actions">{tab==='自定义'&&onImport&&<Btn className="sm" onClick={onImport}>导入 SKILL.md</Btn>}<Find value={q} on={search} placeholder="搜索技能"/></div></section>
   <div className="skill-grid">{rows.map(item=><article className="card skill-card" key={item.id}>
    <div className="skill-card-heading"><span className={'skill-badge '+item.source}><Settings2 size={20}/></span><div className="skill-identity"><h2>{item.name}</h2><small>{item.source==='official_1688'?'next-1688 官方技能':item.source==='custom'?'自定义技能':'本地技能'}</small></div>
     <StateTag tone={item.status==='ready'?'green':item.status==='needs_config'?'amber':'gray'}>{item.status==='ready'?'已就绪':item.status==='needs_config'?'缺少 '+item.missing.join('、'):'未同步'}</StateTag></div>
    <p className="skill-desc">{item.description}</p><div className="skill-actions"><small>{item.access==='write_confirm'?'写入操作需确认':'只读分析'}</small>{item.source==='custom'&&onEdit&&<Btn className="sm" onClick={()=>onEdit(item.id)}>编辑</Btn>}{item.status==='needs_config'&&<Btn className="sm" onClick={()=>openCredentials(true)}>去配置凭据</Btn>}{item.status==='ready'&&<small>可在对话中调用</small>}{item.status==='disabled'&&<small>等待同步</small>}</div>
   </article>)}</div></>}
  {credentialsOpen&&<WorkDialog title="配置技能凭据" close={()=>{if(!busy)openCredentials(false)}}><form className="skill-form skill-body" onSubmit={saveCredentials}>
   <Notice>已配置的字段不会回显。留空表示保持原值，提交后技能状态会自动刷新。</Notice>
   {credentialFields.map(([key,label])=><Field key={key} label={label}><Input type="password" value={draft[key]||''} on={value=>setDraft(old=>({...old,[key]:value}))} placeholder={data?.credentials?.[key]?'已配置 · 留空不修改':'输入后加密保存'} autoComplete="new-password"/></Field>)}
   <div className="skill-footer-buttons"><Btn type="button" onClick={()=>openCredentials(false)}>取消</Btn><Btn type="submit" variant="primary" busy={busy}><Save size={15}/>保存凭据</Btn></div>
  </form></WorkDialog>}
 </div>
}
