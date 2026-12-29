"""Junru Workspace local gateway. Listen only on the loopback interface."""
from __future__ import annotations
from contextlib import asynccontextmanager
import logging,os,time,uuid,hmac
from pathlib import Path
from typing import Any
from fastapi import FastAPI,Request,Response,UploadFile,File,Form
from fastapi.responses import JSONResponse,FileResponse
from fastapi.staticfiles import StaticFiles
from fastapi.exceptions import RequestValidationError
from sqlalchemy.exc import SQLAlchemyError,IntegrityError,OperationalError
from . import operations,admin,assistant,auth,config,db,extract,finance,gateway,reports,trading,deals,slips,shops,permissions,matching,ai_access,skills,chat,mcp_import
from . import public_edge,chat_inspection,agent_space,remote_mcp,chat_media,chat_uploads
from . import workflows,projects
from .agent_graph import CHAT_GRAPH
from .entry_graph import ENTRY_GRAPH
from .core import *
from .models import *

log=logging.getLogger("junru")
BUILD="4.5.0"
PUBLIC=config.ROOT/'web'/'dist'
SITE="cloud" if os.environ.get("JUNRU_CLOUD_SITE")=="1" else "desktop"
HOST="127.0.0.1:"+str(config.WEB_PORT)
UI_ORIGIN="http://"+HOST

@asynccontextmanager
async def lifespan(app):
    db.init()
    with task_journal.transaction() as s:task_journal.recover(s)
    try:
        async with workflows.lifespan(app):yield
    finally:db.engine.dispose()

app=FastAPI(title="君如协同",version=BUILD,docs_url=None,openapi_url=None,redoc_url=None,lifespan=lifespan)

def fail(message,status=400,code="INVALID_ARGUMENT",trace=None):
    return JSONResponse({"error":message,"code":code,"trace_id":trace or uid()},status_code=status)

@app.middleware("http")
async def protect(req:Request,call_next):
    req.state.public_site=public_edge.recognized(req.headers)
    public=public_edge.public(req)
    endpoint=req.scope.get("server")
    if public_edge.HOST and not public and (not endpoint or str(endpoint[0]).startswith("/")):
        return fail("请使用已配置的工作区入口。",403)
    if req.url.path=="/auth/callback" and req.method=="GET" and not req.headers.get("x-junru-edge"):
        from starlette.concurrency import run_in_threadpool
        return await run_in_threadpool(commerce_api.callback,req)
    if not public and (req.headers.get("host")!=HOST or "x-junru-edge" in req.headers):
        return fail("请使用已配置的工作区入口。",403)
    path=req.url.path
    if public and not public_edge.permitted(path):return fail("此入口不提供该操作。",404,"NOT_FOUND")
    if public and req.headers.get("origin") and req.headers["origin"]!="https://"+public_edge.HOST:
        return fail("访问来源不符",403)
    if req.method not in ("GET","HEAD"):
        if req.method!="POST":return fail("请求方式不支持",405)
        origin=req.headers.get("origin")
        if public:
            if not path.startswith("/api/v1/agent/") and origin!="https://"+public_edge.HOST:
                return fail("请从本站发起操作。",403)
        elif origin and origin!=UI_ORIGIN:return fail("访问来源不符",403)
        if path.startswith("/api/v1/agent/"):
            if origin:return fail("请在已授权的 MCP 客户端内调用",403)
        elif req.headers.get('x-junru')!="workspace":return fail("缺少请求标识",403)
        size=req.headers.get("content-length","")
        if not size.isdigit() or len(size)>9 or int(size)>7300000:return fail("请求过大或缺少长度",413)
        if path not in ('/api/assistant/read-file','/api/work/upload','/api/work/ad-preview','/api/personal/skill-package','/api/personal/skill-package-batch') and "application/json" not in req.headers.get("content-type",""):
            return fail("请求格式应为 JSON",415)
    if path.startswith("/api/") and req.headers.get("sec-fetch-site") in ('cross-site','same-site'):
        return fail("请返回当前工作区",403)
    try:res=await call_next(req)
    except Exception as exc:
        ref=uid()
        log.error("internal error %s %s",ref,type(exc).__name__)
        return fail("本次操作未完成，请刷新核对或提供错误编号",500,"INTERNAL",ref)
    res.headers['Cache-Control']='public, max-age=31536000, immutable' if path.startswith('/assets/') else 'no-store'
    res.headers["Referrer-Policy"]="no-referrer"
    res.headers["X-Content-Type-Options"]="nosniff"
    res.headers["X-Frame-Options"]="DENY"
    res.headers["Content-Security-Policy"]="default-src 'self'; img-src 'self' blob: data:; script-src 'self'; connect-src 'self'; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'; object-src 'none'; base-uri 'none'; form-action 'self'"
    res.headers["Permissions-Policy"]="camera=(), microphone=(), geolocation=()"
    return res

