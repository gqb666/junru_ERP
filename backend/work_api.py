"""Authenticated exports, files and approved cloud actions for the browser."""
from urllib.parse import quote
from threading import Lock
from fastapi import BackgroundTasks, APIRouter, Request, Response, UploadFile, File, Form
from . import workspace_files,auth,db,artifacts,config,excel,cloud,grids,worktools,ai_access,admin,permissions,skills,agent_space
from .core import need,only,period,trace,require,txt,Rule,day
from .models import Workspace,User
from agent.toolkit import check
from agent import merchant
from agent.extended_schemas import TABS,SHOP,NATIVE
from . import skill_hub

router=APIRouter(prefix="/api/work")

def attachment(blob,name,mime):
    return Response(blob,media_type=mime,headers={"Content-Disposition":"attachment; filename*=UTF-8''"+quote(name,safe="")})

def runtime(u):
    flags=ai_access.flags(u)
    return dict(cloud=cloud.mode() if {"compute","shop","playbooks"}&flags else "offline",
        store_actions=[merchant.options(k) for k in merchant.SPECS if ai_access.permitted(u,"shop_1688_"+k)] if "shop" in flags else [],
        stores=cloud.visible_stores(u) if "shop" in flags else [],
        datasets=[dict(id=k,title=grids.TITLES[k]) for k in TABS if grids.can_table(u,k)] if "files" in flags else [])

@router.post("/export")
def export(req:Request,d:dict):
    with db.Session() as s:
        u=auth.current(req,s)
        tables=grids.export_tables(s,u,req,d)
        trial=permissions.workspace(u).options.get("trial",True)
        stamp=artifacts.scope(u)
    blob=excel.workbook(tables,d["month"],trial)
    with db.Session.begin() as s:
        u=auth.current(req,s)
        need(stamp==artifacts.scope(u),"权限已变更，请重试",403)
        trace(s,u,"导出 Excel",d["module"],d["month"]+" · "+str(len(tables))+" 个工作表")
    title={"sales":"销售台账","deals":"成交表","plans":"目标与预算","online":"线上数据分析"}.get(d["module"],tables[0].title)
    return attachment(blob,title+"_"+d["month"]+".xlsx",excel.MIME)

@router.get("/files")
def listing(req:Request):
    with db.Session() as s:return dict(items=artifacts.listing(auth.current(req,s)))

_sync_lock = Lock()
_sync = {"phase":"idle", "done":0, "total":0}


def skill_settings(user, store):
    from . import shop_agent
    from .core import rights
    manage = "admin" in rights(user) or user.role == "owner"
    stores = shop_agent.shops() if manage and "shop" in ai_access.flags(user) else []
    need(not store or store in stores, "没有该店铺的配置权限。",403,"FORBIDDEN")
    return manage, stores


@router.get("/skill-hub")
@router.get("/skill-center")
def skill_center(req:Request, store:str=""):
    with db.Session() as s:
        user = auth.current(req,s)
        ai_access.require_flag(user,"library")
        flags = ai_access.flags(user)
        manage, stores = skill_settings(user,store)
        rows = []
        from . import office_tools
        if "playbooks" in flags or manage or office_tools.RIGHTS <= flags:
            catalog = skill_hub.scan(configured_keys=skill_hub.configured_keys(s,user,store),
                                     disabled=skill_hub.disabled_for(user))
            for item in catalog:
                if not item["installed"]:
                    continue
                public = {k:v for k,v in item.items() if k not in {"path","credentials"}}
                native = office_tools.SKILLS.get(item["id"])
                if not native and "playbooks" not in flags and not manage:
                    continue
                if native:
                    public["office"] = native
                    if not office_tools.RIGHTS <= flags:
                        public.update(status="disabled", restricted=True)
                public["executable"] = bool(native or skill_hub.scripts(item))
                public["managed"] = True
                if item["credentials"] and "shop" not in flags:
                    public["status"] = "disabled"
                    public["restricted"] = True
                rows.append(public)
        for item in skills.visible(user, flags, skills.catalog(s)):
            rows.append(dict(id=item["id"],name=item["name"],description=item.get("description","")[:300],
                             source="custom" if not item.get("builtin") else "builtin",
                             status="ready" if item.get("usable") else "disabled",missing=[],
                             access="readonly",builtin=bool(item.get("builtin")),
                             channel=item.get("channel","chat")))
        if "playbooks" in flags:
            from . import playbooks
            seen = {item["id"] for item in rows}
            for item in playbooks.list_for(s, user, limit=500, include_native=False)["items"]:
                if item.get("category") != "1688" or item["id"] in seen:
                    continue
                seen.add(item["id"])
                rows.append(dict(id=item["id"],name=item["title"],description=item.get("summary","")[:300],
                                 source="builtin",status="ready",missing=[],access="readonly",
                                 builtin=True,playbook=True,executable=False,managed=False,
                                 channel="agent1688",mode=item.get("mode","guide"),
                                 tools=list(item.get("tools",[]))))
        return dict(items=rows,credentials=skill_hub.credentials(s,user,store) if manage else {},
                    stores=stores, can_configure=manage, can_sync=can_sync(user), sync=dict(_sync))


