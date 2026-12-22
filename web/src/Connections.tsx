import {useEffect,useRef,useState} from 'react'
import {ArrowUpRight,Check,ChevronLeft,ChevronRight,Cloud,Link2,Link2Off,Monitor,MoreHorizontal,Plus,RefreshCw,Search,ShieldCheck,Store} from 'lucide-react'
import {api,asMsg,useApp,when,type AnyRow} from './domain'
import {Btn,Empty,Field,FormError,Input,Notice,PageTitle,Select,Spin,StateTag,Tabs,useAway} from './ui'
import {WorkDialog} from './Operations'
import './connections.css'

type Account={ref:string;mask:string;company:string;seller:boolean|null;suggested:string}
type Link=Account&{shared:boolean;updated:string;stale:boolean}
type Merchant={store:string;binding:Link|null}
type Job={id:string;name:string;state:string;actor:string;title:string;params:AnyRow;store:string;summary:string;at:string}
type Status={version:string;configured:boolean;available:boolean;expired:boolean;checked:string;environment:'cloud'|'desktop';shops:Merchant[];accounts:Account[];can_review:boolean;requests:Job[]}
type Flow={flow:string;kind:'login'|'store';url?:string}
type Action={shop:Merchant;decision:'share'|'release'|'bind'|'add';shared:boolean}
type Mode='read'|'review'|'managed'
type Service={name:string;description:string;mode:Mode;hint:boolean;schema_json?:string}
type Catalog={total:number;directory:number;items:Service[]}
const modes:Record<Mode,string>={read:'只读查询',review:'需确认',managed:'专用入口'}
function State({mode}:{mode:Mode}){
 return <StateTag tone={mode==='read'?'green':mode==='review'?'amber':'gray'}>{modes[mode]}</StateTag>
}
// Keep exact API names and upstream text in the technical details.
function catalogLabel(name:string,description:string){
 const neutral=description.replace(/accio(?:[ -]?work)?/ig,'平台')
 if(!/accio/i.test(name))return [name,neutral]
 const short=neutral.split(/[。；：:\n]/).find(part=>part.trim().length>=4)?.trim()
 return [short?.slice(0,42)||'平台工具',neutral]
}

