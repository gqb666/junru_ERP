import {useEffect,useRef,useState} from 'react'
import {Check,Clipboard,LockKeyhole,Plus,ShieldCheck} from 'lucide-react'
import {AnyRow,api,asMsg,copy,fresh,Panel,pickPolicy,scopes,Store,useApp,Role} from './domain'
import {Body} from './Panels'
import {Btn,Field,FormSection,Input,KeyValue,Notice,Pair,Select,StateTag,Tabs} from './ui'
function seed({data:d,can}:Store,p:Panel):AnyRow{
 const id=p.id,scope=p.payload?.scope as string
 if(p.kind==='provider'){
  const r=d.providers.find(i=>i.id===id)
  return {id,name:r?.name||'',base_url:r?.base_url||'',models:r?.models.join('\n')||'',enabled:r?.enabled??true,vision:r?.vision||false,
     version:r?.version,api_key:'',clear_key:false}
 }
 if(p.kind==='policy'){
  const r=d.rules.find(i=>i.scope===scope&&i.scope_id===id)
  const service=d.providers.find(i=>i.enabled&&i.id===r?.provider_id)||d.providers.find(i=>i.enabled)
  const mode=r?.mode==='off'||r?.mode==='inherit'?r.mode:'remote'
  return {scope,scope_id:id,version:r?.version,mode,provider_id:service?.id||'',
   model:r?.mode==='remote'&&r.provider_id===service?.id?r.model:service?.models[0]||'',quota:r?.quota??0}
 }
 if(p.kind==='department'){
  const dep=d.departments.find(i=>i.id===id)
  return {id,name:dep?.name||'',version:dep?.version}
 }
 if(p.kind==='user'){
  const u=d.users.find(i=>i.id===id)
  return {id,version:u?.version,username:u?.username||'',name:u?.name||'',role:u?.role||'sales',department_id:u?.department_id||'sales',
   team:u?.team||'一组',password:'',enabled:u?.enabled??true}
 }
 if(p.kind==='token')return {label:'',days:7,allow_draft:false,scopes:[]}
 return {password:'',current:'',again:''}
}
function endpoint(value:string):string{
 const raw=value.trim().replace(/\/+$/,'').replace(/\/(?:chat\/completions|models)$/,'')
 if(!/^https?:\/\//i.test(raw)||/[\s\\?#]/.test(raw))return ''
 try{
  const u=new URL(raw)
  const local=['127.0.0.1','[::1]','localhost'].includes(u.hostname)
  if(u.username||u.password||raw.includes('@')||(!local&&(!u.hostname.includes('.')&&!u.hostname.startsWith('[')||u.hostname.endsWith('.'))))return ''
  return u.origin+(u.pathname==='/'?'/v1':u.pathname.replace(/\/+$/,''))
 }catch{return ''}
}
export function SettingsForm({panel:p}:{panel:Panel}){
 const ctx=useApp(),{data:d,show,close,can,submit,notice,refresh,go}=ctx
 const [v,set]=useState<AnyRow>(()=>seed(ctx,p)),[busy,start]=useState(false),[err,fail]=useState(''),[secret,reveal]=useState('')
 const [key,make]=useState(fresh)
 const k=p.kind
 const my=d.identity,org=d.departments.find(t=>t.id===p.id),user=d.users.find(u=>u.id===p.id)
 const provider=d.providers.find(r=>r.id===p.id)
 const prevent=k==='user'&&user&&(user.role==='owner'||user.id===my.id||my.role!=='owner'&&user.role==='admin')
 const [fetching,browse]=useState(false),[available,models]=useState<string[]>([])
 const [modelError,setModelError]=useState(''),[addressReady,setAddressReady]=useState(false)
 const request=useRef(0),timer=useRef<number|undefined>(undefined),keyAddress=useRef('')
 const base=k==='provider'?endpoint(v.base_url):''
 const [approval,approve]=useState('')
 const plain=!!base&&base.startsWith('http://')&&!['127.0.0.1','[::1]','localhost'].includes(new URL(base).hostname)
 const requireConsent=plain&&approval!==base
 const transport=()=>({base_url:base,http_approval:plain&&approval===base?base:undefined})
 const addressChanged=!!provider?.has_key&&endpoint(provider.base_url)!==base
 const needsNewKey=addressChanged&&!v.api_key?.trim()&&!v.clear_key
 function invalidate(){
  window.clearTimeout(timer.current)
  request.current++
 }
 useEffect(()=>()=>invalidate(),[])
 async function loadModels(){
   if(busy||fetching||!base||needsNewKey||requireConsent)return
   invalidate()
   const current=request.current
   if(v.api_key.trim())keyAddress.current=base
   browse(true);fail('');setModelError('');models([])
   try{
    const r=await api<{models:string[]}>('admin/models',{id:v.id,version:v.version,...transport(),api_key:v.api_key.trim(),clear_key:v.clear_key})
    if(request.current!==current)return
    models(r.models)
    if(!r.models.length)setModelError('服务没有返回模型，请核对地址或手动填写模型 ID。')
   }catch(e){if(request.current===current)setModelError(asMsg(e))}
   finally{if(request.current===current)browse(false)}
 }
 useEffect(()=>{
  if(k!=='provider'||!addressReady||!base||!v.api_key.trim()||v.clear_key||requireConsent)return
  timer.current=window.setTimeout(()=>void loadModels(),700)
  return ()=>window.clearTimeout(timer.current)
 },[k,base,addressReady,v.base_url,v.api_key,v.clear_key,requireConsent])
 function allowHTTP(enable:boolean){
  invalidate();browse(false);models([]);setModelError('');fail('');make(fresh())
  approve(enable?base:'')
  if(enable)setAddressReady(true)
 }
 function patch(x:AnyRow){
  if('base_url' in x||'api_key' in x||'clear_key' in x){
   invalidate();browse(false);models([]);setModelError('')
   if('base_url' in x){
    approve('')
    // If the key was entered first, only a pasted URL or a completed edit may start discovery.
    setAddressReady(x.base_url.trim().length>0&&Math.abs(x.base_url.length-v.base_url.length)>1)
    if(keyAddress.current&&keyAddress.current!==endpoint(x.base_url)){
     x={...x,api_key:''}
     keyAddress.current=''
     setModelError('服务地址已更改，请重新输入 API Key。')
    }
   }else if('api_key' in x){
    keyAddress.current=x.api_key.trim()?base:''
    if(base)setAddressReady(true)
   }
  }
  set({...v,...x});fail('');make(fresh())
 }
 const prop=(name:string)=>({value:v[name],on:(val:string)=>patch({[name]:val})})
 const check=(name:string)=>({type:'checkbox',checked:!!v[name],onChange:(e:React.ChangeEvent<HTMLInputElement>)=>patch({[name]:e.target.checked})})
 async function save(e:React.FormEvent){
  e.preventDefault()
  if(prevent||busy||secret)return
  if(k==='provider'&&(!base||requireConsent||needsNewKey)){
   fail(!base?'请核对服务地址':requireConsent?'先确认是否允许此地址使用 HTTP':'请重新填写 API Key')
   return
  }
  start(true);fail('')
  try{
    if(k==='password'){
     if(v.again!==v.password)throw Error('两次输入的新密码不一致')
     const res=await api('session/password',{current:v.current,password:v.password})
     await refresh();notice(res.message)
    }else if(k==='token'){
     const res=await api('agent/token',v);reveal(res.token);void refresh();return
    }else{
     let payload={...v}
     if(k==='provider')payload={...v,...transport(),models:v.models.split(/[,，\n]/).map((i:string)=>i.trim()).filter(Boolean)}
     if(k==='policy')payload.quota=Number(v.quota||0)
     const result=await submit(k==='policy'?'rule':k,payload,key)
     if(k==='provider'&&!p.id){close();show('provider',result.id,{created:true});return}
    }
    close(false,true)
  }catch(e){fail(asMsg(e))}finally{start(false)}
 }
 const target=v.scope==='global'?'所有未单独分配的成员':user?.name||org?.name
 const enabled=d.providers.filter(i=>i.enabled)
 const service=enabled.find(i=>i.id===v.provider_id)
 const label=k==='token'?'创建令牌':k==='password'?'更新密码':k==='policy'?'保存分配':'保存'
 if(secret)return <Body actions={<Btn variant="primary" onClick={()=>close()}>已保存，关闭</Btn>}>
   <Notice kind="warn">令牌仅显示一次，请存入你使用的智能体客户端的安全配置中。</Notice>
   <div className="secret-code"><code>{secret}</code>
   <Btn onClick={()=>copy(secret).then(()=>notice('令牌已复制')).catch(()=>notice('请手动复制令牌',true))}><Clipboard size={15}/>复制令牌</Btn></div>
 </Body>
 if(p.payload?.created)return <Body actions={<><Btn onClick={()=>close()}>稍后分配</Btn><Btn variant="primary" onClick={()=>{close();show('policy','all',{scope:'global'})}}>设置全局模型</Btn></>}>
  <Notice kind="ok">服务已保存。可在模型服务页测试连接，或在模型分配页为部门、成员指定模型。</Notice>
  <KeyValue rows={[['服务',provider?.name],['Base URL',provider?.base_url],['模型',provider?.models.join(' / ')]]}/>
 </Body>
 return <form className="panel-form" onSubmit={save}><Body error={err}
 actions={<><Btn variant="ghost" onClick={()=>close()} disabled={busy}>{prevent?'关闭':'取消'}</Btn>{!prevent&&<Btn variant="primary" busy={busy} type="submit" disabled={requireConsent||needsNewKey||k==='policy'&&v.mode==='remote'&&!service} reason={requireConsent?'请先核对 HTTP 服务地址':needsNewKey?'更换服务地址后需重新填写密钥':'请先选择可用模型服务'}><Check size={16}/>{label}</Btn>}</>}>
 {k==='provider'&&<>
  <div className="form-grid">
   <Field label="服务名称" required wide><Input {...prop('name')} placeholder="例如 公司模型服务" maxLength={80}/></Field>
   <Field label="Base URL" required wide hint={base?'模型列表地址　'+base+'/models':'只填主机和端口时自动补上 /v1。'}><Input {...prop('base_url')} onBlur={()=>setAddressReady(true)} type="url" placeholder="https://api.example.com/v1" spellCheck={false}/></Field>
   <Field label="API Key" wide hint={provider?.has_key?'密钥已加密保存，更换地址后需重新输入。':plain?'确认传输方式后将自动获取模型列表。':'填完地址和密钥后，将自动向该服务获取模型列表。'}>
    <Input {...prop('api_key')} autoComplete="new-password" type="password" disabled={v.clear_key} placeholder={provider?.has_key?'已加密 · 留空不更改':'输入密钥'}/>
   </Field>
   {provider?.has_key&&<label className="checkbox wide"><input {...check('clear_key')} onChange={e=>patch({clear_key:e.target.checked,api_key:''})}/>清除已保存的密钥</label>}
   {plain&&<div className="wide"><Notice kind="warn">
    HTTP 会明文传输密钥和提交的业务内容。建议优先使用 HTTPS。
    <label className="checkbox" style={{marginTop:8}}><input type="checkbox" checked={!requireConsent} onChange={e=>allowHTTP(e.target.checked)}/><span>允许此地址使用 HTTP<br/><b>{base}</b></span></label>
   </Notice></div>}
   <div className="wide between"><b>可用模型</b><Btn variant="link" busy={fetching} disabled={!base||busy||needsNewKey||requireConsent} reason={!base?'请填写服务地址':requireConsent?'请先核对 HTTP 服务地址':needsNewKey?'新地址需重新输入密钥':'正在保存设置'} onClick={()=>void loadModels()}>{fetching?'正在获取模型…':'从服务获取模型'}</Btn></div>
   <div className="wide" aria-live="polite" hidden={!modelError&&!available.length&&!needsNewKey&&(!v.base_url||!!base||!addressReady)}>
    {modelError||needsNewKey||!base?<Notice kind="warn">{modelError||(needsNewKey?'请重新输入密钥，原密钥不会发往新地址。':'请填写完整的 HTTP 或 HTTPS 服务地址。')}</Notice>:
     <small>已获取 {available.length} 个模型，选择后会加入可选列表。</small>}
   </div>
   {!!available.length&&<Field label="从模型列表添加" wide>
    <Select value="" placeholder="选择一个或多个模型" items={available.filter(m=>!v.models.split(/[,，\n]/).map((s:string)=>s.trim()).includes(m))}
     on={val=>{if(val)patch({models:[v.models.trim(),val].filter(Boolean).join('\n')})}}/>
   </Field>}
   <Field label="可选模型 ID" required wide hint="每行一个，或用逗号分隔。">
    <textarea className="control" rows={4} value={v.models} onChange={e=>patch({models:e.target.value})} placeholder="填写服务商提供的模型 ID" spellCheck={false}/>
   </Field>
   <label className="checkbox"><input {...check('vision')}/>支持图片识别</label>
   <label className="checkbox"><input {...check('enabled')}/>启用服务</label>
  </div>
  <Notice>仅发送使用人选择并确认的材料。请确认服务地址可信，密钥保存后不再回显。</Notice>
 </>}
 {k==='policy'&&<>
  <div className="context-bar"><Pair head={target} sub={scopes[v.scope]}/><ShieldCheck size={19}/></div>
  <div className="form-grid">
   <Field label="使用方式" wide><Select {...prop('mode')} items={[...(v.scope==='global'?[]:[['inherit','跟随上级设置'] as [string,string]]),['remote','指定模型服务'],['off','停用智能录入']]}/></Field>
   {v.mode==='remote'&&service&&<>
    <Field label="模型服务" wide><Select value={v.provider_id} on={provider_id=>patch({provider_id,model:enabled.find(i=>i.id===provider_id)?.models[0]||''})} items={enabled.map(i=>[i.id,i.name])}/></Field>
    <Field label="使用的模型" wide><Select {...prop('model')} items={service.models}/></Field>
    <Field label="每日限额" wide hint="单位为每人每日请求次数。0 表示不限，调用失败也占用一次。"><Input type="number" min={0} max={100000} {...prop('quota')}/></Field>
   </>}
  </div>
  {v.mode==='remote'&&!service?<Notice kind="warn">请先在模型服务中添加并启用一个服务。</Notice>:
    <Notice>{v.mode==='off'?'该范围成员不能使用智能录入，手工业务权限保留。':'个人指定优先于部门，部门优先于全局。已生成的草稿不会被新模型覆盖。'}</Notice>}
 </>}
 {k==='department'&&<Field label="部门名称" required><Input {...prop('name')} maxLength={64} placeholder="输入部门名称"/></Field>}
 {k==='user'&&<>
  {prevent&&user?<KeyValue rows={[
   ['姓名',user.name],['登录名',user.username],['所属部门',d.departments.find(dep=>dep.id===user.department_id)?.name],
   ['分组',user.team],['角色',d.roles[user.role]],['账号状态',user.enabled?'已启用':'已停用']
  ]}/>:<fieldset className="form-grid">
   <Field label="姓名" required><Input {...prop('name')} placeholder="成员姓名"/></Field><Field label="登录名" required><Input {...prop('username')} disabled={!!user} autoComplete="off" placeholder="英文开头，如 linxiao"/></Field>
   <Field label="所属部门" required><Select {...prop('department_id')} items={d.departments.map(o=>[o.id,o.name])}/></Field>
   <Field label="分组" required><Input {...prop('team')} list="all-groups" placeholder="如 一组"/><datalist id="all-groups">{Array.from(new Set(d.users.map(u=>u.team))).map(x=><option key={x}>{x}</option>)}</datalist></Field>
   <Field label="角色" wide><Select {...prop('role')} items={Object.entries(d.roles).filter(([id])=>id==='owner'?user?.role==='owner':id!=='admin'||my.role==='owner'||!!prevent).map(([role,name])=>[role,name])}/></Field>
   {!prevent&&<Field label={user?.can_login?'重置临时密码':'首次登录密码'} wide required={!user} hint="至少 10 位。用户首次登录或重置后须修改。"><Input type="password" {...prop('password')} autoComplete="new-password" placeholder={user?.can_login?'留空不修改':'设置后成员可登录'}/></Field>}
   <label className="checkbox wide"><input {...check('enabled')}/>账号启用</label>
  </fieldset>}
  {user&&<FormSection title="智能录入" extra={<Btn variant="link" onClick={()=>show('policy',user.id,{scope:'user'})}>单独设置模型</Btn>}><KeyValue rows={[['生效模型',pickPolicy(d,user)?.model],['来源',scopes[pickPolicy(d,user)?.scope||'global']]]}/></FormSection>}
  {prevent&&user?.id===my.id?<Btn onClick={()=>show('password')}><LockKeyhole size={15}/>设置个人密码</Btn>:<Notice>更改账号会让已有会话和 MCP 令牌失效。业务范围按角色和销售分组控制。</Notice>}
 </>}
 {k==='password'&&<>
  <div className="form-grid">
  {my.has_password&&<Field label="原密码" wide><Input {...prop('current')} type="password" autoComplete="current-password"/></Field>}
  <Field label="新密码" wide required><Input {...prop('password')} placeholder="至少 10 个字符" type="password" autoComplete="new-password"/></Field>
  <Field label="确认新密码" wide required><Input {...prop('again')} type="password" autoComplete="new-password"/></Field>
  </div><Notice>登录名为 {my.username}。改密后其他设备上的会话和原有 MCP 令牌将失效。</Notice></>}
 {k==='token'&&<>
  <div className="form-grid">
   <Field label="接入名称" wide required><Input {...prop('label')} placeholder="例如 销售查询助手"/></Field>
   <Field label="令牌有效期" wide><Select value={String(v.days)} on={n=>patch({days:Number(n)})} items={[['1','24 小时'],['7','7 天'],['30','30 天']]}/></Field>
   {can('order')&&can('draft')&&<label className="checkbox wide"><input {...check('allow_draft')}/>允许起草订单，仍需本人确认</label>}
   {Object.entries({accio:'平台工具，检索可用工具并提交业务操作审批。读店铺需同时勾选店铺权限',playbooks:'检索和读取获授权的技能指南',native:'运行已审核的云端技能，结果存入我的文件。处理附件和下载需另选文件权限',intake:'起草询盘和历史群报单，仍需本人确认',files:'读写个人文件、制作图表和 Excel',shop:'读取已授权的 1688 店铺数据',compute:'在云端隔离环境执行 Python'}).map(([key,title])=>{
    const allowed=key==='native'?d.mcp_catalog?.some(t=>t.mode==='云端技能'):key==='intake'?can('draft')&&(can('inquiry')||can('slip')):can(key as 'accio'|'shop'|'compute'|'files')
    const selected:string[]=v.scopes||[]
    return allowed&&<label className="checkbox wide" key={key}><input type="checkbox" checked={selected.includes(key)} onChange={e=>patch({scopes:e.target.checked?[...selected,key]:selected.filter(k=>k!==key)})}/>{title}</label>
   })}
  </div><Notice>默认只读。密钥创建后仅显示一次，不提供数据库登录信息。</Notice></>}
 </Body></form>
}