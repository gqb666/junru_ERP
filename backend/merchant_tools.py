"""Typed MCP facade over the live provider catalog. Annotated hints never grant authority."""
from __future__ import annotations
import json,math,re,threading,time
from jsonschema import Draft202012Validator
from . import commerce as c,config
from .core import Rule,need,choice,datestr
from .models import now,uid
from .store_sources import PROGRAMS
from agent import merchant

PRODUCTS="skill_1688_item_select_get_item_overview"
SELLER="is_current_user_seller"
COUNT="skill_1688_item_select_get_shop_data"
DAILY={"daily_"+t:"skill_1688_shop_daily_report_get_"+t+"_data" for t in ("trade","traffic","user")}
DIRECT={"products":PRODUCTS,"daily_users":DAILY["daily_user"],"daily_traffic":DAILY["daily_traffic"],"daily_trade":DAILY["daily_trade"]}
READS={*DIRECT.values(),*merchant.ALIAS,SELLER,COUNT}
LABELS={"has_sales_cnt":"动销商品数","low_sales_cnt":"低销量商品数","mid_sales_cnt":"中销量商品数",
        "high_sales_cnt":"高销量商品数","total_item_cnt":"商品总数","total_pay_amt":"支付金额（平台原值）",
        "total_uv":"访客数","total_buyer_cnt":"买家数","itm_cnt_1d":"近一日商品数"}
CATALOG_LOCK=threading.Lock()
CACHE={}
# Never dispatch credential flows, raw transport, a system shell or arbitrary endpoints as business tools.
CONTROL=re.compile(r"(?:^|[_.-])(?:start|exchange|login|oauth|authenticate|authorize|auth|logout|credential|connect|disconnect|token|secret|password|session|callback|shell|powershell|exec|execute|terminal|debug|cookie|browser|proxy|http|webhook|filesystem|script|sql|ssh|internal)(?:[_.-]|$)",re.I)
PRIVATE=re.compile(r"token|secret|passwd|password|auth(?:orization)?|cookie|session|clientid|(?:access|api|private)key|bearer|verifier|callback|redirecturi|headers?|gateway|proxy|connect(?:or)?id|loginid|newton|credential|openid|accesstoken|signingkey|accioid",re.I)
DANGEROUS={"1688_query_shop_data","batch_get_ali1688_shop_data","1688_rag_query_api_info","1688_item_title_optimizer_interface"}
PRIVATE_OUTPUT=re.compile(r"token|cookie|authorization|credential|bearer\s+\S+|app[_-]?key|password|secret|BEGIN (?:RSA )?PRIVATE",re.I)
HIDDEN=re.compile(r"phone|mobile|address|email|(?:user|customer|member|seller|buyer|shop|staff|company|visitor|contact|passport|login)(?:id|name|nick|key)|手机号|联系人|联系电话|密码|地址|密钥|口令|验证码",re.I)
UNSAFE_ARGUMENT=re.compile(r"^(?:command|cmd|url|endpoint|apipath|script|sql|callback|shell|codeverifier|method|baseurl|specialheaders|env|filepath|filename|stdin|argv|accesscode|codechallenge|connectid|meta|requestheaders|targeturl)$",re.I)
NAME=re.compile(r"[A-Za-z0-9_.-]{1,128}")
def key(k):
    return re.sub("[._ -]","",k)

def permission(name):
    if name in READS:return "read"
    if name in DANGEROUS or CONTROL.search(name) or PRIVATE.search(key(name)):return "managed"
    return "review"

def safe_text(message,limit):
    text=" ".join(str(message or "").replace("\x00","").split())
    text=re.sub(r"https?://\S+","[链接]",text,flags=re.I)
    text=re.sub(r"(?i)(?:bearer\s+|(?:access[_-]?token|api[_-]?key|[a-z]+_secret)\s*[=:]\s*)\S+","[已隐藏]",text)
    text=re.sub(r"[A-Za-z0-9_=-]{70,}","[长值]",text)
    return text[:limit]

