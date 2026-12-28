"""Permission-aware MCP bridge. Explicit token, tool schema and user's current scope apply together."""
import time,json
from datetime import datetime
from sqlalchemy import select
from agent.toolkit import TOOLS,WRITE,check,wrap
from . import db,permissions
from agent.extended_schemas import SCOPES,EXTRA,REPORTS,DRAFTS,ATTACHED,COMMERCE,SHOP
from .core import *
from .models import *
from . import ai_access, reports, tool_scope, sales_tools, order_tools, funnel_tools
from .assistant import draft_exists,put_draft
from .trading import by_owner
from .config import hash_body

def auth(s,value):
    need(value.startswith("Bearer jr2_") and len(value)<150,'请提供令牌',401,'FORBIDDEN')
    token=s.scalar(select(Token).filter_by(token_tag=sign('mcp',value[7:])))
    need(token and token.enabled and token.expires_at>int(time.time()),'令牌无效或已过期',401,'FORBIDDEN')
    u=get(s,User,token.user_id)
    need(u.enabled and token.auth_version==u.auth_version and not u.must_change,'授权已失效',403,'FORBIDDEN')
    require(u,'agent')
    return token,u

def state(d):
    return {"已确认":"ADOPTED","待确认":"DRAFT","已放弃":"REJECTED"}.get(d.status,"EXPIRED")

def scopes(u,token):
    return set(permissions.workspace(u).options.get("token_grants",{}).get(token.id,[]))

def catalog_for(u,draft=False,extensions=()):
    grants=rights(u)
    if "agent" not in grants:return []
    allowed=ai_access.allowed_tools(u)
    for flag,tools in SCOPES.items():
        if flag not in extensions:allowed.difference_update(tools)
    if "shop" not in extensions:allowed.discard("read_accio_tool")
    if "files" not in extensions:allowed.difference_update(ATTACHED)
    if "intake" in extensions and "draft" in grants:
        if "inquiry" in grants:allowed.add("create_inquiry_draft")
        if "slip" in grants:allowed.add("create_slip_draft")
    if draft and {"order","draft"}<=grants:allowed.add(WRITE)
    if draft and {"view_orders","view_drafts"}<=grants:allowed.add("get_order_draft")
    return [name for name in TOOLS if name in allowed]


def catalog(value):
    with db.Session() as s:
        token,u=auth(s,value)
        return dict(tools=catalog_for(u,token.allow_draft,scopes(u,token)))


def provider_index(value):
    # Authority comes from this request, never from the upstream's tool annotations.
    def verify():
        with db.Session() as s:
            token,u=auth(s,value)
            visible=catalog_for(u,token.allow_draft,scopes(u,token))
            need({"search_accio_tools","describe_accio_tool"}<=set(visible),"此令牌未获平台授权。",403,"FORBIDDEN")
            return token.id,u.id
    token=verify()
    from .merchant_tools import catalog as directory
    items=[dict(name=t["name"],mode=t["mode"],store_scoped=t["scoped"],description=t["description"][:160]) for t in directory().values()]
    need(verify()==token,"令牌权限已更新。",403,"FORBIDDEN")
    return dict(items=items)

def tool_category(name):
    if name in {"business_command","fill_business_table"}:return "填写业务表格"
    from agent.merchant import SPECS
    if name in COMMERCE:return "平台工具目录"
    if name.startswith("shop_1688_"):return "1688 · "+SPECS[name[10:]].group
    if name in REPORTS:
        return {"clients":"客户跟进","approval":"订单审核","sales":"销售台账","deals":"成交表","cash":"财务回款",
               "plans":"目标与预算","insights":"经营总览","drafts":"录入草稿","ads":"广告监测","online":"线上分析"}[REPORTS[name][2]]
    if name in ("list_orders","get_order","sales_summary","receivables","create_order_draft","get_order_draft"):return "销售台账"
    if name in ("cash_summary","list_payments","get_payment"):return "财务回款"
    if name in ("inquiry_summary","list_inquiries","create_inquiry_draft"):return "运营询盘"
    if name in ("list_deals","deal_queue","create_slip_draft"):return "成交表"
    if name in ("find_subjects","search_customers","customer_followups"):return "客户跟进"
    if name=="list_1688_stores":return "1688 · 经营分析"
    return "技能与文件"