@router.post("/skill-hub-state")
def enable_hub_skill(req:Request,d:dict):
    only(d,("id","enabled"))
    with db.write() as (session, workspace):
        user = auth.current(req,session)
        need(can_sync(user),"没有更新技能目录的权限。",403,"FORBIDDEN")
        sid = txt(d.get("id"),"技能编号",96)
        skill_hub.get(sid)
        need(type(d.get("enabled")) is bool,"请选择启用状态。")
        disabled = skill_hub.disabled_for(user)
        if d["enabled"]:
            disabled.discard(sid)
        else:
            disabled.add(sid)
        workspace.options = {**workspace.options,"disabled_hub_skills":sorted(disabled)}
        trace(session,user,"启用目录技能" if d["enabled"] else "停用目录技能",sid)
        return {"enabled":d["enabled"]}


@router.post("/skill-hub-sync")
def skill_hub_sync(req:Request,background:BackgroundTasks):
    with db.Session() as s:
        user=auth.current(req,s)
        need(can_sync(user),"没有更新技能目录的权限。",403,"FORBIDDEN")
        actor=user.id
    need(_sync_lock.acquire(blocking=False),"技能同步正在进行。",409)
    _sync.update(phase="fetching",done=0,total=0)
    def verify():
        with db.Session() as s:
            current=auth.current(req,s)
            need(current.id==actor and can_sync(current),"权限已变化。",403,"FORBIDDEN")
    def refresh():
        try:
            from scripts.sync_skills import sync
            result=sync(runtime=skill_hub.runtime_path(), verify=verify,
                        progress=lambda n,total:_sync.update(done=n,total=total))
            with db.Session.begin() as s:
                trace(s,s.get(User,actor),"同步 next-1688 技能","技能中心",f"{result['synced']} 项官方技能")
            _sync.update(phase="done")
        except Exception:
            _sync.update(phase="failed")
        finally:
            _sync_lock.release()
    background.add_task(refresh)
    return dict(_sync)


@router.post("/skill-credentials")
def skill_credentials(req:Request,d:dict):
    only(d,("store",*skill_hub.CREDENTIALS))
    with db.write() as (s,ws):
        u=auth.current(req,s)
        ai_access.require_flag(u,"library")
        store=txt(d.get("store"),"店铺",64,False)
        skill_settings(u,store)
        result=skill_hub.save_credentials(s,u,d,store)
        trace(s,u,"更新技能凭据",store or "工作区")
        return result


@router.post("/upload")
def upload(req:Request,file:UploadFile=File(...),folder:str=Form("")):
    need(not folder and "folder" not in req.query_params,"工作目录仅保存任务成果，附件请随对话提交。",403,"FORBIDDEN")
    with db.Session() as s:
        u=auth.current(req,s);ai_access.require_flag(u,"files")
        stamp=artifacts.scope(u)
    name=artifacts.filename(file.filename)
    blob=file.file.read(artifacts.LIMIT+1)
    need(0<len(blob)<=artifacts.LIMIT,"仅支持不超过 5 MB 的非空文件")
    artifacts.plain(name,blob)
    with db.Session.begin() as s:
        u=auth.current(req,s);ai_access.require_flag(u,"files")
        need(stamp==artifacts.scope(u),"文件权限已变更，请重试",403)
        item=artifacts.save(u,name,blob,"input")
        trace(s,u,"提交临时附件",item["id"],item["kind"])
    return artifacts.public(item)