@app.exception_handler(Rule)
async def invalid(req,e):
    return fail(e.message,e.status,e.code)

@app.exception_handler(RequestValidationError)
async def bad_input(req,e):
    return fail("请求结构有误，请重新填写",422)

@app.exception_handler(IntegrityError)
async def duplicate(req,e):
    return fail("记录冲突，可能已保存。请刷新核对",409,"CONFLICT")

@app.exception_handler(SQLAlchemyError)
async def db_error(req,e):
    ref=uid()
    log.error("database error %s %s",ref,type(e).__name__)
    return fail("数据库暂不可用，请保留输入，稍后刷新核对",503,"UNAVAILABLE",ref)

@app.get("/api/health")
def health(req:Request,challenge:str=''):
    with db.Session()as s:
        w=get(s,Workspace,"main")
        if public_edge.public(req):
            return dict(ok=True,app="junru-workspace",version=BUILD,site=SITE,public=True,trial=w.options.get("trial",True))
        return dict(ok=True,app="junru-workspace",version=BUILD,site=SITE,storage="mysql-test" if db.use_mysql()else "sqlite-sample",
            agent_engine="langgraph",agent_graphs=[CHAT_GRAPH.name,ENTRY_GRAPH.name],
            trial=w.options.get("trial",True),proof=config.sign("service",challenge) if re.fullmatch(r"[a-z0-9]{32}",challenge) else "")

@app.post("/api/local/stop")
def stop(d:dict):
    ticket=d.get('ticket')
    need(isinstance(ticket,str) and re.fullmatch(r"\d{10}\.[a-f0-9]{32}\.[a-f0-9]{64}",ticket),'无效的操作',403)
    body,tag=ticket.rsplit('.',1)
    need(abs(time.time()-int(body[:10]))<15 and hmac.compare_digest(tag,config.sign("stop",body)),'无效的操作',403)
    need(hasattr(app.state,'server'),'此实例请从启动器关闭',409)
    app.state.server.should_exit=True
    return {"ok":True}

@app.get("/api/revision")
def revision(req:Request):
    with db.Session()as s:
        u=auth.current(req,s)
        return {"revision":get(s,Workspace,"main").revision,"identity":u.id}

@app.post("/api/session/login")
def login(req:Request,res:Response,d:dict):
    with db.write()as(s,ws):
        u=auth.authenticate(s,d)
        trace(s,u,'登录工作区',u.id)
        stamp=auth.grant_stamp(ws,u)
    return auth.establish(req,res,u,stamp)

@app.post("/api/session/launch")
def launch(req:Request,res:Response,d:dict):
    auth.consume(d.get("ticket"))
    with db.Session()as s:
        u=get(s,User,"U0")
        need(u.enabled and u.role=="owner","超级管理员未启用",403)
        return auth.establish(req,res,u,auth.grant_stamp(get(s,Workspace,'main'),u))

@app.post("/api/session/logout")
def logout(req:Request,res:Response):
    auth.logout(req,res);return dict(ok=True)

@app.post("/api/session/password")
def password(req:Request,res:Response,d:dict):
    with db.write()as(s,ws):
        u=auth.current(req,s,True)
        out=admin.change_password(s,u,d)
        stamp=auth.grant_stamp(ws,u)
    auth.establish(req,res,u,stamp)
    return out

