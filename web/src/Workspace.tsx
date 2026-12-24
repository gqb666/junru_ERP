import {createContext,useContext,useEffect,useLayoutEffect,useMemo,useRef,useState,type ReactNode,type SetStateAction} from 'react'
import {ArrowLeft,PanelLeftOpen} from 'lucide-react'
import type {SenderRef} from '@ant-design/x/es/sender'
import {type AgentChannel,type Asset,type OutputFile,type Route,useApp} from './domain'
import {type ConversationItem,useConversation} from './useConversation'
import {useChatFiles,type MessageFile} from './ChatFiles'
import {IconBtn} from './ui'

const narrow='(max-width: 1080px)'
const directories:Route[]=['studio','agents','skills','tasks','files']
export const isDirectory=(r:Route)=>directories.includes(r)
export const isConversation=(r:Route)=>r==='chat'||r==='agent1688'

type Draft={text:string;skill:string;skillName?:string;files:MessageFile[]}
const empty:Draft={text:'',skill:'',files:[]}
const updated=<T,>(prev:T,value:SetStateAction<T>)=>typeof value==='function'?(value as (old:T)=>T)(prev):value

// Keep the actual input (including File objects) in this authenticated tab.
// Only the transcript and permission-checked references come from the server.
function useDraftBuffer(){
 const {data}=useApp()
 const {draftId}=useConversation()
 const scope=JSON.stringify([data.identity.id,data.identity.role,data.chat_scope,data.shop_chat_scope,
  data.rights,data.model.id,data.model.version,data.model.provider_version])
 const shelf=useMemo(()=>new Map<string,Draft>(),[scope])
 const positions=useMemo(()=>new Map<string,number>(),[scope])
 const [,redraw]=useState(0)
 const current=()=>shelf.get(draftId)||empty
 function patch(change:Partial<Draft>){
  const draft={...current(),...change}
  if(!draft.text&&!draft.skill&&!draft.files.length)shelf.delete(draftId)
  else shelf.set(draftId,draft)
  redraw(n=>n+1)
 }
 const draft=current()
 return {
  ...draft,positions,
  write:(value:SetStateAction<string>)=>patch({text:updated(current().text,value)}),
  selectSkill:(skill:string,skillName='')=>patch({skill,skillName}),
  setFiles:(value:SetStateAction<MessageFile[]>)=>patch({files:updated(current().files,value)}),
  discard:()=>patch(empty),
  has:(id:string)=>shelf.has(id),
  forget:(id:string)=>{shelf.delete(id);positions.delete(id)}
 }
}

