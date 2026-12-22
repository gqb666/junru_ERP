import {useEffect,useRef,useState} from 'react'
import {Check,ChevronRight,Link2,RefreshCw} from 'lucide-react'
import {AnyRow,Change,api,asMsg,useApp} from './domain'
import {Btn,Field,Input,Spin} from './ui'

type Source={id:string;store:string;date:string;seller:string;status:string;account:string;platform:string}
type Result={matches:Source[];auto_id:string;generic:boolean;suggestions?:Source[];missing?:Pick<Source,'id'|'platform'|'date'|'seller'>[]}
const keys=['placed_on','lead_on','channel','name','owner_id','lead_account']
export function changeSlip(v:AnyRow,field:string,value:string){
 const next:AnyRow={...v,[field]:value}
 if((field==='name'||field==='channel')&&v[field]!==value&&v.lead_account)next.lead_account=''
 if(keys.includes(field)&&v[field]!==value&&(v.store_inquiry_id||v.store_origin)){
   next.store='';next.store_inquiry_id='';next.store_origin=''
 }
 return next
}

export function StoreChoice({v,on,enabled=true,registered=false}:{v:AnyRow;on:Change;enabled?:boolean;registered?:boolean}){
 const {show,data,can}=useApp()
 const [result,setResult]=useState<Result>()
 const [busy,setBusy]=useState(false),[error,fail]=useState('')
 const [seq,refresh]=useState(0)
 const [accountOpen,expand]=useState(false)
 const manual=!!v.store&&!v.store_inquiry_id
 const skip=v.store_origin==='skip'
 const lookup=enabled&&!!(v.name?.trim()||v.lead_account?.trim())&&v.channel!=='线下开发'&&!skip&&!manual
 const params=JSON.stringify(Object.fromEntries(keys.map(k=>[k,String(v[k]||'').trim()])))
 const latest=useRef({v,on,params,lookup})
 latest.current={v,on,params,lookup}
 const apply=(origin:string,source?:Source)=> {
    const {v,on}=latest.current
    on({...v,store:source?.store||'',store_inquiry_id:source?.id||'',store_origin:origin})
 }
 useEffect(()=>{
   setResult(undefined);fail('')
   if(!lookup){setBusy(false);return}
   const request=new AbortController()
   let cancelled=false
   setBusy(true)
   const timer=setTimeout(async()=>{
    try{
     const found=await api<Result>('slips/stores',JSON.parse(params),request.signal)
     if(cancelled||latest.current.params!==params||!latest.current.lookup)return
     setResult(found)
     const row=latest.current.v
     const current=found.matches.concat(found.suggestions||[]).find(s=>s.id===row.store_inquiry_id&&s.store===row.store)
     if(current&&(row.store_origin==='chosen'||found.auto_id===current.id))return
     // Do not silently rewrite a previously confirmed document.
     if(row.store_inquiry_id&&registered)return
     if(found.auto_id)apply('auto',found.matches[0])
     else if(row.store_inquiry_id)apply('')
    }catch(e){if(!cancelled)fail(asMsg(e))}
    finally{if(!cancelled)setBusy(false)}
   },250)
   return()=>{cancelled=true;request.abort();clearTimeout(timer)}
 },[params,lookup,seq,data.revision,registered])
 const provisional=!!result?.suggestions?.length&&!result.matches.length
 const matches=provisional?result!.suggestions!:result?.matches||[]
 const selected=matches.find(i=>i.id===v.store_inquiry_id&&i.store===v.store)
 const retry=()=>refresh(n=>n+1)
 const clear=()=>{apply('');retry()}
 const noMatch=lookup&&!busy&&!error&&result&&!matches.length
 const many=matches.length>1
 return <>
 <Field label="店铺 / 来源细分">
  <Input aria-label="店铺 / 来源细分" value={v.store||''} on={store=>on({...v,store,store_inquiry_id:'',store_origin:''})}
    placeholder={provisional?'选填，请核对':many?'请从下方选择':busy?'查找历史询盘…':'选填'} maxLength={240}/>
 </Field>
 {enabled&&v.channel!=='线下开发'&&<div className="wide shop-association" aria-live="polite">
  {manual?<div className="between"><span>使用已填写的店铺</span><Btn variant="link" onClick={clear}>改从询盘匹配</Btn></div>:
   skip?<div className="between"><span>本次暂不关联</span><Btn variant="link" onClick={clear}>重新匹配</Btn></div>:
   !lookup?<span>输入客户名称后，自动查找历史询盘。</span>:
   busy?<span className="inline"><Spin/>正在匹配历史询盘</span>:
   error?<div className="between"><span>{error}</span><Btn variant="link" onClick={retry}>重试</Btn></div>:
   <>
    {selected&&<div className="shop-selected">
       <span className="inline"><Link2 size={15}/><span>{v.store_origin==='chosen'?'已选择':'历史询盘自动带出'}</span><b>{selected.store}</b></span>
       <button type="button" title="查看原询盘" aria-label="查看原询盘" onClick={()=>show('inquiry',selected.id)}>{selected.date} · {selected.seller}<ChevronRight size={13}/></button>
    </div>}
    {registered&&v.store_inquiry_id&&!selected&&result&&<span className="orange">原关联发生变化，已保留登记时的店铺。请重新核对。</span>}
    {(many||(!selected&&matches.length>0))&&<> 
      <b className={selected?'':'orange'}>{provisional?'以下仅为同日同平台询盘，请核对用户 ID 后再选':selected?'可切换历史店铺':many?'有 '+matches.length+' 家匹配店铺，请选择实际来源':'请选择新的关联询盘'}</b>
      <div className="shop-list">{matches.map(m=><button type="button" key={m.id} aria-pressed={selected?.id===m.id} onClick={()=>apply('chosen',m)}>
       <span><b>{m.store}</b><small>{m.date} · {m.seller}{m.account?' · '+m.account:''}</small></span>
       {selected?.id===m.id?<Check size={16}/>:<ChevronRight size={15}/>}
      </button>)}</div>
    </>}
    {noMatch&&<span>{result.generic&&can('inquiry_review')?'找到了历史询盘，尚未登记店铺。补上后会自动带回。':'没有匹配的历史店铺，可手填或留空。'}</span>}
    {noMatch&&can('inquiry_review')&&result.missing?.map(m=><div className="shop-selected" key={m.id}><span>{m.date} · {m.platform} · {m.seller}</span>
      <button type="button" onClick={()=>show('inquiry',m.id,{returnAfterStore:true})}>去补店铺<ChevronRight size={13}/></button></div>)}
    {lookup&&<div className="shop-actions">
      <Btn variant="link" onClick={()=>expand(!accountOpen)}>{v.lead_account?'用户 ID · '+v.lead_account:'按平台用户 ID 查找'}</Btn>
      {matches.length>0||v.store_inquiry_id?<Btn variant="link" onClick={()=>apply('skip')}>暂不关联</Btn>:<Btn variant="link" onClick={retry}><RefreshCw size={12}/>重查</Btn>}
    </div>}
   </>}
  {(!manual&&!skip&&(accountOpen||!!v.lead_account&&!v.name))&&<Field label="平台用户 ID"><Input placeholder="精确匹配，请保留前导零" value={v.lead_account||''} on={value=>on(changeSlip(v,'lead_account',value))} maxLength={128}/></Field>}
 </div>}
 </>
}