def catalog(refresh=False):
    gen=c.generation()
    with CATALOG_LOCK:
        if not refresh and CACHE.get("generation")==gen and CACHE["until"]>time.monotonic():return CACHE["tools"]
        try:raw=c.rpc("catalog",generation=gen)
        except Rule as e:
            if e.code=="CONNECTOR_LOGIN_REQUIRED":c.invalidate()
            raise
        result={}
        for t in raw:
            name=t["name"]
            if not NAME.fullmatch(name) or not isinstance(t["schema"],dict):continue
            need(name not in result,"工具目录返回了重名项目，请稍后刷新。",503)
            # Descriptions are untrusted display text. Never bind routing, permissions or links from them.
            result[name]=dict(name=name,description=safe_text(t["description"],400) or name,mode=permission(name),
                              hint=t["readonly"] is True,schema=t["schema"],scoped=bool(t.get("store_scoped")) or "1688" in name or name in READS)
        need(result,"当前账户还没有可用工具。",409)
        shop_names=frozenset(t["name"] for t in raw if t.get("store_scoped") is True)
        CACHE.update(generation=gen,until=time.monotonic()+600,tools=result,shop_names=shop_names)
        return result

def shop_directory():
    """A name containing 1688 is not evidence of toolkit membership."""
    directory=catalog()
    with CATALOG_LOCK:
        need(directory is CACHE.get("tools"),"平台目录已刷新，请重试。",409,"CONFLICT")
        return {k:directory[k] for k in CACHE["shop_names"] if k in directory},CACHE["generation"]

def public(t):
    return {k:t[k] for k in ("name","description","hint","mode")}

def browse(q="",offset=0,limit=12,mode="",refresh=False):
    need(isinstance(q,str) and len(q)<=96 and type(offset) is int and 0<=offset<=10000 and type(limit) is int and 1<=limit<=50,"请检查关键词和分页。")
    need(mode in ("","read","review","managed"),"请检查工具类别。")
    index=catalog(refresh)
    terms=q.strip().casefold().split()
    def match(t):
        return all(term in (t["name"]+" "+t["description"]).casefold() for term in terms)
    items=[public(t) for t in index.values() if (not mode or t["mode"]==mode) and match(t)]
    items.sort(key=lambda t:(t["name"].casefold()!=q.casefold(),t["mode"]!="read","1688" not in t["name"],t["name"]))
    return dict(total=len(items),directory=len(index),offset=offset,items=items[offset:offset+limit])

def entry(name,refresh=False):
    need(isinstance(name,str) and NAME.fullmatch(name),"工具名无效。")
    tool=catalog(refresh).get(name)
    need(tool,"当前连接没有该工具。",404,"NOT_FOUND")
    return tool

def projected_schema(obj,depth=0):
    if depth>12:return {}
    if type(obj)==dict:
        allowed=("type","title","description","properties","items","required","enum","minimum","maximum","minLength","maxLength",
                 "oneOf","anyOf","allOf","additionalProperties","minItems","maxItems","format","const")
        out={}
        for k,v in obj.items():
            if k not in allowed:continue
            if k=="properties" and isinstance(v,dict):
                out[k]={str(n)[:100]:projected_schema(spec,depth+1) for n,spec in v.items() if not PRIVATE.search(key(n))}
            elif k=="required" and isinstance(v,list):out[k]=[n for n in v if isinstance(n,str) and not PRIVATE.search(key(n))]
            else:out[k]=projected_schema(v,depth+1)
        return out
    if isinstance(obj,list):return [projected_schema(i,depth+1) for i in obj[:100]]
    return safe_text(obj,300) if isinstance(obj,str) else obj

def describe(name):
    tool=entry(name)
    schema=merchant.alias_fields(name) if name in merchant.ALIAS else projected_schema(tool["schema"])
    val=config.serialize(schema)
    if len(val)>30000:
        val=config.serialize(dict(required=schema.get("required",[])[:60],fields=list(schema.get("properties",{}))[:100],truncated=True))
    return public(tool)|dict(schema_json=val)

def numbers(value,depth=0):
    if depth>6:return {}
    if isinstance(value,list):
        return {str(i+1):out for i,item in enumerate(value[:15]) if (out:=numbers(item,depth+1))}
    if not isinstance(value,dict):return {}
    out={}
    for k,v in value.items():
        if not re.fullmatch(r"[A-Za-z0-9_\u4e00-\u9fff-]{1,50}",k) or PRIVATE.search(key(k)) or HIDDEN.search(key(k)):continue
        if re.search(r"(?:^id$|_?id$|^uid$|^user$|^account$|^name$|_no$|number$|_key$|昵称|编号)",k,re.I):continue
        if isinstance(v,(dict,list)):
            nested=numbers(v,depth+1)
            if nested:out[k]=nested
        elif type(v) in (int,float) and math.isfinite(v) and abs(v)<10**13:out[k]=v
        elif isinstance(v,str) and re.fullmatch(r"-?\d{1,12}(?:\.\d{1,8})?%?|\d{4}-\d{2}-\d{2}",v):out[k]=v
    return out

