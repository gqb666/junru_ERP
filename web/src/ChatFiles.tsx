import {useRef,useState} from 'react'
import {FileSpreadsheet,FileText,Image as ImageIcon,Paperclip,X} from 'lucide-react'
import {asMsg,useApp,type AttachmentInfo,type WorkProduct} from './domain'
import {IconBtn,Spin} from './ui'
import {uploadFile} from './WorkDesk'
import './chat-files.css'

export type MessageFile = WorkProduct | {name:string;kind:'image';image:string;size:number}
const documents='.xlsx,.pdf,.csv,.txt,.md,.tsv,.json'
const images='.jpg,.jpeg,.png,.webp'

function sizeText(bytes?:number){
 if(!bytes)return ''
 return bytes<1024?bytes+' B':bytes<1048576?Math.ceil(bytes/1024)+' KB':(bytes/1048576).toFixed(1)+' MB'
}

async function prepare(file:File,vision:boolean):Promise<MessageFile>{
 if(!file.type.startsWith('image/')&&!/\.(jpe?g|png|webp)$/i.test(file.name))return uploadFile(file)
 if(!vision)throw Error('当前模型不支持图片，请改用文字、表格或可提取文字的 PDF。')
 if(!['image/png','image/jpeg','image/webp'].includes(file.type))throw Error('图片支持 PNG、JPEG 或 WebP。')
 if(!file.size||file.size>4*1024**2)throw Error('请添加 4 MB 以内的非空图片。')
 const image=await new Promise<string>((resolve,reject)=>{
  const reader=new FileReader()
  reader.onload=()=>resolve(String(reader.result))
  reader.onerror=()=>reject(Error('无法读取图片，请重新选择。'))
  reader.readAsDataURL(file)
 })
 return {name:file.name,kind:'image',size:file.size,image}
}

export function FileStrip({files,remove}:{files:AttachmentInfo[];remove?:(i:number)=>void}){
 if(!files.length)return null
 return <div className={'chat-file-strip'+(remove?'':' files-sent')} aria-label={remove?'待发送的附件':'本轮附件'}>
  {files.map((item,i)=>{
   const sheet=['xlsx','csv','tsv'].includes(item.kind)
   const Icon=sheet?FileSpreadsheet:item.kind==='image'?ImageIcon:FileText
   const type=item.kind==='image'?'图片':item.kind.toUpperCase()
   return <div className="jr-attach" key={i+'-'+item.name}>
    <i className={sheet?'sheet':item.kind==='image'?'photo':''}><Icon size={17}/></i>
    <div className="chat-file-text"><b title={item.name}>{item.name}</b>
     <small>{[type,sizeText(item.size)].filter(Boolean).join(' · ')}</small>
    </div>
    {remove&&<button type="button" aria-label={'移除附件 '+item.name} title="移除附件" onClick={()=>remove(i)}><X size={15}/></button>}
   </div>
  })}
 </div>
}

export function useChatFiles(locked:boolean,focus:()=>void){
 const {can,notice,data:{model}}=useApp()
 const enabled=can('files')&&can('query')
 const [files,set]=useState<MessageFile[]>([])
 const [uploading,loading]=useState(false)
 const picker=useRef<HTMLInputElement>(null)
 const task=useRef(false)
 const vision=!!model.vision
 async function add(list:FileList|null){
  if(!list?.length||locked||task.current||!enabled)return
  const selected=Array.from(list)
  task.current=true
  loading(true)
  let hasImage=files.some(f=>'image' in f)
  const errors:string[]=[]
  try{
   for(const file of selected){
    try{
     if(hasImage&&file.type.startsWith('image/'))throw Error('本轮已有一张图片，请移除后再更换。')
     const result=await prepare(file,vision)
     if('image' in result)hasImage=true
     set(before=>[...before,result])
    }catch(error){errors.push(file.name+' · '+asMsg(error))}
   }
   if(errors.length)notice(errors.join('，'),true)
  }finally{task.current=false;loading(false);focus()}
 }
 const input=enabled&&<input hidden type="file" multiple ref={picker} accept={documents+(vision?','+images:'')}
   onChange={e=>{void add(e.target.files);e.target.value=''}}/>
 const button=enabled&&<IconBtn label="添加附件" disabled={locked||uploading} onClick={()=>picker.current?.click()}>
   {uploading?<Spin/>:<Paperclip size={17}/>}</IconBtn>
 const strip=enabled&&!!files.length&&<div className="chat-file-well">
   <FileStrip files={files} remove={i=>set(all=>all.filter((_,n)=>n!==i))}/>
   <small>仅本轮供模型读取，可在下方填写需求</small>
 </div>
 return {files,uploading,clear:()=>set([]),input,button,strip,
  events:{
   onDragOver:(e:React.DragEvent)=>{if(e.dataTransfer.types.includes('Files'))e.preventDefault()},
   onDrop:(e:React.DragEvent)=>{if(e.dataTransfer.files.length){e.preventDefault();void add(e.dataTransfer.files)}},
   onPasteCapture:(e:React.ClipboardEvent)=>{if(e.clipboardData.files.length){e.preventDefault();void add(e.clipboardData.files)}}
  }}
}
