"""Authenticated SSE chat. A separate in-memory MCP session is opened for each query.
No credentials or raw database access are delegated to a model.
"""
import asyncio,base64,json,re,zlib
from contextlib import aclosing
from dataclasses import dataclass,field,replace
from datetime import timedelta
from typing import Any
import anyio
from fastapi.responses import StreamingResponse
from sqlalchemy import select
from sqlalchemy.orm import defer
from mcp.shared.memory import create_connected_server_and_client_session
from agent import server,merchant
from agent.extended_schemas import REPORTS,FILES,SHOP,EXTRA,NATIVE,ATTACHED,WRITES
from agent.toolkit import TOOLS, check, wrap
from . import admin,ai_access as acl,auth,config,db,gateway,skills,agent_space,remote_mcp,chat_media,chat_uploads
from .core import Rule,get,need,only,period,trace,txt,in_team,day
from .models import Draft,User,Sale,Customer,Inquiry,Payment,uid
from . import tool_scope,finance,agent_flow,agent_result,shop_agent,query_runtime,chat_inspection,step_notes,shop_ads,tool_recovery,chat_templates
from . import excel_skill
from .agent_context import ConversationScope,KINDS
from .agent_evidence import Evidence,KEYS
from .chat_protocol import contains_packet
from .core import visible_inquiry,rights,ROLES
from .models import Workspace

KIND="chat_turn"
RUNNING=set()

def context(s,req,shop=False):
    u=auth.current(req,s)
    if shop:acl.require_flag(u,"shop_chat")
    model,_=admin.effective(s,u)
    flags=acl.flags(u,model)
    if shop:
        need("shop_chat" in flags,"1688 智能体未开放。",403,"FORBIDDEN")
        items=[x for x in skills.catalog(s)+agent_space.skills_for(s,u) if x.get("channel")=="agent1688"] if "library" in flags else []
        return u,model,flags,items,shop_agent.scope(u,flags)
    need("chat" in flags,"业务聊天未开放或已停用",403,"FORBIDDEN")
    items=skills.catalog(s) if "library" in flags else []
    s.info["legacy_chat_scope"]=skills.legacy_scope(u,flags,items)
    return u,model,flags,items+(agent_space.skills_for(s,u) if "library" in flags else []),skills.scope(u,flags,items)

def chosen_skill(u,items,flags,key,shop=False):
    if not key:return None
    if key==excel_skill.KEY:return excel_skill.selected(flags)
    if key.startswith("guide:"):
        if shop:return shop_agent.selected(u,key)
        from sqlalchemy.orm import object_session
        from . import playbooks
        return playbooks.chosen(object_session(u),u,key[6:])
    test=key.startswith("test:")
    name=key[5:] if test else key
    item=next((x for x in items if x["id"]==name),None)
    need(item and (item.get("channel")=="agent1688")==shop and (not test or u.role in ("admin","owner") and item["status"] in ("草稿","已停用")),
         "技能不存在或不能试跑",403,"FORBIDDEN")
    need(not acl.usable(u,item,flags,test),"当前账号无法使用此技能，请核对技能和表权限",403,"FORBIDDEN")
    return item

def encode_turn(msg,blocks=None):
    """Keep the common case inline. Long turns share the existing encrypted archive."""
    raw=config.serialize(msg)
    data=raw.encode("utf8")
    if len(data)<=47000:return config.encrypt(raw)
    # Preserve backwards-readable v1 timelines when only the trace is large.
    summary={k:msg[k] for k in ("question","answer","references","model","month","skill")}
    if len(config.serialize(summary).encode("utf8"))<47000:
        extra=config.serialize({k:v for k,v in msg.items() if k not in summary})
        packed=base64.b64encode(zlib.compress(extra.encode("utf8"))).decode("ascii")
        v1=config.serialize(dict(summary,steps=[],sources=[],packed_v1=packed))
        if len(v1.encode("utf8"))<=47000:return config.encrypt(v1)
    # Bind overflow to its encrypted pointer and never place plaintext in result.
    packed=base64.b64encode(zlib.compress(data,level=3)).decode("ascii")
    stub=dict(question="长消息",answer="请使用新版君如协同查看完整记录。",steps=[],sources=[],
              references=[],month=msg["month"],skill="",model=msg["model"])
    if len(packed)<46000 or blocks is None:
        return config.encrypt(config.serialize(stub|dict(packed_v2=packed)))
    blocks["turn_v2"]=config.encrypt(packed)
    return config.encrypt(config.serialize(stub|dict(block_v2=config.hash_body(blocks["turn_v2"]))))

def decode_turn(encrypted,load_block=None):
    msg=json.loads(config.decrypt(encrypted))
    if "block_v2" in msg:
        block=load_block() if load_block else None
        need(block and config.hash_body(block)==msg["block_v2"],"这条会话的完整内容暂时无法读取。",409)
        msg["packed_v2"]=config.decrypt(block)
    if "packed_v2" in msg:
        return json.loads(zlib.decompress(base64.b64decode(msg["packed_v2"],validate=True)))
    packed=msg.pop("packed_v1",None)
    if packed:
        msg.update(json.loads(zlib.decompress(base64.b64decode(packed,validate=True))))
    return msg

def visible_messages(s,u,docs,scope,shop=False):
    # Batch reference checks so replaying a long thread has a bounded query count.
    # Never trust client-supplied links or assume that a historical row remains visible.
    messages=[]
    keys={}
    for doc in docs:
        if not doc or doc.kind!=(shop_agent.KIND if shop else KIND) or doc.actor_id!=u.id:continue
        if doc.fingerprint!=scope and (shop or doc.fingerprint!=s.info.get("legacy_chat_scope")):continue
        def load_block():
            return s.scalar(select(Draft.result["turn_v2"].as_string()).where(
                Draft.id==doc.id,Draft.actor_id==u.id,Draft.fingerprint==doc.fingerprint,Draft.kind==doc.kind))
        msg=decode_turn(doc.payload_enc,load_block)
        # Older builds could save a provider command as the answer. Keep the
        # original record, but never render or forward the broken response.
        if contains_packet(msg.get("answer","")) or contains_packet(msg.get("masked","")):
            msg.update(answer="上次没有生成有效答复，可以重新查询。",retryable=True,sources=[],prior={},steps=[])
            msg.pop("masked",None)
            msg.pop("aliases",None)
        if shop:shop_agent.buyer_links(msg)
        messages.append((doc,msg))
        for kind,key in msg.get("references",[]):keys.setdefault(kind,set()).add(key)
    visible=visible_refs(s,u,keys)
    for doc,msg in messages:
        if all((k,v) in visible for k,v in msg.get("references",[])):yield doc,msg


def visible_refs(s,u,keys):
    visible=set()
    entities={"client":Customer,"seller":User,"inquiry":Inquiry,"order":Sale,"receipt":Payment}
    grants=rights(u)
    for kind,ids in keys.items():
        entity=entities.get(kind)
        if not entity or (kind=="receipt" and "view_cash" not in grants):continue
        allowed=finance.allowed_receipts(s,u) if kind=="receipt" else None
        ids=list(ids)
        for i in range(0,len(ids),500):
            for row in s.scalars(select(entity).where(entity.id.in_(ids[i:i+500]))):
                if kind=="receipt":
                    if allowed is not None and row.id not in allowed:continue
                elif kind=="inquiry":
                    if not visible_inquiry(u,row):continue
                elif kind=="seller":
                    if not in_team(u,row.id,row.team):continue
                elif not in_team(u,row.owner_id,row.team) or kind=="client" and row.stage=="已关联":continue
                visible.add((kind,row.id))
    return visible


