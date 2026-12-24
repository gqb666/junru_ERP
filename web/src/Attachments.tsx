import {useEffect,useLayoutEffect,useRef,useState} from 'react'
import {FileSpreadsheet,FileText,Image as ImageIcon,X} from 'lucide-react'
import {api,asMsg,type AttachmentInfo} from './domain'
import {WorkDialog} from './Operations'
import {sheetStyle,type SheetStyle} from './sheetStyle'
import './chat-files.css'

export type PhotoFile={kind:'image';name:string;size:number;preview:string;original:Blob;optimized?:Blob;style?:SheetStyle}
const imageLimit=4*1024**2
export const imageExtensions='.jpg,.jpeg,.png,.webp'

function sizeText(bytes?:number){
 if(!bytes)return ''
 return bytes<1024?bytes+' B':bytes<1048576?Math.ceil(bytes/1024)+' KB':(bytes/1048576).toFixed(1)+' MB'
}

async function picture(file:File,vision:boolean):Promise<PhotoFile>{
 if(!vision)throw Error('当前模型不支持图片，请改用文字、表格或可提取文字的 PDF。')
 if(!file.size)throw Error('图片为空，请重新选择。')
 const head=new Uint8Array(await file.slice(0,12).arrayBuffer())
 const starts=(sig:number[])=>sig.every((byte,i)=>head[i]===byte)
 const type=starts([137,80,78,71,13,10,26,10])?'image/png':starts([255,216,255])?'image/jpeg':
  starts([82,73,70,70])&&String.fromCharCode(...head.slice(8))==='WEBP'?'image/webp':''
 if(!type)throw Error('图片支持 PNG、JPEG 或 WebP。')
 const original=file.type===type?file:file.slice(0,file.size,type)
 const url=URL.createObjectURL(original)
 try{
  const img=new Image()
  img.src=url
  await img.decode()
  // Keep the full original for local inspection. Only oversized camera
  // photos need a smaller model input. Measure the grid before JPEG compression.
  const canvas=document.createElement('canvas')
  const ctx=canvas.getContext('2d',{alpha:false})
  if(!ctx)throw Error()
  const longest=Math.max(img.naturalWidth,img.naturalHeight)
  const render=(edge:number)=>{
   const scale=Math.min(1,edge/longest)
   canvas.width=Math.max(1,Math.round(img.naturalWidth*scale))
   canvas.height=Math.max(1,Math.round(img.naturalHeight*scale))
   ctx.fillStyle='#fff'
   ctx.fillRect(0,0,canvas.width,canvas.height)
   ctx.drawImage(img,0,0,canvas.width,canvas.height)
  }
  let optimized:Blob|undefined
  if(original.size>imageLimit){
   for(const edge of [3840,2880,2048,1440]){
    render(edge)
    const result=await new Promise<Blob|null>(resolve=>canvas.toBlob(resolve,'image/jpeg',.9))
    if(result&&result.size<=imageLimit){optimized=result;break}
   }
   if(!optimized)throw Error()
  }
  render(1024)
  const style=sheetStyle(ctx.getImageData(0,0,canvas.width,canvas.height))
  let preview=''
  for(const edge of [480,320,192]){
   render(edge)
   preview=canvas.toDataURL('image/jpeg',.84)
   if(preview.length<=65536)break
  }
  return {kind:'image',name:file.name||'图片',size:file.size,preview,original,optimized,style}
 }catch{throw Error('图片无法打开，请检查文件是否完整。')}
 finally{URL.revokeObjectURL(url)}
}

// Queue successive drops/pastes, including identical clipboard filenames.
// Cancel outstanding additions when the user leaves the composer.
export function useAttachments<T extends AttachmentInfo>(read:(f:File)=>Promise<T>,vision:boolean,
 onError:(message:string)=>void,ready:()=>void,
 buffer?:{files:(T|PhotoFile)[];setFiles:React.Dispatch<React.SetStateAction<(T|PhotoFile)[]>>}){
 const [local,setLocal]=useState<(T|PhotoFile)[]>([])
 const files=buffer?.files??local,setFiles=buffer?.setFiles??setLocal
 const [uploading,setUploading]=useState(false)
 const generation=useRef(0)
 const tail=useRef(Promise.resolve())
 useEffect(()=>()=>{generation.current++},[])
 function clear(){
  generation.current++
  setFiles([])
  setUploading(false)
 }
 function remove(index:number){setFiles(all=>all.filter((_,i)=>index!==i))}
 function add(list:FileList|null){
  if(!list?.length)return
  const batch=Array.from(list),version=generation.current
  setUploading(true)
  const task=tail.current.then(async()=>{
   const errors:string[]=[]
   for(const file of batch){
    if(version!==generation.current)return
    try{
     const image=file.type.startsWith('image/')||/\.(jpe?g|png|webp)$/i.test(file.name)
     const result=image?await picture(file,vision):await read(file)
     if(version===generation.current)setFiles(items=>[...items,result])
    }catch(error){errors.push(file.name+' · '+asMsg(error))}
   }
   if(errors.length&&version===generation.current)onError(errors.join('，'))
  })
  tail.current=task
  void task.finally(()=>{
   if(version===generation.current&&task===tail.current){setUploading(false);ready()}
  })
 }
 return {files,uploading,add,remove,clear,include:(items:T[])=>setFiles(prev=>[...prev,...items])}
}

async function dataUrl(file:Blob){
 return new Promise<string>((resolve,reject)=>{
  const reader=new FileReader()
  reader.onload=()=>resolve(String(reader.result))
  reader.onerror=()=>reject(Error('无法读取图片，请重新选择。'))
  reader.readAsDataURL(file)
 })
}

