"""MCP 与智能体业务网关共用的工具目录。拒绝未知字段及意外返回列。"""
import json
from pathlib import Path
from jsonschema import Draft202012Validator, FormatChecker

TOOLS = {}
WRITE = "create_order_draft"
ERR = {
    "INVALID_ARGUMENT": "请按工具字段要求提供参数。金额须为两位小数的字符串。",
    "CONFLICT": "请求号对应的内容有变化，或合同编号已存在，请人工核对。",
    "NOT_FOUND": "未找到当前授权范围内的记录。",
    "FORBIDDEN": "当前主体无权执行该操作。",
    "PERIOD_NOT_AVAILABLE": "演示数据仅覆盖 2027-08 和 2027-09。",
    "UNAVAILABLE": "业务服务暂时不可用。草稿重试请复用原请求号。",
    "BAD_RESPONSE": "返回内容不符合约定，已停止传递。",
}
def obj(fields,optional=()):
    return {"type":"object","properties":fields,"required":[k for k in fields if k not in optional],"additionalProperties":False}

def text(n=100):
    return {"type":"string","minLength":1,"maxLength":n,"pattern":r"\S"}

def nullable(t):
    return {"anyOf":[t,{"type":"null"}]}

def array(t,limit=50):
    return {"type":"array","items":t,"maxItems":limit}

def add(name,desc,params,result):
    out=obj(dict(trace_id=text(64),source={"enum":["demo","mysql-test","business-api"],"type":"string"},data=result))
    TOOLS[name]={"name":name,"description":desc,"inputSchema":params,"outputSchema":out,
        "annotations":{"readOnlyHint":name!=WRITE,"destructiveHint":False,"idempotentHint":True,"openWorldHint":False}}

ident={**text(64),"pattern":"^[a-zA-Z0-9_-]+$"}
day={"type":"string","format":"date","pattern":"^[1-9][0-9]{3}-[0-9]{2}-[0-9]{2}$"}
month={"type":"string","pattern":"^[1-9][0-9]{3}-(0[1-9]|1[0-2])$","description":"业务年月 YYYY-MM，例如 2027-09"}
money={"type":"string","pattern":r"^-?(0|[1-9][0-9]{0,19})\.[0-9]{2}$"}
positive={"type":"string","pattern":r"^(0|[1-9][0-9]{0,15})\.[0-9]{2}$","not":{"const":"0.00"}}
rate=nullable({"type":"string","pattern":r"^-?[0-9]+\.[0-9]{6}$"})
num={"type":"integer","minimum":0}
limit={"type":"integer","minimum":1,"maximum":50,"default":10}
product={"enum":["方形","圆形","管道","外购"],"type":"string"}
order=dict(order_id=ident,external_no=nullable(text()),signed_on=day,customer_id=ident,
           customer_name=text(120),net_amount=money,approved={"type":"boolean"},
           receivable=nullable(money),collected_to_date=nullable(money))
draft=dict(customer_id=ident,external_no=text(),signed_on=day,product_type=product,net_amount=positive)
status={"type":"string","enum":["DRAFT","ADOPTED","REJECTED","EXPIRED"]}
scope_fields=dict(seller=text(60),team=text(48),channel=text(48))
per_person=obj(dict(name=text(60),sales=money,target=nullable(money)))
add("sales_summary","查询授权范围内月销售。by_person 仅在获准查看人员汇总时使用。net_sales 为签约月已审净销售，allocated_cash 为当月到账的已分配净额，signed_month_collected 为当月签约单截至月末已收。金额单位元。",
    obj(dict(month=month,**scope_fields,by_person={"type":"boolean"}),[*scope_fields,"by_person"]),obj(dict(month=month,approved_orders=num,pending_orders=num,net_sales=money,allocated_cash=money,
    signed_month_collected=money,receivable_end=money,sales_target=nullable(money),cash_budget=nullable(money),sales_completion=rate,cash_completion=rate,people=array(per_person,200)),["people"]))
add("inquiry_summary","按询盘业务月查本人线上总询盘、有效、重复、无效及待核数量。",obj(dict(month=month,**scope_fields),scope_fields),
    obj(dict(month=month,inquiries=num,effective=num,duplicates=num,pending=num,invalid=num)))
add("list_orders","按签约月列出可见订单，含未审订单。累计收款截至该月末。用 order_id 查询后续明细。",
    obj(dict(month=month,limit=limit,offset={**num,"maximum":1000000,"default":0}),["limit","offset"]),
    obj(dict(total=num,items=array(obj(order)))))
