"""Shop chat's read contracts. A provider listing is metadata, never permission.

Local contracts constrain what can be sent even if a catalog entry, a skill
or the calling model suggests extra arguments. The public MCP is unchanged.
"""
from __future__ import annotations
from dataclasses import dataclass
import re
from datetime import datetime

from jsonschema import Draft202012Validator

from . import commerce,merchant_tools
from .core import need,Rule

FIND="search_1688_tools"
READ="read_1688_tool"
LABELS={FIND:"查找店铺工具",READ:"读取平台资料"}
GUIDE="cha88-company-report-skill"
SEARCH="companySearch"
CHECK="customer_88cha_company_query_data"
LINK="cbu_501498_loginid_to_company"
RISK={"basic":"工商信息","business_abnormal":"经营异常","administrative_penalty":"行政处罚",
      "tax_arrears":"欠税","enforcement":"被执行","dishonest_enforcement":"失信",
      "restricted_consumption":"限制消费","terminated_enforcement":"终本案件"}
CREDIT=r"[0-9A-HJ-NPQRTUWXY]{18}"
MAX_PAGE=5

@dataclass(frozen=True)
class Read:
    title:str
    words:str
    guide:str
    fields:dict
    required:tuple=()
    inquiries:bool=False
    ads:bool=False

    def schema(self):
        return dict(type="object",properties=self.fields,required=list(self.required),additionalProperties=False)


def text(length=100):
    return dict(type="string",minLength=1,maxLength=length,pattern=r"^[^<>{}\[\]\x00-\x1f]+$")


def integer(limit):
    return dict(type="integer",minimum=1,maximum=limit)


def one(*values):
    return dict(type="string",enum=list(values))


DATE=dict(type="string",pattern=r"^\d{4}-\d{2}-\d{2}$")
STAMP=dict(type="string",pattern=r"^\d{8}$")
CRM="1688-shop-crm-customer-filter"
RECEPTION="1688-cowboy"
RFQ="1688-opportunity-rfq"
ITEM="1688-product-analysis"

# Field names and types match the connector. Identity is injected by the
# authenticated transport, never by a user-supplied login or request envelope.
READS={
    SEARCH:Read("搜索企业主体","背调 信用 工商 公司名称 88查 风险",GUIDE,
                dict(query=text(),pageNo=integer(100),pageSize=integer(MAX_PAGE)),("query",)),
    CHECK:Read("工商与风险核验","背调 企业征信 信用 失信 处罚 欠税 被执行 88查",GUIDE,
               dict(social_credit_code=dict(type="string",pattern="^"+CREDIT+"$"),
                    dimensions=dict(type="array",items=one(*RISK),minItems=1,maxItems=len(RISK),uniqueItems=True),
                    limit=integer(100)),("social_credit_code","dimensions")),
    LINK:Read("买家关联企业","买家 背调 客户 关联企业 关联公司 公司名称 企业名称 企业主体 昵称查企 旺旺账号",
              GUIDE,dict(loginId=dict(type="string",minLength=1,maxLength=100,description="买家旺旺账号")),
              ("loginId",)),
    "1688_source_suppliers_infos":Read("搜索供应商和工厂","找厂家 找工厂 找供应商 寻源 供应商详情",
              "1688-sourcing",dict(keyword=text(80),index=integer(500)),("keyword",)),
    "tool_1688_knowledge_rag_query":Read("平台规则和学习中心","平台知识 1688规则 开店 处罚规则 规则检索",
              "1688-shop-study-knowledge",dict(input=text(320),limit=one("1","3","5","10","20")),("input",)),
    "csbc_opportunity_query":Read("询报价商机","询报价 RFQ 商机 待报价",RFQ,{},inquiries=True),
    "newton_product_opportunity_overview":Read("商品机会总览","买家在找 买家在问 新发品机会 商机",RFQ,{}),
    "customer_stats":Read("客户统计","CRM 客户总数 近7天新增客户",CRM,{},inquiries=True),
    "customer_attr_field_config":Read("客户筛选条件","CRM 客户标签 自定义属性 字段",CRM,{},inquiries=True),
    "crm_reach_effect_query":Read("客群触达效果","客户运营 CRM 触达计划 效果","1688-shop-aicrm-segment-reach-strategy",
               dict(days=one("7","30"),pageSize=one("10","20","50","100")),inquiries=True),
    "cowboy_daily_report":Read("接待助手日报","AI客服 接待 日报 接待数 转人工",RECEPTION,
               dict(date=DATE),("date",),True),
    "1688_bp_inquiry_evaluate_metrics":Read("客服质检指标","客服质检 接待评估","1688-inquiry-evaluate",
               dict(dayRange=one("1","7","30")),inquiries=True),
    "1688_bp_inquiry_evaluate_summary":Read("业务员询盘评估","接待 客服质检 业务员评分","1688-inquiry-evaluate",
               dict(startAt=STAMP,endAt=STAMP),("startAt","endAt"),True),
    "1688_product_trending_plan_candidates":Read("爆品通候选","爆品 候选商品 商品池","1688-product-trending-plan",{},ads=True),
    "skill_1688_item_select_get_shop_data":Read("商品圈选店铺概况","重点品 圈选 店铺维度",ITEM,{}),
}


