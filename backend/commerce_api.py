"""Session-bound administrative API. No raw provider sessions, secrets or paths in HTTP."""
from contextlib import contextmanager
from urllib.parse import urlsplit
from fastapi import APIRouter,Request
from fastapi.responses import HTMLResponse
from . import auth,config,public_edge,commerce as c,merchant_tools as provider,db,ai_access,inquiry_images
from .core import Rule,need,only,choice,trace,txt

router=APIRouter(prefix="/api/commerce")
def owner(req,u):
    return config.sign("auth-window",u.id+":"+(auth.cookie_val(req) or ""))

def current(req,s):
    u=auth.current(req,s)
    c.require_manager(u)
    return u

def record(req,subject,note=""):
    with db.Session.begin() as s:
        u=current(req,s)
        trace(s,u,subject,"外部连接",note)

def screen(u,panel):
    panel["can_review"]=u.role=="owner" and ai_access.permitted(u,"request_accio_action")
    panel["requests"]=provider.queue_items() if panel["can_review"] else []
    return panel

@router.get("/state")
def state(req:Request):
    with db.Session() as s:current(req,s)
    panel=c.public_status()
    with db.Session() as s:return screen(current(req,s),panel)

@router.post("/sync")
def sync(req:Request,d:dict):
    only(d,())
    with db.Session() as s:current(req,s)
    c.sync(auto=False)
    record(req,"核对商家授权")
    return state(req)

@router.post("/start")
def start(req:Request,d:dict):
    only(d,("kind",))
    with db.Session() as s:actor=owner(req,current(req,s))
    kind=choice(d.get("kind"),("login","store"),"连接方式")
    # Only the account login uses the desktop client’s registered localhost callback.
    need(kind=="store" or not public_edge.public(req),"请在管理电脑上打开「打开云端店铺授权.cmd」完成平台登录。",409,"PRIVATE_CALLBACK")
    result=c.rpc("start",kind=kind,owner=actor)
    dest=urlsplit(result["url"])
    origin=("www.accio.com","/login") if kind=="login" else ("member.1688.com","/auth/oauth2/authorize")
    need(dest.scheme=="https" and (dest.netloc,dest.path)==origin,"授权页面地址不正确。",403)
    record(req,"发起平台登录" if kind=="login" else "发起 1688 新增授权")
    return {k:result[k] for k in ("kind","flow","url")}

@router.post("/poll")
def poll(req:Request,d:dict):
    only(d,("flow","cancel"))
    with db.Session() as s:actor=owner(req,current(req,s))
    flow=txt(d.get("flow"),"本次授权",64)
    need(flow.isascii() and flow.isalnum(),"授权编号无效。")
    result=c.rpc("cancel" if d.get("cancel") is True else "poll",owner=actor,flow=flow)
    if result["status"]=="done":
        record(req,"完成平台登录" if result["kind"]=="login" else "完成 1688 授权")
        try:c.sync(auto=True)
        except Rule:return dict(status="done",message="登录已完成，请点击「同步授权」重新核对店铺。")
    return dict(status=result["status"])

@router.post("/exclude")
def exclude(req:Request,d:dict):
    only(d,("ref","version"))
    with db.Session() as s:
        current(req,s)
        c.exclude_nonmerchant(d.get("ref"),d.get("version"))
    record(req,"移除未关联的非商家账号")
    return state(req)

@router.post("/manage")
def manage(req:Request,d:dict):
    only(d,("store","decision","ref","version","shared"))
    def manager(s):
        u=current(req,s)
        if d.get("decision")=="share" and d.get("shared") is True:
            need(u.role=="owner" and ai_access.permitted(u,"shop_1688_products"),"请超级管理员开放数据查询。",403,"FORBIDDEN")
        return u.id
    with db.Session() as s:actor=manager(s)
    @contextmanager
    def check_before_save():
        with db.write() as (s,_):
            need(actor==manager(s),"管理账号已变化，请重新操作。",403)
            yield
    need(all(isinstance(d.get(k,""),str) for k in ("store","ref","version","decision")),"请核对店铺和操作。")
    name=c.manage(d.get("store"),d.get("version"),d.get("decision"),d.get("ref",""),d.get("shared",False),
                  write_guard=check_before_save)
    record(req,{"share":"更新店铺查询范围","release":"解除平台关联","bind":"关联平台商家","add":"新增实查店铺"}[d["decision"]],name)
    return state(req)