def metrics(name,data):
    if isinstance(data,dict) and data.get("success") is True:data=data.get("data")
    if name==SELLER:
        need(type(data) is dict and type(data.get("value")) is bool,"未能核实商家身份。")
        return {"商家账号":data["value"]}
    if name in (PRODUCTS,COUNT):
        if isinstance(data,list) and len(data)==1:data=data[0]
        need(type(data) is dict,"本次没有可用的店铺概况。",409,"SHOP_FAILED")
        filtered=numbers(data)
        order=("total_item_cnt","total_pay_amt","total_uv","total_buyer_cnt","has_sales_cnt","low_sales_cnt","mid_sales_cnt","high_sales_cnt") if name==PRODUCTS else ("itm_cnt_1d",)
        values={LABELS[k]:filtered[k] for k in order if type(filtered.get(k)) in (int,float)}
    else:values=numbers(data)
    need(values and len(config.serialize(values))<32000,"平台没有返回可核对的经营指标。",409,"SHOP_FAILED")
    return values

def read_named(name,store,params,private=False):
    from . import store_analytics
    schema=merchant.alias_fields(name)
    need(Draft202012Validator(schema).is_valid(params),"请按工具说明填写店铺查询条件。")
    options=params.copy()
    action=options.pop("section",None) or options.pop("ranking",None) or merchant.ALIAS[name]
    need(merchant.SPECS[action].provider==name,"不能更换平台接口。",403)
    report=store_analytics.run(action,dict(store=store,**options),private=private)
    raw=config.serialize(report)
    while len(raw)>32000 and len(report["rows"])>1:
        report["rows"].pop()
        report["more"]=True
        raw=config.serialize(report)
    need(len(raw)<=32000,"请减少每页行数。")
    return dict(store=report["store"],name=name,at=report["at"],report_json=raw)

def read(name,store,params,private=False):
    if name in merchant.ALIAS:return read_named(name,store,params,private)
    need(name in READS,"此工具需单独审核。",403,"FORBIDDEN")
    need(store not in PROGRAMS,"君如联营已停用，请在历史来源明细核对。")
    choice(store,c.alias_names(private),"店铺")
    if name in DAILY.values():
        need(set(params)=={"query_date"},"日报只需要统计日期。")
        datestr(params["query_date"])
    else:need(not params,"该工具无需额外参数。")
    link=c.authorized(store,private,True)
    need(link,"请管理员完成店铺绑定和授权。",409,"SHOP_AUTH_REQUIRED")
    try:
        raw=c.rpc("call",generation=link["generation"],shop=link["key"],name=name,args=params)
    except Rule as e:
        if e.code=="CONNECTOR_LOGIN_REQUIRED":c.invalidate()
        raise
    result=metrics(name,raw)
    c.verify_snapshot(link)
    return dict(store=store,at=now(),name=name,report_json=json.dumps(result,ensure_ascii=False,allow_nan=False,separators=(",",":")))

def normalized_args(s):
    def distinct(pairs):
        result=dict(pairs)
        if len(result)!=len(pairs):raise ValueError()
        return result
    need(isinstance(s,str) and len(s)<=16000,"工具参数过长。")
    try:
        args=json.loads(s,object_pairs_hook=distinct,parse_constant=lambda _:None)
        raw=json.dumps(args,allow_nan=False)
    except (ValueError,TypeError,RecursionError):raise Rule("请提供 JSON 对象。") from None
    need(type(args) is dict and len(raw)<=32768,"请核对工具参数格式或缩小输入。")
    def inspect(obj,level=0):
        need(level<=10,"工具参数层级过多。")
        if isinstance(obj,dict):
            for k,v in obj.items():
                need(k.isprintable() and not k.startswith(("_","$")) and not PRIVATE.search(key(k)) and not UNSAFE_ARGUMENT.search(key(k)),
                     "请勿在工具参数中提供授权、路由或系统执行参数。")
                inspect(v,level+1)
        elif isinstance(obj,list):
            need(len(obj)<=100,"请拆分批量操作。")
            for v in obj:inspect(v,level+1)
        elif isinstance(obj,str):
            need(len(obj)<5000 and obj.isprintable() and not PRIVATE_OUTPUT.search(obj) and not re.search(r"(?i)^(?:https?:|file:|data:|[a-z]:\\|\\\\|/)",obj),
                 "请勿提供密码、密钥、文件路径或外部地址。")
    inspect(args)
    return args