def authorize_scope(allowed,skill):
    if not {"search_skills","load_skill"}<=allowed:return ()
    # Limit a guide’s display list, never the set used by the chat dispatcher.
    chosen=skill.removeprefix("guide:") if skill.startswith("guide:") else ""
    return tuple(k for k,v in READS.items() if (not v.inquiries or "shop_1688_inquiry_details" in allowed)
                 and (not v.ads or "shop_1688_ad_compare" in allowed) and (not chosen or chosen==v.guide))


def validate(spec,params):
    need(Draft202012Validator(spec.schema()).is_valid(params) and
         all(not isinstance(v,str) or v.strip() for v in params.values()),
         "请按该工具的参数说明填写必填字段，不要添加账号或额外参数。",422,"TASK_INPUT")
    try:
        for k,fmt in (("date","%Y-%m-%d"),("startAt","%Y%m%d"),("endAt","%Y%m%d")):
            if k in params:datetime.strptime(params[k],fmt)
    except ValueError:raise Rule("请核对日期。",422,"TASK_INPUT") from None
    if "startAt" in params:need(params["startAt"]<=params["endAt"],"日期先后顺序有误。",422,"TASK_INPUT")


def compatible(entry,spec):
    if not entry or not entry.get("scoped"):return False
    schema=entry.get("schema",{})
    fields=schema.get("properties",{})
    required=schema.get("required",[])
    if schema.get("type","object")!="object" or not isinstance(fields,dict) or not isinstance(required,list):return False
    if not all(isinstance(n,str) and n in spec.required for n in required):return False
    return all(isinstance(fields.get(k),dict) and fields[k].get("type")==v["type"] for k,v in spec.fields.items())


def discover(keys,query):
    # Search local business names, guide ids and physical identifiers. Don't
    # forward vendor-supplied instructions or unknown methods to the model.
    entries,_=merchant_tools.shop_directory()
    parts=query.lower().split()
    choices=[]
    for name in keys:
        spec=READS[name]
        hay=" ".join([name,spec.title,spec.words,spec.guide]).lower()
        score=sum(4 if term==name.lower() else 2 if term in hay else
                  int(any(word in term for word in spec.words.lower().split() if len(word)>1))
                  for term in parts)
        if parts and not score:continue
        live=compatible(entries.get(name),spec)
        item=dict(operation=name,title=spec.title,available=live,skill=spec.guide)
        if live:item["parameters"]=spec.schema()
        else:item["reason"]="当前连接未提供该接口或参数定义有变"
        choices.append((score,item))
    matches=[v for _,v in sorted(choices,key=lambda x:-x[0])]
    from agent.merchant import SPECS
    covered={t.provider for t in SPECS.values()}|{"customer_list"}
    pending=[n for n,v in sorted(entries.items()) if n not in READS and n not in covered and
             v["mode"]!="managed" and parts and all(q in (n+" "+v["description"]).lower() for q in parts)]
    return dict(items=matches,not_connected=pending[:15],summary=f"匹配 {len(matches)} 项，其中 {sum(i['available'] for i in matches)} 项可查询")