@router.post("/catalog")
def catalog(req:Request,d:dict):
    only(d,("query","offset","limit","mode","refresh","name"))
    with db.Session() as s:current(req,s)
    if d.get("name"):value=provider.describe(d["name"])
    else:value=provider.browse(d.get("query",""),d.get("offset",0),d.get("limit",15),d.get("mode",""),d.get("refresh") is True)
    with db.Session() as s:current(req,s)
    return value

@router.post("/review")
def approve(req:Request,d:dict):
    only(d,("id","approve"))
    result=provider.decide(req,d.get("id"),d.get("approve"))
    record(req,"核对平台操作",result["name"]+" · "+result["state"])
    return result

def allow_preview(req,s):
    u=auth.current(req,s)
    ai_access.require_flag(u,"shop")
    return u

def scope_for(u,store):
    b=c.authorized(store,private=u.role=="owner")
    need(b and not b.get("stale"),"此店铺尚未授权。",403,"FORBIDDEN")
    return [u.id,u.auth_version,u.role,b["ref"],b["updated"]]

# Each page and its download refer to the very same result. Only the current
# authenticated session and the same active shop bindings can use the handle.
from collections import OrderedDict
from threading import RLock
import time
from agent import merchant
from . import store_analytics as analytics

SNAPSHOTS=OrderedDict()
SNAPSHOT_LOCK=RLock()
MAX_BYTES=32*1024*1024

def originals_allowed(u,stores,action):
    if action!="inquiry_details" or not ai_access.permitted(u,"shop_1688_inquiry_details"):return False
    from sqlalchemy.orm import object_session
    from . import admin
    model,_=admin.effective(object_session(u),u)
    return "shop_chat" in ai_access.flags(u,model) and all(c.authorized(n,private=False) for n in stores)

def snapshot_scope(req,u,stores,action):
    need(ai_access.permitted(u,"shop_1688_"+action),"当前项目不可见。",403,"FORBIDDEN")
    original=originals_allowed(u,stores,action)
    return config.hash_body([owner(req,u),[scope_for(u,n) for n in stores],action,original]),original

def save_snapshot(stamp,stores,report,previews=None):
    from .models import uid
    key=uid()
    # Keep transcripts separate from the tabular report and its Excel export.
    blob=config.serialize([report,previews or {}]).encode("utf8")
    need(len(blob)<=12*1024*1024,"结果过大，请缩短日期范围。")
    with SNAPSHOT_LOCK:
        cutoff=time.monotonic()
        for old in list(SNAPSHOTS):
            if SNAPSHOTS[old][0]<cutoff:SNAPSHOTS.pop(old)
        while SNAPSHOTS and (len(SNAPSHOTS)>=160 or sum(len(i[-1]) for i in SNAPSHOTS.values())+len(blob)>MAX_BYTES):
            SNAPSHOTS.popitem(last=False)
        SNAPSHOTS[key]=(cutoff+900,stamp,stores,report["action"],blob)
    return key

def recall(req,u,key,*,buyer=None):
    import json
    need(type(key) is str and len(key)<=64,"查询编号无效。")
    with SNAPSHOT_LOCK:
        entry=SNAPSHOTS.get(key)
        if entry and entry[0]<=time.monotonic():
            SNAPSHOTS.pop(key)
            entry=None
    need(entry is not None,"查询结果已过期，请重新查询。",409,"CONFLICT")
    _,stamp,stores,action,blob=entry
    need(stamp==snapshot_scope(req,u,stores,action)[0],"登录或授权已变化，请重新查询。",403,"FORBIDDEN")
    report,previews=json.loads(blob)
    if buyer is not None:
        need(action=="inquiry_details" and isinstance(buyer,str) and buyer in previews,"此买家没有可查看的对话。",404,"NOT_FOUND")
        return previews[buyer]
    return report

