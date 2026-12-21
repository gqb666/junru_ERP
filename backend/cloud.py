"""Company-hosted computation and approved read-only 1688 capabilities.

The desktop client delegates only to the preconfigured server through Netcatty.
No model field can select a host, an executable, a path, or a shell argument.
"""
import asyncio
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
import tempfile
import threading
import time
from . import config,permissions,ai_access
from .core import need,Rule,trace,require,txt,only,choice
from .models import uid,now
from .deals import STORES
from .store_sources import PROGRAMS
from agent import merchant
from .core import datestr

LOCK=threading.BoundedSemaphore(2)
SHOP_NAMES=tuple(k for k in STORES["1688"] if k not in PROGRAMS)
PROFILE="netcatty.protected"

def mode():
    if os.environ.get("JUNRU_CLOUD_SITE")=="1" and sys.platform=="linux":return "server"
    if sys.platform=="win32" and (config.HOME/PROFILE).is_file():return "netcatty"
    return "offline"

def unavailable():
    return Rule("云端执行器暂不可用，请检查公司主机或 Netcatty 连接",503,"CLOUD_UNAVAILABLE")

async def exchange(payload,profile):
    import httpx
    from mcp import ClientSession
    from mcp.client.streamable_http import streamable_http_client
    connector="http://127.0.0.1:"+str(int(profile["port"]))+"/mcp"
    host=profile["host_id"]
    remote=profile["directory"]
    if not re.fullmatch(r"/home/[a-z0-9_-]+/junru-worker",remote):raise unavailable()
    async with httpx.AsyncClient(headers={"Authorization":"Bearer "+profile["bearer"]},trust_env=False,timeout=48) as http:
        async with streamable_http_client(connector,http_client=http) as (r,w,_):
            async with ClientSession(r,w) as session:
                await session.initialize()
                async def call(name,**args):
                    response=await session.call_tool(name,args)
                    if response.isError:
                        if name=="sftp_upload":
                            return '{"ok":false}'
                        raise Rule("Netcatty 未完成 "+name,503,"CLOUD_UNAVAILABLE")
                    return "\n".join(item.text for item in response.content if item.type=="text")
                info=json.loads(await call("host_open",hostId=host,newTab="true"))
                if not info.get("ok") or info.get("hostId")!=host:raise unavailable()
                sid=info["sessionId"]
                key=uid()
                try:
                    # host_open returns before the SSH transport and SFTP subsystem are ready.
                    await asyncio.sleep(1)
                    with tempfile.TemporaryDirectory(prefix="junru-job-") as folder:
                        incoming=Path(folder)/(key+".in");outgoing=Path(folder)/(key+".out")
                        incoming.write_bytes(payload)
                        for i in range(8):
                            await asyncio.sleep(.6)
                            sent=json.loads(await call("sftp_upload",sessionId=sid,localPath=incoming.as_posix(),remotePath=remote+"/run/"+key+".in"))
                            if sent.get("ok"):break
                        else:raise Rule("Netcatty 无法传输工作请求",503,"CLOUD_UNAVAILABLE")
                        result=await call("terminal_execute",sessionId=sid,command="python3 -I "+remote+"/runner.py "+key)
                        if "JUNRU_READY "+key not in result:raise Rule("Netcatty 云端任务尚未完成",503,"CLOUD_UNAVAILABLE")
                        received=json.loads(await call("sftp_download",sessionId=sid,localPath=outgoing.as_posix(),remotePath=remote+"/run/"+key+".out"))
                        if not received.get("ok"):raise unavailable()
                        for _ in range(60):
                            if outgoing.is_file() and outgoing.stat().st_size==received.get("totalBytes",outgoing.stat().st_size):
                                try:return json.loads(outgoing.read_bytes())
                                except ValueError:pass
                            await asyncio.sleep(.1)
                        raise unavailable()
                finally:
                    await call("session_close",sessionId=sid)

def server(payload,action):
    if action in ("python","approved"):
        with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as client:
            client.settimeout(35);client.connect("/srv/tasks/skills.sock" if action=="approved" else "/srv/channel/python.sock")
            client.sendall(payload);client.shutdown(socket.SHUT_WR)
            return json.loads(client.makefile("rb").read(1048577 if action=="approved" else 196609))
    result=subprocess.run([sys.executable,"-I","/opt/worker/runner.py"],input=payload,
             stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,timeout=23,env={"LANG":"C.UTF-8","PATH":"/usr/bin:/bin"})
    if result.returncode:raise unavailable()
    return json.loads(result.stdout)