@app.get("/api/state")
def state(req:Request,month:str='',owner:str='',team:str='',channel:str=''):
    with db.Session()as s:
        u=auth.current(req,s)
        ws=get(s,Workspace,'main')
        chosen=month or ws.options.get("show_month") or day()[:7]
        view=reports.get_view(s,u,chosen,owner,team,channel)
        info,p=admin.effective(s,u)
        grants=rights(u)
        from . import agent_policy
        view["agent_policy"]={"full_access":agent_policy.full_access(u)}
        if "admin" in grants:view["agent_policy_admin"]=agent_policy.configuration(u)
        if "admin" in grants:view["permissions"]=permissions.editor(u)
        view.update(skills.snapshot(s,u,info))
        view["personal"]=agent_space.snapshot(s,u,set(view["assistant_rights"]))
        view.update(operations.snapshot(s,u,view,chosen))
        view["work"]=work_api.runtime(u)
        if "agent" in grants:view["mcp_catalog"]=gateway.capabilities(u)
        view.update(access=access(u),notes=permissions.notes(u,chosen),identity=reports.attrs(u,'id username name role department_id team')|dict(has_password=bool(u.pw_hash)),
            roles=ROLES,rights=sorted(grants),products=PRODUCTS,platforms=CHANNELS,order_channels=ORDER_CHANNELS,
            buckets=BUCKETS,stages=STAGES,deal_sources=deals.STORES if grants.intersection({"deals","view_inquiries","order"}) else {},today=day(),workspace={k:ws.options[k] for k in ("name","show_month","trial") if k in ws.options},revision=ws.revision,
            site=SITE,public=public_edge.public(req),storage="mysql-test" if db.use_mysql()else "sqlite-sample",model=info,
            departments=[reports.attrs(i,"id name version enabled")for i in s.scalars(select(Department))],
            slips=slips.view(s,u),drafts=assistant.pending(s,u),**admin.settings(s,u))
        return view

COMMANDS={
    'ad_batch':operations.save_batch,'ad_save':operations.save,'ad_void':operations.void,
    'assistant_policy':ai_access.save,
    'personal_save':agent_space.save,'personal_change':agent_space.change,
    **{k:(lambda s,u,d,action=k:skills.mutate(s,u,d,action)) for k in skills.TRANSITIONS},
    'permissions':permissions.save,'table_note':permissions.save_note,
    'inquiry':lambda s,u,d:trading.add_inquiry(s,u,d,'manual'),
    'inquiry_review':trading.review_inquiry,'inquiry_store':shops.change,
    'customer':trading.offline_customer,'follow':trading.follow,'assign':trading.transfer,
    'order':lambda s,u,d:trading.new_sale(s,u,d,'manual'),
    'review':trading.review,'goal':trading.save_goal,'budget':trading.save_budget,
    'slip':slips.register,'deal':deals.save,'verify_deal':matching.verify,'receipt':finance.receipt,'allocate':finance.allocate,'change':finance.change_sale,
    'draft_confirm':assistant.resolve_draft,'draft_save':assistant.save_fields,'user':admin.manage_user,'department':admin.manage_department,
    'provider':admin.save_provider,'rule':admin.set_policy,'revoke_token':admin.revoke_token,
}

# Recheck even on retries after an administrator changed the policy.
COMMAND_RIGHTS={
    'ad_batch':'edit_ads','ad_save':'edit_ads','ad_void':'edit_ads',
    'assistant_policy':'admin',
    'inquiry':'inquiry','inquiry_store':'inquiry_review','inquiry_review':'inquiry_review',
    'customer':'customer','follow':'customer','assign':'assign','order':'order','review':'approve',
    'goal':'plan','budget':'budget','slip':'slip','deal':'edit_contracts','verify_deal':'verify_contracts','receipt':'receipt',
    'allocate':'receipt','change':'approve','revoke_token':'agent','user':'admin','department':'admin',
    'provider':'admin','rule':'admin','permissions':'admin',
}
def command_key(req,d):
    key=txt(d.get("key"),"请求号",96)
    need(re.fullmatch(r"[\w-]{8,96}",key,re.ASCII),"请求号无效")
    need(req.headers.get("idempotency-key",key)==key,"请求号不一致",409,"CONFLICT")
    return key

def command_actor(req,s):
    u=auth.current(req,s)
    need(req.headers.get("x-junru-actor",u.id)==u.id,"登录账号已切换，请重新登录",401,"UNAUTHENTICATED")
    return u

@app.post("/api/command/resolve")
def resolve_command(req:Request,d:dict):
    """A read alone races delayed requests. Close an unused key under the write lock."""
    only(d,("key",))
    key=command_key(req,d)
    with db.write() as (s,ws):
        u=command_actor(req,s)
        record=s.scalar(select(RequestLog).filter_by(actor_id=u.id,key=key))
        if not record:s.add(RequestLog(actor_id=u.id,key=key,payload_hash="",reply={}))
        return dict(key=key,state="committed" if record and record.payload_hash else "released",revision=ws.revision+1)