def readable(s,u,doc,scope):
    return next((m for _,m in visible_messages(s,u,[doc],scope)),None)


def history_profile(s,u,req,shop):
    profile=txt(getattr(req,"query_params",{}).get("profile"),"智能体",48,False)
    if profile:
        chosen=agent_space.available(s,u,profile,"agent")
        need(agent_space.unpack(chosen)["channel"]==("agent1688" if shop else "chat"),"智能体所属会话不符。",403)
    return profile


def visible_reply(s,req,turn,shop):
    u,_,_,_,scope=context(s,req,shop)
    need(re.fullmatch("[0-9a-f]{32}",turn),chat_media.MISSING,404)
    profile=history_profile(s,u,req,shop)
    doc=s.scalar(select(Draft).filter_by(id=turn,actor_id=u.id).options(defer(Draft.result)))
    need(doc and (doc.origin==agent_space.thread_origin(profile,shop) if profile else not doc.origin.startswith("ap:")),
         chat_media.MISSING,404)
    msg=next((m for _,m in visible_messages(s,u,[doc],scope,shop)),None)
    need(msg,chat_media.MISSING,404)
    return msg


def thumbnail(s,req,turn,index,shop):
    msg=visible_reply(s,req,turn,shop)
    files=msg.get("attachments",[])
    need(0<=index<len(files) and files[index].get("preview"),chat_media.MISSING,404)
    block=s.scalar(select(Draft.result["p"+str(index)].as_string()).where(Draft.id==turn))
    need(block,chat_media.MISSING,404)
    return base64.b64decode(config.decrypt(block),validate=True)


def image_source(s,req,turn,key,shop):
    msg=visible_reply(s,req,turn,shop)
    need(re.fullmatch("[0-9a-f]{24}",key),chat_media.MISSING,404)
    source=next((src for src,ident in chat_media.sources(msg["answer"]).items() if ident==key),None)
    need(source,chat_media.MISSING,404)
    return source


def history(s,req,shop=False):
    u,_,_,_,scope=context(s,req,shop)
    out={}
    scopes=[scope] if shop else [scope,s.info.get("legacy_chat_scope")]
    q=select(Draft).filter_by(actor_id=u.id,kind=shop_agent.KIND if shop else KIND).where(Draft.fingerprint.in_(scopes)).order_by(Draft.created_at.desc(),Draft.id.desc()).limit(150)
    profile=history_profile(s,u,req,shop)
    if profile:q=q.where(Draft.origin==agent_space.thread_origin(profile,shop))
    else:q=q.where(~Draft.origin.startswith("ap:"))
    for item,msg in visible_messages(s,u,s.scalars(q.options(defer(Draft.result))),scope,shop):
        record=out.setdefault(item.model_name,dict(id=item.model_name,title="",updated_at=item.created_at,messages=[]))
        message={k:msg[k] for k in ("question","answer","sources","skill","steps","model","month","retryable","attachments") if k in msg}
        record["messages"].insert(0,message|chat_media.public(msg["answer"],item.id,shop,profile))
        record["title"]=msg["question"][:60]
    return dict(threads=list(out.values()))


def delete(s,req,data,shop=False):
    only(data,("id",))
    u,_,_,_,scope=context(s,req,shop)
    key=txt(data.get("id"),"会话",48)
    q=select(Draft).filter_by(actor_id=u.id,kind=shop_agent.KIND if shop else KIND,model_name=key)
    if shop:q=q.where(Draft.fingerprint==scope)
    docs=list(s.scalars(q.options(defer(Draft.result))))
    need(docs,"会话不存在",404,"NOT_FOUND")
    # The trial DB account has UPDATE but no DELETE on jr2_drafts. Erase the
    # encrypted question/answer itself, then detach the tombstone from the chat.
    for doc in docs:
        doc.payload_enc=""
        doc.result=None
        doc.kind="chat_removed"
        doc.status="已删除"
        doc.model_name=""
        doc.fingerprint=""
        doc.version+=1
    trace(s,u,"删除个人会话",key)
    chat_inspection.discard(u.id,shop)
    return {"ok":True}