function Directory(){
 const [q,setQ]=useState(''),[mode,choose]=useState(''),[offset,skip]=useState(0),[version,bump]=useState(0)
 const [data,set]=useState<Catalog>(),[loading,wait]=useState(true),[err,fail]=useState(''),[tool,view]=useState<Service>()
 const stamp=useRef(0),limit=12
 useEffect(()=>{
  let active=true
  const request=new AbortController()
  wait(true)
  const timer=window.setTimeout(()=>{
    const force=version!==stamp.current
    stamp.current=version
    void api<Catalog>('commerce/catalog',{query:q.trim(),mode,offset,limit,refresh:force},request.signal).then(r=>{
      if(active){set(r);fail('')}
    }).catch(e=>{if(active){fail(asMsg(e));set(undefined)}}).finally(()=>{if(active)wait(false)})
  },q?220:10)
  return()=>{active=false;request.abort();clearTimeout(timer)}
 },[q,mode,offset,version])
 async function details(t:Service){
   if(loading)return
   wait(true);fail('')
   try{view(await api<Service>('commerce/catalog',{name:t.name}))}catch(e){fail(asMsg(e))}finally{wait(false)}
 }
 const total=data?.total||0
 const schema=tool?.schema_json?JSON.parse(tool.schema_json):{}
 return <div className="jr-directory">
  <div className="jr-paths">
   <label className="jr-search"><Search size={16}/><Input aria-label="搜索平台工具" placeholder="输入业务关键词或工具名" value={q} maxLength={96} on={x=>{setQ(x);skip(0)}}/></label>
   <Select aria-label="调用方式" value={mode} items={Object.entries(modes)} on={x=>{choose(x);skip(0)}} placeholder="全部方式"/>
   <Btn variant="ghost" disabled={loading} onClick={()=>{skip(0);bump(x=>x+1)}}><RefreshCw size={15}/>更新目录</Btn>
  </div>
  <FormError value={err}/>
  {data&&<div className="jr-pager"><span aria-live="polite">共 {data.directory.toLocaleString('zh-CN')} 项，匹配 {total.toLocaleString('zh-CN')} 项 {loading&&<Spin/>}</span>
  <div className="actions"><Btn aria-label="上一页工具" disabled={!offset||loading} onClick={()=>skip(offset-limit)}><ChevronLeft size={15}/></Btn>
   <span>{total?Math.floor(offset/limit)+1:0} / {Math.ceil(total/limit)}</span>
   <Btn aria-label="下一页工具" disabled={loading||offset+limit>=total} onClick={()=>skip(offset+limit)}><ChevronRight size={15}/></Btn></div></div>}
  {!data&&loading&&<div className="jr-fetch"><Spin/>正在同步平台目录</div>}
  {data&&!loading&&!total&&<Empty title="没有匹配的工具" help="换个关键词，或清除调用方式的筛选。"/>}
  {data?.items.map(t=>{
   const [label,summary]=catalogLabel(t.name,t.description)
   return <button key={t.name} type="button" className="jr-tool-line" disabled={loading} onClick={()=>void details(t)}>
    <span><b>{label}</b>{label!==summary&&<small>{summary}</small>}</span><State mode={t.mode}/><ChevronRight size={16}/>
  </button>})}
  {tool&&<WorkDialog title="工具详情" close={()=>view(undefined)}>
    <div className="jr-provider-detail">
     <State mode={tool.mode}/><b>{tool.name}</b><p>{tool.description}</p>
     <Notice>{tool.mode==='read'?'仅查询授权店铺的汇总指标。连接由系统选择。':tool.mode==='review'?'实际调用前需核对参数并由超级管理员确认。是否能完成取决于平台授权。':'此工具涉及授权或系统能力，请在相应平台或专用页面操作。'}</Notice>
     <h3>业务参数</h3>
     {Object.keys(schema.properties||{}).length?<dl>{Object.entries(schema.properties as AnyRow).map(([k,v])=><div key={k}><dt>{k}{schema.required?.includes(k)?' *':''}</dt><dd>{v.description||v.type||'—'}</dd></div>)}</dl>:<small>{schema.truncated?'参数较多，请通过工具详情接口核对。':'没有可手动填写的业务参数'}</small>}
    </div>
  </WorkDialog>}
 </div>
}

function ShopActions({shop,disabled,share,connected,edit}:{shop:Merchant;disabled:boolean;share:boolean;connected:boolean;edit:(shop:Merchant,d:Action['decision'])=>void}){
 const [open,set]=useState(false)
 const area=useAway(open,()=>set(false))
 const bound=shop.binding
 return <div className="jr-shop-actions">
   {connected&&(!bound||bound.stale)&&<Btn variant="soft" disabled={disabled} onClick={()=>edit(shop,'bind')}>关联店铺</Btn>}
   {bound&&<>
    {share&&<button type="button" className="jr-shop-switch" role="switch" aria-label={shop.store+' 智能体查询'} aria-checked={bound.shared}
      disabled={disabled||!bound.shared&&(!connected||bound.stale)} onClick={()=>edit(shop,'share')}>
       <span>智能体查询</span><i aria-hidden="true"/></button>}
    <div className="jr-shop-pop" ref={area}>
      <button type="button" className="jr-more" aria-label={shop.store+' 更多操作'} aria-expanded={open} disabled={disabled} onClick={()=>set(v=>!v)}><MoreHorizontal size={18}/></button>
      {open&&<div className="jr-popup-actions"><button type="button" onClick={()=>{set(false);edit(shop,'release')}}><Link2Off size={15}/>解除关联</button></div>}
    </div>
   </>}
 </div>
}