@app.post("/api/command")
def command(req:Request,d:dict,res:Response):
    only(d,('action','key','data'))
    action=txt(d.get('action'),'操作',32)
    need(action in COMMANDS,"无法执行此操作")
    key=command_key(req,d)
    data=d.get('data')
    need(isinstance(data,dict),'操作字段有误')
    fp=config.hash_body(d)
    with db.write() as(s,ws):
        u=command_actor(req,s)
        res.headers["X-Junru-Receipt"]=key
        res.headers["X-Junru-Revision"]=str(ws.revision+1)
        if action in skills.TRANSITIONS:skills.authorize(s,u,action,data)
        elif action in ("personal_save","personal_change"):
            # A user may only create personal assets or mutate their own.
            if data.get("id"):
                doc=get(s,Draft,txt(data["id"],"项目编号",48))
                need(doc.kind in agent_space.KINDS.values() and agent_space.managed(doc,u),"只能管理自己的项目。",403)
        elif action=='table_note':permissions.require_note(u,data)
        elif action in ('draft_save','draft_confirm'):assistant.read_draft(s,u,data.get("id"),write=True)
        else:require(u,COMMAND_RIGHTS[action])
        record=s.scalar(select(RequestLog).filter_by(actor_id=u.id,key=key))
        if record:
            need(record.payload_hash,"原请求已关闭，请核对后再提交",409,"KEY_CLOSED")
            need(record.payload_hash==fp,'请求号已使用，请刷新核对',409,"CONFLICT")
            if action in ("review","change"):trading.approval_target(s,u,data.get("id"))
            if action in ("receipt","allocate"):finance.check_receipt(s,u,record.reply.get("id"))
            if action in ("customer","follow"):trading.by_owner(s,u,Customer,record.reply.get("id"))
            if action=="order":trading.by_owner(s,u,Sale,record.reply.get("id"))
            res.headers["X-Junru-Record"]=record.id
            return {**record.reply,"replayed":True}
        result=COMMANDS[action](s,u,data)
        grant_change=auth.invalidate_grants(s,ws,req,u)
        record=RequestLog(id=uid(),actor_id=u.id,key=key,payload_hash=fp,reply=result)
        s.add(record)
        res.headers["X-Junru-Record"]=record.id
    auth.acknowledge_grants(req,res,u,grant_change)
    return result


@app.post("/api/command/undo")
def undo_command(req:Request,d:dict,res:Response):
    """Undo a previously committed batch when its receipt contains a manifest."""
    only(d,("key","undo_key"))
    original_key=txt(d.get("key"),"原请求号",96)
    undo_key=txt(d.get("undo_key"),"撤销请求号",96)
    need(re.fullmatch(r"[\w-]{8,96}",original_key,re.ASCII) and
         re.fullmatch(r"[\w-]{8,96}",undo_key,re.ASCII),"请求号无效。",422,"INVALID_ARGUMENT")
    need(req.headers.get("idempotency-key",undo_key)==undo_key,"请求号不一致",409,"CONFLICT")
    with db.write() as (s,ws):
        u=command_actor(req,s)
        original=s.scalar(select(RequestLog).filter_by(actor_id=u.id,key=original_key))
        need(original and original.payload_hash,"原业务请求不存在或已关闭。",404,"NOT_FOUND")
        manifest=(original.reply or {}).get("undo")
        need(isinstance(manifest,dict) and manifest.get("action")=="ad_void" and manifest.get("ids"),
             "该业务操作没有可撤销的批次。",409,"UNDO_UNAVAILABLE")
        record=s.scalar(select(RequestLog).filter_by(actor_id=u.id,key=undo_key))
        if record:
            need(record.payload_hash,"撤销请求已关闭。",409,"KEY_CLOSED")
            return {**record.reply,"replayed":True}
        require(u,"edit_ads")
        result=operations.void(s,u,dict(ids=manifest["ids"]))
        reply=dict(result,original_key=original_key,undone=True)
        record=RequestLog(id=uid(),actor_id=u.id,key=undo_key,
                          payload_hash=config.hash_body(dict(key=undo_key,original_key=original_key)),reply=reply)
        s.add(record)
        original.reply=dict(original.reply,undone=True)
        res.headers["X-Junru-Receipt"]=undo_key
        res.headers["X-Junru-Revision"]=str(ws.revision+1)
    return reply

