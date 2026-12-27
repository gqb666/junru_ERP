"""On-demand, per-invocation business details. Never replay a tool on a click."""
import base64
import json
import re
import threading
import time
import zlib
from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.orm import defer
from agent.extended_schemas import COMMERCE, FILES, GUIDES, NATIVE, REPORTS, SHOP
from . import ai_access as acl, config, shop_agent,agent_space,remote_mcp,shop_batch,table_details,agent_runtime
from .agent_evidence import Evidence, KEYS
from .core import need, only
from .models import Draft, uid

# A closed list of resolved, business-facing inputs. Never retain the model's
# raw packet, internal record IDs, upload contents, scripts or transport data.
PARAMS = frozenset("""
store stores date start end month days device limit offset page view keyword
campaign_id solution_id item plan solution strategy tag channel category audience
label min_spend sort dimension product group_by by_person assigned bucket converted
date_basis entry_scope online payment_status review stage status team kind query
customer seller external_no number payer dataset title columns x y length mode
""".split())
TABLE = ("store","window","action","title","at","columns","formats","rows","total","offset","more","summary","note")
MISSING = "这条执行记录不存在或已不可见。"
_LIVE = {}
_INTERRUPTED = {}
_LOCK = threading.Lock()
_MAX_TEMP_BYTES = 16 * 1024 * 1024
_TEMP_SECONDS = 600
_RAW_HIDDEN = re.compile(
    r"token|secret|password|authorization|cookie|credential|api[_-]?key|private|payload|"
    r"file_id|inquiry_file_id|data_json|source_code|stdout|stderr|guide|content|raw|"
    r"buyer_index|attachments|image|rows|items|text|customer_id|order_id|phone|address|seller_id|user_id|"
    r"worksheets|cells|id",
    re.I,
)


def raw_public(value, key="", depth=0):
    """Keep tool I/O inspectable without persisting credentials or internals."""
    if _RAW_HIDDEN.search(key):
        return "[已隐藏]"
    if depth > 8:
        return "[嵌套过深]"
    if isinstance(value, dict):
        return {str(k): raw_public(v, str(k), depth + 1) for k, v in value.items()
                if not _RAW_HIDDEN.search(str(k))}
    if isinstance(value, list):
        return [raw_public(v, key, depth + 1) for v in value[:2000]]
    if isinstance(value, str):
        return value if len(value) <= 16000 else value[:16000] + "…[已截断]"
    return value


def _prune(actor=None,shop=None):
    now=time.monotonic()
    for key,(until,archive,_) in list(_INTERRUPTED.items()):
        if until<=now or (actor,shop)==(archive.actor,archive.shop):del _INTERRUPTED[key]


def discard(actor,shop):
    with _LOCK:_prune(actor,shop)


def parameters(job, shop):
    args=job.args
    if job.name in {"web_fetch", "web_search"}:
        return {k:v for k,v in args.items() if k in {"url", "max_chars", "query", "freshness", "count"}}
    if job.name in agent_runtime.LABELS:return agent_runtime.parameters(job.name,args)
    if job.name==table_details.TOOL:return {k:args[k] for k in ("sheet","search","offset") if k in args}
    if job.name==shop_batch.NAME:
        return {k:args[k] for k in ("source","queries","tables","columns","merchant_ids","primary_table","export","offset","limit") if k in args}
    if job.name.startswith(remote_mcp.PREFIX):return {"fields":list(args)}
    values={k:v for k,v in args.items() if k in PARAMS}
    if job.name=="load_skill" and job.data and job.data.get("title"):values["skill_title"]=job.data["title"]
    if shop and job.name==shop_agent.DETAIL and "buyer_id" in args:
        values["buyer_id"]=args["buyer_id"]
    for kind,ref in job.targets.items():
        if args.get(kind+"_id")==ref.get("id") and ref.get("label"):
            values[{"order":"external_no","customer":"customer","seller":"seller"}[kind]]=ref["label"]
    if job.name in FILES and "rows" in args:values["input_rows"]=len(args["rows"])
    if job.name=="create_workbook" and "worksheets" in args:
        values["input_sheets"]=len(args["worksheets"])
        values["input_rows"]=sum(len(sheet["cells"]) for sheet in args["worksheets"])
    if job.name=="write_file" and "content" in args:values["characters"]=len(args["content"])
    if job.name=="write_file" and "name" in args:values["name"]=args["name"]
    return values


