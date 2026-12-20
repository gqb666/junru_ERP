"""Authenticated exports, files and approved cloud actions for the browser."""
from urllib.parse import quote
from fastapi import APIRouter, Request, Response, UploadFile, File
from . import auth,db,artifacts,config,excel,cloud,grids,worktools,ai_access,admin,permissions
from .core import need,only,period,trace,require,txt,Rule,day
from .models import Workspace
from agent.toolkit import check
from agent.extended_schemas import TABS

router=APIRouter(prefix="/api/work")

def attachment(blob,name,mime):
    return Response(blob,media_type=mime,headers={"Content-Disposition":"attachment; filename*=UTF-8''"+quote(name,safe="")})

def runtime(u):
    flags=ai_access.flags(u)
    return dict(cloud=cloud.mode() if {"compute","shop"}&flags else "offline",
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

@router.post("/upload")
def upload(req:Request,file:UploadFile=File(...)):
    with db.Session.begin() as s:
        u=auth.current(req,s);ai_access.require_flag(u,"files")
        name=artifacts.filename(file.filename)
        blob=file.file.read(artifacts.LIMIT+1)
        need(0<len(blob)<=artifacts.LIMIT,"仅支持不超过 5 MB 的非空文件")
        artifacts.plain(name,blob)
        item=artifacts.save(u,name,blob,"uploaded")
        trace(s,u,"上传个人文件",item["id"],item["kind"])
    return artifacts.public(item)

@router.get("/files/{key}")
def download(req:Request,key:str):
    with db.Session.begin() as s:
        u=auth.current(req,s)
        meta,data=artifacts.read(u,key)
        trace(s,u,"下载个人文件",key,meta["kind"])
        return attachment(data,meta["name"],excel.MIME if meta["kind"]=="xlsx" else "application/octet-stream")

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
    only(d,("tool","args"))
    tool=d.get("tool");args=d.get("args")
    need(tool in ("write_file","draw_chart","create_workbook","run_python","shop_1688_metrics",
                  "shop_1688_rank","shop_1688_traffic","shop_1688_customers"),"不支持的操作")
    try:check(tool,args)
    except ValueError:raise Rule("请检查输入项和表头格式") from None
    with db.Session.begin() as s:
        u=auth.current(req,s)
        need(ai_access.permitted(u,tool),"没有此工具权限",403)
        stamp=artifacts.scope(u)
        result=worktools.run(s,u,tool,args)
    with db.Session.begin() as s:
        u=auth.current(req,s)
        need(artifacts.scope(u)==stamp and ai_access.permitted(u,tool),"权限已变更",403)
        trace(s,u,"使用工作工具",tool,result.get("kind",""))
    return result

@router.post("/bind")
def bind(req:Request,d:dict):
    with db.write() as (s,ws):return cloud.authorize(s,auth.current(req,s),d)