QUEUE="commerce-requests.enc"
def pending():
    with c.LOCK:
        data=c.load(QUEUE)
        cutoff=time.time()
        rows={k:dict(i) for k,i in data.items() if i["expire"]>=cutoff-86400}
        for i in rows.values():
            if i["state"]=="待确认" and i["expire"]<cutoff:i["state"]="已过期"
            if i["state"]=="执行中" and i.get("sent",0)+90<cutoff:i["state"]="需人工核对"
            if i["state"] not in ("待确认","执行中"):i.pop("params",None)
        if rows!=data:c.save(rows,QUEUE)
        return rows

def receipt(item):
    return dict(id=item["id"],name=item["name"],state=item["state"],summary=item.get("summary") or item["state"])

def queue_items():
    rows=list(pending().values())
    return [receipt(i)|dict(at=i["at"],actor=i["actor"],store=i["store"],params=i.get("params",{}),
             title=i["description"]) for i in reversed(sorted(rows,key=lambda r:r["at"]))][:80]

def stage(user,token,name,params,store,key_id):
    gen=c.generation()
    t=entry(name)
    need(t["mode"]=="review","授权和系统工具须走专用入口。已开通的只读工具请直接查询。",403,"FORBIDDEN")
    if store:choice(store,c.alias_names(),"店铺")
    need(not t["scoped"] or store,"需要选择已授权的 1688 店铺。")
    if store:need(c.authorized(store),"店铺尚未开放智能体权限。",403,"FORBIDDEN")
    # Validate local schema fragments only. No remote references or untrusted regex execution.
    schema=projected_schema(t["schema"])
    allowed=set(schema.get("properties",{}))
    need(set(params)<=allowed,"存在工具定义之外的字段。")
    try:valid=Draft202012Validator(schema).is_valid(params)
    except Exception:valid=False
    need(valid,"请核对工具要求的参数。")
    owner_id=token.id if token else "chat"
    fingerprint=config.hash_body([gen,user.id,owner_id,name,store,params])
    key_id=config.sign("action-request",user.id+":"+owner_id+":"+key_id)[:32]
    with c.LOCK:
        jobs=pending()
        if key_id in jobs:
            need(fingerprint==jobs[key_id]["fingerprint"],"重复请求的内容不一致。",409,"CONFLICT")
            return receipt(jobs[key_id])
        previous=next((row for row in jobs.values() if row["fingerprint"]==fingerprint and row["state"] in ("待确认","执行中")),None)
        if previous:return receipt(previous)
        need(sum(1 for i in jobs.values() if i["state"]=="待确认" and i["user"]==user.id)<20 and len(jobs)<300,"待处理操作过多，请稍后再试。")
        binding=c.authorized(store) if store else None
        need(not store or binding and not binding.get("stale"),"请重新核实店铺。",409,"SHOP_AUTH_REQUIRED")
        ref=binding["ref"] if store else ""
        jobs[key_id]=dict(id=key_id,state="待确认",at=now(),user=user.id,actor=user.name,token=owner_id,version=user.auth_version,
            generation=gen,expire=time.time()+600,store=store,ref=ref,name=name,params=params,fingerprint=fingerprint,
            schema=config.hash_body(t),description=t["description"][:240])
        c.save(jobs,QUEUE)
        return receipt(jobs[key_id])

def validate_owner(s,i):
    from .models import User,Token
    from . import ai_access,gateway
    u=s.get(User,i["user"])
    need(u and u.enabled and not u.must_change and u.auth_version==i["version"] and ai_access.permitted(u,"request_accio_action"),
         "发起人的操作权限已变化。",403,"FORBIDDEN")
    if i["store"]:ai_access.require_flag(u,"shop")
    if i["token"]=="chat":
        need({"query","chat"}<=ai_access.flags(u),"聊天权限已撤销。",403,"FORBIDDEN")
    else:
        token=s.get(Token,i["token"])
        need(token and token.enabled and token.user_id==u.id and token.expires_at>int(time.time()) and token.auth_version==u.auth_version
             and (not i["store"] or "shop" in gateway.scopes(u,token))
             and "request_accio_action" in gateway.catalog_for(u,token.allow_draft,gateway.scopes(u,token)),
             "发起令牌已过期或撤销。",403,"FORBIDDEN")

