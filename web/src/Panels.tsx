import {ReactNode,useEffect,useRef,useState} from 'react'
import {AnimatePresence,motion} from 'motion/react'
import {ArrowLeft,ChevronRight,HelpCircle,LockKeyhole,ShieldCheck,X} from 'lucide-react'
import {Panel,PanelKind,asMsg,useApp} from './domain'
import {IconBtn,Btn,Notice,KeyValue,Field,Input,FormError} from './ui'
import {SlipPanel} from './Slips'
import {DealPanel} from './Deals'
import {Palette} from './Shell'
import {BusinessForm} from './BusinessForm'
import {SettingsForm} from './SettingsForm'
import {OrderPanel,InquiryPanel,ClientPanel,PaymentPanel,Numbers} from './Details'

const titles:Record<PanelKind,string>={
 slip:'成交报单',deal:'成交资料',order:'订单详情',inquiry:'询盘详情',client:'客户档案',receipt:'流水详情',newOrder:'登记订单',
 newInquiry:'登记线上询盘',newClient:'线下客户建档',newReceipt:'登记到账',follow:'新增跟进',assign:'客户转派',
 reviewInquiry:'核对询盘',budget:'月度预算',change:'审核合同调整',goal:'设置销售目标',provider:'添加模型服务',
 policy:'分配模型',user:'添加成员',department:'新建部门',token:'创建 MCP 令牌',password:'登录密码',
 numbers:'数据明细',palette:'全局搜索',guide:'使用帮助'}