def capabilities(u):
    names=ai_access.TOOL_NAMES | DRAFTS | {WRITE:"起草订单","get_order_draft":"查看本令牌的草稿"}
    return [dict(id=k,title=names[k],description=TOOLS[k]["description"],category=tool_category(k),required=TOOLS[k]["inputSchema"].get("required",[]),
                 fields=list(TOOLS[k]["inputSchema"]["properties"]),
                 draft=k in (WRITE,"get_order_draft",*DRAFTS),mode=("业务接口写操作" if k=="business_command" else next(({"accio":"平台工具","native":"云端技能","playbooks":"技能检索","files":"个人文件","compute":"云端计算","shop":"1688 店铺","web":"联网搜索","intake":"运营草稿"}[f] for f,v in SCOPES.items() if k in v),"订单草稿" if k in (WRITE,"get_order_draft") else "业务查询"))) for k in catalog_for(u,True,SCOPES)]


def handle(s,token,u,tool,args):
    if token is not None:
        if tool=="get_order_draft" and not token.allow_draft:raise Rule("找不到草稿",404,"NOT_FOUND")
        need(tool in catalog_for(u,token.allow_draft,scopes(u,token)),"此令牌未获该工具权限",403,"FORBIDDEN")
    if tool in DRAFTS:
        from .worktools import intake
        need(token is not None,"仅限授权草稿令牌",403,"FORBIDDEN")
        return intake(s,u,token,tool,args)
    if tool in {"business_command","fill_business_table"}:
        from . import business_command
        return business_command.run_in_session(s,u,args)
    if tool in (WRITE,'get_order_draft'):
        if tool=='get_order_draft':
            require(u,'view_orders')
            require(u,'view_drafts')
            d=get(s,Draft,args['draft_id'])
            need(d.actor_id==u.id and d.origin=='mcp' and d.kind=='order',"找不到草稿",404)
            content=json.loads(decrypt(d.payload_enc))
            need(content.get('grant')==token.id,"找不到草稿",404)
            return dict(draft_id=d.id,status=state(d),**content['original'])
        require(u,'order')
        require(u,'draft')
        need(token.allow_draft,'这是只读令牌',403,"FORBIDDEN")
        fp=hash_body(args)
        key='mcp:'+sign('request',token.id+':'+args['request_id'])
        previous=draft_exists(s,u,key,fp)
        if previous:return dict(draft_id=previous.id,status=state(previous),replayed=True)
        c=by_owner(s,u,Customer,args['customer_id'])
        who=get(s,User,c.owner_id)
        need(c.stage!='已关联' and can_sell(who),'客户暂时不能登记订单')
        num=txt(norm(args['external_no']).upper(),"合同号",100)
        need(not s.scalar(select(Sale.id).where(Sale.number==num)),'已有同编号合同',409,'CONFLICT')
        datestr(args['signed_on']);cents(args['net_amount'],'合同金额',False)
        row=dict(customer_id=c.id,name=c.name,unit=c.name,number=num,owner_id=c.owner_id,signed_on=args['signed_on'],
            amount=args['net_amount'],discount='',category='待核',channel='待定',lines=[dict(product=args['product_type'],amount=args['net_amount'])])
        raw=dict(records=[row],warnings=[['来自 MCP，请核对客户和合同原件']],grant=token.id,original={k:v for k,v in args.items() if k!='request_id'})
        d=put_draft(s,u,'order','mcp','外部智能体',raw,key,fp)
        return dict(draft_id=d.id,status=state(d),replayed=False)
    need(tool in ai_access.TOOL_RIGHTS,"不支持该工具",404,"NOT_FOUND")
    need(ai_access.permitted(u,tool),"无权使用该工具",403,"FORBIDDEN")
    if tool in COMMERCE:
        from . import merchant_tools
        if token is not None and (tool=="read_accio_tool" or tool=="request_accio_action" and args.get("store")):
            need("shop" in scopes(u,token),"缺少店铺查询范围",403,"FORBIDDEN")
        if tool=="request_accio_action" and args.get("store"):ai_access.require_flag(u,"shop")
        db.release_reader(u)
        return merchant_tools.run(u,token,tool,args)
    if tool in REPORTS or tool in EXTRA:
        from . import worktools
        result=worktools.run(s,u,tool,args)
        if token is not None and tool in ("search_skills","load_skill"):
            permitted=set(catalog_for(u,token.allow_draft,scopes(u,token)))
            for item in result["items"] if tool=="search_skills" else [result]:
                item["tools"]=[name for name in item["tools"] if name in permitted]
                if item.get("provider_tools"):
                    from .playbooks import methods
                    directory=methods()
                    item["provider_tools"]=[n for n in item["provider_tools"] if n in directory and ("read_accio_tool" if directory[n]["mode"]=="read" else "request_accio_action") in permitted and (not directory[n]["scoped"] or "shop" in scopes(u,token))]
                if item["mode"]=="mapped" and not item["tools"]:item["mode"]="dependency"
        return result
    if "end" in args and "start" not in args:
        need(tool in ("get_order","receivables"),"请同时提供起止日期")
    start,end=tool_scope.interval(args)
    # Keep the raw ledger local to the aggregate calculator. All directory lookups
    # and drill-downs must use exactly the columns allowed by the web tables.
    data,raw=tool_scope.snapshot(s,u,end[:7])
    directory=tool_scope.Directory(u,data)
    if tool=="find_subjects":return directory.find(args)
    scope=directory.resolve(args)
    if tool=="sales_summary":
        return sales_tools.summary(u,raw,start,end,scope)
    engine=order_tools if tool in order_tools.TOOLS else funnel_tools
    return engine.run(s,u,tool,args,data,start,end,scope)

