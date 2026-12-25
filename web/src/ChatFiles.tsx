import {useRef,useState} from 'react'
import {Paperclip} from 'lucide-react'
import {useApp,type WorkProduct} from './domain'
import {IconBtn,Spin} from './ui'
import {uploadFile} from './WorkDesk'
import {DirectoryPicker} from './Folders'
import {FileStrip,imageExtensions,useAttachments,type PhotoFile} from './Attachments'

export type MessageFile=WorkProduct|PhotoFile
const documents='.xlsx,.docx,.pptx,.pdf,.csv,.txt,.md,.tsv,.json,.zip'

export function useChatFiles(locked:boolean,focus:()=>void,
 buffer:{files:MessageFile[];setFiles:React.Dispatch<React.SetStateAction<MessageFile[]>>}){
 const {can,notice,data:{model}}=useApp()
 const [folderOpen,pickFolder]=useState(false)
 const enabled=can('files')&&can('query')
 const picker=useRef<HTMLInputElement>(null)
 const vision=!!model.vision
 const {files,uploading,clear,add,remove,include}=useAttachments<WorkProduct>(uploadFile,vision,msg=>notice(msg,true),focus,buffer)
 const choose=(list:FileList|null)=>{if(enabled&&!locked)add(list)}
 const input=enabled&&<input hidden type="file" multiple ref={picker} accept={documents+(vision?','+imageExtensions:'')}
   onChange={e=>{choose(e.target.files);e.target.value=''}}/>
 const button=enabled&&<div className="chat-file-actions"><IconBtn label="添加附件" disabled={locked} onClick={()=>picker.current?.click()}>
   {uploading?<Spin/>:<Paperclip size={17}/>}</IconBtn>
 </div>
 const strip=enabled&&!!files.length&&<div className="chat-file-well">
   <FileStrip files={files} remove={remove}/>
 </div>
 return {files,uploading,clear,switchFolder:()=>pickFolder(true),input:<>{input}{folderOpen&&<DirectoryPicker existing={files.flatMap(f=>'file_id' in f?[f.file_id]:[])}
  attach={include} close={()=>{pickFolder(false);focus()}}/>}</>,button,strip,
  events:{
   onDragOver:(e:React.DragEvent)=>{if(e.dataTransfer.types.includes('Files'))e.preventDefault()},
   onDrop:(e:React.DragEvent)=>{if(e.dataTransfer.files.length){e.preventDefault();choose(e.dataTransfer.files)}},
   onPasteCapture:(e:React.ClipboardEvent)=>{if(e.clipboardData.files.length){e.preventDefault();choose(e.clipboardData.files)}}
  }}
}
