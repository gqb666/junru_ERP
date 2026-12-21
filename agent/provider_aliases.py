"""Optional paged, namespaced MCP entries. All calls still use the checked Junru API."""
from __future__ import annotations
import hashlib
import re
from jsonschema import Draft202012Validator
from mcp import types
if __package__:
    from . import merchant
else:
    import merchant

SIZE=96
NAME=re.compile(r"^[A-Za-z0-9_.-]{1,128}$")
METHODS={"read":"read_accio_tool","request":"request_accio_action","info":"describe_accio_tool"}

def public_name(mode,name):
    raw="accio_"+mode+"_"+name
    if len(raw)<=64 and "." not in raw:return raw
    return raw[:49].replace(".","_")+"_"+hashlib.sha256(raw.encode()).hexdigest()[:14]

def prepare(rows,allowed):
    result={}
    if not {"describe_accio_tool","search_accio_tools"}<=allowed:return result
    for row in rows:
        name,category=row.get("name"),row.get("mode")
        if not isinstance(name,str) or not NAME.fullmatch(name) or category not in ("read","review","managed"):
            raise ValueError("BAD_RESPONSE")
        mode="info"
        if category=="read" and METHODS["read"] in allowed:mode="read"
        scoped="1688" in name or bool(row.get("store_scoped"))
        if category=="review" and METHODS["request"] in allowed and (not scoped or METHODS["read"] in allowed):mode="request"
        alias=public_name(mode,name)
        if alias in result:raise ValueError("BAD_RESPONSE")
        result[alias]=(mode,name,scoped,str(row.get("description",""))[:164])
    return result

def schema(mode,name,scoped=False):
    props={}
    required=[]
    if mode in ("request","read"):
        props["store"]={"type":"string","minLength":1,"maxLength":64,"description":"工作区内已授权店铺名称"}
        if mode=="read" or scoped or "1688" in name:required.append("store")
    if mode=="read" and name in merchant.ALIAS:
        spec=merchant.alias_fields(name)
        props.update(spec["properties"]);required.extend(spec["required"])
    if mode=="read" and "_daily_report_" in name:
        props["query_date"]={"type":"string","format":"date","description":"平台统计日期 YYYY-MM-DD"}
        required.append("query_date")
    if mode=="request":
        props.update(arguments_json={"type":"string","maxLength":16000,"description":"按工具说明填写 JSON 参数对象。不得包含连接、账号或凭据参数。"},
                     request_id={"type":"string","pattern":r"^[a-zA-Z0-9_-]{8,96}$","description":"本次申请的唯一编号。重试必须沿用。"})
        required.append("request_id")
    return dict(type="object",properties=props,additionalProperties=False,required=required)

def descriptor(alias,entry):
    mode,name,scoped,detail=entry
    description={
        "read":"按已绑定店铺查询，支持说明中列出的筛选项。",
        "request":"仅提交一笔待确认申请。超级管理员在君如协同核对前不会执行。先用 describe_accio_tool 查看业务参数。",
        "info":"只显示工具说明和业务参数，不能发起平台操作。"
    }[mode]
    return types.Tool(name=alias,description=(detail or name)+" · "+description,inputSchema=schema(mode,name,scoped),
        annotations=types.ToolAnnotations(readOnlyHint=mode!="request",destructiveHint=False,
                                          idempotentHint=True,openWorldHint=True))

def translate(entry,args):
    mode,name,scoped,detail=entry
    if not Draft202012Validator(schema(mode,name,scoped)).is_valid(args):raise ValueError("INVALID_ARGUMENT")
    if mode=="info":return METHODS[mode],dict(name=name)
    if mode=="request":return METHODS[mode],dict(name=name,**args)
    import json
    return METHODS[mode],dict(name=name,store=args["store"],arguments_json=json.dumps({k:v for k,v in args.items() if k!="store"}))