def public_result(job, shop, refs):
    name,data=job.name,job.data
    if name == "web_search":
        return dict(total=len(data["results"]), items=data["results"], source=data["source"])
    if name == "web_fetch":
        return dict(url=data["url"], title=data["title"], characters=len(data["text"]),
                    truncated=data["truncated"], text=data["text"][:4000])
    if name in agent_runtime.LABELS:return agent_runtime.summary(name,data)
    if name.startswith(remote_mcp.PREFIX):return dict(service=data["source"],tool=data["method"],characters=len(data["text"]))
    if name==table_details.TOOL:return {k:data[k] for k in ("title","count","offset","more","summary")}
    if name==shop_batch.NAME:
        result={k:data[k] for k in ("reads","reused","script","exported")}
        if data["incomplete"]:result.update(incomplete=data["incomplete"],gaps=data["gaps"])
        result["tables"]=[dict(title=t["title"],total=t["count"]) for t in data["tables"]]
        return result
    if name in SHOP or name=="read_accio_tool":
        if name=="list_1688_stores":return dict(items=data["items"],total=data["total"])
        if "report_json" in data:
            # Only the business API's projected report, never a provider response.
            report=json.loads(data["report_json"])
            if not isinstance(report,dict) or "rows" not in report:
                return dict(store=data.get("store"),date=data.get("date"),metrics=report)
            data=report
        if not shop:
            need(data.get("action")!="inquiry_messages" and "旺旺账号" not in data.get("columns",[]),
                 "当前会话不能查看原文。",403,"FORBIDDEN")
        return {k:data[k] for k in TABLE if k in data}
    if name in FILES or name in NATIVE:
        result={k:data[k] for k in ("name","kind","size","offset","total","more","summary") if k in data}
        if name=="read_file":result["characters"]=len(data.get("text",""))
        return result
    if name=="run_python":
        return dict(characters=len(data.get("stdout","")),engine=data.get("engine"))
    if name in GUIDES or name in COMMERCE:
        def summary(item):
            return {k:item[k] for k in ("title","category","mode","summary","total","more","state","status") if k in item}
        result=summary(data)
        if "items" in data:result["items"]=[summary(r) for r in data["items"]]
        return result
    # Use the same business field filtering as the model, but do not mutate
    # the live model's alias numbering or source order on out-of-order replies.
    evidence=Evidence()
    projected=evidence.record(name,job.args,data,job.args.get("month",""))
    refs.update(evidence.refs)
    if name in REPORTS:
        return {k:projected[k] for k in (*TABLE,"month") if k in projected}
    def display(v):
        if isinstance(v,list):return [display(item) for item in v]
        if isinstance(v,dict):return {k:display(item) for k,item in v.items()}
        if isinstance(v,str) and v in evidence.values:
            ref=evidence.values[v]
            if ref["type"] not in ("账号","信息"):return ref["label"]
        return v
    return display(projected)


@dataclass
class Archive:
    actor:str
    scope:str
    shop:bool
    store_scope:str
    profile:str=""
    project:str=""
    full_access:bool=False
    key:str=field(default_factory=uid)
    blocks:dict=field(default_factory=dict)

    def start(self):
        with _LOCK:
            _prune(self.actor,self.shop)
            _LIVE[self.key]=self

    def close(self,interrupted=False):
        with _LOCK:
            _LIVE.pop(self.key,None)
            if not interrupted:return
            # An interrupted reply isn't a saved conversation. Only keep the
            # encrypted tool snapshots until the next request or their expiry.
            self.blocks={k:v for k,v in self.blocks.items() if k.startswith("s")}
            size=sum(map(len,self.blocks.values()))
            if not 0<size<=_MAX_TEMP_BYTES:return
            _prune(self.actor,self.shop)
            used=sum(n for _,_,n in _INTERRUPTED.values())
            while used+size>_MAX_TEMP_BYTES:
                used-=_INTERRUPTED.pop(next(iter(_INTERRUPTED)))[2]
            _INTERRUPTED[self.key]=(time.monotonic()+_TEMP_SECONDS,self,size)

    def capture(self,job,status,reason=""):
        step=job.step["id"]
        refs={(KEYS[k],v["id"]) for k,v in job.targets.items()}
        result=public_result(job,self.shop or self.full_access,refs) if status=="done" else None
        body=dict(parameters=parameters(job,self.shop or self.full_access),result=result,status=status)
        # External MCP responses and skill loading may contain server-held
        # credentials, private instructions, or opaque control IDs. Their
        # already-filtered business projection remains visible, while raw I/O
        # stays suppressed. Local business tools expose the sanitized payload.
        inspect_raw = not job.name.startswith(remote_mcp.PREFIX) and job.name != "load_skill"
        if inspect_raw:
            body["raw_parameters"] = raw_public(getattr(job,"raw",job.args))
            if status == "done":
                body["raw_result"] = raw_public(job.data)
            elif getattr(job, "error", None) is not None:
                error_raw = getattr(job.error, "raw", None)
                if error_raw is not None:
                    body["raw_result"] = raw_public(error_raw)
        if reason:body["error"]=reason
        snapshot=dict(key=self.key,step=step,actor=self.actor,scope=self.scope,shop=self.shop,
                      tool=job.name,profile=self.profile,project=self.project,refs=sorted(refs),body=body)
        if job.name in SHOP or job.name in ("read_accio_tool",shop_batch.NAME):snapshot["store_scope"]=self.store_scope
        packed=zlib.compress(config.serialize(snapshot).encode("utf8"),level=3)
        block=config.encrypt(base64.b64encode(packed).decode("ascii"))
        with _LOCK:self.blocks["s"+step]=block


