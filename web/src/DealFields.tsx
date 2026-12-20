import {useId} from 'react'
import {DealFieldsData,useApp} from './domain'
import {Field,Input} from './ui'

export function DealFields({value,on,channel,lead,disabled=false}:{value:DealFieldsData;on:(d:DealFieldsData)=>void;channel?:string;lead?:string;disabled?:boolean}){
 const {data}=useApp(),uid=useId()
 const props=(key:keyof DealFieldsData)=>({value:value[key]||'',on:(v:string)=>on({...value,[key]:v})})
 const stores=data.deal_sources[channel||'']||[]
 return <fieldset disabled={disabled} className="form-grid">
 <Field label="信息获取日" hint={lead?'取自所选询盘':undefined}>{lead?<Input value={lead} disabled type="date"/>:<Input type="date" {...props('lead_on')}/>}</Field>
 <Field label="成交日" hint="单独记录，不改变签约月份"><Input type="date" {...props('won_on')}/></Field>
 <Field label="店铺 / 细分来源"><Input list={uid+'store'} {...props('store')} placeholder={channel==='待定'?'先选择主渠道':channel||'选填'} maxLength={80}/>
 <datalist id={uid+'store'}>{stores.map(v=><option key={v} value={v}/>)}</datalist></Field>
 <Field label="客户类别"><Input list={uid+'client'} {...props('client_type')} placeholder="例如 终端-公司采购" maxLength={80}/>
 <datalist id={uid+'client'}>{['终端-公司采购','终端-个人买家','经销商-工程配套','经销商-贸易公司','大型集团-建筑公司','大型集团-机电安装','水箱厂','安装公司','机电安装-设备用水'].map(v=><option key={v}>{v}</option>)}</datalist></Field>
 <Field label="项目地址" wide><Input {...props('address')} maxLength={240} placeholder="选填"/></Field>
 <Field label="预估利润率（%）"><Input inputMode="decimal" {...props('rate')} placeholder="如 20 代表 20%"/></Field>
 <Field label="时间点" hint="沿用原表分类，可手填"><Input {...props('period_label')} list={uid+'period'} placeholder="如 线上新增" maxLength={80}/>
 <datalist id={uid+'period'}>{['线上新增','线下新增','线下复购','25年12月前线上复购','26年1月25日后线上复购','26年6月10日后线上复购','26年9月1日后线上复购'].map(v=><option key={v}>{v}</option>)}</datalist></Field>
 </fieldset>
}
