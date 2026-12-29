"""Company-hosted computation for the workspace.

The desktop client delegates only to the preconfigured server through Netcatty.
Only the isolated project worker receives a shell command. Host transport is fixed.
"""
import asyncio
import json
import os
from pathlib import Path
import re
import socket
import sys
import tempfile
import threading
import time
from . import config,ai_access
from .core import need,Rule
from .models import uid
from .deals import STORES
from .store_sources import PROGRAMS

LOCK=threading.BoundedSemaphore(max(2,int(os.environ.get("JUNRU_CLOUD_CONCURRENCY","6"))))
SHOP_NAMES=tuple(k for k in STORES["1688"] if k not in PROGRAMS)
PROFILE="netcatty.protected"

def mode():
    if os.environ.get("JUNRU_CLOUD_SITE")=="1" and sys.platform=="linux":return "server"
    if sys.platform=="win32" and (config.HOME/PROFILE).is_file():return "netcatty"
    return "offline"

def unavailable():
    return Rule("云端执行器暂不可用，请检查公司主机或 Netcatty 连接",503,"CLOUD_UNAVAILABLE")

async def exchange(payload,profile,*,long_job=False):
    import httpx
    from mcp import ClientSession
    from mcp.client.streamable_http import streamable_http_client
    connector="http://127.0.0.1:"+str(int(profile["port"]))+"/mcp"
    host=profile["host_id"]
    remote=profile["directory"]
    if not re.fullmatch(r"/home/[a-z0-9_-]+/junru-worker",remote):raise unavailable()
    async with httpx.AsyncClient(headers={"Authorization":"Bearer "+profile["bearer"]},trust_env=False,timeout=130 if long_job else 48) as http:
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

def server(payload,action,on_chunk=None):
    if action in ("python","approved","project","shell"):
        with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as client:
            client.settimeout(200 if action=="shell" else 35);client.connect("/srv/tasks/skills.sock" if action=="approved" else "/srv/channel/python.sock")
            client.sendall(payload);client.shutdown(socket.SHUT_WR)
            if on_chunk is not None and action=="shell":
                reader=client.makefile("rb")
                final=None
                while True:
                    line=reader.readline(24*1024*1024+1)
                    if not line:break
                    msg=json.loads(line)
                    if isinstance(msg,dict) and msg.get("stream")=="chunk":
                        try:on_chunk(str(msg.get("text","")))
                        except Exception:pass
                    elif isinstance(msg,dict) and msg.get("stream")=="result":
                        final=msg.get("data")
                        break
                    else:
                        # Fallback if worker returned plain JSON without streaming
                        final=msg
                        break
                return final
            return json.loads(client.makefile("rb").read(24*1024*1024+1))
    if action=="health":return dict(ok=True,version=2,compute=True)
    raise Rule("不支持的云端任务。",422)

def request(job,*,on_chunk=None):
    need(job.get("action") in ("python","approved","project","shell","health"),"不支持的云端任务。")
    use_stream=bool(on_chunk is not None and mode()=="server" and job.get("action")=="shell")
    wire={**job,"stream":True} if use_stream else job
    payload=json.dumps(wire,ensure_ascii=False,allow_nan=False).encode()
    large=job["action"] in ("project","shell") or (job["action"],job.get("entry")) in (("approved","workbook"),("approved","office"),("python","tables"),("python","program"))
    limit=24*1024*1024 if large else 196608
    need(len(payload)<=limit,"输入数据过多，请先筛选")
    need(LOCK.acquire(timeout=4),"云端正在执行其他任务，请稍后再试",503,"CLOUD_UNAVAILABLE")
    try:
        if mode()=="server":
            res=server(payload,job["action"],on_chunk=on_chunk) if use_stream else server(payload,job["action"])
        elif mode()=="netcatty":
            profile=config.read_secret(config.HOME/PROFILE)
            res=asyncio.run(asyncio.wait_for(exchange(payload,profile,long_job=job["action"]=="shell"),timeout=150 if job["action"]=="shell" else 65))
        else:raise unavailable()
        if not isinstance(res,dict):raise unavailable()
    except Rule:raise
    except Exception:raise unavailable() from None
    finally:LOCK.release()
    if res.get("ok"):return res
    code=res.get("error")
    if job["action"] in ("project","shell"):
        raise Rule("开发环境未能运行这条命令。原始回执见 raw。",422,"JOB_FAILED",raw=res)
    if job["action"]=="python":
        reason={"TIMEOUT":"计算超过时限","OUTPUT_LIMIT":"计算输出超过限制","EXEC_FAILED":"代码执行失败，请核对脚本"}.get(code,"计算没有完成")
        line,kind=res.get("line"),res.get("exception")
        if code=="EXEC_FAILED" and type(line) is int and 0<line<=12000 and isinstance(kind,str) and re.fullmatch("[A-Za-z]{1,30}Error",kind):
            reason=f"计算脚本第 {line} 行出现 {kind}，请检查此处的语法、字段与类型。"
        raise Rule(reason,422,"JOB_FAILED",raw=res)
    if job["action"]=="approved":
        reason={"TIMEOUT":"技能运行超时，请缩小数据范围","SIZE_LIMIT":"请减少单次处理的数据量","SKILL_FAILED":"请核对技能输入和已安装的脚本版本"}.get(code,"云端技能未就绪，请联系管理员检查安装")
        if code=="SKILL_FAILED" and job.get("entry")=="workbook":reason="请检查工作簿格式，保留至少一张可见的在用工作表。超过 20 万个单元格时请拆分文件"
        raise Rule(reason,422,"JOB_FAILED",raw=res)
    raise Rule("云端执行器返回未知错误。原始回执见 raw。",503,"CLOUD_UNAVAILABLE",raw=res)

def visible_stores(u):
    ai_access.require_flag(u,"shop")
    from . import commerce
    rows=[]
    for name in commerce.alias_names(private=u.role=="owner"):
        link=commerce.authorized(name,private=u.role=="owner")
        active=bool(link and not link.get("stale"))
        status="未连接" if not link else "授权待核对" if not active else "已授权" if link["shared"] else "已关联"
        rows.append(dict(store=name,ledger=name in SHOP_NAMES,status=status,updated=link["updated"] if link else "",
                         connected=active,shared=bool(active and link["shared"])))
    return rows

def query(u,action,args):
    from . import db
    ai_access.require_flag(u,"shop")
    db.release_reader(u)
    from .store_analytics import run
    return run(action,args)