@router.post("/analytics/conversation")
def inquiry_preview(req:Request,d:dict):
    only(d,("snapshot","buyer"))
    with db.Session() as s:
        u=allow_preview(req,s)
        result=recall(req,u,d.get("snapshot"),buyer=txt(d.get("buyer"),"买家",200))
        if result.get("original"):
            for i,msg in enumerate(result["messages"]):
                if inquiry_images.is_image(msg["text"]):msg["image_index"]=i
        return result

@router.post("/analytics/conversation/image")
def inquiry_image(req:Request,d:dict):
    only(d,("snapshot","buyer","index"))
    buyer=txt(d.get("buyer"),"买家",200)
    index=d.get("index")
    def selected():
        with db.Session() as s:
            entry=recall(req,allow_preview(req,s),d.get("snapshot"),buyer=buyer)
            need(entry.get("original"),"当前账号不能查看图片原文。",403,"FORBIDDEN")
            need(type(index) is int and 0<=index<len(entry["messages"]),"消息序号无效。")
            return entry["messages"][index]["text"]
    text=selected()
    data=inquiry_images.load(text)
    need(selected()==text,"消息已变化，请重新查询。",409,"CONFLICT")
    return data

@router.post("/analytics")
def analytics_page(req:Request,d:dict):
    only(d,("action","args","snapshot","limit","offset"))
    paging={"offset":d.get("offset",0),"limit":d.get("limit",25)}
    need(type(paging["offset"]) is int and 0<=paging["offset"]<=20000 and type(paging["limit"]) is int and 1<=paging["limit"]<=50,"分页范围有误。")
    with db.Session() as s:
        u=allow_preview(req,s)
        if "snapshot" in d:
            need("action" not in d and "args" not in d,"请重新查询。")
            data=recall(req,u,d["snapshot"])
            return analytics.slice_result(data,paging)|{"snapshot":d["snapshot"]}
        key=choice(d.get("action"),merchant.SPECS,"查询项目")
        args=d.get("args",{})
        need(isinstance(args,dict) and key not in merchant.DIRECT and not {"offset","limit"}.intersection(args),"请核对查询条件。")
        try:analytics.check("shop_1688_"+key,args)
        except ValueError:raise Rule("请核对店铺和查询条件。") from None
        private=u.role=="owner"
        stores=analytics.compare_shops(args,private) if key in merchant.COMPARE else [analytics.store_name(args["store"],private)]
        if key in merchant.COMPARE:args={**args,"stores":stores}
        stamp,original=snapshot_scope(req,u,stores,key)
    previews={}
    result=analytics.run(key,args,private=private,full=True,**({"previews":previews,"original":original} if key=="inquiry_details" else {}))
    with db.Session.begin() as s:
        u=allow_preview(req,s)
        need(stamp==snapshot_scope(req,u,stores,key)[0],"授权已更新，请重新查询。",403,"FORBIDDEN")
        trace(s,u,"查询店铺数据",key,f"{len(stores)} 家店铺")
        token=save_snapshot(stamp,stores,result,previews)
    return analytics.slice_result(result,paging)|{"snapshot":token}

@router.post("/analytics/export")
def analytics_file(req:Request,d:dict):
    from .grids import Table
    from . import excel
    from .work_api import attachment
    only(d,("snapshot",))
    with db.Session() as s:
        u=allow_preview(req,s)
        ai_access.require_flag(u,"files")
        result=recall(req,u,d.get("snapshot"))
    cols=result["columns"]
    values=result["rows"]
    title=result["title"]
    scope=result["store"]
    if "店铺" not in cols:
        cols=["店铺",*cols]
        values=[[scope,*r] for r in values]
        result["formats"].insert(0,"s")
    detail=Table("accio_analysis",title,cols,values,result["formats"],[""]*len(cols))
    notes=[["来源","1688 店铺实查"],["店铺",scope],["查询时间",result["at"]],["统计期间",result["window"]],
           ["总行数",result["total"]],["统计说明",result["note"]]]
    notes.extend([[row["label"]+{"¥":"（元）","%":"（比例）"}.get(row["format"],""),row["value"]] for row in result["summary"]])
    intro=excel.custom(["项目","内容"],notes,"取数说明")
    chart=None
    if result["action"] in ("ad_trend","traffic_trend","ad_compare") and len(values)>1:
        axis="店铺" if result["action"]=="ad_compare" else "日期"
        y="访客UV" if result["action"]=="traffic_trend" else "消耗"
        if all(isinstance(r[cols.index(y)],(float,int)) for r in values):
            chart=excel.chart_data(detail,"bar",axis,y,title+" · "+y)
    blob=excel.workbook([detail,intro],result["window"],False,chart=chart)
    with db.Session.begin() as s:
        u=allow_preview(req,s)
        ai_access.require_flag(u,"files")
        recall(req,u,d["snapshot"])
        trace(s,u,"导出店铺数据",result["action"],title)
    return attachment(blob,title+".xlsx",excel.MIME)