function useWorkspaceState(){
 const {data,route,can,go,guard,notice}=useApp()
 const chat=useConversation()
 const draft=useDraftBuffer()
 const input=useRef<SenderRef>(null)
 const opener=useRef<HTMLButtonElement>(null)
 const [small,resize]=useState(()=>matchMedia(narrow).matches)
 const saved='junru:conversations:hide-history:'+data.identity.id
 const [desktop,setDesktop]=useState(()=>{
  try{return localStorage.getItem(saved)!=='1'}catch{return true}
 })
 const [drawer,setDrawer]=useState(false)
 const open=small?drawer:desktop
 const [newId,resetWelcome]=useState(0)
 const [quick,editAgent]=useState<'new'|Asset>()
 function launchEditor(item?:Asset){
  if(!can('personal'))return
  guard(()=>{
   setDrawer(false)
   editAgent(item||'new')
  })
 }
 const active=useRef(chat.visible)
 useLayoutEffect(()=>{active.current=chat.visible},[chat.visible])
 function focus(){window.requestAnimationFrame(()=>{if(active.current)input.current?.focus()})}
 const uploads=useChatFiles(chat.locked,focus,draft)
 function setOpen(show:boolean){
  if(small){setDrawer(show);return}
  setDesktop(show)
  try{
   if(show)localStorage.removeItem(saved)
   else localStorage.setItem(saved,'1')
  }catch{/* Use the current tab only. */}
 }
 function close(){
  setOpen(false)
  window.requestAnimationFrame(()=>opener.current?.focus({preventScroll:true}))
 }
 useLayoutEffect(()=>setDrawer(false),[route])
 useEffect(()=>{
  const media=matchMedia(narrow)
  const change=()=>{resize(media.matches);setDrawer(false)}
  media.addEventListener('change',change)
  return()=>media.removeEventListener('change',change)
 },[])
 useEffect(()=>{
  if(!small||!drawer)return
  const escape=(e:KeyboardEvent)=>{
   if(e.key==='Escape'&&!e.defaultPrevented&&!document.querySelector('dialog[open],.session-menu,.profile-card'))close()
  }
  document.addEventListener('keydown',escape)
  return()=>document.removeEventListener('keydown',escape)
 },[small,drawer])
 function back(){
  setDrawer(false)
  if(!chat.visible)chat.returnToChat()
  else focus()
 }
 function newChat(){
  if(!chat.assistant||chat.locked||uploads.uploading)return
  function start(){
   // Starting a new conversation must not erase another thread's draft.
   if(chat.draftId.endsWith('/')){uploads.clear();draft.discard()}
   chat.startBlank()
   resetWelcome(n=>n+1)
   setDrawer(false)
   focus()
  }
  if(chat.visible)guard(start)
  else chat.returnToChat(start)
 }
 function visit(row:ConversationItem){
  if(uploads.uploading)return
  setDrawer(false)
  if(chat.visible&&row.id===(chat.current||chat.attempt?.sessionId)&&!chat.returnToLive){focus();return}
  chat.openItem(row)
 }
 function pickSkill(id:string,name:string,channel?:AgentChannel){
  if(!chat.assistant||!can('library'))return
  if(uploads.uploading||chat.busy){notice('当前对话正忙，稍后再添加技能。');return}
  if(channel&&channel!==chat.assistant.route){
   go(channel,id)
   return
  }
  draft.selectSkill(id,name)
  back()
 }
 function attach(item:OutputFile){
  if(!can('files')||!can('query')||!chat.assistant||chat.locked||uploads.uploading)return
  if(!draft.files.some(f=>'file_id' in f&&f.file_id===item.id)){
   draft.setFiles(old=>[...old,{file_id:item.id,name:item.name,kind:item.kind,size:item.size}])
  }
  back()
  notice('已附加到输入框，发送后才会处理')
 }
 return {small,open,close,opener,setOpen,setDrawer,back,newChat,newId,visit,input,focus,draft,uploads,
  attach,pickSkill,launchEditor,quick,closeEditor:()=>editAgent(undefined)}
}

const WorkspaceContext=createContext<ReturnType<typeof useWorkspaceState>|null>(null)

export function WorkspaceProvider({children}:{children:ReactNode}){
 const workspace=useWorkspaceState()
 return <WorkspaceContext.Provider value={workspace}>{children}</WorkspaceContext.Provider>
}
export function useWorkspace(){
 const value=useContext(WorkspaceContext)
 if(!value)throw Error('工作区不可用')
 return value
}

export function RailButton({label='打开导航'}:{label?:string}){
 const {opener,setOpen,open}=useWorkspace()
 if(open)return null
 return <button type="button" className="icon-btn history-reveal" ref={opener}
  aria-label={label} title={label} aria-expanded={open} aria-controls="chat-history-panel"
  onClick={()=>setOpen(true)}><PanelLeftOpen size={18}/></button>
}

export function WorkspaceTitle({title,children}:{title:string;children?:ReactNode}){
 const {assistant}=useConversation()
 const {back}=useWorkspace()
 return <header className="workspace-title">
  <div className="workspace-heading">
   <RailButton/>
   {assistant&&<IconBtn label="返回对话" title={'返回'+assistant.name} onClick={back}><ArrowLeft size={18}/></IconBtn>}
   <h1>{title}</h1>
  </div>
  <div className="workspace-actions">{children}</div>
 </header>
}
