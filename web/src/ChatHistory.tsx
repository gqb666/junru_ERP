import {useEffect,useRef,useState} from 'react'
import {History,MessageSquare,PanelLeftClose,RotateCcw,Search,X} from 'lucide-react'
import {SessionMenu} from './SessionMenu'
import {type ChatThread,when} from './domain'
import {Btn,IconBtn,Notice,Spin} from './ui'

function groupName(updated:string,today:string){
 const days=Math.round((Date.parse(today)-Date.parse(updated.slice(0,10)))/86400000)
 return days<=0?'今天':days===1?'昨天':days<7?'近 7 天':updated.slice(0,7).replace('-',' 年 ')+' 月'
}

export function ChatHistory({items,active,sessionId,sendingTitle,select,remove,loading,error,request,close,locked,open,small}:{
 items:ChatThread[];active:string;sessionId:string;sendingTitle?:string;select:(id:string)=>void;remove:(id:string)=>Promise<void>;
 loading:boolean;error:string;request:()=>void;close:()=>void;locked:boolean;open:boolean;small:boolean
}){
 const [pending,confirm]=useState(''), [filter,search]=useState('')
 // Keep the temporary first turn separate from the saved selection.
 const visible=sendingTitle?[{id:active,title:sendingTitle,updated_at:new Date().toISOString()},...items.filter(t=>t.id!==active)]:items
 const rows=visible.filter(t=>t.title.toLowerCase().includes(filter.trim().toLowerCase()))
 const panel=useRef<HTMLElement>(null)
 const today=when(Date.now()).slice(0,10)
 useEffect(()=>{
  if(!sendingTitle)return
  confirm('');search('')
  panel.current?.querySelector('.chat-history-list')?.scrollTo({top:0})
 },[sendingTitle])
 useEffect(()=>{
  if(!open){confirm('');search('');return}
  const current=panel.current?.querySelector<HTMLButtonElement>('.chat-thread[aria-current="true"]')
  current?.scrollIntoView({block:'nearest'})
  if(small)panel.current?.querySelector<HTMLButtonElement>('[aria-label="收起历史"]')?.focus({preventScroll:true})
 },[open,small])
 function trap(e:React.KeyboardEvent){
  if(e.key==='Escape'&&pending){e.stopPropagation();confirm('');return}
  if(!small||e.key!=='Tab')return
  const all=panel.current?.querySelectorAll<HTMLElement>('button:enabled,input')
  if(!all?.length)return
  const first=all[0],last=all[all.length-1]
  if(e.shiftKey&&document.activeElement===first){e.preventDefault();last.focus()}
  if(!e.shiftKey&&document.activeElement===last){e.preventDefault();first.focus()}
 }
 return <div className="chat-rail" id="chat-history-panel" inert={!open}>
  <aside ref={panel} className="chat-history" aria-label="历史会话列表" role={small?'dialog':undefined}
   aria-modal={small||undefined} onKeyDown={trap}>
   <div className="between"><h3>历史会话</h3>
    <div><IconBtn label="刷新历史" disabled={locked||loading} onClick={request}><RotateCcw size={15}/></IconBtn>
     <IconBtn label="收起历史" onClick={close}>{small?<X size={17}/>:<PanelLeftClose size={16}/>}</IconBtn></div>
   </div>
   {(items.length>5||filter)&&<label className="chat-search"><Search size={15}/><input value={filter} onChange={e=>{search(e.target.value);confirm('')}} placeholder="搜索会话" aria-label="搜索会话"/></label>}
   <div className="chat-history-list">
    {error&&!sendingTitle?<Notice kind="error">{error}</Notice>:loading?<span className="chat-progress"><Spin/>加载中</span>:
     !rows.length?<div className="chat-history-empty">
      {filter?<Search size={22}/>:<History size={22}/>}
      <p>{filter?'没有匹配的会话':'暂无历史会话'}</p>
      <small>{filter?'换个关键词试试':'发出消息后，可以在这里接着聊。'}</small>
     </div>:
     rows.map((item,i)=>{
      const stamp=when(item.updated_at),group=groupName(stamp,today)
      const running=!!sendingTitle&&active===item.id
      const start=i===0||group!==groupName(when(rows[i-1].updated_at),today)
      return <div key={item.id}>
       {start&&<h4 className="chat-history-day">{group}</h4>}
       <div className={'chat-history-item'+(active===item.id?' current':'')}>
        <button type="button" className="chat-thread" aria-current={item.id===active} aria-busy={running} disabled={locked}
         title={item.title+' · '+stamp} onClick={()=>{confirm('');select(item.id)}}>
         <MessageSquare size={15}/><strong>{item.title}</strong>
        </button>
        <SessionMenu key={running?sessionId:item.id} history id={running?sessionId:item.id} running={running}
          onOpen={()=>confirm('')} remove={locked?undefined:()=>confirm(item.id)}/>
        {item.id&&pending===item.id&&<div className="chat-confirm"><Btn className="sm" variant="ghost" disabled={locked} onClick={()=>confirm('')}>取消</Btn>
         <Btn className="sm" variant="danger" disabled={locked} onClick={async()=>{await remove(item.id);confirm('')}}>确认删除</Btn></div>}
       </div>
      </div>
     })}
   </div>
  </aside>
 </div>
}