type Channel='chat'|'agent1688'|'entry'
export function discardPhotos(key:string,channel:Channel){
 void api('chat/discard-images',{key,channel}).catch(()=>{}) // Unreachable uploads also expire on the server.
}
// Each image travels in its own request. One-time handles preserve selection
// order even when requests finish out of order.
export async function uploadPhotos(files:PhotoFile[],key:string,channel:Channel,signal?:AbortSignal,
 progress?:(done:number)=>void){
 const handles:string[]=[]
 let done=0
 for(let i=0;i<files.length;i+=3){
  signal?.throwIfAborted()
  const batch=await Promise.allSettled(files.slice(i,i+3).map(async file=>{
   const image=await dataUrl(file.optimized||file.original)
   signal?.throwIfAborted()
   const result=await api<{id:string}>('chat/upload-image',{key,channel,image,name:file.name,
    preview:channel==='entry'?undefined:file.preview,sheet_style:channel==='entry'?undefined:file.style},signal)
   progress?.(++done)
   return result.id
  }))
  for(const result of batch){
   if(result.status==='rejected')throw result.reason
   handles.push(result.value)
  }
 }
 return handles
}

type FileView=AttachmentInfo&{original?:Blob;optimized?:Blob}
const visiblePreviews=new WeakMap<AttachmentInfo,HTMLImageElement>()

// Older conversations have previews but no measurements. Reuse pixels already
// displayed in this conversation, without fetching or uploading a file again.
export function priorSheetStyle(attachments?:AttachmentInfo[]){
 const photos=attachments?.filter(f=>f.kind==='image')??[]
 const turn=photos[0]?.preview?.match(/^\/api\/chat\/thumbnail\/([a-f0-9]{32})\//)?.[1]
 if(!turn||photos.length>30)return
 const canvas=document.createElement('canvas')
 const ctx=canvas.getContext('2d',{alpha:false})
 if(!ctx)return
 const styles=[]
 for(const photo of photos){
  const img=visiblePreviews.get(photo)
  if(!photo.preview?.startsWith('/api/chat/thumbnail/'+turn+'/')||!img?.complete||!img.naturalWidth||
    Math.max(img.naturalWidth,img.naturalHeight)>480)return
  canvas.width=img.naturalWidth
  canvas.height=img.naturalHeight
  ctx.drawImage(img,0,0)
  const style=sheetStyle(ctx.getImageData(0,0,canvas.width,canvas.height))
  styles.push(style??{})
 }
 if(styles.some(style=>Object.keys(style).length))return {turn,styles}
}

function PhotoDialog({photo,close}:{photo:FileView;close:()=>void}){
 const [src,show]=useState(photo.original?undefined:photo.preview)
 useLayoutEffect(()=>{
  if(!photo.original)return
  const url=URL.createObjectURL(photo.original)
  show(url)
  return()=>URL.revokeObjectURL(url)
 },[photo])
 return <WorkDialog title={photo.name} close={close}><img className="jr-photo-large" alt={photo.name} src={src}/></WorkDialog>
}

export function FileStrip({files,remove,disabled=false}:{files:FileView[];remove?:(i:number)=>void;disabled?:boolean}){
 const [photo,view]=useState<FileView>()
 const strip=useRef<HTMLDivElement>(null)
 const lastCount=useRef(0)
 useEffect(()=>{
  const el=strip.current
  if(el&&remove&&files.length>lastCount.current)el.scrollTop=el.scrollHeight
  lastCount.current=files.length
 },[files.length,!!remove])
 if(!files.length)return null
 return <div ref={strip} className={'chat-file-strip'+(remove?'':' files-sent')} aria-label={remove?'待发送的附件':'本轮附件'}>
  {files.map((item,i)=>{
   const sheet=['xlsx','csv','tsv'].includes(item.kind)
   const Icon=sheet?FileSpreadsheet:item.kind==='image'?ImageIcon:FileText
   const type=item.kind==='image'?'图片':item.kind.toUpperCase()
   const info=[item.name,sizeText(item.size),item.optimized?'发送时压缩至 '+sizeText(item.optimized.size):''].filter(Boolean).join(' · ')
   const close=remove&&<button type="button" className="jr-attach-remove" aria-label={'移除附件 '+item.name}
     disabled={disabled} title="移除附件" onClick={()=>remove(i)}><X size={14}/></button>
   if(item.kind==='image'&&item.preview)return <div className="jr-attach jr-photo" key={i+'-'+item.name}>
    <button type="button" className="jr-photo-open" onClick={()=>view(item)} title={info} aria-label={'预览图片 '+item.name} aria-haspopup="dialog">
     <img alt={item.name} src={item.preview} loading={remove?'eager':'lazy'} decoding="async"
      ref={el=>{if(el&&!remove)visiblePreviews.set(item,el);else visiblePreviews.delete(item)}}/>
     <span>{item.name}</span>
     {item.optimized&&<small>发送时压缩</small>}
    </button>
    {close}
   </div>
   return <div className="jr-attach jr-document" key={i+'-'+item.name} title={info}>
    <i className={sheet?'sheet':''}><Icon size={17}/></i>
    <div className="chat-file-text"><b>{item.name}</b><small>{[type,sizeText(item.size)].filter(Boolean).join(' · ')}</small></div>
    {close}
   </div>
  })}
  {photo&&<PhotoDialog photo={photo} close={()=>view(undefined)}/>}
 </div>
}
