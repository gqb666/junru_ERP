import {useEffect,useMemo,useRef,useState} from 'react'
import {ArrowDownToLine, Check, CornerDownLeft, FilePenLine, PanelsTopLeft, X} from 'lucide-react'
import {api,asMsg,fresh,useApp,when} from './domain'
import {MessageBody} from './ReplyMarkdown'
import {Btn,IconBtn,Notice,Spin} from './ui'
import type {Message} from './useConversation'
import './answer-editor.css'

type Version={at:string;text:string}
type Event={versions:Version[]}
type Mode='编辑'|'预览'|'对比'

function splitChanges(before:string,after:string){
 const a=before.split('\n'), b=after.split('\n')
 let head=0,tail=0
 while(head<a.length&&head<b.length&&a[head]===b[head])head++
 while(tail<Math.min(a.length,b.length)-head&&a[a.length-1-tail]===b[b.length-1-tail])tail++
 return {head,beforeEnd:a.length-tail,afterEnd:b.length-tail}
}

function Compare({before,after}:{before:string;after:string}){
 const changes=useMemo(()=>splitChanges(before,after),[before,after])
 return <div className="edition-compare">
  {[before,after].map((text,i)=>{
   const lines=text.split('\n'),end=i?changes.afterEnd:changes.beforeEnd
   return <section key={i}>
    <h3>{i?'当前草稿':'所选版本'}</h3>
    <pre>{lines.slice(0,changes.head).join('\n')}{changes.head?'\n':''}
     <mark>{lines.slice(changes.head,end).join('\n')}</mark>{changes.head!==end?'\n':''}
     {lines.slice(end).join('\n')}</pre>
   </section>
  })}
 </div>
}

export default function AnswerEditor({message,onUse,profile,close}:{
 message:Message;onUse:(s:string)=>void;profile:string;close:()=>void
}){
 const ref=useRef<HTMLDialogElement>(null)
 const {route,notice}=useApp()
 const url='chat/revisions/'+message.turn_id+'?shop='+(route==='agent1688'?'true':'false')+
  (profile?'&profile='+encodeURIComponent(profile):'')
 const [rows,setRows]=useState<Version[]>([])
 const [source,choose]=useState(0)
 const [text,write]=useState('')
 const [error,fail]=useState('')
 const [mode,switchTo]=useState<Mode>('编辑')
 const [saving,saveBusy]=useState(false)
 const [guard,warn]=useState(false)
 const token=useRef('')
 const current=rows.length-1
 const changed=!!rows.length&&text!==rows[current].text
 function finish(){
  if(saving)return
  if(changed){warn(true);return}
  close()
 }
 useEffect(()=>{
  const dialog=ref.current!
  dialog.showModal()
  const controller=new AbortController()
  api<Event>(url,undefined,controller.signal).then(({versions})=>{
   if(controller.signal.aborted)return
   setRows(versions);choose(Math.max(0,versions.length-2));write(versions.at(-1)!.text)
  }).catch(e=>{if(!controller.signal.aborted)fail(asMsg(e))})
  return()=>{controller.abort();dialog.close()}
 },[url])
 async function save(){
  if(!changed||saving||!text.trim())return
  saveBusy(true);fail('')
  try{
   const key=token.current||fresh()
   token.current=key
   const {versions}=await api<Event>(url,{text,base:current,key})
   setRows(versions);choose(current);warn(false);token.current=''
   notice('已保存为第 '+versions.length+' 版')
  }catch(e){fail(asMsg(e))}finally{saveBusy(false)}
 }
 function download(){
  const url=URL.createObjectURL(new Blob([text],{type:'text/markdown;charset=utf-8'}))
  const link=document.createElement('a')
  link.href=url;link.download=(message.question.trim().slice(0,36).replace(/[\\/:*?"<>|\s]+/g,'_')||'答复')+'.md'
  link.click()
  window.setTimeout(()=>URL.revokeObjectURL(url),1000)
 }
 return <dialog className="answer-editor" ref={ref} aria-label="编辑答复" data-unsaved={changed}
  onCancel={event=>{event.preventDefault();finish()}}>
  <header><div><PanelsTopLeft size={17}/><strong>编辑答复</strong><small>{current<1?'原文保留':'已保存 '+rows.length+' 版'}</small></div>
   <IconBtn label="关闭编辑" onClick={finish}><X size={18}/></IconBtn>
  </header>
  {error&&<Notice kind="error">{error}</Notice>}
  {!rows.length?!error&&<Spin/>:<>
   <div className="edition-toolbar">
    <div role="group" aria-label="内容视图">{(['编辑','预览','对比'] as const).map(k=>
     <button key={k} type="button" aria-pressed={mode===k} onClick={()=>switchTo(k)}>{k}</button>)}
    </div>
    {mode==='对比'&&<div>
     <select aria-label="对比版本" value={source} onChange={e=>choose(Number(e.target.value))}>
      {rows.map((r,i)=><option key={i} value={i}>{i?'第 '+(i+1)+' 版':'原始答复'} · {when(r.at)}</option>)}
     </select>
     <button type="button" disabled={saving} onClick={()=>{write(rows[source].text);token.current='';switchTo('编辑')}}>采用这版</button>
    </div>}
   </div>
   <div className="edition-content">
    {mode==='编辑'?<textarea aria-label="编辑 Markdown" className="edition-source" value={text} disabled={saving}
      onChange={e=>{write(e.target.value);token.current='';warn(false)}}/>:
     mode==='预览'?<div className="edition-preview"><MessageBody text={text} streaming={false} media={message.media}/></div>:
     <Compare before={rows[source].text} after={text}/>}
   </div>
   {guard?<footer className="edition-footer"><span>要保留未保存的修订吗？</span>
    <Btn onClick={()=>warn(false)}>继续编辑</Btn><Btn variant="danger" onClick={close}>放弃修改</Btn>
    <Btn variant="primary" busy={saving} disabled={!text.trim()} onClick={()=>void save()}>保存新版</Btn></footer>:
    <footer className="edition-footer">
     <button type="button" onClick={download} disabled={!text.trim()}><ArrowDownToLine size={15}/>下载 Markdown</button>
     <Btn disabled={!text.trim()||saving} onClick={()=>{onUse(text);close()}}><CornerDownLeft size={15}/>带入输入框</Btn>
     <Btn variant="primary" busy={saving} disabled={!changed||!text.trim()} onClick={()=>void save()}>
      {changed?<FilePenLine size={15}/>:<Check size={15}/>}{changed?'保存新版':'已保存'}</Btn>
    </footer>}
  </>}
 </dialog>
}