@dataclass
class Turn:
    req:Any
    actor:str
    scope:str
    text:str
    month:str
    previous:dict
    thread:str
    last:str
    key:str
    policy:list
    skill_id:str
    skill:Any
    allowed:set
    scope_state:ConversationScope
    evidence:Evidence
    memory:list
    role:str
    trial:bool
    model:str
    archive:chat_inspection.Archive
    requests:int=0
    transport:str="native"
    streaming:bool=True
    directory:Any=None
    file_id:str=""
    shop:bool=False
    shop_names:tuple=()
    plans:shop_ads.PlanReports|None=None
    concurrency:int=acl.DEFAULT_QUERY_CONCURRENCY
    summarize:bool=False
    compact:bool=False
    reuse_guides:bool=False
    partial:bool=False
    attempts:int=0
    documents:tuple=()
    attachments:tuple=()
    images:tuple=()
    template:chat_templates.Request|None=None
    excel_method:bool=False
    profile:dict=field(default_factory=dict)
    external:dict=field(default_factory=dict)
    profile_stamp:str=""

    @property
    def run_key(self):return (self.actor,self.shop)

    @property
    def skill_name(self):
        return self.skill["name"] if self.skill else excel_skill.TITLE if self.excel_method else ""

    @property
    def include_excel_guide(self):
        return self.excel_method and not excel_skill.supplied(self.skill,self.profile)

    def verify(self,s):
        u,model,flags,items,scope=context(s,self.req,self.shop)
        need(u.id==self.actor and scope==self.scope,"权限已变更，请刷新后重新提问",403,"FORBIDDEN")
        need(model["mode"]=="remote" and self.policy==model_key(model),
             "模型配置已更新，请刷新后重新提问。",409,"STALE_VERSION")
        if self.plans and self.plans.versions:
            current={i["id"]:i["version"] for i in items if i["id"] in self.plans.versions and i.get("auto")
                     and not acl.usable(u,i,flags)}
            need(current==self.plans.versions,"投放方案配置已更新，请重新提问。",409,"STALE_VERSION")
        if self.profile_stamp:
            _,_,stamp=agent_space.activate(s,u,flags,items,self.profile.get("id"),self.shop)
            need(stamp==self.profile_stamp,"智能体、技能或 MCP 设置已更新，请重新提问。",409,"STALE_VERSION")
        if self.skill:
            selected=chosen_skill(u,items,flags,self.skill_id,self.shop)
            need(selected["version"]==self.skill["version"],"技能已变更，请重新选择。",409)
        return u

    def resolve_sync(self,name,raw):
        if name in self.external and name in self.allowed:return remote_mcp.validate(self.external[name],raw)
        need(name in self.allowed and name in acl.TOOL_RIGHTS,"当前账号或技能不能使用此工具。",403,"FORBIDDEN")
        if name=="load_skill":
            from . import playbooks
            # Keep the public MCP strict. A chat model can echo a slash command,
            # the UI's guide: key or the display title instead of the catalog ID.
            keys=set(raw)&{"id","name","skill_id"}
            need(len(keys)==1 and set(raw)-keys<={"offset"},"请按技能检索返回的 id 读取，可选填 offset。",
                 422,"GUIDE_LOOKUP")
            key=keys.pop()
            with db.Session() as s:
                u=self.verify(s)
                code=playbooks.chat_guide_id(s,u,raw[key],self.shop)
            raw={**raw,"id":code}
            if key!="id":raw.pop(key)
            check(name,raw)
            return raw
        if name=="create_workbook" and (self.template or self.excel_method):
            if self.shop:shop_agent.check_output(name,raw)
            if self.template:raw=self.template.apply(raw,self.shop_names)
            chat_templates.validate(raw)
        if self.skill and self.skill_id.startswith("guide:") and name in ("read_accio_tool","request_accio_action"):
            need(raw.get("name") in self.skill.get("provider_tools",[]),"该工具不属于所选工作流。",403,"FORBIDDEN")
        if name in ATTACHED:
            need(self.file_id and not ({"file_id","inquiry_file_id"}&set(raw)),"请先附上本轮要读取的文件",403,"FORBIDDEN")
            args=dict(raw,file_id=self.file_id)
            check(name,args)
            return args
        if name=="read_file":
            need(self.file_id and not set(raw)-{"length","offset","attachment"},"请先附上本轮要读取的文件",403,"FORBIDDEN")
            need(len(self.documents)==1 or "attachment" in raw,"读取多份文件时请指定 attachment，按上传顺序从 1 开始。",422,"ATTACHMENT_INDEX")
            index=raw.get("attachment",1)
            need(type(index) is int and 1<=index<=len(self.documents),"只能读取本轮所选附件。",403,"FORBIDDEN")
            args={k:v for k,v in raw.items() if k!="attachment"}
            args["file_id"]=self.documents[index-1]
            check(name,args)
            return args
        if self.shop:
            shop_agent.check_output(name,raw)
            args=self.scope_state.resolve(name,raw,None,catalog=shop_agent.CATALOG)
            context=[*self.profile.get("skills",[]),*([self.skill] if self.skill else [])]
            guidance=dict(channel="agent1688",content="\n".join([self.profile.get("content",""),*(v["content"] for v in context)]))
            return shop_ads.bind(name,args,guidance,self.text,self.previous.get("calls",()),
                                 self.plans.labels if self.plans else None)
        if self.directory is None:
            with db.Session() as s:
                u=self.verify(s)
                view,_=tool_scope.snapshot(s,u,self.month)
                self.directory=tool_scope.Directory(u,view)
        return self.scope_state.resolve(name,raw,self.directory)

    def checkpoint(self):
        with db.Session() as s:self.verify(s)

    def execute_sync(self,tool,args,trace_id):
        need(tool in self.allowed and tool in acl.TOOL_RIGHTS,"工具不可用",403)
        check(tool,args,catalog=shop_agent.CATALOG if self.shop else TOOLS)
        with db.Session() as s:
            u=self.verify(s)
            need(tool in acl.allowed_tools(u),"数据权限已收回",403)
            if self.shop:
                need(tool in shop_agent.allowed(u,attached=bool(self.documents)),"此工具未向 1688 智能体开放。",403,"FORBIDDEN")
            if tool=="read_file":
                need(args.get("file_id") in self.documents,"只能读取本轮所选附件。",403,"FORBIDDEN")
            if tool in SHOP:
                # All shop ACLs have been loaded. Return the SQL connection
                # before the potentially long merchant network calls.
                s.commit()
            if self.shop and tool==shop_agent.DETAIL:
                value=shop_agent.inquiry(args)
            elif self.shop and tool in shop_ads.LOOKUPS and "solution_id" in args:
                value=shop_ads.lookup(tool,args,self.plans)
            elif self.shop and tool in merchant.AD_TOOLS:
                need(acl.permitted(u,tool),"广告查询权限已变化",403,"FORBIDDEN")
                value=self.plans.run(tool.removeprefix("shop_1688_"),args)
            elif self.shop and tool in shop_agent.GUIDES:
                value=shop_agent.guide_call(u,tool,args)
            elif self.shop and tool in shop_agent.SHEETS:
                value=shop_agent.output(u,tool,args,self.evidence)
            else:value=gateway.handle(s,None,u,tool,args)
            return wrap(tool,"business-api" if tool in SHOP or tool=="read_accio_tool" else "mysql-test" if db.use_mysql() else "demo",value,trace_id)

    def meter(self):
        with db.write() as (s,ws):
            u=self.verify(s)
            info,provider=admin.effective(s,u,True)
            trace(s,u,"1688 智能体调用模型" if self.shop else "业务聊天调用模型",provider.id,info["model"])
            return provider,info["model"]

    def persist(self,answer,masked,steps,results):
        evidence=self.evidence
        state=self.scope_state
        for row in list(state.targets.values())+state.choices:
            evidence.refs.add((KEYS[row["kind"]],row["id"]))
        state_data=state.state()
        rows=evidence.rows or (self.previous.get("rows",[]) if not results else [])
        state_data["rows"]=rows
        aliases={k:v for k,v in evidence.values.items() if (k in masked and k in evidence.used) or k in rows}
        for alias in aliases.values():
            kind={"合同":"order","客户":"client","流水":"receipt","销售":"seller"}.get(alias["type"])
            if kind and alias.get("key"):evidence.refs.add((kind,alias["key"]))
        msg=dict(question=self.text,answer=answer,sources=evidence.sources,month=self.month,
                 skill=self.skill_name,steps=steps,
                 references=sorted(evidence.refs),prior=state_data,model=self.model,
                 binding=self.policy,masked=masked[:2800],aliases=aliases)
        if self.attachments:msg["attachments"]=list(self.attachments)
        if self.images and self.template and any(self.template.styles):
            msg["sheet_styles"]=self.template.styles
        if self.shop:shop_agent.buyer_links(msg)
        encrypted=encode_turn(msg,self.archive.blocks)
        with db.write() as (s,ws):
            u=self.verify(s)
            last=s.scalar(latest(u,self.thread,shop=self.shop))
            need((last.id if last else "")==self.last,"会话已更新或已删除，请刷新后重试。",409)
            doc=Draft(id=self.archive.key,kind=shop_agent.KIND if self.shop else KIND,status="已完成",origin=agent_space.thread_origin(self.profile.get("id"),self.shop),request_key=self.key,model_name=self.thread,
                      actor_id=u.id,fingerprint=self.scope,payload_enc=encrypted,result=self.archive.blocks or None)
            s.add(doc)
            for name in results:trace(s,u,"聊天查询 · "+name,self.thread,"",doc.id)
            trace(s,u,"保存个人会话",self.thread,"",doc.id)


def latest(u,thread,count=1,shop=False):
    return select(Draft).options(defer(Draft.result)).filter_by(actor_id=u.id,kind=shop_agent.KIND if shop else KIND,model_name=thread).order_by(Draft.created_at.desc(),Draft.id.desc()).limit(count)


def model_key(model):
    return [model["id"],model["version"],model.get("provider_version",0)]