@app.post("/api/personal/skill-package")
def preview_skill(req: Request, files: list[UploadFile] = File(...), entry: str = Form("")):
    from . import skill_packages
    with db.Session() as s:
        user = auth.current(req, s)
        ai_access.require_flag(user, "library")
        actor = user.id
    return skill_packages.read_uploads(files, actor, entry)


@app.post("/api/personal/skill-package-batch")
def import_skill_batch(req: Request, files: list[UploadFile] = File(...), channel: str = Form("chat")):
    from . import skill_packages
    with db.Session() as s:
        user = auth.current(req, s)
        ai_access.require_flag(user, "library")
        actor = user.id
    items = skill_packages.read_all_uploads(files, actor)
    need(0 < len(items) <= 30, "单次最多批量导入 30 个技能。")
    saved = []
    with db.write() as (s, ws):
        u = auth.current(req, s)
        ai_access.require_flag(u, "library")
        for item in items:
            target = item.get("channel") or (channel if channel in ("chat", "agent1688") else "chat")
            payload = dict(
                kind="skill",
                name=item["name"],
                description=item.get("description", ""),
                content=item["content"],
                channel=target,
                auto=True,
                publish=False,
                **({"package": item["package"]} if item.get("package") else {}),
            )
            res = agent_space.save(s, u, payload)
            saved.append(dict(id=res["id"], name=item["name"], resources=len(item.get("resources", []))))
    return {"imported": saved, "count": len(saved)}


@app.post("/api/personal/skill-from-url")
def preview_skill_url(req: Request, d: dict):
    from . import skill_packages
    only(d, ("url", "entry"))
    with db.Session() as s:
        user = auth.current(req, s)
        ai_access.require_flag(user, "library")
        actor = user.id
    return skill_packages.fetch_url(d.get("url", ""), actor, d.get("entry", ""))


@app.get("/api/personal/skill-package/{identifier}")
def download_skill(req: Request, identifier: str, version: int):
    from . import skill_packages
    with db.Session() as session:
        user = auth.current(req, session)
        ai_access.require_flag(user, "library")
        item = get(session, Draft, txt(identifier, "技能编号", 48))
        need(item.kind == agent_space.KINDS["skill"] and agent_space.managed(item, user)
             and item.status != agent_space.BIN, "仅可导出自己管理的技能。", 403, "FORBIDDEN")
        check_version(item, version)
        fields = agent_space.unpack(item)
        files = skill_packages.resources(item.actor_id, (item.result or {}).get("package", ""))
    return work_api.attachment(skill_packages.export_zip(fields, files), fields["name"] + ".zip", "application/zip")


@app.post("/api/personal/probe")
async def probe_mcp(req:Request,d:dict):
    with db.Session() as s:
        u=auth.current(req,s)
        key=u.id
        connection=agent_space.probe_fields(s,u,d)
    return await remote_mcp.probe(key,connection)

@app.post("/api/personal/import-mcp")
def import_mcp(req:Request,d:dict):
    only(d,("json",))
    with db.Session() as s:
        u=auth.current(req,s)
        ai_access.require_flag(u,"external")
    return {"items":mcp_import.parse(d.get("json"))}


@app.post("/api/personal/import-mcp-batch")
async def import_mcp_batch(req: Request, d: dict):
    only(d, ("json",))
    with db.Session() as s:
        u = auth.current(req, s)
        ai_access.require_flag(u, "external")
        actor = u.id
    servers = mcp_import.parse(d.get("json"))
    imported, failed = [], []
    for item in servers:
        try:
            protocol = "sse" if item["transport"] == "sse" else "streamable_http"
            conn = dict(url=item["url"], token=item.get("token", ""), headers=item.get("headers", {}), protocol=protocol)
            probed = await remote_mcp.probe(actor, conn)
            tool_names = [t["name"] for t in probed.get("tools", [])]
            with db.write() as (s, ws):
                u = auth.current(req, s)
                ai_access.require_flag(u, "external")
                res = agent_space.save(s, u, dict(
                    kind="mcp",
                    name=item["name"],
                    url=item["url"],
                    token=item.get("token", ""),
                    headers=item.get("headers", {}),
                    protocol=protocol,
                    probe=probed["probe"],
                    enabled_tools=tool_names,
                    publish=False,
                ))
            imported.append(dict(id=res["id"], name=item["name"], tools=len(tool_names)))
        except Exception as exc:
            msg = exc.message if isinstance(exc, Rule) else str(exc) or type(exc).__name__
            failed.append(dict(name=item["name"], error=msg))
    return {"imported": imported, "failed": failed}


