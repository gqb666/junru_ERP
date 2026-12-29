import {createContext,useContext} from 'react'

export type Role='owner'|'admin'|'ops'|'sales'|'leader'|'finance'|'manager'
export type Level='hidden'|'read'|'edit'
export type Right='install_skill'|'install_mcp'|'install_cli'|'developer'|'personal'|'shop_chat'|'accio'|'playbooks'|'files'|'compute'|'shop'|'view_ads'|'edit_ads'|'view_online'|'edit_online'|'entry'|'chat'|'library'|'query'|'external'|'skill_create'|'skill_delete'|'no_pages'|'verify_contracts'|'view_orders'|'view_clients'|'view_slips'|'view_contracts'|'edit_contracts'|'view_approval'|'view_plan'|'view_goals'|'view_budgets'|'budget'|'view_drafts'|'slip'|'deals'|'order'|'customer'|'report'|'draft'|'view_inquiries'|'agent'|'inquiry'|'inquiry_review'|'receipt'|'view_cash'|'overview'|'approve'|'plan'|'admin'|'assign'
export type Route='tasks'|'studio'|'agent1688'|'connections'|'ads'|'online'|'files'|'stores'|'chat'|'skills'|'assistant_access'|'empty'|'permissions'|'deals'|'sales'|'inquiries'|'clients'|'cash'|'approval'|'insights'|'drafts'|'agents'|'models'|'staff'|'audit'|'plans'
export type DraftKind='order'|'inquiry'|'slip'
export type AnyRow=Record<string,any>
export type Change=(d:AnyRow)=>void
export interface Staff {id:string;name:string;department_id:string;team:string;enabled:boolean;role:Role;username?:string;can_login?:boolean;must_change?:boolean;version?:number}
export interface RecordBase{id:string;version:number;owner_id:string;team:string}
export type DealFieldsData={won_on?:string;lead_on?:string;store?:string;client_type?:string;address?:string;rate?:string;period_label?:string}
export interface DealCandidate {id:string;date:string;account:string;platform:string;store:string;seller:string;status:string;reason:string}
export interface DealMatch {state:'auto'|'multiple'|'none'|'manual'|'offline'|'hidden'|'stale';selected_id:string;token:string;candidates:DealCandidate[];verified:boolean;actor?:string;at?:string}
export interface DealInfo{match?:DealMatch;extra:DealFieldsData;lead_on?:string;lead_linked:boolean;days:number|null;period_amount:number;estimated_gross:number|null;review:{status?:string;basis?:string;actor?:string;at?:string}}
export interface Order extends RecordBase {
 deal?:DealInfo
 number:string;name:string;customer_id:string;signed_on:string;entered_at?:string;unit:string;payment_terms:string;amount:number;discount:number
 status:string;note?:string;channel?:string;category?:string;origin?:string;inquiry_id?:string;reviewed_at?:string;reviewed_by?:string;review_note?:string
 paid:number;open:number|null;current:number;paid_end:number;due_end:number|null
 lines:{product:string;net:number;gross:number}[]
 payments:{amount:number;posted_on:string;payment_id?:string;number?:string}[]
 changes:{id:string;amount:number;reason:string;actor_id:string;effective_on:string;lines:{product:string;net:number}[]}[]
}
export interface Inquiry extends RecordBase{
 store?:string
 date:string;account:string;platform:string;phone_mask:string;status:string;first_id?:string;reason:string
 customer_id:string;created_by:string;origin:string;assigned:string;conversion?:string
}
export interface Customer extends RecordBase{
 name:string;contact:string;phone_mask:string;source:string;stage:string;bucket:string;acquired_on:string;next_on?:string
}
export interface Payment{
 id:string;version:number;number:string;posted_on:string;payer:string;amount:number;actor_id:string;note:string;original_id?:string
 opening_available?:number;closing_available?:number;unassigned_change?:number;available:number;refundable:number;refunds:string[];splits:{sale_id:string;amount:number}[]
}
export interface Stats{
 sales:number;cash:number;prior_cash:number;advance_cash:number;signed_collected:number;due:number;pending:number;pending_amount:number;approved:number;
 target:number|null;cash_budget:number|null;sales_budget:number|null;products:Record<string,number>;changes:number;overpaid:number
 inquiries:number;effective:number;duplicates:number;invalid:number;uncertain:number;converted:number;repeat:number
 net_received:number;unassigned:number;allocated:number
}
export interface Draft{
 id:string;status:string;origin:string;model_name:string;created_at:string;version:number;count:number;kind:DraftKind
 result?:{ids:string[];statuses:string[]};records?:AnyRow[];warnings?:string[][]
}
export type Mode='remote'|'unconfigured'|'off'|'inherit'|'blocked'
export interface Provider{id:string;version:number;name:string;base_url:string;models:string[];has_key:boolean;vision:boolean;enabled:boolean;verified_at?:string}
export interface Policy{id:string;version:number;mode:Mode;model:string;scope:string;scope_id:string;provider_id?:string;quota:number}
export interface Filter{owner:string;team:string;channel:string}
export const noFilter:Filter={owner:'',team:'',channel:''}
export interface Slip{ id:string;actor_id:string;version:number;origin:string;created_at:string;team:string;row:AnyRow;amount:number;gross:number|null;status:string;order_id?:string }
export interface UsageInfo{prompt_tokens:number;completion_tokens:number;total_tokens:number;cached_tokens:number;reasoning_tokens:number;cache_hit_rate:number;context_window:number}
export interface ChatStep {id:string;assignments?:{title:string;agent:string;status:'running'|'done'|'failed';reads:number}[];title:string;status:'running'|'done'|'error';detail?:string;tool?:string;inspect?:string;duration_ms?:number;model_step?:boolean;partial_result?:boolean;incomplete?:boolean;plan?:{title:string;done:boolean}[];recovered?:boolean;skipped?:boolean;caption?:string;thinking?:string;output?:string;summary?:string;purpose?:string;finding?:string;reply_ms?:number}
export interface ChatSource {title:string;excerpt?:string;url?:string;provider?:string;published_at?:string;draft_id?:string;stores?:string[];buyer?:string;buyers?:string[];file_id?:string;file_kind?:string;tool:string;month:string;period?:string;route?:Route;tab?:string;id?:string;kind?:'order'|'client'|'deal'|'receipt'|'inquiry'}
export interface AttachmentInfo{name:string;kind:string;size?:number;preview?:string}
export interface ResultDetails {turn:string;profile:string;index:number;title:string;count?:number;books?:string[]}
export type Delivery={status:'answered'|'completed'|'delivered'|'partial'|'unknown'|'incomplete';files:number}
export interface LimitsInfo{model_remaining:number;tool_remaining:number;model_limit:number;tool_limit:number}
export interface ChatThread {id:string;project?:string;folder?:string;title:string;updated_at:string;messages:{turn_id?:string;renderKey?:string;delivery?:Delivery;usage?:UsageInfo;limits?:LimitsInfo;incomplete?:string;details?:ResultDetails;media?:Record<string,string>;attachments?:AttachmentInfo[];question:string;answer:string;retryable?:boolean;skill:string;sources:ChatSource[];model?:string;month?:string;steps?:ChatStep[]}[]}
export interface Skill {channel?:'agent1688'|'chat';auto?:boolean;id:string;name:string;description:string;content?:string;tools:string[];status:'草稿'|'已发布'|'已停用'|'回收站';version:number;builtin:boolean;author:string;can_delete:boolean;can_edit:boolean;can_manage:boolean;usable:boolean;reason?:string;updated_at?:string}
export interface AgentSkillOption {id:string;name:string;description:string;channel?:'agent1688'|'chat'|'all';status:string;usable:boolean;source?:string;missing?:string[]}
export interface OutputFile{id:string;name:string;source:string;created:string;size:number;kind:string;folder:string;version:number}
export interface ChartData{title:string;kind:'line'|'bar'|'pie';x:string;y:string;format:string;points:{label:string;value:number}[]}
export interface WorkProduct{file_id:string;name:string;kind:string;size:number}
export type AssetKind='agent'|'skill'|'mcp'
export type AgentChannel='chat'|'agent1688'
export type ToolInfo={name:string;description:string;readonly:boolean}
export type Asset={
 id:string;kind:AssetKind;name:string;resources?:string[];description?:string;content?:string;channel?:AgentChannel;auto?:boolean
 version:number;status:'仅自己'|'已共享'|'已停用'|'回收站';author:string;mine:boolean;updated_at:string
 global_item?:boolean;roles?:Role[];included?:boolean;skills?:string[];connections?:Record<string,string[]>
 protocol?:'sse'|'streamable_http';header_names?:string[];enabled_tools?:string[]
 tools?:ToolInfo[];global_tools?:string[];url?:string;has_token?:boolean;source?:string;transport?:'http'|'https'|'local'
}
export function usableAsset(item:Asset){
 return item.included!==false&&(item.status==='仅自己'||item.status==='已共享')
}
export function personalSkills(d:Snapshot){
 return d.personal.filter(s=>s.kind==='skill'&&usableAsset(s)).map(s=>({id:s.id,name:s.name,
  description:s.description||s.content?.slice(0,70)||'',channel:s.channel,usable:true}))
}
export interface Snapshot{
 personal:Asset[]
 site:'cloud'|'desktop';public?:boolean
 work:{store_actions:{id:string;group:string;title:string;fields:string[];hint:string}[];cloud:'server'|'netcatty'|'offline';stores:{store:string;updated:string;status:string;ledger?:boolean;connected?:boolean;shared?:boolean}[];datasets:{id:string;title:string}[]}
 cash_balance?:{month:string;opening:number;movement:number;closing:number;closing_count:number;current:number;current_count:number}
 ad_tools?:string[];ad_stores?:string[]
 ad_monitor?:{has_archive:boolean;breakdown:AnyRow[];totals:AnyRow;plans:AnyRow[];stores:AnyRow[];tools:AnyRow[];stages:AnyRow[];rows:AnyRow[]}
 online?:{has_archive:boolean;breakdown:AnyRow[];gaps:{store:string;code:string;issue:string;effect:string;next:string}[];totals:AnyRow;stores:AnyRow[];sellers:AnyRow[];weeks:AnyRow[];trend:AnyRow[];comparisons:AnyRow[];sources:{inquiries:boolean;ads:boolean;contracts:boolean}}
 query_concurrency:number
 assistant_policy?:{version:number;concurrency:{default:number;maximum:number;users:Record<string,number>};features:{id:string;title:string;help:string;group:string;action:boolean;locked?:boolean;needs_query?:boolean;channel?:'agent1688';allowed_roles?:Role[]}[];defaults:Record<Role,Record<string,boolean>>;roles:Record<Role,Record<string,boolean>>;users:Record<string,Record<string,boolean>>;manageable:Role[];limits:Record<Role,Record<string,string>>;user_limits:Record<string,Record<string,string>>}
 mcp_catalog?:{id:string;title:string;description:string;fields:string[];required?:string[];category?:string;draft:boolean;mode?:string}[]
 assistant_rights:Right[];skills:Skill[];agent_skills?:AgentSkillOption[];office_skills?:Pick<Skill,'id'|'name'|'description'>[];skill_tools:{id:string;title:string}[];chat_scope:string;shop_chat_scope?:string
  agent_policy?:{full_access:boolean}
  agent_policy_admin?:{full_access:boolean;roles:Role[]}
 access:Record<string,Level>
 permissions?:{version:number,tables:{id:string,title:string,group:string,help?:string}[],defaults:Record<Role,Record<string,Level>>,roles:Record<Role,Record<string,Level>>,manageable:Role[]}
 notes:Record<string,{text:string,version:number,author:string,at:string}>
 contract_orders:Order[];review_orders:Order[];cash_orders:Pick<Order,'id'|'customer_id'|'number'|'unit'|'signed_on'|'status'|'name'|'open'|'amount'|'current'|'paid'|'owner_id'|'team'>[]
 customer_refs:(Pick<Customer,'id'|'name'|'owner_id'|'team'>&Partial<Pick<Customer,'bucket'|'version'|'contact'|'source'>>)[]
 slips:Slip[]
 month:string;today:string;revision:number;storage:string;workspace:{name:string;show_month:string;trial:boolean}
 identity:Staff&{has_password:boolean};users:Staff[];roles:Record<Role,string>;rights:Right[];buckets:string[]
 products:string[];platforms:string[];order_channels:string[];stages:string[];departments:{id:string;name:string;version:number;enabled:boolean}[]
 model:Policy&{provider:string;endpoint:string;plaintext:boolean;vision:boolean;used:number;provider_version:number}
 deal_sources:Record<string,string[]>;conversions:{id:string;inquiry_id:string;signed_on:string;category:string;owner_id:string}[]
 orders:Order[];payments:Payment[];customers:Customer[];inquiries:Inquiry[];drafts:Draft[]
 follows:{id:string;actor_id:string;stage:string;customer_id:string;date:string;created_at:string;content:string}[]
 goals:{id:string;owner_id:string;month:string;target:number;version:number}[]
 budgets:{id:string;month:string;customer_id:string;owner_id:string;bucket:string;sales:number|null;cash:number|null}[]
 totals:Stats;trend:(Stats&{month:string})[];people:(Stats&{owner_id:string;team:string})[];channels:(Stats&{channel:string})[]
 details:(Stats&{customer_id:string;owner_id:string;team:string;bucket?:string})[]
 providers:Provider[];rules:Policy[];audit:{id:string;event:string;actor_id:string;at:string;target:string;detail:string}[]
 usage:{user_id:string;rule_id:string;calls:number;date:string}[]
 tokens:{id:string;enabled:boolean;label:string;expires_at:number;scopes?:string[];allow_draft:boolean;created_at:string}[]
}
export type PanelKind='slip'|'deal'|'order'|'inquiry'|'client'|'receipt'|'newOrder'|'newInquiry'|'newClient'|'newReceipt'|'follow'|'assign'|'reviewInquiry'|'budget'|'change'|'goal'|'provider'|'policy'|'user'|'department'|'token'|'password'|'numbers'|'palette'|'guide'
export interface Panel{kind:PanelKind;id?:string;payload?:AnyRow;key?:string}
export type AssistantIntent={kind?:DraftKind|'auto';draft?:string;sample?:boolean;text?:string;seq:number}
export interface Store{
 data:Snapshot;route:Route;newVersion:boolean;chatMonth:string;go:(r:Route,tab?:string,onEnter?:()=>boolean|void)=>void;tab:string;setTab:(t:string)=>void
 show:(kind:PanelKind,id?:string,payload?:AnyRow)=>void;close:(all?:boolean,saved?:boolean)=>void
 guard:(leave:()=>void,scope?:HTMLElement|null)=>void
 notice:(msg:string,error?:boolean)=>void;can:(r:Right)=>boolean
 refresh:(month?:string,f?:Filter)=>Promise<void>;busy:boolean;filter:Filter
 submit:(action:string,data:AnyRow,key?:string)=>Promise<AnyRow>
 assistant:(kind?:DraftKind|'auto',draft?:string,sample?:boolean,text?:string)=>void;logout:()=>void
 staff:(id?:string)=>string;customer:(id:string)=>string;sellers:Staff[]
}
export const Context=createContext<Store|null>(null)
export function useApp(){const value=useContext(Context);if(!value)throw Error('工作区未初始化');return value}
export class ApiError extends Error{
 constructor(message:string,public status:number,public trace=''){super(message)}
}
export async function api<T=AnyRow>(url:string,d?:AnyRow|FormData,signal?:AbortSignal,receipt?:{actor:string;key:string;revision?:number}):Promise<T>{
 let response:Response
 try{
  const form=d instanceof FormData
  response=await fetch('/api/'+url,{method:d?'POST':'GET',cache:'no-store',credentials:'same-origin',
   headers:{'X-Junru':'workspace',...(receipt?{'Idempotency-Key':receipt.key,'X-Junru-Actor':receipt.actor}:{}),...(!form&&d?{'Content-Type':'application/json'}:{})},body:form?d:d?JSON.stringify(d):undefined,signal:signal?AbortSignal.any([AbortSignal.timeout(85000),signal]):AbortSignal.timeout(85000)})
 }catch{throw new ApiError('暂时无法连接君如协同，请保留输入并重试',0)}
 const body=await response.json().catch(()=>null)
 signal?.throwIfAborted()
 if(!body||typeof body!=='object')throw new ApiError('服务响应不完整，请核对结果',502)
 if(response.ok&&receipt&&url==='command'){
  const version=Number(response.headers.get('X-Junru-Revision'))
  if(response.headers.get('X-Junru-Receipt')!==receipt.key||!response.headers.get('X-Junru-Record')||
     !Number.isSafeInteger(version)||version<1||Array.isArray(body)||body.error)
   throw new ApiError('未能核对提交回执',502)
  receipt.revision=version
 }
 if(!response.ok){
  if((response.status===401||response.status===428)&&!url.startsWith('session/'))window.dispatchEvent(new CustomEvent('auth-reset',{detail:response.status}))
  throw new ApiError(body.error||'请求失败，请重试',response.status,body.trace_id)
 }
 return body
}
const fmt=new Intl.NumberFormat('zh-CN',{maximumFractionDigits:2})
export const cash=(v?:number|null)=>v==null?'—':fmt.format(v===0?0:v/100)
export function compact(v:number|null){return v==null?'未填':(Math.abs(v)>=1000000&&v%10000===0?fmt.format(v/1000000)+' 万':cash(v))}
export function inputMoney(v?:number|null){return v==null?'':String(v/100)}
export function toCents(v:unknown):number{
 const t=String(v??'').normalize('NFKC').replaceAll(',','').trim()
 if(!/^\d{1,12}(?:\.\d{1,2})?$/.test(t))return 0
 const [i,f='']=t.split('.');return Number(i)*100+Number(f.padEnd(2,'0'))
}
export const pct=(n:number,t:number|null)=>t?fmt.format(Math.round(n*1000/t)/10)+'%':t===0?'不适用':'—'
export function monthCn(m:string){return m.slice(0,4)+' 年 '+Number(m.slice(5))+' 月'}
export function shift(m:string,n:number){const d=new Date(m+'-01T12:00:00Z');d.setUTCMonth(d.getUTCMonth()+n);return d.toISOString().slice(0,7)}
export function when(s?:string|number){return s?new Date(s).toLocaleString('zh-CN',{year:'numeric',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',hour12:false,timeZone:'Asia/Shanghai'}).replaceAll('/','-'):'—'}
export function payLabel(o:Order){
 if(o.status!=='已审核')return o.status
 if(!o.due_end&&o.due_end!=null)return '已结清'
 return o.paid_end?'部分回款':'待回款'
}
export function matchOrder(o:Order,f:Filter){return (!f.owner||o.owner_id===f.owner)&&(!f.team||o.team===f.team)&&(!f.channel||o.channel===f.channel)}
export function unique<T>(a:T[]){return Array.from(new Set(a))}
export function isMatch(q:string,...values:(string|undefined)[]){return values.some(x=>x?.toLocaleLowerCase().includes(q.trim().toLocaleLowerCase()))}
export function sum<T>(rows:T[],access:(r:T)=>number|null|undefined){return rows.reduce((s,i)=>s+(access(i)??0),0)}
export function pickPolicy(d:Snapshot,u:Staff){
 return ['user','department','global'].map((level,i)=>d.rules.find(r=>r.scope===level&&r.scope_id===[u.id,u.department_id,'all'][i]&&r.mode!=='inherit')).find(Boolean)
}
export const scopes:Record<string,string>={global:'全局默认',department:'部门指定',user:'个人指定'}
export const origins:Record<string,string>={mcp:'MCP',manual:'手工登记',assistant:'智能录入',sample:'模拟数据'}
export function copy(value:string){return navigator.clipboard.writeText(value)}
export const fresh=()=>crypto.randomUUID()
export const asMsg=(e:unknown)=>e instanceof Error?e.message:'操作未成功，请重试'