def attachment_refs(d):
    """Keep visual order while read_file numbers only documents."""
    if "attachments" in d:
        need(not any(key in d for key in ("file_id","file_ids","image","image_name")),"请只提供一组附件。")
        refs=d["attachments"]
        need(isinstance(refs,list),"请核对所选附件。")
        for ref in refs:
            only(ref,("file_id","image_id"))
            need(len(ref)==1 and isinstance(ref.get("file_id",ref.get("image_id")),str),"请核对所选附件。")
        return refs
    need(not (d.get("file_id") and d.get("file_ids")),"请只提供一组附件。")
    ids=d.get("file_ids",[d["file_id"]] if d.get("file_id") else [])
    need(isinstance(ids,list) and all(isinstance(i,str) for i in ids),"请核对所选附件。")
    return [{"file_id":i} for i in ids]


def prepare(s,req,d,shop=False):
    need(not any(k in d for k in ("target","clear_target","consent","deep")),
         "聊天已更新。请刷新页面，使用已分配的模型。",409,"STALE_VERSION")
    only(d,("text","skill","month","key","policy","thread_id","file_id","file_ids","image","image_name","profile","attachments","prior_style"))
    u,model,flags,items,scope=context(s,req,shop)
    text=txt(d.get("text"),"问题",agent_flow.MAX_QUESTION)
    base=period(d.get("month"))
    key=txt(d.get("key"),"请求号",96)
    need(re.fullmatch("[-a-zA-Z0-9_]{8,96}",key),"请求号格式不正确")
    upload_key=key
    key=("chat1688:" if shop else "chat:")+key
    need(not s.scalar(select(Draft.id).filter_by(actor_id=u.id,request_key=key)),"这条消息已保存，请查看历史会话。",409)
    profile_id=txt(d.get("profile"),"智能体",48,False)
    profile,external,stamp=agent_space.activate(s,u,flags,items,profile_id,shop)
    selection=txt(d.get("skill"),"技能",110,False) or skills.matches(items,u,flags,text,shop)
    skill=chosen_skill(u,items,flags,selection,shop)
    need(model["mode"]=="remote","尚未分配聊天模型，请联系管理员配置。",409,"MODEL_REQUIRED")
    policy=model_key(model)
    need(d.get("policy")==policy,"模型配置已更新，请刷新页面。",409,"STALE_VERSION")
    refs=attachment_refs(d)
    ids=[r["file_id"] for r in refs if "file_id" in r]
    image_ids=[r["image_id"] for r in refs if "image_id" in r]
    need(len(ids)<=300 and len(set(ids))==len(ids),"请核对所选附件。")
    allowed=acl.allowed_tools(u) if "query" in flags else set()
    if shop:
        allowed=shop_agent.allowed(u,attached=bool(ids))
        if skill and selection!=excel_skill.KEY and (skill["tools"] or selection.startswith("guide:")):
            allowed.intersection_update(set(skill["tools"])|shop_agent.SHEETS|{"read_file","load_skill","list_1688_stores"})
    elif selection==excel_skill.KEY:
        # A format selection should not remove the user's authorized read tools.
        allowed.difference_update(WRITES-shop_agent.SHEETS-{"accio_workbook_check"})
    elif skill and not skill["builtin"] and not skill.get("personal"):
        permitted=set(skill["tools"])
        if selection.startswith("guide:"):permitted.update({"read_file","write_file","create_workbook","draw_chart","load_skill"})
        allowed.intersection_update(permitted)
    if skill and not skill.get("personal"):external={}
    allowed.update(external)
    allowed.difference_update({"list_files","download_file"})
    if refs or d.get("image"):
        need("files" in flags and "query" in flags,"此账号未开启文件读取。",403,"FORBIDDEN")
    if image_ids or d.get("image"):need(model.get("vision"),"请先启用支持图片的模型。")
    documents={}
    if ids:
        from . import artifacts
        need("read_file" in allowed,"此技能或账号未开启文件读取",403,"FORBIDDEN")
        for file_id in ids:
            meta=artifacts.read(u,file_id,True)
            documents[file_id]={k:meta[k] for k in ("name","kind","size")}
        if len(ids)!=1 or documents[ids[0]]["kind"]!="xlsx":allowed.discard("accio_workbook_check")
        if len(ids)!=1 or documents[ids[0]]["kind"]!="json":allowed.discard("accio_inquiry_files")
    else:allowed.difference_update({"read_file",*ATTACHED})
    thread=txt(d.get("thread_id"),"会话编号",48,False)
    previous={};last_id="";memory=[];aliases={};history_for_template=[]
    if thread:
        docs=list(s.scalars(latest(u,thread,agent_flow.MEMORY_TURNS,shop)))
        visible={doc.id:msg for doc,msg in visible_messages(s,u,docs,scope,shop)}
        need(docs and docs[0].id in visible,"该会话不可用，请新建对话。",404)
        origin=agent_space.thread_origin(profile_id,shop)
        need(all(doc.origin==origin if profile_id else not doc.origin.startswith("ap:") for doc in docs),
             "请在原智能体继续此会话。",403,"FORBIDDEN")
        last_id=docs[0].id
        last=visible[last_id]
        if "query" in flags and last.get("binding") in (None,policy):
            previous=last.get("prior",{})
        # Preserve consecutive turns only. Never transmit historical 2.8 replies
        # or forward messages from a different provider, role or login.
        budget=7200
        for doc in docs:
            msg=visible.get(doc.id)
            if not msg or msg.get("binding")!=policy or "masked" not in msg:break
            history_for_template.append((doc,msg))
            question=msg["question"][:1400];reply=msg["masked"][:1600]
            if len(question)+len(reply)>budget:
                # Continue checking the same consecutive history for a referenced
                # layout, without forwarding any more text or aliases.
                budget=0
                continue
            budget-=len(question)+len(reply)
            memory[0:0]=[dict(role="user",content=question),dict(role="assistant",content=reply)]
            for token,entry in msg.get("aliases",{}).items():aliases.setdefault(token,entry)
    else:thread=uid()
    trial=bool(s.get(Workspace,"main").options.get("trial",True))
    evidence=Evidence(aliases)
    store_scope=scope if shop else shop_agent.scope(u,flags) if "shop" in flags else ""
    archive=chat_inspection.Archive(u.id,scope,shop,store_scope,profile=profile_id)
    attachments=[]
    images=[]
    styles=[]
    photos=iter(chat_uploads.take(u.id,u.auth_version,"agent1688" if shop else "chat",upload_key,image_ids))
    for index,ref in enumerate(refs):
        if "file_id" in ref:
            attachments.append(documents[ref["file_id"]])
            continue
        photo=next(photos)
        images.append(photo["image"])
        styles.append(photo.get("style",{}))
        item=dict(name=photo["name"],size=photo["size"],kind="image")
        if photo["preview"]:
            archive.blocks["p"+str(index)]=config.encrypt(photo["preview"].split(",",1)[1])
            item["preview"]=f"/api/chat/thumbnail/{archive.key}/{index}"+chat_media.channel_query(shop,profile_id)
        attachments.append(item)
    if d.get("image"):
        chat_uploads.validate(d["image"])
        images.append(d["image"])
        styles.append({})
        attachments.append(dict(name=txt(d.get("image_name") or "图片","图片名称",105),kind="image"))
    template=None
    if "create_workbook" in allowed and {"files","query"}<=flags:
        if images:template=chat_templates.from_photos(text,styles,selected=excel_skill.supplied(skill,profile))
        elif not refs:template=chat_templates.recall(s,text,history_for_template,model.get("vision"),d.get("prior_style"))
        if not template and chat_templates.STRUCTURE.search(text) and not (
                chat_templates.DEFAULT.search(text) or chat_templates.SKIP.search(text)):
            template=chat_templates.Request()
    shop_names=tuple(shop_agent.shops()) if shop else ()
    plans=shop_agent.plan_reports(u,flags,items,profile,skill,shop_names) if shop else None
    return Turn(req,u.id,scope,text,base,previous,thread,last_id,key,policy,selection,skill,allowed,
        ConversationScope(text,base,previous,aliases=evidence.values),evidence,memory,ROLES[u.role],trial,model["model"],file_id=ids[0] if ids else "",documents=tuple(ids),attachments=tuple(attachments),images=tuple(images),shop=shop,
        profile=profile,external=external,profile_stamp=stamp,
        archive=archive,template=template,excel_method=excel_skill.auto(text,template,flags,allowed,skill,profile),
        shop_names=shop_names,plans=plans,concurrency=acl.query_concurrency(u))


