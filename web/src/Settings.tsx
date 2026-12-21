import {useState} from 'react'
import {ArrowRight,Boxes,Building2,CheckCircle2,ChevronRight,Clipboard,CloudCog,FileLock2,Group,History,KeyRound,Landmark,MonitorCheck,Network,Plug,Plus,Radio,Settings2,ShieldCheck,SlidersHorizontal,UserRoundCog,Users} from 'lucide-react'
import {useApp,api,asMsg,copy,fresh,isMatch,pickPolicy,scopes,when,Policy,Provider} from './domain'
import {Btn,Empty,Field,Find,KeyValue,Notice,PageTitle,Pair,Select,StateTag,Table,Tabs} from './ui'
export function Models(){
 const {data:d,show,can,refresh,notice}=useApp()
 const [tab,set]=useState("assign"),[scope,choose]=useState("department"),[q,search]=useState('')
 const global=d.rules.find(r=>r.scope==='global')!
 const rows=scope==='department'?d.departments.map(dep=>({id:dep.id,name:dep.name,dep:'共 '+d.users.filter(u=>u.department_id===dep.id).length+' 人',rule:d.rules.find(r=>r.scope==='department'&&r.scope_id===dep.id&&r.mode!=='inherit')||global}))
 :d.users.map(u=>({id:u.id,name:u.name,dep:d.departments.find(dep=>dep.id===u.department_id)?.name+' · '+d.roles[u.role],rule:pickPolicy(d,u)!}))
 const calls=d.usage.reduce((n,u)=>n+u.calls,0)
 return <>
 <PageTitle title="模型配置"><Btn variant="primary" onClick={()=>show('provider')}><Plus size={17}/>添加模型服务</Btn></PageTitle>
 <div className="setting-overview">
  <div className="setting-title"><span className="badge-icon"><SlidersHorizontal size={21}/></span><div><small>全局默认</small><strong>{global.model}</strong></div><Btn className="sm" onClick={()=>show('policy','all',{scope:'global'})}>更改</Btn></div>
  <div className="setting-title"><span className="badge-icon blue"><CloudCog size={21}/></span><div><small>启用的服务</small><strong>{d.providers.filter(x=>x.enabled).length} 个</strong></div><Btn className="sm" onClick={()=>set('providers')}>管理</Btn></div>
  <div className="setting-title"><span className="badge-icon gold"><Radio size={21}/></span><div><small>今日模型请求</small><strong>{calls} 次</strong></div></div>
 </div>
 <section className="card">
  <div className="tabbar"><Tabs value={tab} on={set} items={[
   ['assign',<><UserRoundCog size={16}/>模型分配</>],['providers',<><CloudCog size={16}/>模型服务</>],['usage',<><History size={16}/>今日用量</>]]}/>
   <span className="lock"><ShieldCheck size={15}/>密钥仅服务端使用</span>
  </div>
  {tab==='assign'&&<>
   <div className="table-tools">
    <Tabs small value={scope} on={v=>{choose(v);search('')}} items={[['department','按部门'],['user','按成员']]}/>
    <Find value={q} on={search} placeholder={scope==='user'?'搜索成员 / 部门':'搜索部门'}/>
   </div>
   <Table rows={rows.filter(i=>isMatch(q,i.name,i.dep))} rowKey={r=>r.id} onRow={r=>show('policy',r.id,{scope})} columns={[
    {title:scope==='user'?'成员':'部门',render:r=><Pair head={r.name} sub={r.dep}/>},
    {title:'当前生效模型',render:r=><b>{r.rule.model}</b>},
    {title:'模型服务',render:r=>d.providers.find(p=>p.id===r.rule.provider_id)?.name||'—'},
    {title:'配置来源',render:r=><StateTag tone={r.rule.scope===scope?'green':'gray'}>{scopes[r.rule.scope]}</StateTag>},
    {title:'每人每日上限',render:r=>r.rule.mode==='remote'?(r.rule.quota?r.rule.quota+' 次':'不限'):'—'},
    {title:'',render:r=><span className="inline teal">配置<ChevronRight size={14}/></span>}
   ]}/>
  </>}
  {tab==='providers'&&(d.providers.length?<div className="provider-list">{d.providers.map(p=><ProviderRow key={p.id} provider={p}/>)}</div>:
    <Empty title="还没有模型服务" help="填写 Base URL 和 API Key 后，系统会自动获取模型列表。" action={<Btn variant="soft" onClick={()=>show('provider')}><Plus size={15}/>连接第一个服务</Btn>}/>)}
  {tab==='usage'&&<Table rows={d.usage} rowKey={r=>r.user_id+'-'+r.rule_id} columns={[
    {title:'成员',render:r=>d.users.find(u=>u.id===r.user_id)?.name},
    {title:'配置范围',render:r=>scopes[d.rules.find(q=>q.id===r.rule_id)?.scope||'global']},
    {title:'日期',render:r=>r.date},{title:'请求次数',render:r=>r.calls,amount:true}]}
    empty={<Empty title="今天还没有模型调用" help="模型解析请求按成员统计"/>}/>}
 </section>
 <div className="footline"><span><ShieldCheck size={14}/>个人指定优先，其次是部门，最后使用全局默认</span><span>调用额度按北京时间每日更新</span></div>
 </>
}
function ProviderRow({provider:p}:{provider:Provider}){
 const {show,notice,refresh}=useApp()
 const [model,change]=useState(p.models[0]),[testing,set]=useState(false)
 async function test(){
 set(true)
 try{
 const r=await api('admin/test',{id:p.id,version:p.version,model})
 await refresh();notice(r.message)
 }catch(e){notice(asMsg(e),true)}finally{set(false)}
 }
 return <article className="provider-row">
 <div><div className="inline"><b>{p.name}</b><StateTag>{p.enabled?'已启用':'已停用'}</StateTag>{p.vision&&<StateTag tone="blue">支持图片</StateTag>}</div>
 <p>{p.base_url} {p.base_url.startsWith('http://')&&!['127.0.0.1','[::1]','localhost'].includes(new URL(p.base_url).hostname)&&<StateTag tone="amber">明文传输</StateTag>}</p><span>{p.has_key?'已配置密钥':'无密钥'} · {p.verified_at?'上次连通 '+when(p.verified_at):'未验证连接'}</span></div>
 <div className="inline"><Select aria-label="测试模型" value={p.models.includes(model)?model:p.models[0]} items={p.models} on={change}/><Btn busy={testing} disabled={!p.enabled} onClick={test}>测试连接</Btn><Btn variant="soft" onClick={()=>show('provider',p.id)}>编辑</Btn></div></article>
}
export function Members(){
 const {data:d,show}=useApp()
 const [tab,set]=useState('users'),[q,search]=useState(''),[dep,choose]=useState('')
 return <>
 <PageTitle title="部门与成员">
 <Btn onClick={()=>show('department')}><Building2 size={16}/>新建部门</Btn>
 <Btn variant="primary" onClick={()=>show('user')}><Plus size={16}/>添加成员</Btn></PageTitle>
 <section className="card">
 <div className="tabbar"><Tabs value={tab} on={set} items={[['users','成员 '+d.users.length],['deps','部门 '+d.departments.length]]}/><span className="lock"><ShieldCheck size={15}/>角色权限控制</span></div>
 {tab==='users'?<>
 <div className="table-tools"><div className="inline"><Find value={q} on={search} placeholder="搜索姓名或登录名"/><Select value={dep} on={choose} placeholder="全部部门" items={d.departments.map(i=>[i.id,i.name])} aria-label="选择部门"/></div></div>
 <Table rows={d.users.filter(u=>(!dep||u.department_id===dep)&&isMatch(q,u.name,u.username))} rowKey={u=>u.id}
 onRow={u=>show('user',u.id)} columns={[
 {title:'姓名 / 登录名',sort:u=>u.name,render:u=><Pair head={u.name} sub={u.username}/>},
 {title:'部门',render:u=>d.departments.find(i=>i.id===u.department_id)?.name},
 {title:'分组',render:u=>u.team},{title:'角色',render:u=>d.roles[u.role]},
 {title:'使用模型',render:u=>pickPolicy(d,u)?.model||'—'},
 {title:'账号状态',render:u=><StateTag>{!u.enabled?'已停用':u.role==='owner'?'工作区负责人':!u.can_login?'未开通':u.must_change?'待改密':'已启用'}</StateTag>},
 {title:'',cl:'chev-col',render:()=><ChevronRight size={15}/>}
 ]}/></>:<Table rows={d.departments} rowKey={r=>r.id} onRow={r=>show('department',r.id)} columns={[
 {title:'部门',render:r=><b>{r.name}</b>},{title:'人数',render:r=>d.users.filter(u=>u.department_id===r.id).length},
 {title:'成员',render:r=>d.users.filter(u=>u.department_id===r.id).map(u=>u.name).join('、')||'—'},
 {title:'',cl:'chev-col',render:()=><ChevronRight size={15}/>}
 ]}/>}
 </section><div className="footline"><span><ShieldCheck size={15}/>设置首次登录密码后成员才可登录，首次登录需改密</span></div></>
}
export function Audit(){
 const {data:d,staff}=useApp()
 const [q,search]=useState('')
 const visible=d.audit.filter(r=>isMatch(q,r.event,staff(r.actor_id),r.detail,r.target))
 return <>
 <PageTitle title="操作记录"/>
 <section className="card"><div className="table-tools"><Find value={q} on={search} placeholder="搜索人员、操作或记录号"/><span className="muted">显示最近 300 条</span></div>
 <Table rows={visible} rowKey={r=>r.id} columns={[
 {title:'时间',render:r=>when(r.at),sort:r=>r.at},
 {title:'操作人',render:r=>staff(r.actor_id)},
 {title:'操作',render:r=><b>{r.event}</b>},
 {title:'记录号',render:r=><span title={r.target} className="mono">{r.target.length>18?r.target.slice(0,12)+'…':r.target||'—'}</span>},
 {title:'摘要',render:r=>r.detail||'—'}]}/>
 </section></>
}
const queryField:Record<string,string>={
 month:'月份',start:'起始日',end:'结束日',seller:'销售姓名',seller_id:'销售编号',customer:'客户名',customer_id:'客户编号',team:'分组',channel:'渠道',
 date_basis:'签约日或录单日',entry_scope:'归属销售或录入人',order_id:'订单编号',external_no:'合同号',category:'首购或复购',product:'产品',status:'状态',payment_status:'回款状态',limit:'每页条数',
 offset:'跳过条数',group_by:'分组维度',kind:'类型',payer:'付款方',number:'流水号',payment_id:'流水编号',query:'关键词',by_person:'按人员汇总',
 online:'线上或线下',assigned:'接收情况',store:'店铺',account:'平台账号',converted:'转化情况',inquiry_id:'询盘编号',stage:'跟进阶段',review:'核对结果',bucket:'预算分类',
 date:'统计日期',days:'统计周期（天）',device:'设备',item:'商品 ID',tool:'投放工具',keyword:'关键词',file_id:'个人文件编号',inquiry_file_id:'询盘文件编号',length:'读取长度',dataset:'数据表',title:'标题',columns:'表头',rows:'数据行',x:'分类列',y:'指标列',code:'脚本',data_json:'输入数据',id:'技能编号',name:'名称',content:'内容',
 signed_on:'签约日',product_type:'产品',net_amount:'合同金额',request_id:'请求编号',draft_id:'草稿编号'
}
function ToolCatalog(){
 const {data,notice}=useApp()
 const [q,search]=useState('')
 const catalog=data.mcp_catalog||[]
 const [category,group]=useState('')
 if(!catalog.length)return null
 const rows=catalog.filter(t=>(!category||category===t.category)&&[t.title,t.id,t.description,t.category,...t.fields.flatMap(f=>[f,queryField[f]])]
  .some(v=>v?.toLowerCase().includes(q.trim().toLowerCase())))
 return <section className="card spaced mcp-directory">
  <div className="card-heading"><h3>可用工具 · {rows.length} 项</h3>
   <div className="actions"><Select aria-label="按业务模块筛选工具" placeholder="全部模块" value={category} on={group} items={[...new Set(catalog.map(x=>x.category||'其他'))]}/>
    <Find value={q} on={search} placeholder="查工具或条件"/></div>
  </div>
  {rows.map(t=><details key={t.id}>
   <summary><ChevronRight size={15}/><b>{t.title}</b><code>{t.id}</code><small>{t.mode||(t.draft?'需起草令牌':'只读')}</small></summary>
   <div className="mcp-parameters">
    <p>{t.description}</p>
    <div>{t.fields.map(f=><span key={f}>{queryField[f]||f}{t.required?.includes(f)&&<em title="必填" aria-label="必填"> *</em>} <code>{f}</code></span>)}</div>
    <Btn variant="link" onClick={()=>copy(t.id).then(()=>notice('已复制工具名称')).catch(()=>notice('请手动复制',true))}><Clipboard size={14}/>复制工具名</Btn>
   </div>
  </details>)}
  {!rows.length&&<Empty title="没有匹配的工具" help="试试客户、合同、回款或渠道。"/>}
 </section>
}
export function Access(){
 const {data:d,show,notice,submit,can}=useApp()
 const [pending,set]=useState(''),[busy,start]=useState(false)
 async function revoke(id:string){
 start(true)
 try{await submit('revoke_token',{id});set('')}catch(e){notice(asMsg(e),true)}finally{start(false)}
 }
 return <>
 {!Object.values(d.access).some(v=>v!=='hidden')&&<Notice>当前角色没有可查看的业务表，请联系管理员分配权限。</Notice>}
 <PageTitle title="MCP 接入"><Btn variant="primary" onClick={()=>show('token')}><Plus size={17}/>创建令牌</Btn></PageTitle>
 <section className="card"><div className="card-heading"><h3>我的接入令牌</h3><span>仅继承本人权限</span></div>
 {d.tokens.length?<Table rows={d.tokens} rowKey={r=>r.id} columns={[
 {title:'名称',render:t=><Pair head={t.label} sub={'创建于 '+when(t.created_at)}/>},
 {title:'权限',render:t=>[t.allow_draft&&can('order')&&can('draft')?'查询和起草订单':'查询',...(t.scopes||[]).map(k=>({accio:'Accio 连接',native:'云端技能',playbooks:'技能指南',files:'文件',shop:'店铺',intake:'运营草稿',compute:'云端计算'} as Record<string,string>)[k])].join(' · ')},
 {title:'有效期至',render:t=>when(t.expires_at*1000)},
 {title:'状态',render:t=><StateTag>{!t.enabled?'已撤销':t.expires_at*1000<Date.now()?'已过期':'已启用'}</StateTag>},
 {title:'操作',render:t=>t.enabled&&t.expires_at*1000>Date.now()?pending===t.id?<div className="inline"><Btn variant="danger" className="sm" busy={busy} onClick={()=>revoke(t.id)}>确认撤销</Btn><Btn variant="ghost" onClick={()=>set('')}>取消</Btn></div>:<Btn variant="link" onClick={()=>set(t.id)}>撤销</Btn>:'—'}]}/>:
 <Empty title="还没有接入智能体" help="为每个客户端单独创建令牌，随时可以撤销。"/>}
 </section>
 <section className="card spaced info-card"><div className="card-heading"><h3>接入{d.site==='cloud'?'云端':'本机'}工作区</h3><Plug size={18}/></div>
 <div className="info-body">
 <p>用项目内的 <code>agent/server.py --backend api</code> 启动标准输入输出服务。为客户端设置以下环境变量。</p>
 <div className="codebox"><code>JUNRU_API_BASE={location.origin}/api/v1<br/>JUNRU_API_TOKEN=填写创建后显示的令牌</code><Btn variant="ghost" onClick={()=>copy(location.origin+'/api/v1').then(()=>notice('已复制 API 地址')).catch(()=>notice('请手动复制地址',true))}><Clipboard size={15}/>复制地址</Btn></div>
 {d.site==='cloud'&&!d.public&&<p>此地址经本机专用通道访问云端试用站。部署在其他电脑或服务器上的客户端需要使用各自能访问的工作区地址。</p>}
 {can('accio')&&<p>为令牌勾选「Accio」后，外部 MCP 客户端可翻页发现平台工具。若客户端一次加载所有工具，可加 <code>--compact-catalog</code> 按需检索。</p>}
 <Notice>工具清单随表权限和令牌更新。请先选定同名客户，再用客户编号查订单和回款。起草的订单需本人在「录入草稿」里核对确认。</Notice>
 </div></section>
 <ToolCatalog/></>
}