function openWindow(){
 const tab=window.open('about:blank','_blank')
 if(tab){
  tab.opener=null
  tab.document.title='正在打开授权页'
  tab.document.body.textContent='正在准备授权页面，请稍候…'
  tab.document.body.style.cssText='font:17px system-ui;color:#153746;margin:10vh 8vw'
 }
 return tab
}
export function Connections(){
 const {data,refresh,notice,can,go}=useApp()
 const key='jr-provider-'+data.identity.id
 const [model,set]=useState<Status>(),[tab,select]=useState('accounts'),[busy,wait]=useState(''),[err,fail]=useState('')
 const [action,act]=useState<Action>(),[account,pick]=useState(''),[job,review]=useState<Job>()
 const [removal,remove]=useState<Account>()
 const [loginGuide,guide]=useState(false)
 const [confirmed,confirm]=useState(false),[alias,label]=useState('')
 const [flow,watch]=useState<Flow|undefined>(()=>{
   try{const f=JSON.parse(sessionStorage.getItem(key)||'null')
    return f&&typeof f.flow==='string'&&f.until>Date.now()?{kind:f.kind,flow:f.flow}:undefined
   }catch{return}
 })
 const active=useRef(true),last=useRef(0),request=useRef<AbortController|null>(null)
 function done(){sessionStorage.removeItem(key);watch(undefined)}
 async function load(notify=false){
   const version=++last.current
   request.current?.abort()
   request.current=new AbortController()
   const r=await api<Status>('commerce/state',undefined,request.current.signal)
   if(active.current&&last.current===version)set(r)
   if(notify)await refresh()
 }
 useEffect(()=>{
   active.current=true
   void load().catch(e=>{if(active.current)fail(asMsg(e))})
   return()=>{active.current=false;request.current?.abort()}
 },[])
 useEffect(()=>{
   if(!flow)return
   let stale=false,timer=0
   const check=async()=>{
     try{
      const result=await api('commerce/poll',{flow:flow.flow})
      if(stale)return
      if(result.status==='pending'){timer=window.setTimeout(check,2000);return}
      done();fail('');await load(true)
      if(result.status==='done')notice(result.message||'授权完成，已重新核对店铺')
     }catch(e){if(!stale){done();fail(asMsg(e));void load().catch(()=>{})}}
   }
   timer=window.setTimeout(check,1300)
   return()=>{stale=true;clearTimeout(timer)}
 },[flow])
 async function start(kind:Flow['kind']){
   if(busy||flow)return
   if(data.public&&kind==='login'){fail('');guide(true);return}
   const popup=openWindow()
   fail('');wait(kind)
   try{
     const r=await api<Required<Flow>>('commerce/start',{kind})
     const url=new URL(r.url)
     if(url.protocol!=='https:'||url.username||url.password||url.host!==(kind==='login'?'www.accio.com':'member.1688.com'))throw new Error('无法核对授权网址。')
     sessionStorage.setItem(key,JSON.stringify({kind,flow:r.flow,until:Date.now()+320000}))
     watch(r)
     if(popup&&!popup.closed)popup.location.replace(r.url)
   }catch(e){popup?.close();fail(asMsg(e))}finally{wait('')}
 }
 async function perform(name:string,payload:AnyRow,message:string){
   if(busy)return
   fail('');wait(name)
   try{
     const r=await api('commerce/'+name,payload)
     if(name==='poll')done()
     act(undefined);review(undefined);remove(undefined);await load(true);notice(name==='review'?r.summary:message)
   }catch(e){fail(asMsg(e));if(name==='poll')done();void load().catch(()=>{})}
   finally{wait('')}
 }
 function edit(shop:Merchant,decision:Action['decision']){
   fail('');pick('');act({shop,decision,shared:!shop.binding?.shared})
 }
 if(!model)return <><PageTitle title="平台连接"/>{err?<Notice kind="error">{err} <Btn onClick={()=>void load().catch(e=>fail(asMsg(e)))}>重试</Btn></Notice>:<div className="jr-fetch"><Spin/>读取授权状态</div>}</>
 const activeLinks=model.shops.filter(x=>model.configured&&!model.expired&&x.binding&&!x.binding.stale)
 const free=model.accounts.filter(a=>!model.shops.some(s=>s.binding?.ref===a.ref))
 const selected=free.find(x=>x.ref===account)
 const eligible=free.filter(v=>v.seller&&(!v.suggested||v.suggested===action?.shop.store))
 const connected=model.configured&&!model.expired
 const locked=!!busy||!!flow
 const waiting=model.requests.filter(j=>j.state==='待确认').length
 const tabs:[string,string][]=[['accounts','店铺授权'],['catalog','工具目录']]
 if(model.can_review)tabs.push(['requests','操作确认'+(waiting?'（'+waiting+'）':'')])
 return <div className="jr-connect">
  <PageTitle title="平台连接">
    {connected&&<Btn disabled={locked} busy={busy==='sync'} onClick={()=>void perform('sync',{},'已核对平台授权')}><RefreshCw size={15}/>同步授权</Btn>}
    <Btn variant="primary" disabled={!model.available||locked} busy={busy==='store'||busy==='login'} onClick={()=>void start(connected?'store':'login')}>
      {connected?<><Plus size={16}/>新增店铺</>:<><ArrowUpRight size={16}/>{model.expired?'重新授权':'连接平台'}</>}
    </Btn>
  </PageTitle>
  {!action&&!job&&!removal&&!loginGuide&&<FormError value={err}/>}
  <section className="card jr-account">
   <div className="jr-connection-summary">
    <div className="jr-provider-icon"><Link2 size={24}/></div>
    <div className="jr-provider-title"><div><h3>店铺授权</h3><StateTag tone={connected?'green':'amber'}>{!model.available?'组件未安装':model.expired?'授权已过期':connected?'已连接':'待登录'}</StateTag></div>
     <small>{model.environment==='cloud'?<><Cloud size={14}/>云端独立授权</>:<><Monitor size={14}/>本机独立授权</>}
      {model.checked?' · 上次核对 '+when(model.checked):' · 使用官方页面登录'}</small></div>
    {connected&&<Btn disabled={locked} variant="ghost" onClick={()=>void start('login')}>重新授权</Btn>}
   </div>
   {flow&&<div className="jr-connecting" role="status"><Spin/><span>在新标签页完成{flow.kind==='store'?'店铺授权':'登录'}，完成后这里会自动更新。</span>
    {flow.url&&<a href={flow.url} rel="noreferrer" target="_blank">打开授权页 ↗</a>}
    <Btn variant="link" disabled={!!busy} onClick={()=>void perform('poll',{flow:flow.flow,cancel:true},'已取消等待')}>取消等待</Btn></div>}
   {!model.available?<div className="jr-quiet">请在当前环境安装并核对独立客户端。无需在此输入密码或密钥。</div>:
    !connected&&!flow&&<div className="jr-quiet">{model.expired?'再次登录后会重新核对商家身份。':'首次登录后会同步账号下的 1688 商家授权。'}</div>}
  </section>
  <section className="card jr-connections">
   <div className="tabbar"><Tabs value={tab} on={x=>{fail('');select(x);if(x==='requests')void load().catch(e=>fail(asMsg(e)))}} items={tabs}/>
    {tab==='accounts'&&<span className="muted">{activeLinks.length} / {model.shops.length} 家已关联</span>}
    {tab==='requests'&&<Btn variant="link" onClick={()=>void load().catch(e=>fail(asMsg(e)))}>刷新</Btn>}
   </div>
   {tab==='accounts'&&<>
    {model.shops.map(s=><div key={s.store} className="jr-connection-row">
      <div className="jr-shop-brand"><span className="jr-shop-sign"><Store size={18}/></span><b>{s.store}</b></div>
      <div className="jr-connection-identity">{s.binding?<><span>{s.binding.company}</span><small>{s.binding.mask}{(s.binding.stale||!connected)&&' · 需要核对授权'}</small></>:<span className="muted">尚未关联商家</span>}</div>
      <ShopActions shop={s} disabled={locked} share={can('shop')&&data.identity.role==='owner'} connected={connected} edit={edit}/>
    </div>)}
    {free.length>0&&<div className="jr-unused"><b>未关联的授权</b>{free.map(a=><div key={a.ref}><span>{a.company}　{a.mask}</span>
      <small>{a.seller===false?'非商家账号，无法绑定':a.seller?a.suggested?'可能对应 '+a.suggested:'待选择店铺':'暂未核实身份'}</small>
      {a.seller===false&&<Btn variant="ghost" disabled={locked} onClick={()=>{fail('');remove(a)}}>移除</Btn>}
      {a.seller&&connected&&<Btn variant="link" disabled={locked} onClick={()=>{pick(a.ref);label('');fail('');act({shop:{store:'1688',binding:null},decision:'add',shared:false})}}>关联为新店</Btn>}</div>)}</div>}
   </>}
   {tab==='catalog'&&(connected?<Directory/>:<Empty title="登录后同步可用工具" help="支持按业务关键词、工具名及调用方式筛选。"/>)}
   {tab==='requests'&&model.can_review&&(model.requests.length?model.requests.map(i=><div className="jr-task-line" key={i.id}>
     <div><b>{i.name}</b><small>{i.actor} · {i.store||'当前平台账号'} · {when(i.at)}</small></div>
     <StateTag>{i.state}</StateTag><Btn variant="link" disabled={locked} onClick={()=>{confirm(false);review(i);fail('')}}>{i.state==='待确认'?'核对操作':'查看结果'}</Btn>
    </div>):<Empty title="暂无待确认操作" help="智能体提交的外部业务操作在这里核对。申请 10 分钟内有效。"/>)}
  </section>
  {tab==='accounts'&&<div className="jr-connection-foot"><ShieldCheck size={16}/>授权仅在当前环境生效。解除关联会停止君如协同的调用，平台授权仍可在原平台管理。
    {can('shop')&&<Btn variant="link" onClick={()=>go('stores')}>查看店铺数据 <ArrowUpRight size={14}/></Btn>}</div>}
  {loginGuide&&<WorkDialog title="连接云端店铺" close={()=>{guide(false);fail('')}}>
    <div className="jr-provider-detail">
      <p>在管理电脑上双击「打开云端店铺授权.cmd」，在打开的官方页面完成登录。完成后回到这里刷新连接。</p>
      <small>首次登录和重新授权需要管理电脑接收回调。日常查询和新增 1688 店铺都能直接在网页完成。</small>
      <FormError value={err}/>
      <div className="jr-form-buttons">
        <Btn disabled={!!busy} onClick={()=>{guide(false);fail('')}}>关闭</Btn>
        <Btn variant="primary" busy={!!busy} onClick={async()=>{
          wait('check');fail('')
          try{await load(true);guide(false)}catch(e){fail(asMsg(e))}finally{wait('')}
        }}>刷新连接</Btn>
      </div>
    </div>
   </WorkDialog>}
  {removal&&<WorkDialog title="移除非商家授权" close={()=>{if(!busy){remove(undefined);fail('')}}}>
    <div className="jr-provider-detail">
      <b>{removal.company}　{removal.mask}</b>
      <p>从君如协同移除，后续同步会跳过这个账号。原平台的授权保持不变。</p>
      <FormError value={err}/>
      <div className="jr-form-buttons"><Btn disabled={!!busy} onClick={()=>{remove(undefined);fail('')}}>取消</Btn><Btn variant="danger" busy={!!busy}
       onClick={()=>void perform('exclude',{version:model.version,ref:removal.ref},'已移除非商家账号')}>确认移除</Btn></div>
    </div>
   </WorkDialog>}
  {action&&<WorkDialog title={action.shop.store+' · '+(action.decision==='share'?action.shared?'开放查询':'停止共享':action.decision==='add'?'关联为新店':action.decision==='bind'?'关联商家':'解除关联')} close={()=>{if(!busy){act(undefined);fail('')}}}>
    <div className="jr-provider-detail">
     {action.decision==='add'?<>
       <b>{selected?.company}　{selected?.mask}</b>
       <Field label="店铺简称" hint="例如华东二店。保存后在 1688 实查中显示。"><Input aria-label="店铺简称" maxLength={26} value={alias} on={label} placeholder="输入店铺简称"/></Field>
       <Notice>仅为已核实商家建立独立查询入口，不会导入订单或改动历史台账。新店默认关闭共享。</Notice>
      </>:action.decision==='bind'?(eligible.length?<Field label="已授权的商家"><Select value={account} placeholder="请选择商家" on={pick} items={eligible.map(a=>[a.ref,a.company+'  '+a.mask])}/></Field>:<Notice>未找到匹配的商家。请先同步授权，或使用「新增店铺」登录商家账号。</Notice>):
      <><b>{action.shop.binding?.company}　{action.shop.binding?.mask}</b>
       {action.decision==='share'?(action.shared?<Notice kind="warn">开放后，有店铺权限的成员可以查看经营指标。已授权的 MCP 和业务聊天也能查询，聊天时会把相关指标发给配置的模型。</Notice>:<p>停止后，其他成员和智能体将不能查询这家店的经营数据。</p>):
       <p>停止查询这家店的经营数据，不影响其他店铺和已登记的历史数据。</p>}</>}
    <FormError value={err}/>
    <div className="jr-form-buttons"><Btn disabled={!!busy} onClick={()=>{act(undefined);fail('')}}>取消</Btn>
     <Btn busy={!!busy} variant={action.decision==='release'?'danger':'primary'} disabled={action.decision==='bind'&&!account||action.decision==='add'&&alias.trim().length<2}
      onClick={()=>void perform('manage',{version:model.version,store:action.decision==='add'?alias.trim():action.shop.store,ref:account,decision:action.decision,shared:action.shared},'关联设置已更新')}>
     {action.decision==='release'?'确认解除':action.decision==='bind'||action.decision==='add'?'确认关联':action.shared?'确认开放':'确认停止'}</Btn></div>
    </div>
   </WorkDialog>}
   {job&&<WorkDialog title={job.state==='待确认'?'核对平台操作':'平台回复'} close={()=>{if(!busy){review(undefined);fail('')}}}>
    <div className="jr-provider-detail">
     <b>{job.name}</b><span>{job.actor} · {job.store||'当前平台账号'} · {when(job.at)}</span>
     <p>{job.title}</p>
     {job.state==='待确认'?<>
      <pre>{JSON.stringify(job.params,null,2)}</pre>
      <Notice kind="warn">确认后会向外部平台发出真实请求。请逐项核对账号、参数和操作后果。</Notice>
      <label className="jr-agree"><input type="checkbox" disabled={!!busy} checked={confirmed} onChange={e=>confirm(e.target.checked)}/>已核对本次操作和全部参数</label>
      <FormError value={err}/>
      <div className="jr-form-buttons"><Btn disabled={!!busy} onClick={()=>void perform('review',{id:job.id,approve:false},'已拒绝')}>拒绝</Btn>
       <Btn variant="danger" disabled={!confirmed} busy={!!busy} onClick={()=>void perform('review',{id:job.id,approve:true},'已提交')}><Check size={15}/>确认执行一次</Btn></div>
     </>:<pre>{job.summary}</pre>}
    </div>
   </WorkDialog>}
 </div>
}