def fetch(operation,params,store):
    spec=READS[operation]
    validate(spec,params)
    entries,generation=merchant_tools.shop_directory()
    entry=entries.get(operation)
    need(compatible(entry,spec),"当前连接未开放该工具或参数定义已变化。",409,"TOOL_UNAVAILABLE")
    # Apply live primitive bounds too, without resolving provider-controlled $refs.
    limits=("type","enum","minimum","maximum","minLength","maxLength","minItems","maxItems")
    for key,value in params.items():
        field=entry["schema"]["properties"][key]
        rules={k:field[k] for k in limits if k in field}
        if isinstance(field.get("items"),dict):
            rules["items"]={k:field["items"][k] for k in limits if k in field["items"]}
        try:valid=Draft202012Validator(rules).is_valid(value)
        except (TypeError,ValueError):valid=False
        need(valid,"平台参数要求已变化，请重新核对工具定义。",422,"TASK_INPUT")
    link=commerce.authorized(store,False,True)
    need(link,"店铺未共享或当前授权不可用。",409,"SHOP_AUTH_REQUIRED")
    need(generation==link['generation'],'平台授权已变化。',409,'CONFLICT')
    raw=commerce.rpc("call",generation=link["generation"],shop=link["key"],name=operation,args=params)
    commerce.verify_snapshot(link)
    return raw


# The connector is a data source. No provider output can add a tool, change
# arguments or supply a new authorization. Keep private transport fields out of
# model context, step inspection and persisted candidates.
SECRET=re.compile(r"phone|mobile|contact|address|email|idcard|passport|account|cookie|session|"
                  r"login|sellerid|buyerid|userid|memberid|token|secret|password|credential|header|"
                  r"companyid|企业内部编号|地址|手机|电话|邮箱|身份证|密钥|联系人",re.I)


def project(value):
    import math
    budget=[9000]
    omitted=False
    def walk(item,depth):
        nonlocal omitted
        if depth>7 or budget[0]<=0:
            omitted=True
            return None
        budget[0]-=8
        if isinstance(item,dict):
            out={}
            for k,v in item.items():
                if not isinstance(k,str) or len(k)>75 or k.startswith("_") or not k.strip():continue
                if SECRET.search(merchant_tools.key(k)) or merchant_tools.PRIVATE.search(merchant_tools.key(k)):continue
                if not re.fullmatch(r"[\w .%()（）/-]+",k):continue
                budget[0]-=len(k)
                val=walk(v,depth+1)
                if val is not None and val not in ({},[]):out[k]=val
                if budget[0]<=0:
                    omitted=True
                    break
            return out
        if isinstance(item,list):
            if len(item)>40:omitted=True
            return [s for v in item[:40] if (s:=walk(v,depth+1)) not in (None,{},[])]
        if isinstance(item,str):
            if merchant_tools.PRIVATE_OUTPUT.search(item):return None
            safe=merchant_tools.safe_text(item,900)
            if len(item)>900:omitted=True
            budget[0]-=len(safe)
            return re.sub(r"(?<!\d)1[3-9]\d{9}(?!\d)|[\w.+-]+@[\w.-]+\.\w+","[联系方式]",safe)
        if type(item) in (int,float) and (abs(item)>10**15 or not math.isfinite(item)):return None
        return item if type(item) in (int,float,bool) else None
    return walk(value,0),omitted


def payload(raw):
    import json
    for _ in range(5):
        if isinstance(raw,str) and raw.strip().startswith(("{","[")):
            try:raw=json.loads(raw)
            except (RecursionError,ValueError):break
        elif isinstance(raw,dict):
            if raw.get("status")=="partial" and "dimensions" in raw:break
            need(raw.get("success") is not False and not raw.get("error") and not raw.get("isError")
                 and raw.get("status") not in ("error","failed","ERROR","FAILED"),
                 "平台未能返回有效结果。",409,"SHOP_FAILED")
            if "data" not in raw:break
            raw=raw["data"]
        else:break
    return raw


