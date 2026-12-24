import {useId,useLayoutEffect,useRef,useState} from 'react'
import {Copy,EllipsisVertical,Pin,PinOff,Trash2} from 'lucide-react'
import {copy,useApp} from './domain'

export function SessionMenu({id,history=false,running=false,remove,onOpen,pinned,pin}:{
 id:string;history?:boolean;running?:boolean;remove?:()=>void;onOpen?:()=>void;pinned?:boolean;pin?:()=>void
}){
 const {notice}=useApp()
 const menu=useRef<HTMLDivElement>(null),trigger=useRef<HTMLButtonElement>(null)
 const [opened,open]=useState(false),[manual,reveal]=useState(false)
 const uid=useId()
 useLayoutEffect(()=>{
  if(!opened)return
  const el=menu.current!,button=trigger.current!
  const reset=()=>{open(false);reveal(false)}
  const outside=(e:Event)=>{if(!el.contains(e.target as Node)&&!button.contains(e.target as Node))reset()}
  const scroll=(e:Event)=>{if(e.target instanceof Element&&e.target.contains(button))reset()}
  if(el.showPopover&&!el.matches(':popover-open'))el.showPopover()
  const a=button.getBoundingClientRect()
  const up=innerHeight-a.bottom<el.offsetHeight+14&&a.top>innerHeight-a.bottom
  el.style.left=Math.max(8,Math.min(innerWidth-el.offsetWidth-8,history?a.right-el.offsetWidth:a.left))+'px'
  el.style.top=Math.max(8,Math.min(innerHeight-el.offsetHeight-8,up?a.top-el.offsetHeight-6:a.bottom+6))+'px'
  if(manual)el.querySelector('input')?.select()
  else el.querySelector('button')?.focus({preventScroll:true})
  document.addEventListener('pointerdown',outside,true)
  document.addEventListener('focusin',outside)
  window.addEventListener('resize',reset)
  document.addEventListener('scroll',scroll,true)
  return ()=>{
    document.removeEventListener('pointerdown',outside,true)
    document.removeEventListener('focusin',outside)
    window.removeEventListener('resize',reset)
    document.removeEventListener('scroll',scroll,true)
  }
 },[opened,history,manual])
 function close(){
  open(false);reveal(false)
  trigger.current?.focus({preventScroll:true})
 }
 function show(){
  if(opened){close();return}
  onOpen?.()
  open(true)
 }
 async function copyId(){
  try{
   await copy(id)
   if(!menu.current)return
   close();notice('已复制此对话 SessionID')
  }catch{
   if(menu.current)reveal(true)
  }
 }
 return <>
  <button type="button" ref={trigger} className={'session-more icon-btn'+(running?' generating':'')}
    aria-label={history?'会话操作':'当前对话操作'} title="更多操作" disabled={!id}
    aria-haspopup="menu" aria-expanded={opened} aria-controls={uid} onClick={show}
    onKeyDown={e=>{if(e.key==='ArrowDown'){e.preventDefault();show()}}}>
    {running&&<span className="chat-thread-spinner" role="status" aria-label="正在生成"/>}
    <EllipsisVertical size={17}/>
  </button>
  {opened&&<div ref={menu} id={uid} popover="manual" className="session-menu" role="menu" aria-label="对话操作"
    onKeyDown={e=>{
      if(e.key==='Escape'||e.key==='Tab'){e.stopPropagation();e.preventDefault();close();return}
      if(!['ArrowDown','ArrowUp','Home','End'].includes(e.key))return
      e.stopPropagation();e.preventDefault()
      const buttons=[...e.currentTarget.querySelectorAll('button')]
      const next=buttons.indexOf(document.activeElement as HTMLButtonElement)+(e.key==='ArrowDown'?1:-1)
      buttons[e.key==='Home'?0:e.key==='End'?buttons.length-1:(next+buttons.length)%buttons.length]?.focus()
    }}>
   <button type="button" role="menuitem" onClick={copyId}><Copy size={15}/>复制此对话 SessionID</button>
   {manual&&<label>请手动复制<input aria-label="此对话 SessionID" readOnly value={id} onFocus={e=>e.target.select()}/></label>}
   {pin&&<button type="button" role="menuitem" onClick={()=>{close();pin()}}>
    {pinned?<PinOff size={15}/>:<Pin size={15}/>}{pinned?'取消置顶':'置顶会话'}
   </button>}
   {remove&&<button type="button" role="menuitem" className="session-remove" onClick={()=>{close();remove()}}><Trash2 size={15}/>删除会话</button>}
  </div>}
 </>
}