def request(job):
    payload=json.dumps(job,ensure_ascii=False,allow_nan=False).encode()
    limit=7*1024*1024 if job.get("action")=="approved" and job.get("entry")=="workbook" else 196608
    need(len(payload)<=limit,"输入数据过多，请先筛选")
    need(LOCK.acquire(timeout=4),"云端正在执行其他任务，请稍后再试",503,"CLOUD_UNAVAILABLE")
    try:
        if mode()=="server":res=server(payload,job["action"])
        elif mode()=="netcatty":
            profile=config.read_secret(config.HOME/PROFILE)
            res=asyncio.run(asyncio.wait_for(exchange(payload,profile),timeout=65))
        else:raise unavailable()
        if not isinstance(res,dict):raise unavailable()
    except Rule:raise
    except Exception:raise unavailable() from None
    finally:LOCK.release()
    if res.get("ok"):return res
    code=res.get("error")
    if code=="SHOP_AUTH_REQUIRED":raise Rule("该店铺尚未完成授权",409,"SHOP_AUTH_REQUIRED")
    if job["action"]=="python":
        reason={"TIMEOUT":"计算超过时限","OUTPUT_LIMIT":"计算输出超过限制","EXEC_FAILED":"代码执行失败，请核对脚本"}.get(code,"计算没有完成")
        raise Rule(reason,422,"JOB_FAILED")
    if job["action"]=="approved":
        reason={"TIMEOUT":"技能运行超时，请缩小数据范围","SIZE_LIMIT":"请减少单次处理的数据量","SKILL_FAILED":"请核对技能输入和已安装的脚本版本"}.get(code,"云端技能未就绪，请联系管理员检查安装")
        if code=="SKILL_FAILED" and job.get("entry")=="workbook":reason="请检查工作簿格式，保留至少一张可见的在用工作表。超过 20 万个单元格时请拆分文件"
        raise Rule(reason,422,"JOB_FAILED")
    if code=="INVALID_AK":raise Rule("请检查 1688 授权密钥格式",422,"SHOP_FAILED")
    raise Rule("店铺服务未返回有效数据，请核对授权或稍后重试",422,"SHOP_FAILED")

def bindings(u):return permissions.workspace(u).options.get("shop_bindings",{})

def visible_stores(u):
    ai_access.require_flag(u,"shop")
    configured=bindings(u)
    from . import commerce
    rows=[]
    for k in commerce.alias_names(private=u.role=="owner"):
        link=commerce.authorized(k,private=u.role=="owner")
        state="已配置，待实查" if k in configured else "待授权"
        if link:state="授权待核对" if link.get("stale") else "Accio 已授权" if link["shared"] else "仅负责人可预览"
        rows.append(dict(store=k,native=k in SHOP_NAMES,status=state,updated=configured.get(k,{}).get("updated",""),
                         connected=bool(link and not link.get("stale")),shared=bool(link and link["shared"] and not link.get("stale"))))
    return rows

def authorize(s,u,d):
    require(u,"admin");ai_access.require_flag(u,"shop")
    need(u.role=="owner","仅工作区负责人可管理店铺授权",403,"FORBIDDEN")
    only(d,("store","ak","remove","updated"))
    name=choice(d.get("store"),SHOP_NAMES,"店铺")
    rows=bindings(u).copy();old=rows.get(name,{})
    need(d.get("updated","")==old.get("updated",""),"绑定状态已更新，请刷新",409,"CONFLICT")
    key=old.get("key") or uid()
    if d.get("remove") is True:
        need(old,"店铺尚未绑定")
        request(dict(action="disconnect",store_key=key))
        del rows[name];verb="解除店铺授权"
    else:
        ak=txt(d.get("ak"),"店铺授权",2048)
        need(re.fullmatch(r"[A-Za-z0-9_=-]{32,2048}",ak),"请填入店铺专用的 1688 AK")
        result=request(dict(action="bind",store_key=key,ak=ak))
        need(result.get("configured"),"店铺配置未完成")
        rows[name]=dict(key=key,updated=now());verb="保存店铺授权"
    ws=permissions.workspace(u)
    ws.options={**ws.options,"shop_bindings":rows}
    trace(s,u,verb,"1688",name)
    return dict(message="已解除授权" if d.get("remove") else "授权已保存，请查询一次核对店铺数据")

def query(u,action,args):
    ai_access.require_flag(u,"shop")
    choice(action,merchant.SPECS,"店铺分析类型")
    need(args.get("store") not in PROGRAMS,"君如联营已停用。历史明细请查投放来源。全店经营数据请选择 1688君如。")
    from . import commerce,merchant_tools
    name=choice(args.get("store"),commerce.alias_names(),"店铺")
    if action in merchant_tools.DIRECT and commerce.authorized(name):
        value=merchant_tools.read(merchant_tools.DIRECT[action],name,{"query_date":args.get("date")} if action!="products" else {})
        return dict(store=name,days=1 if action!="products" else 0,device="ALL",at=value["at"],report_json=value["report_json"],
                    **({"date":args["date"]} if action!="products" else {}))
    row=bindings(u).get(name)
    need(row,"请工作区负责人先绑定该 1688 店铺",409,"SHOP_AUTH_REQUIRED")
    fields=merchant.options(action)
    days=choice(args.get("days",7),fields["days"],"周期") if fields["days"] else 1 if fields["date"] else 0
    device=choice(args.get("device","ALL"),("PC","ALL","WIRELESS"),"设备") if fields["device"] else "ALL"
    more={}
    if fields["date"]:more["date"]=datestr(args.get("date"))
    if fields["item"]:
        need(re.fullmatch("[0-9]{1,23}",str(args.get("item",""))),"请填写正确的商品 ID")
        more["item"]=str(args["item"])
    if fields["keyword"]:
        more["keyword"]=txt(args.get("keyword"),"关键词",50,fields["required"])
        need(not more["keyword"].startswith("-"),"请填写正确的关键词")
    res=request(dict(action=action,store_key=row["key"],days=days,device=device,**more))
    need(isinstance(res.get("data"),dict) and res["data"],"未取得有效的店铺数据",422,"SHOP_FAILED")
    return dict(store=name,days=days,device=device,at=res["at"],report_json=config.serialize(res["data"]),
                **({"date":more["date"]} if fields["date"] else {}))