class LocalTool:
    """An isolated MCP call keeps its own typed, sanitized failure for recovery."""
    def __init__(self,turn):
        self.turn=turn
        self.failure=None

    async def execute(self,tool,args,trace_id):
        try:return await anyio.to_thread.run_sync(self.turn.execute_sync,tool,args,trace_id)
        except Rule as exc:
            self.failure=tool_recovery.safe_failure(tool,exc)
            raise ValueError(exc.code) from None


async def query_one(turn,name,args):
    if name in turn.external:
        spec=turn.external[name]
        def load_connection():
            with db.Session() as s:
                u=turn.verify(s)
                doc,current=agent_space.service(s,u,spec["service"])
                need(doc.version==spec["version"],"MCP 连接已经变化，请重新提问。",409,"STALE_VERSION")
                return current
        current=await anyio.to_thread.run_sync(load_connection)
        async def before_call():
            await anyio.to_thread.run_sync(turn.checkpoint)
        return await remote_mcp.exchange(current,(spec["spec"],args),before_call=before_call)
    call=LocalTool(turn)
    # Leave the MCP cancellation scope before emitting anything to the browser.
    async with create_connected_server_and_client_session(server.build(call,False,turn.allowed-set(turn.external),catalog=shop_agent.CATALOG if turn.shop else None),
                   read_timeout_seconds=timedelta(seconds=75)) as client:
        result=await client.call_tool(name,args)
    if result.isError:
        if call.failure:raise call.failure
        err=json.loads(result.content[0].text)
        message="有重名或条件冲突，请先选定具体对象。" if err["code"]=="CONFLICT" else err["message"]
        if err["code"]=="INVALID_ARGUMENT":message="查询参数不符合该工具要求，请核对字段及日期。"
        raise Rule(message,403 if err["code"]=="FORBIDDEN" else 422,err["code"])
    data=result.structuredContent
    check(name,data,True)
    return data["data"]

def event(kind,**data):
    return "data: "+config.serialize(dict(type=kind,**data))+"\n\n"

class Timeline:
    """Only concrete operations and their verified outcomes enter the public trace."""
    def __init__(self):
        self.steps=[]
        self.since={}
        self.started=asyncio.get_running_loop().time()

    def begin(self,title,detail="",tool=None,*,caption="",model=False,summary="",inspect="",purpose=""):
        row=dict(id=str(len(self.steps)+1),title=title,detail=detail,status="running")
        self.since[row["id"]]=asyncio.get_running_loop().time()
        if tool:row["tool"]=tool
        if inspect:row["inspect"]=inspect
        if purpose:row["purpose"]=purpose
        if caption:row["caption"]=caption
        if summary:row["summary"]=summary
        if model:row["model_step"]=True
        self.steps.append(row)
        return event("step",step=row)

    def finish(self,detail="",failed=False,*,summary="",step=None,finding=""):
        row=step if step is not None else self.steps[-1]
        elapsed=asyncio.get_running_loop().time()-self.since.pop(row["id"])
        row.update(status="error" if failed else "done",duration_ms=max(1,round(elapsed*1000)))
        if detail:row["detail"]=detail
        row.pop("summary",None)
        if finding:row["finding"]=finding
        if summary:row["summary"]=summary
        return event("step",step=row)

    def progress(self,part):
        row=self.steps[-1]
        row["caption"]=row.get("caption","")+part
        return event("progress",id=row["id"],text=part)

    def reply(self):
        # Thinking time ends at the first displayable token, not at the end
        # of the entire answer. A provider preamble may later be reset.
        delay=max(1,round((asyncio.get_running_loop().time()-self.started)*1000))
        self.steps[-1]["reply_ms"]=delay
        return event("reply",duration_ms=delay)

    def reset(self):
        self.steps[-1].pop("reply_ms",None)
        return event("reset")

    @property
    def pending(self):
        return self.steps and self.steps[-1]["status"]=="running"


