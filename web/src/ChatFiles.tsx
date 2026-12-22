import {useRef} from 'react'
import {Paperclip} from 'lucide-react'
import {useApp,type WorkProduct} from './domain'
import {IconBtn,Spin} from './ui'
import {uploadFile} from './WorkDesk'
import {FileStrip,imageExtensions,useAttachments,type PhotoFile} from './Attachments'

export type MessageFile=WorkProduct|PhotoFile
const documents='.xlsx,.pdf,.csv,.txt,.md,.tsv,.json'

export function useChatFiles(locked:boolean,focus:()=>void){
 const {can,notice,data:{model}}=useApp()
 const enabled=can('files')&&can('query')
 const picker=useRef<HTMLInputElement>(null)
 const vision=!!model.vision
 const {files,uploading,clear,add,remove}=useAttachments(uploadFile,vision,msg=>notice(msg,true),focus)
 const choose=(list:FileList|null)=>{if(enabled&&!locked)add(list)}
 const input=enabled&&<input hidden type="file" multiple ref={picker} accept={documents+(vision?','+imageExtensions:'')}
   onChange={e=>{choose(e.target.files);e.target.value=''}}/>
 const button=enabled&&<IconBtn label="添加附件" disabled={locked} onClick={()=>picker.current?.click()}>
   {uploading?<Spin/>:<Paperclip size={17}/>}</IconBtn>
 const strip=enabled&&!!files.length&&<div className="chat-file-well">
   <FileStrip files={files} remove={remove}/>
 </div>
 return {files,uploading,clear,input,button,strip,
  events:{
   onDragOver:(e:React.DragEvent)=>{if(e.dataTransfer.types.includes('Files'))e.preventDefault()},
   onDrop:(e:React.DragEvent)=>{if(e.dataTransfer.files.length){e.preventDefault();choose(e.dataTransfer.files)}},
   onPasteCapture:(e:React.ClipboardEvent)=>{if(e.clipboardData.files.length){e.preventDefault();choose(e.clipboardData.files)}}
  }}
}