@router.get("/files/{key}")
def download(req:Request,key:str):
    with db.Session.begin() as s:
        u=auth.current(req,s)
        meta,data=artifacts.read(u,key)
        trace(s,u,"下载个人文件",key,meta["kind"])
        from .office_files import MIME
        return attachment(data,meta["name"],{**MIME,"xlsx":excel.MIME,"png":"image/png","zip":"application/zip"}.get(meta["kind"],"application/octet-stream"))

@router.get("/files/{key}/image")
def view_output_image(req:Request,key:str):
    with db.Session() as s:
        u=auth.current(req,s)
        meta,data=artifacts.read(u,key)
        # Shell-generated images are stored as project artifacts.  They still
        # pass artifacts.read(), which enforces the developer permission and
        # signed scope, so allow the same authenticated preview path used by
        # program-generated images instead of making the card look deleted.
        need(meta.get("source") in ("program", "project") and meta.get("kind")=="png","图片不可用。",404)
        return Response(data,media_type="image/png")


@router.get("/files/{key}/chart")
def chart_preview(req: Request, key: str, point: int | None = None):
    """Load just the chart metadata initially, and only one source row on demand."""
    with db.Session() as session:
        user = auth.current(req, session)
        meta = artifacts.read(user, key, meta_only=True)
        chart = meta.get("chart") if meta["source"] == "chart" and meta["kind"] == "xlsx" else None
        if point is None:
            return {"chart": chart}
        need(chart, "找不到对应图表。", 404)
        _, raw = artifacts.read(user, key)
        return excel.chart_row(raw, chart, point)


@router.get("/files/{key}/preview")
def preview(req:Request,key:str,offset:int=0):
    with db.Session() as s:
        u=auth.current(req,s)
        meta=artifacts.read(u,key,True)
        need(0<=offset<=artifacts.LIMIT,"读取位置不正确")
        return dict(chart=meta.get("chart"),**artifacts.as_text(u,key,offset))

@router.post("/remove")
def remove(req:Request,d:dict):
    only(d,("id",))
    with db.Session.begin() as s:
        u=auth.current(req,s)
        artifacts.remove(u,d.get("id"))
        trace(s,u,"删除个人文件",d["id"])
    return {"message":"文件已删除"}

@router.post("/columns")
def columns(req:Request,d:dict):
    only(d,("dataset","month","store"))
    with db.Session() as s:
        u=auth.current(req,s)
        ai_access.require_flag(u,"files")
        table=worktools.dataset(s,u,d.get("dataset"),period(d.get("month")),d)
        return dict(columns=table.columns,formats=table.formats,total=len(table.rows))

@router.post("/tool")
def work(req:Request,d:dict):
    only(d,("tool","args","folder"))
    tool=d.get("tool");args=d.get("args")
    need(tool in ("write_file","draw_chart","create_workbook","run_python",
                  *SHOP,*NATIVE),"不支持的操作")
    try:check(tool,args)
    except ValueError:raise Rule("请检查输入项和表头格式") from None
    with db.external_reader() as s:
        u=auth.current(req,s)
        need(ai_access.permitted(u,tool),"没有此工具权限",403)
        if tool in ("write_file","create_workbook","draw_chart","run_python"):
            need(u.role=="owner","请通过智能体执行任务。",403,"FORBIDDEN")
        stamp=artifacts.scope(u)
        with workspace_files.selected(workspace_files.current(u,d.get("folder",""))):
            result=worktools.run(s,u,tool,args)
    with db.Session.begin() as s:
        u=auth.current(req,s)
        need(artifacts.scope(u)==stamp and ai_access.permitted(u,tool),"权限已变更",403)
        trace(s,u,"使用工作工具",tool,result.get("kind",""))
    return result