add("get_order","按 order_id 或合同编号 external_no 查授权订单，二选一。注意 as_of 日期。",
    obj(dict(order_id=ident,external_no=text(100)),["order_id","external_no"])|dict(minProperties=1,maxProperties=1),obj(dict(**order,as_of=day,products=array(obj(dict(product_type=product,net_amount=money)),500),
    payments=array(obj(dict(posted_on=day,amount=money)),1000))))
add("search_customers","在本人可见客户中按名称查候选，返回客户 ID 和显示名。不要用同名自动关联。",
    obj(dict(query=text(),limit=limit),["limit"]),obj(dict(total=num,items=array(obj(dict(customer_id=ident,display_name=text(120)))))))
add("deal_queue","查询签约月已审合同核对进度，待选择包含在待核对内。仅返回授权范围内的待办。",
    obj(dict(month=month,limit=limit,offset={**num,"maximum":1000000,"default":0}),["limit","offset"]),
    obj(dict(month=month,total=num,pending=num,verified=num,choices=num,items=array(obj(dict(
        order_id=ident,external_no=text(100),customer_name=text(140),signed_on=day,needs_choice={"type":"boolean"}))))))
add("cash_summary","按实际到账月查询本人授权范围内的收款、退款、净到账、已分配和未分配。金额单位元。",
    obj(dict(month=month)),obj(dict(month=month,received=money,refunds=money,net_received=money,allocated=money,unassigned=money)))
add(WRITE,"仅在用户明确要求起草订单时使用。先确认客户、日期、产品、金额和合同号。只写一条单产品草稿，重试沿用 request_id，不能审批或入账。",
    obj(dict(request_id={**text(128),"pattern":"^[A-Za-z0-9_-]+$"},**draft)),
    obj(dict(draft_id=ident,status=status,replayed={"type":"boolean"})))
add("get_order_draft","只读当前用户和客户端的草稿箱记录。",obj(dict(draft_id=ident)),obj(dict(draft_id=ident,status=status,**draft)))

# The standalone demo has only the original fixture projections.
DEMO_TOOLS={k:v for k,v in TOOLS.items() if k not in ("deal_queue","cash_summary")}
if __package__:
    from . import order_schemas, funnel_schemas
else:
    import order_schemas, funnel_schemas
common=dict(month=month,start=day,end=day,seller=text(60),seller_id=ident,team=text(48),channel=text(48),
            online={"type":"boolean","description":"true 仅线上渠道，false 仅线下开发，均排除待定"},
            customer=text(140),customer_id=ident,external_no=text(100),order_id=ident,product=product,
            category={"type":"string","enum":["首购","复购","待核"]})
for module in (order_schemas,funnel_schemas):
    module.register(add,obj,text,nullable,array,ident,day,month,money,num,limit,order,product,common)
page=dict(limit=limit,offset={**num,"maximum":1000000,"default":0})
subject_kind={"type":"string","enum":["seller","customer","order"]}
add("find_subjects","按客户名、联系人、销售姓名或合同号查询授权范围内的候选。重名先选择，再用对应 ID 查业务明细。",
    obj(dict(query=text(140),kind=subject_kind,**page),["kind",*page]),
    obj(dict(total=num,exact={"type":"boolean"},items=array(obj(dict(kind=subject_kind,id=ident,label=text(140),detail=text(240)))))))
sales_params=dict(**common,by_person={"type":"boolean"},**page,
                  group_by={"type":"string","enum":["seller","team","channel","day","month","product","customer"]})
sales_input=obj(sales_params,sales_params)|{"oneOf":[{"required":["month"]},{"required":["start","end"]}]}
sales_output=dict(month=month,start=day,end=day,approved_orders=num,pending_orders=num,rejected_orders=num,
    net_sales=money,adjustments=money,allocated_cash=money,signed_month_collected=money,receivable_end=money,
    sales_target=nullable(money),cash_budget=nullable(money),sales_completion=rate,cash_completion=rate,
    people=array(per_person,200),group_by=text(30),group_total=num,groups=array(obj(dict(label=text(160),sales=money,contracts=num))))
add("sales_summary","已审签约业绩及调整、已分配回款和期末未收。month 或 start/end 二选一。支持客户/销售/组/合同/渠道/产品/首复购筛选；产品条件按含该产品的整单筛选，group_by=product 按产品净额。by_person 查看个人目标和差额。",
    sales_input,obj(sales_output,("people","group_by","group_total","groups")))

if __package__:
    from . import extended_schemas as extra
else:
    import extended_schemas as extra
extra.register(add,obj,text,nullable,array,ident,day,month,money,num,limit)
for name in extra.WRITES:
    TOOLS[name]["annotations"].update(readOnlyHint=False,idempotentHint=name in extra.DRAFTS)