def review_actor(req,s):
    from . import ai_access,auth
    approver=auth.current(req,s)
    c.require_manager(approver)
    need(approver.role=="owner" and ai_access.permitted(approver,"request_accio_action"),"请超级管理员复核操作。",403,"FORBIDDEN")
    return approver.id

def decide(req,request_id,approve):
    from . import db
    need(type(approve) is bool and isinstance(request_id,str),"请明确确认或拒绝。")
    with db.write() as (s,_):
        actor=review_actor(req,s)
        with c.LOCK:
            jobs=pending()
            item=jobs.get(request_id)
            need(item and item["state"]=="待确认","此请求已处理或已过期。",409,"CONFLICT")
            if not approve:
                item.update(state="已拒绝");item.pop("params",None)
                c.save(jobs,QUEUE)
                return receipt(item)
        validate_owner(s,item)
    # Catalog refresh and shop validation may contact a slow provider.
    gen=c.generation()
    need(gen==item["generation"],"账号已变化，原请求不能执行。",409)
    fresh=entry(item["name"],True)
    need(fresh["mode"]=="review" and config.hash_body(fresh)==item["schema"],"工具定义发生变化，请重新发起。",409)
    link=c.authorized(item["store"],check=True) if item["store"] else None
    need(not item["store"] or link and item["ref"]==link["ref"],"店铺已改绑或关闭调用。",409)
    if link:c.verify_snapshot(link)
    lease=uid()
    with db.write() as (s,_):
        need(review_actor(req,s)==actor,"审核账号已变化",403)
        validate_owner(s,item)
        with c.LOCK:
            jobs=pending()
            current=jobs.get(request_id)
            need(current and current["state"]=="待确认" and current["fingerprint"]==item["fingerprint"],
                 "此请求已过期或处理。",409,"CONFLICT")
            if link:need(link["stamp"]==c.load().get("version"),"授权已变化，请重新发起。",409)
            current.update(state="执行中",sent=time.time(),lease=lease)
            c.save(jobs,QUEUE)
    # Only one outbound attempt. Never replay an uncertain write.
    try:
        out=c.rpc("call",generation=gen,shop=link["key"] if link else "",name=item["name"],args=item["params"])
        result=numbers(out)
        summary=config.serialize(result) if result and len(config.serialize(result))<2500 else "工具已响应，请在原平台核对最终状态。"
        state="已响应"
    except Exception:
        state="需人工核对"
        summary="未收到可核实的结果。请先到原平台查看，系统不会自动重试。"
    with c.LOCK:
        jobs=pending()
        item=jobs.get(request_id)
        need(item and item.get("lease")==lease,"请求已失效，请核对原平台状态。",409,"CONFLICT")
        if item["state"]!="执行中":return receipt(item)
        item.update(state=state,summary=summary)
        item.pop("lease",None)
        item.pop("params",None)
        c.save(jobs,QUEUE)
        return receipt(item)

def run(user,token,name,args):
    if name=="search_accio_tools":return browse(args.get("query",""),args.get("offset",0),args.get("limit",12),args.get("mode",""))
    if name=="describe_accio_tool":return describe(args["name"])
    if name=="get_accio_action":
        item=pending().get(args["id"])
        need(item and item["user"]==user.id and item["token"]==(token.id if token else "chat"),
             "没有可查看的操作。",404,"NOT_FOUND")
        return receipt(item)
    params=normalized_args(args.get("arguments_json","{}"))
    if name=="read_accio_tool":
        from . import ai_access
        action=merchant.ALIAS.get(args["name"])
        if action:need(ai_access.permitted(user,"shop_1688_"+action),"当前项目不可见。",403,"FORBIDDEN")
        from . import db
        db.release_reader(user)
        return read(args["name"],args["store"],params)
    need(name=="request_accio_action","不支持的调用。",404,"NOT_FOUND")
    return stage(user,token,args["name"],params,args.get("store",""),args["request_id"])
