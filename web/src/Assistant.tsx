import {useState,useEffect,useRef,ChangeEvent,KeyboardEvent} from 'react'
import {AnimatePresence,motion} from 'motion/react'
import {AlertCircle,ArrowDownRight,ArrowLeft,ArrowRight,ArrowUp,Check,CheckCheck,ChevronDown,ChevronLeft,ChevronRight,CircleHelp,Clipboard,Cloud,File,FileCheck,FileText,History,Inbox,Laptop,MessageCircle,Minimize2,Paperclip,Plus,RotateCcw,ShieldCheck,Sparkles,SquarePen,Table2,Trash2,TrendingUp,UsersRound,X} from 'lucide-react'
import {AnyRow,api,asMsg,AssistantIntent,cash,Draft,DraftKind,fresh,isMatch,matchOrder,monthCn,origins,pct,Snapshot,Store,useApp,when,sum,toCents} from './domain'
import {AssistantMark,Btn,Empty,FormError,IconBtn,Notice,Pair,Select,Spin,StateTag,Tabs} from './ui'
import {discardPhotos,FileStrip,imageExtensions,useAttachments,uploadPhotos,type PhotoFile} from './Attachments'
import {SlipFields} from './Slips'
import {OrderFields,InquiryFields,validateRecord} from './Editors'
type Mode=DraftKind|'auto'
type Phase='input'|'review'|'done'|'history'
function demo(ctx:Store,mode:Mode){
 const {data:d,sellers}=ctx
 const who=sellers.find(u=>u.id==='S01')||sellers[0]
 const stamp=d.month.slice(2).replace('-','')
 const on=d.month+'-18'
 if(mode==='slip')return ['销售群报单','1.落单日期：'+on,'2.信息获取信息：'+d.month+'-02','3.获客渠道：1688首购','4.采购产品：水箱','5.项目地址：南京','6.成交金额：1250','7.预估利润率：20%','8.客户类别：水箱厂','9.客户名称/公司名称：演示供水设备有限公司','10.单号：未录','客户不愿意操作'].join('\n')
 if(mode==='inquiry'||!ctx.can('order'))return on+' 线上询盘，用户ID 00'+(321+d.inquiries.length)+'，获取平台 1688，分组 '+(who?.team||'一组')+'，跟进人 '+(who?.name||'林晓')+'，电话 13800000000'
 let n=9
 while(d.orders.some(i=>i.number==='JR-'+stamp+'-'+String(n).padStart(3,'0')))n++
 return on+' 与苏州远山环保有限公司签订合同，合同编号 JR-'+stamp+'-'+String(n).padStart(3,'0')+'，方形6万元，圆形4万元，合同总额10万元，'+(who?.name||'林晓')+'负责，来源1688，首购。'
}
export function Assistant({open,intent,hide}:{open:boolean;intent:AssistantIntent;hide:()=>void}){
 const ctx=useApp()
 const {data:d,can,show,go,notice,refresh,submit}=ctx
 const model=d.model
 const canDraft=can('draft')&&can('entry')
 const [mode,choose]=useState<Mode>('auto')
 const [phase,setPhase] =useState<Phase>('input'),[text,write]=useState('')
 const [draft,setDraft]=useState<Draft>(),[records,setRecords]=useState<AnyRow[]>([]),[idx,setIndex]=useState(0)
 const [busy,load]=useState(''),[err,setError]=useState('')
 const [consent,accept]=useState(false),[done,setDone]=useState<AnyRow>(),[discard,setDiscard]=useState(false)
 const file=useRef<HTMLInputElement>(null),textarea=useRef<HTMLTextAreaElement>(null),scroll=useRef<HTMLDivElement>(null)
 const parseKey=useRef(fresh()),confirmKey=useRef(fresh()),lastIntent=useRef(0)
 const remote=model.mode==='remote'
 const first:Mode='auto'
 const pending=d.drafts.filter(r=>r.status==='待确认')
 const types:[Mode,string][]=[['auto','自动'],...(can('order')?[['order','录订单'] as [Mode,string]]:[]),
    ...(can('inquiry')?[['inquiry','线上客户'] as [Mode,string]]:[]),...(can('slip')?[['slip','成交报单'] as [Mode,string]]:[])]
 const {files,add,clear:clearFile,remove,uploading}=useAttachments(async(f:File)=>{
   const form=new FormData();form.append('file',f)
   const doc=await api<{text:string}>('assistant/read-file',form)
   return {name:f.name,kind:f.name.split('.').pop()?.toLowerCase()||'txt',size:f.size,text:doc.text}
 },remote&&!!model.vision,setError,()=>textarea.current?.focus())
 const photos=files.filter((item):item is PhotoFile=>'original' in item)
 const documents=files.flatMap(f=>'text' in f?[f.text]:[])
 function attach(items:FileList|null){
  if(!items?.length||busy||!canDraft)return
  accept(false);setError('');add(items)
 }
 function detach(index:number){remove(index);accept(false);setError('')}
 function toInput(kind?:Mode,clear=false){
   if(kind)choose(kind)
   setPhase('input');setError('');setDiscard(false);setDraft(undefined);setIndex(0);setRecords([]);setDone(undefined);accept(false)
   if(clear){write('');clearFile()}
   parseKey.current=fresh();confirmKey.current=fresh()
 }
 function present(p:Draft){
  setDraft(p);setRecords(p.records||[]);setIndex(0);setError('');setDiscard(false)
  confirmKey.current=fresh();setPhase('review')
 }
 async function restore(id:string){
   if(busy)return
   load('正在取回草稿');setError('')
   try{const p=await api<Draft>('drafts/'+id);present(p);choose(p.kind);write('');clearFile()}
   catch(e){setError(asMsg(e))}finally{load('')}
 }
 useEffect(()=>{
   if(!open||!intent.seq||lastIntent.current===intent.seq||busy)return
   lastIntent.current=intent.seq
   if(intent.text){toInput('auto',true);write(intent.text);return}
   if(intent.draft){void restore(intent.draft);return}
   const next=intent.kind||mode
   if(phase==='review'&&draft?.status==='待确认'&&next===draft.kind)return
   toInput(next,phase!=='input'||next!==mode)
   if(intent.sample)write(demo(ctx,next))
 },[open,intent,busy])
 useEffect(()=>{parseKey.current=fresh()},[text,files,mode,model.version,model.provider_version,d.month])
 useEffect(()=>{accept(false)},[model.version,model.provider_version,model.id])
 useEffect(()=>{if(open)scroll.current?.scrollTo({top:0,behavior:'instant'})},[open,idx,phase])
 useEffect(()=>{
  if(open&&phase==='input'&&innerWidth>750){const id=setTimeout(()=>textarea.current?.focus(),180);return()=>clearTimeout(id)}
 },[open,phase,mode])
 useEffect(()=>{
   if(!open)return
   const paste=(e:ClipboardEvent)=>{
     if(phase!=='input'||busy)return
     if(e.defaultPrevented||!e.clipboardData?.files.length)return
     e.preventDefault();attach(e.clipboardData.files)
   }
   document.addEventListener('paste',paste);return()=>document.removeEventListener('paste',paste)
 })
 async function parse(){
   if(!text.trim()&&!files.length){setError('请先粘贴内容，或试试示例');return}
   if(busy||uploading||!consent)return
   if(!remote){setError("请先配置模型服务并分配模型");return}
   const key=parseKey.current
   load(photos.length?'正在上传图片':'模型识别中');setError('')
   try{
     const ids=await uploadPhotos(photos,key,'entry')
     load('模型识别中')
     const p=await api<Draft>('assistant/parse',{text,image_ids:ids.length?ids:undefined,
      file_texts:documents.length?documents:undefined,kind:mode,key,month:d.month,consent:remote&&consent,policy:[model.id,model.version,model.provider_version]})
     present(p);void refresh()
   }catch(e){if(photos.length)discardPhotos(key,'entry');setError(asMsg(e));if(remote)void refresh()}finally{load('')}
 }
 const errors=records.map(row=>validateRecord(draft?.kind||'order',row,d))
 async function later(){
   if(!draft||busy)return
   load('保存中');setError('')
   try{
     const result=await submit('draft_save',{id:draft.id,version:draft.version,records},'save-'+confirmKey.current)
     setDraft({...draft,records,version:result.version,warnings:records.map(()=>[])})
     confirmKey.current=fresh()
     hide()
   }catch(e){setError(asMsg(e))}finally{load('')}
 }
 async function confirm(drop=false){
  if(!draft||busy)return
  const index=errors.findIndex(i=>i.length)
  if(!drop&&index>=0){setIndex(index);setError('请核对'+(records.length>1?'第 '+(index+1)+' 条的':'')+errors[index].join('、'));return}
  load(drop?'放弃中':'登记中');setError('')
  try{
   const reply=await submit('draft_confirm',{id:draft.id,version:draft.version,...(drop?{discard:true}:{confirmed:true,records})},drop?fresh():confirmKey.current)
   if(drop){toInput(draft.kind,true);return}
   setDone(reply);setPhase('done');write('');clearFile()
  }catch(e){setError(asMsg(e))}finally{load('')}
 }
 function edit(row:AnyRow){
  setRecords(records.map((r,i)=>idx===i?row:r));confirmKey.current=fresh();setError('');setDiscard(false)
 }
 function chooseMode(m:Mode){if(busy)return;choose(m);setError('');accept(false)}
 const hints=mode==='slip'?'粘贴需补录的历史群报单…':mode==='order'?'粘贴合同、聊天记录或表格，提取客户、签约日和产品金额…':mode==='inquiry'?'粘贴线上询盘或六列数据，识别用户 ID、平台和跟进人…':can('order')?'粘贴合同、订单或客户资料…':'粘贴客户资料或线上询盘…'
 const editable=canDraft&&!!draft&&can(draft.kind)&&draft.status==='待确认'
 const kind=draft?.kind,title=kind==='slip'?'成交报单':kind==='inquiry'?'线上询盘':'订单'
 return <AnimatePresence>{open&&<>
  <motion.button className="ai-scrim" type="button" aria-label="暂时收起智能录单助手" onClick={hide} initial={{opacity:0}} animate={{opacity:1}} exit={{opacity:0}}/>
  <motion.aside className={'assistant '+(phase==='review'?'wide-assist':'')} aria-label="智能录单助手" initial={{x:'100%'}} animate={{x:0}} exit={{x:'100%'}} transition={{duration:.24,ease:[.16,.8,.32,1]}}>
   <div className="assistant-head">
    <span className="ai-emblem"><AssistantMark size={21}/></span>
    <div><h2>智能录单助手</h2><span>{phase==='review'?draft?.model_name:remote?model.model:'未分配模型'}</span></div>
    {canDraft&&<><IconBtn label="新建录入" onClick={()=>toInput(first,true)} disabled={!!busy}><SquarePen size={17}/></IconBtn>
    <IconBtn label="我的草稿" onClick={()=>{setPhase('history');setError('')}} disabled={!!busy}><History size={18}/>{pending.length>0&&<i/>}</IconBtn></>}
    <IconBtn label="收起助手" onClick={hide}><X size={20}/></IconBtn>
   </div>
   <div className="assistant-scroll" ref={scroll}>
   {phase==='input'&&<>
    <div className="assistant-intro">
     <h2>今天想处理什么？</h2>
     <p>{canDraft?'粘贴内容，大模型会判断该录到哪张表。':'可在草稿里查看已经录入的内容。'}</p>
    </div>
    {canDraft&&<Tabs small items={types} value={mode} on={v=>chooseMode(v as Mode)}/>} 
    {!remote&&<div className="model-setup"><Notice kind="warn">{model.mode==='blocked'?'模型服务已停用。':"尚未分配可用的大模型。"}{can('admin')?'填入服务地址和密钥，选择模型后即可识别。':'请联系管理员分配模型。'}</Notice>
     {can('admin')&&<Btn variant="soft" onClick={()=>go('models')}>配置模型</Btn>}</div>}
    <div className="compose" onDragOver={e=>e.preventDefault()} onDrop={e=>{e.preventDefault();attach(e.dataTransfer.files)}}>
     <FileStrip files={files} remove={detach} disabled={!!busy}/>
     {files.map((item,i)=>'text' in item&&<details key={i} className="entry-file-preview"><summary>查看{item.name} · {item.text.length} 字</summary><pre>{item.text}</pre></details>)}
     <textarea ref={textarea} aria-label="输入待解析内容" value={text} readOnly={!!busy} onChange={e=>{write(e.target.value);setError('')}} maxLength={18000} placeholder={files.length?'补充录入要求，例如按合同签订日登记，备注交付时间…':hints} onKeyDown={e=>{if((e.ctrlKey||e.metaKey)&&e.key==='Enter'&&(!remote||consent)){e.preventDefault();void parse()}}}/>
     <div className="between">
     <div className="inline">
      <input ref={file} hidden type="file" multiple accept={'.pdf,.txt,.xlsx,.csv,.tsv'+(remote&&model.vision?','+imageExtensions:'')} onChange={e=>{attach(e.target.files);e.target.value=''}}/>
      <IconBtn label="添加文件" onClick={()=>file.current?.click()} disabled={!!busy}><Paperclip size={17}/></IconBtn>
      <span className="char-count">{text.length?text.length+' 字':'可拖入文件'}</span></div>
      <Btn variant="primary" disabled={!!busy||uploading||!remote||!consent} onClick={()=>void parse()} busy={!!busy||uploading}>{busy||(uploading?'读取附件中':'开始解析')}{!busy&&<ArrowUp size={16}/>}</Btn>
     </div>
    </div>
    {remote&&<div className="model-line"><span><Cloud size={14}/>{model.provider+' · '+model.model}</span>{can('admin')&&<Btn variant="link" onClick={()=>go('models')}>配置模型</Btn>}</div>}
    {remote&&<label className="checkbox remote-consent"><input type="checkbox" checked={consent} disabled={uploading||!!busy} onChange={e=>accept(e.target.checked)}/>同意将本次文字{photos.length&&documents.length?'、图片和附件内容':photos.length?'和图片':documents.length?'和附件内容':''}发往 {model.endpoint} 解析{model.plaintext?'（HTTP 明文传输）':''}{model.quota>0?'，今日已用 '+model.used+'/'+model.quota+' 次':''}</label>}

    {<div className="assurance"><ShieldCheck size={15}/>先生成草稿，你确认后才会录入。</div>}
    <FormError value={err}/>
    <div className="suggestions">
     <h4>试一试</h4> 
     {mode==='auto'&&can('verify_contracts')&&<button onClick={()=>go('deals','contracts')} disabled={!!busy}><span><Table2 size={18}/></span><Pair head="核对成交表" sub="已审订单自动同步，无需重复录单"/><ArrowUpRightSmall/></button>}
     {mode==='slip'&&can('slip')&&<button onClick={()=>{toInput('slip',true);write(demo(ctx,'slip'))}} disabled={!!busy}><span><FileText size={18}/></span><Pair head="录一份销售群报单" sub="用于历史补录，已审订单无需再填"/><ArrowUpRightSmall/></button>}
     {can('order')&&mode!=='slip'&&mode!=='inquiry'&&<button onClick={()=>{toInput('order',true);write(demo(ctx,'order'))}} disabled={!!busy}><span><FileCheck size={19}/></span><Pair head="用一份合同试录单" sub="两种产品、签约日期、合同金额"/><ArrowUpRightSmall/></button>}
     {can('inquiry')&&mode!=='slip'&&mode!=='order'&&<button onClick={()=>{toInput('inquiry',true);write(demo(ctx,'inquiry'))}} disabled={!!busy}><span><UsersRound size={19}/></span><Pair head="分配一条线上询盘" sub="识别六项信息，保留用户 ID 前导零"/><ArrowUpRightSmall/></button>}
     {can('chat')&&mode==='auto'&&<button onClick={()=>go('chat')} disabled={!!busy}><span><TrendingUp size={18}/></span><Pair head="业务聊天" sub="查询订单、回款和客户跟进"/><ArrowUpRightSmall/></button>}
    </div>
    {pending.length>0&&<Btn variant="link" disabled={!!busy} onClick={()=>setPhase('history')}><Inbox size={16}/>继续核对 {pending.length} 份草稿</Btn>}
   </>}
   {phase==='history'&&<>
    <Btn variant="link" onClick={()=>toInput(mode,true)}><ArrowLeft size={15}/>返回录入</Btn><h2 className="assist-h">待确认草稿</h2>
    <div className="preview-list">{pending.map(p=><button key={p.id} onClick={()=>void restore(p.id)} disabled={!!busy}><Pair head={(p.kind==='slip'?'成交报单':p.kind==='order'?'订单':'线上询盘')+' · '+p.count+' 条'} sub={p.model_name+' · '+when(p.created_at)}/><ChevronRight size={16}/></button>)}</div>
    {!pending.length&&<Empty title="没有待确认的草稿"/>}<FormError value={err}/>
   </>}
   {phase==='review'&&draft&&records[idx]&&<>
    <div className="review-title"><div><h2>核对{title}</h2><p>{editable?'请核对提取结果，可直接修改。':draft.status==='待确认'?'只读草稿，无法修改或确认。':'初始提取结果 · '+draft.status}</p></div><StateTag>{draft.status}</StateTag></div>
    {draft.kind!=='slip'&&can('slip')&&editable&&(text||files.length>0)&&<Btn variant="link" className="reroute" onClick={()=>toInput('slip')}>按历史群报单重新识别</Btn>}
    {draft.kind==='slip'&&editable&&<Notice>已审订单会自动进入成交表，无需重复录入群报单。</Notice>}
    {(text||files.length>0)&&<details className="source-text"><summary>查看原文{files.length?' · '+files.length+' 个附件':''}</summary><FileStrip files={files}/><p>{text}</p>
     {files.map((item,i)=>'text' in item&&<p key={i}>{item.name}<br/>{item.text}</p>)}</details>}
    {records.length>1&&<div className="batch-pages">{records.map((_,i)=><button key={i} type="button" className={(i===idx?'active ':'')+(errors[i]?.length?'check':'')} onClick={()=>{setIndex(i);setError('')}}>{i+1}</button>)}</div>}
    {!!draft.warnings?.[idx]?.length&&<Notice kind="warn">{uniqueWarnings(draft.warnings[idx]).join('。')}</Notice>}
    <fieldset disabled={!editable||!!busy} className="extracted">
     {draft.kind==='slip'?<SlipFields key={draft.id+'-'+idx} v={records[idx]} on={edit} enabled={editable}/>:draft.kind==='order'?<OrderFields key={idx} v={records[idx]} on={edit} compact/>:<InquiryFields v={records[idx]} on={edit}/>}
    </fieldset>
    {draft.kind==='order'&&editable&&<p className="mini-help">确认后提交审核，审核通过后计入签约月。</p>}
   </>}
   {phase==='done'&&done&&<>
    <div className="success-box"><span><CheckCheck size={31}/></span><h2>{records.length} 条{title}已登记</h2>
    <p>{kind==='slip'?'已保存到销售群报单，未生成订单或询盘。':kind==='order'?'已提交审核，通过后自动同步到成交表。':'派单完成，判重结果已更新到运营询盘。'}</p></div>
    <div className="preview-list">{records.map((r,i)=><button key={i} onClick={()=>show(kind!,done.ids[i])}><Pair head={r.name||r.account||r.phone} sub={r.number||r.platform}/><span>{kind==='slip'?'报单详情':kind==='order'?'查看订单':'查看询盘'} <ChevronRight size={15}/></span></button>)}</div>
    <div className="success-actions"><Btn variant="primary" onClick={()=>toInput(kind,true)}>继续录入</Btn><Btn onClick={()=>{go(kind==='slip'?'deals':kind==='order'?'sales':'inquiries',kind==='slip'?'slips':kind==='order'?'pending':undefined);hide()}}>{kind==='slip'?'查看成交表':kind==='order'?'查看待审列表':'返回台账'}</Btn></div>
   </>}
   </div>
   {phase==='review'&&editable&&<div className="assist-bottom">
    <FormError value={err}/>
    {!discard&&<div className="confirm-info"><span>{kind==='slip'?'报单金额':kind==='order'?'合同净额合计':'分配至'}</span><strong>{kind!=='inquiry'?'¥ '+cash(sum(records,i=>toCents(i.amount))):Array.from(new Set(records.map(i=>i.owner_id?ctx.staff(i.owner_id):'待选择'))).join('、')}</strong>
    <small>{errors.some(r=>r.length)?errors.filter(r=>r.length).length+' 条需核对':kind==='slip'?'只录入成交表':kind==='order'?'确认后进入待审':'确认后派单'}</small></div>}
    {discard?<div className="between"><span>确定放弃整份草稿？</span><Btn variant="ghost" onClick={()=>setDiscard(false)}>取消</Btn><Btn variant="danger" busy={!!busy} onClick={()=>void confirm(true)}>确认放弃</Btn></div>:
    <div className="between"><Btn variant="ghost" onClick={()=>setDiscard(true)} disabled={!!busy}><Trash2 size={15}/>放弃</Btn>
    <div className="inline"><Btn className="save-draft" disabled={!!busy} onClick={()=>void later()}>存草稿</Btn>{records.length>1&&<Btn className="next-row" onClick={()=>setIndex((idx+1)%records.length)}>下一条</Btn>}
    <Btn variant="primary" busy={!!busy} onClick={()=>void confirm()}><Check size={16}/>{records.length===1?'确认录入':'确认录入 '+records.length+' 条'}</Btn></div></div>}
   </div>}
  </motion.aside>
 </>}</AnimatePresence>
}
function ArrowUpRightSmall(){return <ArrowRight size={15}/>}
function uniqueWarnings(items:string[]){return Array.from(new Set(items))}
