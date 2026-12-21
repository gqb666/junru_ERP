"""Single-order projection for 成交客户信息统计表.

No second revenue ledger. The V2 demo database account has no DDL permission.
The versioned, sealed contract appendix shares the existing sales TEXT field.
Plain legacy notes remain readable. Only authorized views see decoded fields.
"""
import json
import re
from datetime import date
from decimal import Decimal,ROUND_HALF_UP
from .config import serialize,encrypt,decrypt
from .core import Rule,choice,txt,datestr,get,only,check_version,require,need,in_team,trace,rights
from .models import Sale,Inquiry,now
from .store_sources import retired

MAGIC="JR.SALE.EXTRA/1:"
FIELDS={'won_on':'成交日','lead_on':'信息获取日','store':'店铺或来源细分','client_type':'客户类别',
        'address':'项目地址','rate':'预估利润率','period_label':'时间点'}
STORES={'1688':['1688君如','1688君梦','1688智洁'],
        '百度':['百度搜索','珍岛百度','珍岛百家号'],'抖音':['蓝V抖音','抖音','珍岛抖音'],
        '小红书':['小红书','珍岛小红书'],'微信推广':['视频号','珍岛微信视频号'],
        '线下开发':['RCC瑞达恒','行业展会协会','自己开发','公司资源','转介绍','设计院','上下游配套'],
        '其他推广渠道':['京东慧采','京东君如','淘宝君如','淘宝君梦','天猫君如','快手','珍岛搜狐号','珍岛快手','珍岛美拍','珍岛哔哩哔哩','AI搜索','珍岛豆包']}
def unpack(value):
    if not value or not value.startswith(MAGIC):return value or '',{}
    raw=json.loads(decrypt(value[len(MAGIC):]))
    return raw['text'],raw['extra']

def pack(text,extra):
    if not extra and not text.startswith(MAGIC):return text
    return MAGIC+encrypt(serialize({'text':text,'extra':extra}))

def clean_extra(values,channel,lead=None,previous_store=None):
    only(values,FIELDS)
    obj={}
    for key,raw in values.items():
        if raw is None or raw=='':continue
        val=txt(raw,FIELDS[key],240 if key=='address' else 80,False)
        if not val:continue
        if key in ('lead_on','won_on'):datestr(val,FIELDS[key])
        if key=='rate':
            val=val.rstrip('%％').strip()
            need(re.fullmatch(r'-?\d{1,3}(\.\d{1,4})?',val) and -100<=Decimal(val)<=100,
                 '预估利润率须在 -100% 至 100% 之间，最多四位小数')
        if key=='store':
            need(not retired(val) or val==previous_store,'联营已停用，请核对在用店铺。')
            need(channel!='待定','请先明确主渠道，再补充店铺或来源细分')
            need(not any(val in names and family!=channel for family,names in STORES.items()),"来源细分与主渠道不匹配")
        obj[key]=val
    if lead and obj.get('lead_on'):
        need(lead==obj.pop('lead_on'),'信息获取日与关联首询不符，请先核对原询盘')
    start=lead or obj.get('lead_on')
    need(not(start and obj.get('won_on') and start>obj['won_on']),'信息获取日不能晚于成交日')
    return obj

def save(s,u,d):
    require(u,'edit_contracts')
    need(u.role!='ops',"请通过成交核对保存补充信息",403,"FORBIDDEN")
    only(d,['id','version','extra','check','basis','category'])
    o=get(s,Sale,d.get('id'))
    need(in_team(u,o.owner_id,o.team),'不在当前数据权限内',403)
    check_version(o,d.get("version"))
    need(o.status=='已审核','审核通过后才可补充成交资料')
    from .matching import History,contract
    from .models import Customer
    note,old=unpack(o.note)
    flow=old.get("flow")
    form=contract(o)
    match,lead=History(s).project(form,s.get(Customer,o.customer_id),dict(old),u,rights(u))
    info=clean_extra(d.get('extra',{}),form["channel"],lead,old.get("store"))
    check=old.get('review',{})
    changed=info!={k:v for k,v in old.items()if k in FIELDS}
    if 'category' in d and d['category']!=o.category:
        require(u,'approve')
        category=choice(d['category'],['首购','复购','待核'],'购买类型')
        trace(s,u,'更新首复购分类',o.id,o.category+' → '+category)
        o.category=category
        changed=True
    if 'check' in d:
        require(u,'approve')
        status=choice(d.get('check'),['待核','一致','有差异'],'核对结果')
        basis=txt(d.get('basis'),'核对依据',250,status!='待核')
        check={'status':status,'basis':basis,'actor':u.id,'at':now()}
    elif changed and check:
        check={'status':'待核','basis':'成交资料已修改，请重新核对','actor':u.id,'at':now()}
    if flow:
        if changed:flow["verified"]=False
        info["flow"]=flow
    if check:info['review']=check
    o.note=pack(note,info);o.version+=1
    trace(s,u,'补充成交资料' if 'check' not in d else '人工核对成交',o.id,check.get("status","待核"))
    return {'id':o.id,'message':'成交资料已保存，签约业绩与回款不变'}

def enrich(o,leads,month,*,history=None,customer=None,user=None,grants=None):
    text,info=unpack(o.pop('note',''))
    review=info.pop('review',{})
    match=None
    if history is not None and o["status"]=="已审核":
        match,linked_on=history.project(o,customer,info,user,grants)
    else:
        linked=leads.get(o["inquiry_id"])
        linked_on=linked["date"] if linked and linked["status"]=="有效" else None
    info.pop("flow",None)
    lead=linked_on or info.get('lead_on')
    signed=o['signed_on']
    end=info.get('won_on')
    days=(date.fromisoformat(end)-date.fromisoformat(lead)).days if lead and end else None
    amount=(o['amount'] if signed[:7]==month else 0)+sum(a['amount']for a in o['changes']if a['effective_on'][:7]==month)
    margin=None
    if info.get('rate') is not None:
        margin=int((Decimal(o['amount'])*Decimal(info['rate'])/100).quantize(Decimal("1"),rounding=ROUND_HALF_UP))
    o.update(note=text,deal=dict(extra=info,review=review,lead_on=lead,lead_linked=bool(linked_on),days=days,
           estimated_gross=margin,period_amount=amount))
    if match:o["deal"]["match"]=match