def can_sync(u):
    from .core import rights
    return u.role in ("owner","admin") and "admin" in rights(u) and {"library","skill_create","playbooks"}<=ai_access.flags(u)


@router.get("/agent-policy")
def get_agent_policy(req:Request):
    from . import agent_policy
    from .core import rights, ROLES
    with db.Session() as s:
        user=auth.current(req,s)
        need(user.role in ("owner","admin") and "admin" in rights(user),"没有智能体策略管理权限。",403,"FORBIDDEN")
        return {"full_access":agent_policy.full_access(user),"roles":list(ROLES)}


@router.post("/agent-policy")
def save_agent_policy(req:Request,d:dict):
    from . import agent_policy
    from .core import rights, ROLES
    only(d,("full_access","roles"))
    need(type(d.get("full_access")) is bool,"full_access 必须是布尔值。",422,"TASK_INPUT")
    roles=d.get("roles",list(ROLES))
    need(isinstance(roles,list) and all(isinstance(role,str) and role in ROLES for role in roles)
         and len(roles)==len(set(roles)),"roles 必须是有效的角色列表。",422,"TASK_INPUT")
    with db.write() as (s,workspace):
        user=auth.current(req,s)
        need(user.role in ("owner","admin") and "admin" in rights(user),"没有智能体策略管理权限。",403,"FORBIDDEN")
        workspace.options={**workspace.options,"agent_policy":{"full_access":d["full_access"],"roles":list(roles)}}
        trace(s,user,"更新智能体策略","full_access","开启" if d["full_access"] else "关闭")
        return {"full_access":agent_policy.full_access(user),"roles":list(roles)}

@router.get("/playbooks")
def playbook_list(req:Request):
    from . import playbooks
    with db.Session() as s:
        u=auth.current(req,s)
        result=playbooks.list_for(s,u,limit=5000,include_native=False)
        return result|playbooks.inventory()|dict(can_sync=can_sync(u))

@router.get("/skill-sync")
def check_sync(req:Request):
    from . import accio_library
    with db.Session() as s:need(can_sync(auth.current(req,s)),"没有更新技能目录的权限。",403)
    return accio_library.status()

@router.post("/skill-sync")
def sync_library(req:Request,d:dict,background:BackgroundTasks):
    from . import accio_library
    only(d,())
    with db.Session() as s:
        u=auth.current(req,s)
        need(can_sync(u),"请由有技能新增权限的管理员更新目录。",403)
        actor=u.id
    def verify():
        with db.Session() as s:
            user=auth.current(req,s)
            need(user.id==actor and can_sync(user),"权限已变更，未更新技能目录。",403)
    def refresh():
        try:
            result=accio_library.sync(verify)
            with db.Session.begin() as s:trace(s,s.get(User,actor),"更新扩展技能","官方目录",f"{result['total']} 项，更新 {result['changed']} 项")
        except Rule:pass
    need(not accio_library.LOCK.locked(),"技能目录正在更新。",409)
    background.add_task(refresh)
    return {"phase":"fetching"}

@router.get("/playbooks/{name}")
def playbook_view(req:Request,name:str):
    from . import playbooks
    with db.Session() as s:
        row=playbooks.one(s,auth.current(req,s),name,False)
        record=playbooks.index()[name]
        return row|dict(guide=playbooks.prompt(row),manual=record.get("manual",row["guide"]),shortened=record.get("shortened",False),
                        method_details=playbooks.method_details(row.get("provider_tools",[])))

@router.post("/ad-preview")
def ad_preview(req:Request,month:str,store:str,sheet:str="",file:UploadFile=File(...)):
    from . import ad_import
    with db.Session() as s:
        u=auth.current(req,s);require(u,"edit_ads")
        need(artifacts.filename(file.filename).lower().endswith(".xlsx"),"请选择 XLSX 工作簿")
        return ad_import.inspect(s,u,file.file.read(5242881),month,store,sheet)
