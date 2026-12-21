"""Open the company's private trial through the operator's Netcatty connection."""
import argparse
import asyncio
import hmac
import json
from pathlib import Path
import re
import secrets
import sys
import tempfile
import webbrowser
import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from backend import config,cloud

PORT=17321
ORIGIN=f"http://127.0.0.1:{PORT}"

async def connect(client,profile):
    connector="http://127.0.0.1:"+str(int(profile["port"]))+"/mcp"
    remote=profile["directory"]
    if not re.fullmatch(r"/home/[a-z0-9_-]+/junru-worker",remote):raise ValueError()
    challenge=secrets.token_hex(16)
    async with httpx.AsyncClient(headers={"Authorization":"Bearer "+profile["bearer"]},timeout=32,trust_env=False) as http:
        async with streamable_http_client(connector,http_client=http) as (r,w,_):
            async with ClientSession(r,w) as session:
                await session.initialize()
                async def call(name,**params):
                    result=await session.call_tool(name,params)
                    if result.isError:raise RuntimeError(name)
                    text=next((i.text for i in result.content if i.type=="text"),"")
                    return text if name in ("terminal_execute","load_netcatty_tools") else json.loads(text)
                await call("load_netcatty_tools",toolset="portforward")
                rules=await call("portforward_rules_list")
                spec=dict(type="local",bindAddress="127.0.0.1",localPort=PORT,remoteHost="127.0.0.1",remotePort=PORT,hostId=profile["host_id"])
                rule=next((x for x in rules["rules"] if all(x.get(k)==v for k,v in spec.items())),None)
                if not rule:raise RuntimeError("未配置云端试用转发")
                tunnels=await call("portforward_tunnels_list")
                if not any(t.get("ruleId")==rule["id"] for t in tunnels["tunnels"]):
                    await call("portforward_start",ruleId=rule["id"])
                status=None
                for _ in range(12):
                    try:
                        status=(await client.get("/api/health",params=dict(challenge=challenge))).raise_for_status().json()
                        break
                    except (ValueError,httpx.HTTPError):await asyncio.sleep(.45)
                if not status or status.get("app")!="junru-workspace" or not status.get("trial"):raise RuntimeError("站点未就绪")
                ssh=await call("host_open",hostId=profile["host_id"],newTab="true")
                if not ssh.get("ok") or ssh.get("hostId")!=profile["host_id"]:raise RuntimeError("主机身份不符")
                sid=ssh["sessionId"]
                try:
                    await asyncio.sleep(1.6)
                    output=await call("terminal_execute",sessionId=sid,command="docker exec junru-trial-web python -B cloud/desktop_entry.py "+challenge)
                    if "JR_LAUNCH_READY" not in output:raise RuntimeError("云端登录未就绪")
                    with tempfile.TemporaryDirectory(prefix="junru-session-") as folder:
                        file=Path(folder)/"entry"
                        transfer=await call("sftp_download",sessionId=sid,remotePath=remote+"/site/state/launch-"+challenge,localPath=file.as_posix())
                        if not transfer.get("ok"):raise RuntimeError("登录信息未就绪")
                        for _ in range(30):
                            if file.is_file() and file.stat().st_size==transfer.get("totalBytes",file.stat().st_size):
                                try:
                                    entry=json.loads(file.read_bytes())
                                    if not hmac.compare_digest(entry["proof"],status["proof"]):raise RuntimeError("站点校验失败")
                                    return entry["ticket"]
                                except ValueError:pass
                            await asyncio.sleep(.1)
                        raise RuntimeError("连接超时")
                finally:await call("session_close",sessionId=sid)

async def main():
    p=argparse.ArgumentParser()
    p.add_argument("--check",action="store_true")
    p.add_argument("--connections",action="store_true")
    args=p.parse_args()
    profile=config.read_secret(config.HOME/cloud.PROFILE)
    async with httpx.AsyncClient(trust_env=False,base_url=ORIGIN,headers={"X-Junru":"workspace"},timeout=15) as client:
        ticket=await connect(client,profile)
        if args.check:
            (await client.post("/api/session/launch",json={"ticket":ticket})).raise_for_status()
            try:
                state=(await client.get("/api/state")).raise_for_status().json()
                assert state["work"]["cloud"]=="server" and state["storage"]=="mysql-test"
                n=(await client.get("/api/work/playbooks")).raise_for_status().json()["total"]
                print("Private site verified",len(state["mcp_catalog"]),"tools",n,"playbooks",state["model"]["mode"])
            finally:await client.post("/api/session/logout",json={})
        else:
            if not webbrowser.open(ORIGIN+"/#launch="+ticket+("&page=connections" if args.connections else "")):raise RuntimeError("浏览器未打开")
            print("已打开君如云端试用版。")
if __name__=="__main__":
    try:asyncio.run(main())
    except Exception as e:
        while hasattr(e,"exceptions"):e=e.exceptions[0]
        print("云端连接未完成。请确认 Netcatty 正在运行，且试用转发已设置。",type(e).__name__)
        raise SystemExit(1)