def read(s,req,d,*,shop=False):
    # Import locally to keep the history ACL and the live ACL in one place.
    from . import chat
    u,_,flags,items,scope=chat.context(s,req,shop)
    only(d,("turn","step"))
    key=d.get("turn");step=d.get("step")
    need(isinstance(key,str) and re.fullmatch("[0-9a-f]{32}",key) and
         isinstance(step,str) and re.fullmatch("[1-9][0-9]{0,5}",step),"执行记录编号有误。")
    need("query" in flags,"当前账号没有聊天查数权限。",403,"FORBIDDEN")
    with _LOCK:
        _prune()
        archive=_LIVE.get(key)
        if not archive and key in _INTERRUPTED:archive=_INTERRUPTED[key][1]
        block=archive.blocks.get("s"+step) if archive and (archive.actor,archive.scope,archive.shop)==(u.id,scope,shop) else None
    if not block:
        allowed=(Draft.id==key,Draft.actor_id==u.id,Draft.kind==(shop_agent.KIND if shop else chat.KIND),
                 Draft.fingerprint==scope)
        doc=s.scalar(select(Draft).where(*allowed).options(defer(Draft.result)))
        message=next((m for _,m in chat.visible_messages(s,u,[doc],scope,shop)),None)
        need(message and any(r.get("inspect")==key and r["id"]==step for r in message.get("steps",[])),MISSING,404,"NOT_FOUND")
        block=s.scalar(select(Draft.result["s"+step].as_string()).where(*allowed))
    need(block,MISSING,404,"NOT_FOUND")
    record=json.loads(zlib.decompress(base64.b64decode(config.decrypt(block),validate=True)))
    need((record["actor"],record["scope"],record["shop"],record["key"],record["step"])==
         (u.id,scope,shop,key,step),MISSING,404,"NOT_FOUND")
    if record.get('project'):
        from . import projects
        projects.project(s,u,record['project'],light=True)
    tool=record["tool"]
    if record.get("profile") or tool.startswith(remote_mcp.PREFIX):
        _,external,_=agent_space.activate(s,u,flags,items,record.get("profile"),shop)
    if tool in agent_runtime.LABELS:
        need(agent_runtime.can_inspect(u,flags,tool),MISSING,403)
    elif tool==table_details.TOOL:
        need("files" in flags,MISSING,403)
    elif tool==shop_batch.NAME:
        from . import agent_policy
        need((shop or agent_policy.full_access(u)) and "shop_chat" in flags,"店铺查询权限已变化。",403)
    elif tool.startswith(remote_mcp.PREFIX):
        need(tool in external,"此 MCP 工具已经停用或取消共享。",403,"FORBIDDEN")
    else:
        need(tool in (shop_agent.allowed(u,attached=tool in ("read_file","accio_workbook_check")) if shop else acl.allowed_tools(u)) and acl.permitted(u,tool),
             "该工具权限已变更。",403,"FORBIDDEN")
    if "store_scope" in record:
        need(record["store_scope"]==shop_agent.scope(u,flags),"店铺授权已变更。",403,"FORBIDDEN")
    keys={}
    for kind,item in record["refs"]:keys.setdefault(kind,set()).add(item)
    visible=chat.visible_refs(s,u,keys)
    need(all((k,i) in visible for k,i in record["refs"]),MISSING,404,"NOT_FOUND")
    return record["body"]