def candidates(data):
    """Only verified name/code pairs can be used by the next tool call."""
    for _ in range(5):
        if not isinstance(data,dict):break
        if any(k in data for k in ("ent_name","entName","companyName")):
            data=[data]
            break
        data=next((data[k] for k in ("items","list","hits","rows","records","companies","results","result","data")
                   if isinstance(data.get(k),(dict,list))),None)
    need(isinstance(data,list),"无法解析企业搜索结果。",409,"SHOP_FAILED")
    result=[]
    for row in data[:MAX_PAGE]:
        if not isinstance(row,dict):continue
        if isinstance(row.get("_source"),dict):row=row["_source"]
        def field(*names):
            v=next((row.get(k) for k in names if isinstance(row.get(k),str)),"")
            v=re.sub(r"</?em>","",v,flags=re.I).strip()
            return v if re.fullmatch(r"[\w ·（）()&-]{1,100}",v) else ""
        name=field("ent_name","entName","companyName")
        if not name:continue
        code=field("social_credit_code","socialCreditCode").upper()
        result.append(dict(name=name,status=field("ent_status","entStatus"),representative=field("legal_name","legalName"),
                           code=code if re.fullmatch(CREDIT,code) else ""))
    need(len(result)==min(len(data),MAX_PAGE),"企业候选信息不完整。",409,"SHOP_FAILED")
    return result


def dimensions(data,params):
    need(isinstance(data,dict) and isinstance(data.get("dimensions"),dict)
         and data.get("status") in ("success","empty","partial"),"无法核实企业资料。",409,"SHOP_FAILED")
    views={}
    for name in params["dimensions"]:
        record=data["dimensions"].get(name)
        state=record.get("status") if isinstance(record,dict) else None
        if state=="empty":views[name]={"status":"empty"}
        elif state=="success" and record.get("data") not in (None,{},[],""):
            views[name]={k:record[k] for k in ("data","coverage","source_total","status") if k in record}
        else:views[name]={"status":"unavailable"}
    basic=views.get("basic",{}).get("data")
    for row in (data,basic):
        if isinstance(row,dict):
            code=row.get("social_credit_code") or row.get("socialCreditCode")
            need(not code or code==params["social_credit_code"],"返回主体与已选企业不符。",409,"SHOP_FAILED")
    return views


def present(operation,raw,params):
    data=payload(raw)
    if operation==SEARCH:
        rows=candidates(data)
        return dict(candidates=rows,status="candidates" if rows else "empty",summary=f"返回 {len(rows)} 个企业候选")
    if operation==CHECK:
        rows=dimensions(data,params)
        # Retain dimension status even when the detailed hits are truncated.
        missing=[RISK[k] for k,v in rows.items() if v["status"]=="unavailable"]
        empty=[RISK[k] for k,v in rows.items() if v["status"]=="empty"]
        facts,short=project(rows)
        amount=len(rows)-len(missing)-len(empty)
        return dict(status="partial" if missing or short or data["status"]=="partial" else "ok",data=facts,
                    unavailable=missing,empty=empty,truncated=short,
                    summary=f"{amount} 项有资料，{len(empty)} 项未返回记录，{len(missing)} 项未核实")
    if operation==LINK:
        facts,short=project(data)
        association=data.get("associationStatus") if isinstance(data,dict) else None
        if isinstance(facts,dict):facts.pop("associationStatus",None)
        # The connector returns a successful envelope even when there is no
        # enterprise association for the buyer. That is an empty result, not a
        # company and not a reason to fall back to web-search guessing.
        if association=="company_not_returned" or not facts:
            return dict(status="empty",data={},truncated=False,summary="平台未返回该买家的关联企业")
        return dict(status="partial" if short else "ok",data=facts,truncated=short,summary="已读取买家关联企业")
    facts,short=project(data)
    empty=facts in (None,{},[],"")
    return dict(status="empty" if empty else "partial" if short else "ok",data=facts,truncated=short,
                summary="该条件未返回记录" if empty else "已读取部分资料" if short else "已读取"+READS[operation].title)