@app.get("/api/work/cli")
def list_work_cli(req: Request, folder: str = ""):
    from types import SimpleNamespace
    from . import workspace_cli
    with db.Session() as s:
        u = auth.current(req, s)
        ai_access.require_flag(u, "shell")
        actor = u.id
    turn = SimpleNamespace(
        actor=actor,
        directory_id=folder,
        verify=lambda session: auth.current(req, session),
    )
    return workspace_cli.run(turn, "list_cli", {})


@app.post("/api/work/cli/install")
def install_work_cli(req: Request, d: dict):
    from types import SimpleNamespace
    from . import workspace_cli
    only(d, ("ecosystem", "package", "version", "folder"))
    with db.Session() as s:
        u = auth.current(req, s)
        ai_access.require_flag(u, "shell")
        actor = u.id
    turn = SimpleNamespace(
        actor=actor,
        directory_id=d.get("folder") or "",
        verify=lambda session: auth.current(req, session),
    )
    args = dict(ecosystem=d.get("ecosystem", "python"), package=d.get("package", ""))
    if d.get("version"):
        args["version"] = d["version"]
    return workspace_cli.run(turn, "install_cli", args)


@app.get("/api/chat/revisions/{turn}")
def response_revisions(req: Request, turn: str, shop: bool=False):
    from . import response_edits
    with db.Session() as session:
        return response_edits.revisions(session,req,turn,shop)


@app.post("/api/chat/revisions/{turn}")
def revise_response(req: Request, turn: str, d: dict, shop: bool=False):
    from . import response_edits
    with db.write() as (session,_):
        return response_edits.revisions(session,req,turn,shop,d)


@app.get("/api/chat/conversations")
def conversation_index(req: Request):
    from . import thread_index
    with db.Session() as s:
        return thread_index.index(s,req)


@app.post("/api/chat/conversations/pin")
def pin_conversation(req: Request,d: dict):
    from . import thread_index
    with db.write() as (s,_):
        return thread_index.pin(s,req,d)


@app.get("/api/chat/history")
def chat_history(req:Request):
    with db.Session() as s:return chat.history(s,req)

@app.post("/api/chat/upload-image")
async def upload_image(req:Request,d:dict):
    return await chat_uploads.stage(req,d)

@app.post("/api/chat/discard-images")
def discard_images(req:Request,d:dict):
    return chat_uploads.cancel(req,d)

@app.get("/api/chat/thumbnail/{turn}/{index}")
def chat_thumbnail(req:Request,turn:str,index:int,shop:bool=False):
    with db.Session() as s:data=chat.thumbnail(s,req,turn,index,shop)
    return Response(data,media_type="image/jpeg",headers={"Cross-Origin-Resource-Policy":"same-origin"})

@app.get("/api/chat/image/{turn}/{key}")
async def chat_image(req:Request,turn:str,key:str,shop:bool=False):
    from starlette.concurrency import run_in_threadpool
    def source():
        with db.Session() as s:return chat.image_source(s,req,turn,key,shop)
    url=await run_in_threadpool(source)
    data,mime=await chat_media.load(url)
    # Do not hold a database connection while fetching the image.
    need(await run_in_threadpool(source)==url,chat_media.MISSING,404)
    return Response(data,media_type=mime,headers={"Content-Disposition":"inline","Cross-Origin-Resource-Policy":"same-origin"})

@app.post("/api/chat/step")
def chat_step(req:Request,d:dict):
    with db.Session() as s:return chat_inspection.read(s,req,d)

@app.post("/api/chat/delete")
def delete_chat(req:Request,d:dict):
    with db.write() as (s,ws):return chat.delete(s,req,d)

@app.post("/api/chat/stream")
async def chat_stream(req:Request,d:dict):
    return await chat.send(req,d)

@app.get("/api/chat/1688/skills")
def shop_skills(req:Request):
    from . import shop_agent
    with db.Session() as s:
        u,*_=chat.context(s,req,shop=True)
        return shop_agent.guides(u)

@app.get("/api/chat/1688/history")
def shop_history(req:Request):
    with db.Session() as s:return chat.history(s,req,shop=True)