def describe(plan,name,args):
    if name in NATIVE:return "云端技能 · "+(args.get("date") or args.get("month") or "本轮附件")
    if name in SHOP and name!="list_1688_stores":
        return " · ".join(x for x in [args.get("store") or "已授权店铺对比",args.get("plan"),args.get("solution"),args.get("keyword")] if x)
    if name in EXTRA:return args.get("store") or ("隔离容器" if name=="run_python" else "授权工作区")
    pieces=[]
    if plan.target:pieces.append(plan.target["label"])
    when=args.get("date") or args.get("month") or (args["start"]+" 至 "+args["end"] if "start" in args and args["start"]!=args["end"] else args.get("end",""))
    if when:pieces.append(when)
    pieces.extend(args[k] for k in ("team","channel","store","category","product","status","kind","payment_status",
                                    "assigned","bucket","stage","review") if args.get(k))
    if "offset" in args:pieces.append("第 "+str(args["offset"]//args.get("limit",10)+1)+" 页")
    if name=="list_orders" and args.get("date_basis")=="entered":
        pieces.extend(("按首次录入时间","实际录入人" if args.get("entry_scope")=="operator" else "归属销售"))
    elif name in ("list_orders","list_deals","deal_queue"):pieces.append("按签约日")
    if name=="receivables":pieces.append("含往期未收合同")
    if name in ("list_payments","cash_summary"):pieces.append("按到账日")
    if name in ("list_inquiries","inquiry_summary"):pieces.append("按获取日")
    return " · ".join(pieces) or "当前可见范围"


def outcome(name,d):
    if name.startswith(remote_mcp.PREFIX):return "已收到外部工具结果"
    if name=="read_file":return "已读取 "+str(len(d.get("text","")))+" 字"
    if d.get("action")=="ad_solution_detail":
        covered=d["summary"] and d["summary"][0]["value"] is not None
        return f'{d["store"].removeprefix("1688")} · {d["window"]} · '+("部分日期已核对" if "未归属" in d["note"] and covered else "已按编号核对" if covered else "暂无可归属数据")
    if name=="load_skill":return "已读取「"+d["title"]+"」"
    if name in NATIVE:return "工作簿已生成"
    if name=="create_workbook" and d.get("summary"):return d["summary"].split("。")[0]
    if name in FILES:return "已读取附件" if name=="read_file" else "已保存到我的文件"
    if name=="run_python":return "云端计算完成"
    if name=="shop_1688_inquiry_compare":return f'{d["window"]} · {d["total"]} 家店铺'
    if name==shop_agent.DETAIL and d["action"]=="inquiry_messages":
        first=d["offset"]+1
        page=f'第 {first}–{first+len(d["rows"])-1} 段 · ' if d["rows"] and (d["offset"] or d["more"]) else ""
        return f'{d["store"].removeprefix("1688")} · {d["window"]} · {page}共 {d["summary"][0]["value"]} 条消息'
    if name==shop_agent.DETAIL:
        store=d["store"].removeprefix("1688")
        status=" · 对话未取全" if "对话不全" in d["note"] else ""
        return f'{store} · {d["window"]} · 已核 {d["total"]} 个买家账号{status}' if d["total"] else d["note"].split("。")[0]
    if name in SHOP and "rows" in d:
        store=d.get("store","")
        note=d.get("note","")
        if note.startswith((shop_ads.SPLIT_NOTE,shop_ads.PARTIAL_NOTE)):
            status="部分方案待归属" if note.startswith(shop_ads.PARTIAL_NOTE) else "已核对方案编号"
            return f'{d["window"]} · {d["total"]} 条记录 · {status}'
        prefix=store.removeprefix("1688")+" · " if store and "、" not in store else ""
        if not d["total"] and d.get("note","").startswith("平台未提供"):
            return prefix+d["window"]+" · 平台未提供"
        return f'{prefix}{d["window"]} · {d["total"]} 条记录'
    if name in SHOP and name!="list_1688_stores":return "已取回店铺的授权数据"
    if name=="sales_summary":return "已审 "+str(d["approved_orders"])+" 笔，销售净额 "+d["net_sales"]+" 元"
    if name=="list_orders":
        result=f'{d["total"]} 笔订单，已审 {d["approved_count"]} 笔，待审 {d["pending_count"]} 笔，退回 {d["rejected_count"]} 笔'
        if d.get("date_basis")=="entered":
            result+=f'，登记金额 {d["entry_amount"]} 元'
            if d.get("entry_scope")=="owner":result+=f'（本人录入 {d["self_entered_count"]} 笔，代录 {d["delegated_count"]} 笔）'
        return result
    if name=="receivables":return f'{d["total"]} 笔未收清'
    if name in ("list_payments","cash_summary"):
        return f'{d["total"]} 笔流水，'+("按合同分摊" if d["scoped"] else "按流水金额")+f'，净回款 {d["net_received"]} 元'
    if name in ("inquiry_summary","list_inquiries"):return f'{d["inquiries"]} 条，其中有效 {d["effective"]} 条'
    if name in ("list_deals","deal_queue"):return f'{d["total"]} 笔，其中待核对 {d["pending"]} 笔'
    if name=="get_order":return "已核对合同及可见的回款记录"
    if name=="get_payment":return f'已核对 {len(d["splits"])} 份合同分摊'
    return f'匹配 {d.get("total",0)} 条'



@dataclass
class Query:
    name:str
    raw:dict
    title:str
    caption:str
    args:dict=field(default_factory=dict)
    detail:str=""
    targets:dict=field(default_factory=dict)
    step:dict|None=None
    data:dict|None=None
    error:Exception|None=None
    repair:bool=False
    retry:bool=False
    previous_step:dict|None=None
    segment:str=""
    span:tuple=()


def independent(item):
    """Only adjacent reads with a known scope may overlap. A lookup, page,
    buyer reference, calculation, file or write always forms a barrier."""
    name=item["name"];raw=item["arguments"]
    if raw.get("offset") or raw.get("scope","continue")!="continue":return ""
    if name in SHOP:
        if "buyer_index" in raw or raw.get("view")=="messages" or "buyer_id" in raw:return ""
        props=TOOLS[name]["inputSchema"]["properties"]
        if any(key in props and not raw.get(key) for key in ("store","date")):return ""
        if "start" in props and not (raw.get("start") and raw.get("end")):
            # All such calls inherit the same range, including the default
            # seven days. Do not combine with an explicit date change.
            return "default_ads" if not (raw.get("start") or raw.get("end")) else ""
        return "shop"
    if name in {"sales_summary","inquiry_summary","cash_summary","receivables","list_payments",
                "list_orders","list_deals","list_inquiries"} and not raw.get("status"):
        return "ledger"
    return ""


def groups(pending,limit):
    batch=[];kind=""
    for item in pending:
        key=independent(item)
        # A repeated order query may inherit the previous date basis.
        if batch and (not key or key!=kind or limit==1 or
                      item["name"]=="list_orders" and any(q["name"]=="list_orders" for q in batch)):
            yield batch
            batch=[]
        batch.append(item)
        kind=key
    if batch:yield batch


async def dispatch_queries(turn,jobs):
    """Each task owns a separate MCP session. Only the stream task publishes
    progress and mutates the conversation, in particular the buyer row map."""
    if not jobs:return
    events=asyncio.Queue()
    pending=iter(jobs)
    stop=False
    # A long batch should not put dozens of tickets ahead of another member.
    workers=min(len(jobs),turn.concurrency)
    if jobs[0].name in SHOP:workers=min(workers,query_runtime.STORE_SLOTS)
    async def read():
        nonlocal stop
        for job in pending:
            if stop:return
            try:
                async with query_runtime.slot(turn.actor,turn.concurrency,job.name in SHOP):
                    if stop:return
                    events.put_nowait((job,True))
                    if not job.error:
                        job.data=await query_one(turn,job.name,job.args)
                        await anyio.to_thread.run_sync(turn.checkpoint)
            except Exception as exc:
                job.error=exc
                if not isinstance(exc,(ValueError,Rule)) or isinstance(exc,Rule) and exc.status in (401,403):
                    stop=True
            finally:
                events.put_nowait((job,False))

    tasks=[asyncio.create_task(read()) for _ in range(workers)]
    try:
        remaining=len(jobs)
        while remaining:
            job,started=await events.get()
            if not started:
                remaining-=1
                if job.error and not isinstance(job.error,(Rule,ValueError)):raise job.error
                if isinstance(job.error,Rule) and job.error.status in (401,403):raise job.error
            yield job,started
    finally:
        for task in tasks:
            if not task.done():task.cancel()
        with anyio.CancelScope(shield=True):
            await asyncio.gather(*tasks,return_exceptions=True)


async def recovered_queries(turn,jobs):
    """Retry failed reads only, after revalidating the original actor and scope."""
    retry=[]
    async with aclosing(dispatch_queries(turn,jobs)) as stream:
        async for job,started in stream:
            if (not started and isinstance(job.error,Rule) and job.error.code in tool_recovery.TRANSIENT
                    and tool_recovery.readonly(job.name) and turn.attempts<agent_flow.MAX_CALLS):
                job.retry=True
                retry.append(job)
                turn.attempts+=1
            yield job,started
    if not retry:return
    await asyncio.sleep(1 if any(j.error.code=="CONNECTOR_RATE_LIMITED" for j in retry) else .25)
    await anyio.to_thread.run_sync(turn.checkpoint)
    replacements={id(j):replace(j,error=None,step=None,retry=False,previous_step=j.step,
                                caption="",title="重试 · "+j.title) for j in retry}
    jobs[:]=[replacements.get(id(j),j) for j in jobs]
    async with aclosing(dispatch_queries(turn,list(replacements.values()))) as stream:
        async for item in stream:yield item


def record_query(turn,job,executed):
    """Commit results in the order requested, not in response-time order."""
    state=turn.scope_state
    name,args,data=job.name,job.args,job.data
    if job.error:
        reason=job.error.message if isinstance(job.error,Rule) else "该工具的参数不完整或不符合要求，请核对条件。"
        result=dict(tool=name,success=False,error=reason)
        if isinstance(job.error,Rule) and job.error.code=="AMBIGUOUS":
            result["candidates"]=turn.evidence.candidates(state.choices)
        return result,""
    if name in turn.external:
        executed.append(name)
        return dict(tool=name,success=True,data=data),""
    delivered=turn.evidence.record(name,args,data,turn.month)
    if state.choices and (name=="find_subjects" or name=="search_customers" and args.get("query")):
        delivered["candidates"]=turn.evidence.candidates(state.choices)
    executed.append(name)
    remembered={k:v for k,v in args.items() if k in ("store","days","device","dataset","month","date")} if name in EXTRA else args
    if name in SHOP:remembered=dict(args)
    if job.span:remembered.update(start=job.span[0],end=job.span[1])
    if turn.shop and name==shop_agent.DETAIL:
        if data["action"]=="inquiry_details":
            remembered["buyer_ids"]=[row[0] for row in delivered["rows"]]
        else:
            remembered["buyer_ids"]=state.buyer_page(name,args)
    state.calls.append((name,remembered))
    result=dict(tool=name,success=True,data=delivered)
    subject=""
    if job.targets and name not in EXTRA:
        result["scope"]=KINDS[next(k for k in ("order","customer","seller") if k in job.targets)]
        subject=" · ".join(turn.evidence.tag(KINDS[k],r["label"],r["id"]) for k,r in job.targets.items())
    return result,subject


async def generate(turn):
    """Stream one answer. Only the configured model can request business tools."""
    if turn.run_key in RUNNING:
        yield event("error",message="上一条回复仍在生成，请稍后再试。")
        return
    RUNNING.add(turn.run_key)
    turn.archive.start()
    log=Timeline()
    clock=asyncio.get_running_loop().time
    evidence=turn.evidence
    state=turn.scope_state
    records=[];executed=[];seen=set()
    masked=answer=""
    allow=True
    interrupted=False
    try:
        yield log.begin("核对会话权限")
        await anyio.to_thread.run_sync(turn.checkpoint)
        detail=f"衔接最近 {len(turn.memory)//2} 轮对话" if turn.memory else "新问题"
        if turn.template and turn.template.prior:detail+=" · 已参考本会话的表格模板"
        if turn.skill:detail+=" · 已加载「"+turn.skill["name"]+"」"
        if turn.include_excel_guide:detail+=" · 已加载「"+excel_skill.TITLE+"」"
        yield log.finish(detail)
        stage,description="阅读问题",""
        while turn.requests<agent_flow.MAX_REQUESTS:
            round_no=turn.requests+1
            yield log.begin(stage,turn.model,model=True,purpose=description)
            pending=[];proposed=set()
            direct=False
            last_at=0
            progress_size=0
            async for kind,value in agent_flow.invoke(turn,records,allow):
                if kind=="recovery":
                    yield log.finish("模型未完整返回，正在调整本次请求。")
                    yield log.begin(value,turn.model,model=True,purpose="保留已完成的查询，不重复执行。")
                    continue
                if kind=="progress":
                    if masked or pending or not isinstance(value,str) or not value:continue
                    if progress_size+len(value)>80 or not re.fullmatch(r"[\u3400-\u9fff ，。、；：！？…]+",value):continue
                    if not progress_size or clock()-last_at>0.7:
                        await anyio.to_thread.run_sync(turn.checkpoint)
                        last_at=clock()
                    progress_size+=len(value)
                    yield log.progress(value)
                    continue
                if kind=="format_error":
                    # Only a failed presentation step may expose the verified
                    # result view. Never run another query or widen a scope.
                    need(not pending and not state.blocked and not state.choices,
                         "未能完成查询，请补充对象或日期后重试。",502)
                    count=sum(bool(src.get("file_id")) for src in evidence.sources)
                    visible=[r for r in records if r["tool"] not in shop_agent.GUIDES and r["tool"]!="list_1688_stores"]
                    text=(f"已生成 {count} 个文件，可在下方下载。模型未完成文字说明，请核对文件和执行记录。"
                          if count else agent_result.render(visible,agent_flow.MAX_ANSWER))
                    need(text and len(text)<=agent_flow.MAX_ANSWER,"模型没有完成答复，请重试。",502)
                    await anyio.to_thread.run_sync(turn.checkpoint)
                    if masked:yield log.reset()
                    evidence.buffer=""
                    masked=text
                    answer=evidence.visible(masked,True)
                    direct=True
                    yield log.reply()
                    yield event("delta",text=answer)
                    continue
                if kind=="reset":
                    masked=answer=""
                    evidence.buffer=""
                    yield log.reset()
                    continue
                if kind=="call":
                    need(allow and isinstance(value,dict) and isinstance(value.get("name"),str)
                         and value["name"] in turn.allowed and isinstance(value.get("arguments"),dict),
                         "模型请求了未开放的工具，请核对权限。",403)
                    raw=dict(value["arguments"])
                    caption=raw.pop("progress","") if value["name"] not in turn.external else ""
                    if not isinstance(caption,str) or not re.fullmatch(r"[\u3400-\u9fff ，。、！？]{2,28}",caption):
                        caption=""
                    request=(value["name"],config.serialize(raw))
                    if request not in proposed:
                        proposed.add(request)
                        pending.append(dict(name=value["name"],arguments=raw,caption=caption))
                    continue
                if kind!="text" or pending:continue
                need(isinstance(value,str) and len(masked)+len(value)<=agent_flow.MAX_ANSWER,"模型回复过长，请缩小范围。")
                if not masked or clock()-last_at>0.7:
                    await anyio.to_thread.run_sync(turn.checkpoint)
                    last_at=clock()
                masked+=value
                part=evidence.visible(value)
                if part:
                    if not answer.strip() and part.strip():yield log.reply()
                    answer+=part
                    yield event("delta",text=part)
            await anyio.to_thread.run_sync(turn.checkpoint)
            if not pending:
                tail=evidence.visible("",True)
                if tail:
                    if not answer.strip() and tail.strip():yield log.reply()
                    answer+=tail
                    yield event("delta",text=tail)
                need(answer.strip(),"模型没有返回答复，请重试。")
                yield log.finish("已展示本轮 MCP 查询结果" if direct else "已根据本轮查询作答" if executed else "已回复")
                break
            if masked:
                # Some providers send a preamble before a tool call. Keep one answer.
                masked=answer=""
                evidence.buffer=""
                yield log.reset()
            labels=acl.TOOL_NAMES|{n:info["name"]+" · "+info["spec"]["name"] for n,info in turn.external.items()}
            selected=list(dict.fromkeys(labels[item["name"]] for item in pending))
            yield log.finish("模型选择 · "+"、".join(selected))
            reused=covered=False
            before=len(records)
            history=state.calls or state.previous.get("calls",[])
            pending=tool_recovery.split_ranges(pending,agent_flow.MAX_CALLS,history)
            if any(p.get("segment") for p in pending):
                yield log.begin("核对投放日期")
                yield log.finish("单次最多查询 31 天，已按连续日期分段查询，不重复计算交界日。")
            for group in groups(pending,turn.concurrency):
                jobs=[]
                for item in group:
                    if turn.attempts>=agent_flow.MAX_CALLS:
                        turn.partial=True
                        break
                    name=item["name"]
                    if name=="load_skill" and any(r["tool"]==name and r.get("repairable")
                            and r["args"]==item["arguments"] for r in records):
                        reused=True
                        continue
                    title="查找业务对象" if name=="find_subjects" else "查询"+labels[name]
                    if name in EXTRA or name in turn.external:title=labels[name]
                    job=Query(name,item["arguments"],title,item["caption"],segment=item.get("segment",""),span=item.get("span",()))
                    try:
                        args=await anyio.to_thread.run_sync(turn.resolve_sync,name,job.raw)
                        signature=(name,config.serialize(args))
                        if signature in seen:
                            reused=True
                            continue
                        if agent_result.covered_status(name,args,records):
                            reused=covered=True
                            continue
                        seen.add(signature)
                        job.args=args
                        job.targets=state.targets.copy()
                        job.detail="MCP 服务" if name in turn.external else describe(state,name,args)
                        if args.get("date_basis")=="entered":job.title="查询录单记录"
                    except (ValueError,Rule) as exc:
                        if isinstance(exc,Rule) and exc.status in (401,403):raise
                        job.error=exc
                    jobs.append(job)
                    turn.attempts+=1
                async with aclosing(recovered_queries(turn,jobs)) as stream:
                    async for job,started in stream:
                        if started:
                            store=job.args.get("store","")
                            hint=next((s.removeprefix("1688") for s in turn.shop_names if store in (s,s.removeprefix("1688"))),"")
                            if job.name==shop_agent.DETAIL and job.args.get("view")=="messages":
                                job.title="1688 询盘聊天记录"
                            if job.name in shop_ads.LOOKUPS and job.args.get("solution_id"):
                                job.title="1688 SKA 方案核对" if not job.previous_step else "重试 · 1688 SKA 方案核对"
                            if job.segment:hint=" · ".join(filter(None,(hint,job.segment)))
                            frame=log.begin(job.title,"核对条件与可见范围",job.name,caption=job.caption,
                                            summary=hint,inspect=turn.archive.key,
                                            purpose=step_notes.purpose(job.name,job.args) if not job.error else "")
                            job.step=log.steps[-1]
                            turn.archive.capture(job,"running")
                            yield frame
                        elif job.error:
                            exc=job.error
                            code=exc.code if isinstance(exc,Rule) else "INVALID_ARGUMENT"
                            reason=exc.message if isinstance(exc,Rule) else "该工具的参数不完整或不符合要求，请核对条件。"
                            turn.archive.capture(job,"error",reason)
                            if job.retry:
                                yield log.finish(reason+"正在核对授权并重试。",True,step=job.step)
                                continue
                            job.repair=tool_recovery.repairable(job,records)
                            if code=="AMBIGUOUS":yield log.finish("同名对象，等待用户说明",step=job.step)
                            elif job.repair:yield log.finish(reason+"已请智能体核对条件。",True,step=job.step)
                            else:yield log.finish(reason,True,step=job.step)
                            if not job.repair:
                                state.blocked=True
                                allow=False
                        else:
                            if job.name=="find_subjects" or job.name=="search_customers" and job.args.get("query"):
                                rows=job.data["items"] if job.name=="find_subjects" else [
                                    turn.directory.get("customer",row["customer_id"]) for row in job.data["items"]]
                                state.bind_search(rows,job.data["total"])
                                job.targets=state.targets.copy()
                                if state.blocked:allow=False
                                else:job.detail=KINDS[state.target["kind"]]+" · "+state.target["label"]
                            old=job.previous_step or tool_recovery.corrected_step(job,records)
                            if old:
                                old["recovered"]=True
                                yield event("step",step=old)
                            if job.name in shop_agent.SHEETS:
                                for r in records:
                                    if r["tool"]=="load_skill" and r.get("repairable") and not r["step"].get("recovered"):
                                        r["step"]["skipped"]=True
                                        yield event("step",step=r["step"])
                            summary=outcome(job.name,job.data)
                            if job.segment:summary=job.segment+" · "+summary
                            turn.archive.capture(job,"done")
                            yield log.finish(job.detail+" · "+summary,summary=summary,step=job.step,
                                             finding=step_notes.finding(job.name,job.data))
                for job in jobs:
                    result,subject=record_query(turn,job,executed)
                    records.append(dict(tool=job.name,args=job.raw,id=f"jr_{round_no}_{len(records)}",round=round_no,result=result,
                        resolved=job.args,subject=subject,title=job.title,repairable=job.repair,step=job.step,filter_label=job.args.get("status","")))
                if not allow or turn.partial:break
            stage,description=step_notes.review(records[before:])
            if reused and len(records)==before:
                if turn.excel_method and not turn.reuse_guides and all(t["name"] in shop_agent.GUIDES for t in pending):
                    # A repeated optional lookup must not disable the remaining
                    # data and workbook tools for this turn.
                    turn.reuse_guides=True
                    yield log.begin("沿用本轮制表说明")
                    yield log.finish("已核对过这项技能，继续使用本轮已有资料。")
                else:
                    yield log.begin("核对查询范围")
                    yield log.finish("本轮结果已覆盖查询条件，未重复查表")
                    allow=False
                    turn.summarize=covered
            if turn.attempts>=agent_flow.MAX_CALLS:
                # Reserve a text-only answer even if a later batch requested
                # more tools than remain. Never discard the completed queries.
                turn.summarize=True
                allow=False
                if turn.partial:
                    yield log.begin("汇总已完成的查询")
                    yield log.finish(f"已执行 {turn.attempts} 次工具调用，剩余请求未执行。")
            if turn.requests>=agent_flow.MAX_REQUESTS-1:allow=False
        need(answer.strip(),"模型未完成答复，请重新提问。")
        if turn.partial:
            note=f"\n\n> 本次已执行 {turn.attempts} 次工具调用，部分请求尚未执行。以上仅涵盖已返回的数据。"
            masked+=note
            answer+=note
            yield event("delta",text=note)
        await anyio.to_thread.run_sync(turn.persist,answer,masked,log.steps,executed)
        yield event("done",thread_id=turn.thread,sources=evidence.sources,skill=turn.skill_name,
                    model=turn.model,steps=log.steps,month=turn.month,attachments=list(turn.attachments),
                    **chat_media.public(answer,turn.archive.key,turn.shop,turn.profile.get("id")))
    except Rule as exc:
        interrupted=exc.status not in (401,403,409)
        for step in log.steps:
            if step["status"]=="running":
                step.pop("inspect",None)
                yield log.finish(exc.message,True,step=step)
            elif not interrupted and step.pop("inspect",None):
                yield event("step",step=step)
        yield event("error",message=exc.message)
    except Exception as exc:
        import logging
        logging.getLogger("junru").warning("chat incomplete (%s)",type(exc).__name__)
        for step in log.steps:
            had_detail=step.pop("inspect",None)
            if step["status"]=="running":yield log.finish("此步骤未完成",True,step=step)
            elif had_detail:yield event("step",step=step)
        yield event("error",message="本次对话未完成，请稍后重试。")
    finally:
        turn.archive.close(interrupted)
        RUNNING.discard(turn.run_key)


async def send(req,d,shop=False):
    def start():
        with db.Session() as s:return prepare(s,req,d,shop)
    turn=await anyio.to_thread.run_sync(start)
    need(turn.run_key not in RUNNING,"上一条回复仍在生成，请稍后再试",409)
    return StreamingResponse(generate(turn),media_type="text/event-stream",headers={"X-Accel-Buffering":"no"})