for name in set(extra.COMMERCE)|set(extra.SHOP)|{"run_python"}:
    TOOLS[name]["annotations"]["openWorldHint"]=True
ERR.update({"CONNECTOR_LOGIN_REQUIRED":"请管理员在平台连接页重新授权 Accio。","CONNECTOR_PENDING":"请等待授权完成。","CONNECTOR_TIMEOUT":"平台响应超时，请先核对结果。",
            "CONNECTOR_CONFIG":"当前环境尚未连接 Accio。","CONNECTOR_STALE":"授权已变更，请重新核对。","CONNECTOR_PROVIDER_FAILED":"账号未获该能力或服务未完成请求。",
            "CLOUD_UNAVAILABLE":"云端执行器暂不可用，请检查云端连接。",
            "SHOP_AUTH_REQUIRED":"请在平台连接核对店铺绑定和智能体查询开关。",
            "RANK_UNAVAILABLE":"Accio 暂未提供该店的行业排名，可改查行业流量对照。","SHOP_FAILED":"Accio 未返回可核对的数据，请检查店铺权限、时间和筛选条件。","CONNECTOR_TOO_LARGE":"店铺明细过多，请缩短日期范围或指定单个商品。",
            "JOB_FAILED":"云端计算未完成，请核对脚本或缩小输入范围。"})
def check(tool,values,output=False,*,catalog=None):
    registry=TOOLS if catalog is None else catalog
    if tool not in registry:
        raise ValueError("FORBIDDEN")
    kind="outputSchema" if output else "inputSchema"
    valid=Draft202012Validator(registry[tool][kind],format_checker=FormatChecker()).is_valid(values)
    if not output and valid:
        valid=not any(isinstance(x,str) and ((key in ("code","data_json","content") and "\x00" in x)
            or (key not in ("code","data_json","content") and (x!=x.strip() or not x.isprintable()))) for key,x in values.items())
        valid=valid and all(type(values.get(k,0)) is int for k in ("offset","limit"))
    if not valid:
        raise ValueError("BAD_RESPONSE" if output else "INVALID_ARGUMENT")

def wrap(tool,source,result,trace,*,catalog=None):
    payload={"trace_id":trace,"source":source,"data":result}
    check(tool,payload,True,catalog=catalog)
    return payload

def write_contracts():
    d=Path(__file__).resolve().parents[1]/"contracts"
    ops={}
    errors=obj({"code":{"type":"string","enum":list(ERR)},"trace_id":text(64)})
    for name,t in TOOLS.items():
        def content(schema):
            return {"application/json":{"schema":schema}}
        responses={"200":{"description":"已授权业务投影","content":content(t["outputSchema"])}}
        for code in ("401","403","404","409","422","503"):
            responses[code]={"description":"受控错误","content":content(errors)}
        ops["/agent/"+name]={"post":{"operationId":name,"summary":t["description"],
            "requestBody":{"required":True,"content":content(t["inputSchema"])},
            "responses":responses,"x-read-only":t["annotations"]["readOnlyHint"]}}
    ops["/agent/catalog"]={"post":{"operationId":"agent_catalog","summary":"按当前账号及令牌列出可用工具",
        "requestBody":{"required":True,"content":content(obj({}))},
        "responses":{"200":{"description":"允许的工具名称","content":content(obj(dict(
            tools=array({"type":"string","enum":list(TOOLS)},256))))}},"x-read-only":True}}
    ops["/agent/provider-catalog"]={"post":{"operationId":"agent_provider_catalog","summary":"读取已授权 MCP 外部工具名称和调用类别",
        "requestBody":{"required":True,"content":content(obj({}))},
        "responses":{"200":{"description":"外部目录","content":content(obj(dict(
            items=array(obj(dict(name=text(128),description=text(160),store_scoped={"type":"boolean"},mode={"type":"string","enum":["read","review","managed"]})),10000))))}},"x-read-only":True}}
    spec={"openapi":"3.1.0","info":{"version":"3.3.2","title":"君如协同智能体工具网关"},
        "servers":[{"url":"/api/v1"}],"security":[{"AgentGrant":[]}],
        "components":{"securitySchemes":{"AgentGrant":{"type":"http","scheme":"bearer"}}},"paths":ops}
    for file,value in (("agent-openapi.json",spec),("mcp-tools.json",{"tools":list(TOOLS.values())})):
        (d/file).write_text(json.dumps(value,ensure_ascii=False,indent=2)+chr(10),encoding="utf8")

if __name__=="__main__":
    write_contracts()