const documents=new Set<PanelKind>(['newOrder','order','change','slip','deal','newReceipt','receipt'])
const settings=['policy','user','department','token','password','provider']
function titleFor(p:Panel){
 if(p.kind==='newOrder'&&p.payload?.edit)return '重新提交订单'
 if(p.kind==='newReceipt'&&p.id)return p.payload?.refund?'登记退款':'分配收款'
 if(p.kind==='provider'&&p.id)return '编辑模型服务'
 if(p.kind==='user'&&p.id)return '成员资料'
 if(p.kind==='department'&&p.id)return '编辑部门'
 if(p.kind==='numbers')return ({cash:'当月回款',receipts:'当月净到账',due:'期末未收',sales:'当月签约',inquiries:'线上询盘',effective:'有效询盘',duplicates:'重复询盘'} as Record<string,string>)[p.id||'']||titles.numbers
 return titles[p.kind]
}
export function Body({children,actions,error}:{children:ReactNode;actions?:ReactNode;error?:string}){
 return <><div className="panel-body">{children}</div>{(actions||error)&&<footer className="panel-foot">{error&&<FormError value={error}/>}<div className="form-actions">{actions}</div></footer>}</>
}
export function PanelHost({stack}:{stack:Panel[]}){
 const {close}=useApp()
 const pane=useRef<HTMLDivElement>(null)
 const top=stack.at(-1)
 const page=!!top&&documents.has(top.kind),hasPage=stack.some(row=>documents.has(row.kind))
 // Browser Back returns to the original mounted list. Never put document contents into history.
 useEffect(()=>{
   if(!hasPage)return
   const url=location.href
   const mark=()=>history.pushState({jrDocument:true},'',url)
   if(!history.state?.jrDocument)mark()
   const back=()=>{
    if(location.href===url&&!history.state?.jrDocument){mark();close()}
   }
   window.addEventListener('popstate',back)
   return ()=>{
    window.removeEventListener('popstate',back)
    if(location.href===url&&history.state?.jrDocument)history.back()
   }
 },[hasPage,close])
 useEffect(()=>{
   if(!top)return
   const active=document.activeElement as HTMLElement|null
   const node=pane.current
   const focusable=()=>[...node?.querySelectorAll<HTMLElement>('button:not(:disabled),input:not(:disabled),select:not(:disabled),textarea:not(:disabled),a[href],.why-disabled')||[]].filter(n=>n.getClientRects().length)
   const timer=window.setTimeout(()=>{
    if(!node?.contains(document.activeElement)) (node?.querySelector<HTMLElement>('.panel-page:not([hidden]) input:not([disabled])')||node)?.focus({preventScroll:true})
   },80)
   const trap=(e:KeyboardEvent)=>{
     if(e.key!=='Tab'||document.querySelector('dialog[open]'))return
     const els=focusable()
     if(!els.length)return
     const first=els[0],last=els[els.length-1]
     if(e.shiftKey&&(document.activeElement===first||document.activeElement===node)){e.preventDefault();last.focus()}
     else if(!e.shiftKey&&document.activeElement===last){e.preventDefault();first.focus()}
   }
   if(!page)document.addEventListener('keydown',trap)
   return()=>{window.clearTimeout(timer);document.removeEventListener('keydown',trap);if(active?.isConnected)active.focus({preventScroll:true})}
 },[top?.key])
 return <AnimatePresence>{top&&<motion.div role={page?'main':undefined} className={'panel-layer'+(page?' document-page':top.kind==='palette'?' center':'')} initial={page?false:{opacity:0}} animate={{opacity:1}} exit={{opacity:0}} transition={{duration:page ? .05 : .14}}
 onMouseDown={e=>{if(!page&&e.target===e.currentTarget)close()}}>
 <motion.div role="dialog" aria-label={titleFor(top)} aria-modal={!page} ref={pane} tabIndex={-1} className={'panel-box'+(top.kind==='palette'?' search-modal':'')} initial={page?false:top.kind==='palette'?{y:-12,opacity:.4}:{x:100,opacity:.6}} animate={{x:0,y:0,opacity:1}} exit={{x:page||top.kind==='palette'?0:40,opacity:0}} transition={{duration:.21,ease:[.16,.8,.27,1]}}>
 {stack.map((p,i)=><div key={p.key} hidden={p!==top} data-document={p.kind} className="panel-page" onChangeCapture={e=>{
   if(!['palette','guide','numbers','client','receipt'].includes(p.kind)&&!(e.target as Element).closest('[data-filter],form[data-unsaved]'))e.currentTarget.dataset.unsaved='true'
 }}>
 {p.kind==='palette'?<Palette/>:<>
  <div className="panel-head">{page?<Btn variant="ghost" className="doc-back" onClick={()=>close()}><ArrowLeft size={17}/>返回</Btn>:i>0&&<IconBtn label="返回" onClick={()=>close()}><ArrowLeft size={19}/></IconBtn>}
   <h2>{titleFor(p)}</h2><IconBtn label="关闭面板" onClick={()=>close(true)}><X size={20}/></IconBtn>
  </div>
  <Content panel={p}/>
 </>}
 </div>)}
 </motion.div></motion.div>}</AnimatePresence>
}
function Content({panel:p}:{panel:Panel}){
 if(p.kind==='slip')return <SlipPanel id={p.id}/>
 if(p.kind==='deal')return <DealPanel id={p.id!}/>
 if(p.kind==='order')return <OrderPanel id={p.id!}/>
 if(p.kind==='client')return <ClientPanel id={p.id!}/>
 if(p.kind==='receipt')return <PaymentPanel id={p.id!}/>
 if(p.kind==='inquiry')return <InquiryPanel id={p.id!} returnAfterStore={p.payload?.returnAfterStore}/>
 if(p.kind==='numbers')return <Numbers panel={p}/>
 if(p.kind==='guide')return <Body><div className="guide">
  <Notice>当前是独立试用环境，只使用模拟数据。不会改写 WPS。</Notice>
  <h3>快速录入</h3><p>先配置大模型。点智能录单助手，粘贴合同、询盘或销售群报单。核对字段，再点确认。草稿也能从左边的智能体合集找回。</p>
  <h3>业绩和到账</h3><p>审核通过后按合同签订日统计业绩，回款按实际到账日统计。每日登记默认展示已审核合同，待审可从表格上方进入。</p>
  <h3>常用操作</h3><KeyValue rows={[[<kbd>Ctrl K</kbd>,'全局搜索'],[<kbd>Ctrl Enter</kbd>,'在助手内开始解析'],[<kbd>Esc</kbd>,'返回上一层'],['表头边线','拖动设置列宽'],['卡片和行','点击查看明细']]}/>
  <h3>模型与授权</h3><p>管理员在「系统设置 → 模型配置」添加服务并按部门或个人分配。外部智能体使用「MCP 接入」，权限受登录人和令牌共同限制。</p>
 </div></Body>
 return settings.includes(p.kind)?<SettingsForm panel={p}/>:<BusinessForm panel={p}/>
}