@app.post("/api/chat/table")
def chat_result_table(req:Request,d:dict):
    from . import table_details
    with db.Session() as s:return table_details.read(s,req,d)

@app.post("/api/chat/1688/table")
def shop_result_table(req:Request,d:dict):
    from . import table_details
    with db.Session() as s:return table_details.read(s,req,d,shop=True)

@app.post("/api/chat/1688/step")
def shop_step(req:Request,d:dict):
    with db.Session() as s:return chat_inspection.read(s,req,d,shop=True)

@app.post("/api/chat/1688/delete")
def delete_shop_chat(req:Request,d:dict):
    with db.write() as (s,ws):return chat.delete(s,req,d,shop=True)

@app.post("/api/chat/1688/stream")
async def shop_stream(req:Request,d:dict):
    return await chat.send(req,d,shop=True)

@app.post("/api/contact")
def contact(req:Request,d:dict):
    with db.write()as(s,ws):return trading.reveal(s,auth.current(req,s),d)

@app.post("/api/agent/token")
def token(req:Request,d:dict):
    with db.write()as(s,ws):return admin.save_token(s,auth.current(req,s),d)

@app.post("/api/v1/agent/catalog")
def agent_catalog(req:Request,d:dict):
    only(d,())
    return gateway.catalog(req.headers.get("authorization",""))

@app.post("/api/v1/agent/provider-catalog")
def agent_extensions(req:Request,d:dict):
    only(d,())
    return gateway.provider_index(req.headers.get("authorization",""))

@app.post("/api/v1/agent/{tool}")
def agent(req:Request,tool:str,d:dict):
    return gateway.run(req.headers.get("authorization",""),tool,d,req.headers.get('x-request-id',''))

@app.post("/api/assistant/read-file")
def read_file(req:Request,file:UploadFile=File(...)):
    with db.Session() as s:
        u=auth.current(req,s);require(u,'draft')
        ai_access.require_flag(u,"entry",admin.effective(s,u)[0])
    return {"text":extract.from_file(file.filename or '',file.file.read(5*1024*1024+1))}

@app.post("/api/assistant/parse")
def parse(req:Request,d:dict):
    with db.Session() as s:u=auth.current(req,s)
    return assistant.parse(u.id,u.auth_version,d)

@app.post("/api/slips/stores")
def store_candidates(req:Request,d:dict):
    with db.Session()as s:
        return shops.candidates(s,auth.current(req,s),d)

@app.get("/api/drafts/{draft_id}")
def draft(req:Request,draft_id:str):
    with db.Session() as s:
        u=auth.current(req,s)
        return assistant.open_draft(assistant.read_draft(s,u,draft_id),session=s,user=u)

@app.post("/api/admin/models")
def available_models(req:Request,d:dict):
    with db.Session()as s:base,key=assistant.available_models(s,auth.current(req,s),d)
    return assistant.list_models(base,key)

@app.post("/api/admin/test")
def test_connection(req:Request,d:dict):
    with db.Session() as s:p,model=assistant.test_provider(s,auth.current(req,s),d)
    start=time.perf_counter()
    assistant.invoke(p,model,[{"role":"user","content":"请仅回复 OK"}])
    took=round((time.perf_counter()-start)*1000)
    with db.write()as(s,ws):
        user=auth.current(req,s)
        current,model=assistant.test_provider(s,user,d)
        current.verified_at=now();current.version+=1
        trace(s,user,"测试模型连接",p.id,model)
    return dict(message=f"{model} 已连通 · {took} ms")

from . import work_api,commerce_api,workspace_files,task_journal,personal_memory
app.include_router(work_api.router)
app.include_router(workspace_files.router)
app.include_router(task_journal.router)
app.include_router(workflows.router)
app.include_router(projects.router)
app.include_router(personal_memory.router)
app.include_router(commerce_api.router)

if PUBLIC.is_dir():app.mount("/",StaticFiles(directory=PUBLIC,html=True),name="web")

def serve():
    from .runtime import apply_local_profile
    apply_local_profile(config.HOME)
    import uvicorn
    server=uvicorn.Server(uvicorn.Config(app,host="127.0.0.1",port=config.WEB_PORT,
        log_level="warning",proxy_headers=False,access_log=False,timeout_graceful_shutdown=100))
    app.state.server=server
    public_edge.run(server)

if __name__=="__main__":serve()