def run(value,tool,args,request_id):
    need(tool in TOOLS,'不存在此工具',404)
    try:check(tool,args)
    except ValueError:raise Rule("工具参数有误")from None
    request_id=request_id if re.fullmatch('[a-zA-Z0-9_-]{8,48}',request_id) else uid()
    if (tool in EXTRA and tool not in {"business_command","fill_business_table"}) or tool in REPORTS:
        # No external tool, file read or calculation holds the workspace write lock.
        with db.external_reader() as s:
            token,u=auth(s,value)
            stamp=(u.id,u.role,u.team,access(u))
            data=handle(s,token,u,tool,args)
        with db.Session.begin() as s:
            token,u=auth(s,value)
            need(stamp==(u.id,u.role,u.team,access(u)) and tool in catalog_for(u,token.allow_draft,scopes(u,token)),
                 "授权已经变更",403,"FORBIDDEN")
            trace(s,u,"MCP · "+tool,token.id,"",request_id)
            try:return wrap(tool,"business-api" if tool in COMMERCE or tool in SHOP else "mysql-test" if db.use_mysql() else "demo",data,request_id)
            except ValueError:raise Rule("返回值未通过格式校验",503,"BAD_RESPONSE")from None
    with db.write() as (s,ws):
        token,u=auth(s,value)
        data=handle(s,token,u,tool,args)
        trace(s,u,"MCP · "+tool,token.id,"",request_id)
        try:return wrap(tool,"mysql-test" if db.use_mysql() else "demo",data,request_id)
        except ValueError:raise Rule("返回值未通过格式校验",503,"BAD_RESPONSE")from None
