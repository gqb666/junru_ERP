import {createContext,memo,useContext,useId,useState,type ComponentProps} from 'react'
import Markdown,{type ExtraProps} from 'react-markdown'
import remarkGfm from 'remark-gfm'
import {ExternalLink,ImageOff} from 'lucide-react'
import {WorkDialog} from './Operations'
import {ReplyTable,replyTables} from './ReplyTable'
import type {Message} from './useConversation'

const mdPlugins=[remarkGfm]
const htmlPlugins=[replyTables]
const InLink=createContext(false)
type Photo={src:string;original:string;label:string}
const Media=createContext<{media?:Message['media'];preview:(photo:Photo)=>void;streaming:boolean}>({preview:()=>{},streaming:false})

function Link({node,children,href,...props}:ComponentProps<'a'>&ExtraProps){
 if(!href)return <>{children}</>
 // Footnotes are local to this reply. Do not replace the workspace hash route.
 const local=href.startsWith('#')
 return <a {...props} href={href} target={local?undefined:'_blank'} rel="noopener noreferrer"
  onClick={local?e=>{
   e.preventDefault()
   const root=e.currentTarget.closest('.chat-markdown')
   const target=root?.querySelector<HTMLElement>('#'+CSS.escape(href.slice(1)))
   target?.scrollIntoView({block:'center'})
   target?.focus({preventScroll:true})
  }:undefined}><InLink.Provider value>{children}</InLink.Provider></a>
}

function Picture({src,alt,title}:ComponentProps<'img'>){
 const {media,preview,streaming}=useContext(Media)
 const linked=useContext(InLink)
 const [failed,fail]=useState('')
 const label=alt||title||'图片'
 if(!src||streaming)return <span>{alt}</span>
 let original:string
 try{
  const url=new URL(src)
  if(!['https:','http:'].includes(url.protocol)||url.username||url.password)return <span>{alt}</span>
  original=url.href
 }catch{return <span>{alt}</span>}
 const local=media?.[src]||media?.[original]
 if(!local||failed===local){
  const fallback=<><ImageOff size={15} aria-hidden/>{label}</>
  return linked?<span className="md-unavailable">{fallback}</span>:
   <a className="md-unavailable" href={original} target="_blank" rel="noopener noreferrer" title="图片无法预览，打开原链接">{fallback}<ExternalLink size={13}/></a>
 }
 const image=<img src={local} alt={alt||''} title={title} loading="lazy" decoding="async" onError={()=>fail(local)}/>
 if(linked)return image
 return <button type="button" className="md-image" aria-label={'放大图片 · '+label} aria-haspopup="dialog"
  onClick={()=>preview({src:local,original,label})}>{image}</button>
}

type Props={text:string;streaming:boolean;media?:Message['media'];buyers?:string[];onBuyer?:(id:string)=>void}
export const MessageBody=memo(function MessageBody({text,streaming,media,onBuyer,buyers}:Props){
 const [photo,preview]=useState<Photo>()
 const prefix='reply-'+useId()+'-'
 // Keep a partially received table row out of the rendered table.
 const lastLine=text.lastIndexOf('\n')+1
 const markdown=streaming&&text.slice(lastLine).trimStart().startsWith('|')?text.slice(0,lastLine):text
 return <div className="chat-markdown">
  <Media.Provider value={{media,preview,streaming}}>
   <Markdown skipHtml remarkPlugins={mdPlugins} rehypePlugins={htmlPlugins}
    remarkRehypeOptions={{clobberPrefix:prefix,footnoteLabel:'注释',footnoteBackLabel:'返回正文'}}
    components={{
     a:Link,img:Picture,
     code:function Code({node,children,...props}){
      const linked=useContext(InLink)
      if(!linked&&onBuyer&&typeof children==='string'&&buyers?.includes(children))
       return <button type="button" className="inquiry-id-link" title="查看这位买家的聊天记录" onClick={()=>onBuyer(children)}><code>{children}</code></button>
      return <code {...props}>{children}</code>
     },
     table:ReplyTable,
     td:({node,children,...props})=><td {...props}>
      {typeof node?.properties.dataBar==='number'?<>
       <span className="reply-bar" aria-hidden="true"><span style={{width:node.properties.dataBar+'%'}}/></span>
       <span style={{minWidth:node.properties.dataDigits+'ch'}}>{children}</span>
      </>:children}
     </td>
    }}>
    {markdown}
   </Markdown>
  </Media.Provider>
  {photo&&<WorkDialog title={photo.label} close={()=>preview(undefined)}>
   <img className="md-preview" src={photo.src} alt={photo.label}/>
   <a href={photo.original} target="_blank" rel="noopener noreferrer">查看原图 <ExternalLink size={14}/></a>
  </WorkDialog>}
 </div>
})