@router.post("/preview")
def preview(req:Request,d:dict):
    import time
    only(d,("store","action","date"))
    with db.Session() as s:
        u=allow_preview(req,s)
        need(isinstance(d.get("action"),str) and isinstance(d.get("store"),str),"请指定店铺和查询项目。")
        name=choice(d["action"],provider.DIRECT,"店铺项目")
        stamp=scope_for(u,d["store"])
        private=u.role=="owner"
    args={"query_date":d.get("date")} if name!="products" else {}
    result=provider.read(provider.DIRECT[name],d["store"],args,private=private)
    with db.Session() as s:
        u=allow_preview(req,s)
        need(stamp==scope_for(u,d["store"]),"授权已更新，请重新查询。",403,"FORBIDDEN")
        result.update(action=name,date=args.get("query_date",""),expires=int(time.time()+900))
        return result|dict(proof=config.hash_body([stamp,result]))

@router.post("/export")
def export(req:Request,d:dict):
    import time,hmac,json
    from . import excel
    from .work_api import attachment
    from agent import merchant
    only(d,("proof","action","store","at","name","date","report_json","expires"))
    with db.Session() as s:
        u=allow_preview(req,s)
        ai_access.require_flag(u,"files")
        proof=d.pop("proof","")
        need(isinstance(d.get("store"),str) and type(proof) is str and proof.isascii() and
             hmac.compare_digest(proof,config.hash_body([scope_for(u,d["store"]),d])) and time.time()<d["expires"],
             "数据已变化或已过期，请重新查询。",409,"CONFLICT")
    rows=[]
    def flatten(obj,parts):
        if isinstance(obj,dict):
            for k,v in obj.items():flatten(v,[*parts,k])
        else:rows.append([d["store"]," / ".join(parts),obj,d["date"] or "平台口径",d["at"]])
    flatten(json.loads(d["report_json"]),[])
    title=d["store"]+" · "+merchant.SPECS[d["action"]].title
    sheet=excel.custom(["店铺","指标","平台返回值","统计日期","查询时间"],rows,title)
    return attachment(excel.workbook([sheet],d["date"] or "商品概况",False),title+".xlsx",excel.MIME)

def callback(req):
    # Public only on the private loopback host for the OAuth redirect. The CLI
    # verifies the one-time state. Activation still requires the original admin session.
    ok=False
    if c.CLOUD and req.method=="GET" and req.headers.get("host")=="localhost:"+str(config.WEB_PORT):
        try:
            raw=req.scope.get("query_string",b"").decode("ascii")
            if len(raw)<=8192:ok=c.rpc("callback",query=raw).get("accepted") is True
        except (Rule,UnicodeError):pass
    title="已收到授权回调" if ok else "此授权链接已失效"
    note="请返回君如协同查看连接结果。可以关闭此标签页。" if ok else "请在君如协同重新发起授权。"
    return HTMLResponse('<!doctype html><html lang="zh"><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>君如协同</title>'
        '<body style="margin:12vh auto;padding:24px;max-width:32rem;font:16px system-ui;color:#153746"><h2>'+title+'</h2><p>'+note+'</p></body></html>',
        status_code=200 if ok else 400,headers={"Cache-Control":"no-store","Referrer-Policy":"no-referrer","X-Frame-Options":"DENY",
        "Content-Security-Policy":"default-src 'none';style-src 'unsafe-inline';frame-ancestors 'none';base-uri 'none'"})
