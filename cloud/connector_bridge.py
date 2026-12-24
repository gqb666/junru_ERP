"""Isolated adapter for a user-supplied, version-pinned standard MCP client.

The provider is the only process performing OAuth. No session files or passwords are
handled by the ERP. Auth completions need a second, session-bound acknowledgement.
"""
from __future__ import annotations
import hashlib
import hmac
import http.client
import json
import os
from pathlib import Path
import re
import secrets
import socket
import socketserver
import subprocess
import sys
import threading
from contextlib import contextmanager
import time
from urllib.parse import urlsplit, parse_qs

MAX_BYTES=10*1024*1024
MAX_CALL=196608
# Extension runs in the already pinned client process. The ERP receives only
# public identifiers and release versions, never the provider's login state.
CATALOG_COMMAND="junru-official-skills"
OFFICIAL_QUERY=b"""
async function officialSkills() {
  const s = await requireSession()
  const rows = new Map()
  let total = 0
  for (let page = 1; page <= 60; ++page) {
    const response = await fetch("https://phoenix-gw.alibaba.com/api/skill/load", {
      method:"POST", headers:commonHeaders(s.utdid), redirect:"error",
      body:JSON.stringify({utdid:s.utdid,version:VERSION,accessToken:s.accessToken,
                           language:"zh",pageNum:page,pageSize:50}),
      signal:AbortSignal.timeout(12000)
    })
    if (!response.ok) throw Error(String(response.status))
    const doc = await response.json()
    if (!doc.success || !Array.isArray(doc.data)) throw Error(String(doc.code))
    if (page === 1) total = Number(doc.total)
    if (!Number.isInteger(total) || total < 1 || total > 3000 || Number(doc.total)!==total)
      throw Error("Unexpected catalog")
    let count = 0
    for (const group of doc.data) for (const skill of group.skills || []) {
      if (skill.skillOwnerType !== "official") continue
      const name = skill.skillFolder
      const release = skill.skillVersion
      const path = "https://skill.accio.com/skills/phoenix/official/"+release+"/"
      if (!/^[a-zA-Z0-9_-]{2,95}$/.test(name) || !/^\\d+\\.\\d+\\.\\d+$/.test(release) ||
          skill.resourcePath !== path || skill.resourceName !== name+".zip")
        throw Error("Unexpected official package")
      rows.set(name,{name,version:release})
      count++
    }
    if (page*50 >= total) break
    if (!count) throw Error("Incomplete catalog")
  }
  if (!rows.size || rows.size !== total) throw Error("Catalog changed during sync")
  console.log(JSON.stringify([...rows.values()]))
}
officialSkills().catch(e=>{
  console.error(/401|expired|no accio session/i.test(e.message)?"LOGIN_REQUIRED 401":"CATALOG_UNAVAILABLE")
  process.exitCode=1
})
"""

NAME=re.compile(r"[A-Za-z0-9_.-]{1,128}")
KEY=re.compile(r"[A-Za-z0-9_-]{4,96}")

class Problem(Exception):
    pass

def valid(cond,code="BAD_RESPONSE"):
    if not cond:raise Problem(code)

def encode(x):
    return json.dumps(x,ensure_ascii=False,allow_nan=False,separators=(",",":")).encode()

def opaque():
    return secrets.token_hex(20)

def restricted_env():
    names={"LOCALAPPDATA","USERPROFILE","HOMEDRIVE","HOMEPATH","TEMP","TMP","SYSTEMROOT","WINDIR","SYSTEMDRIVE","APPDATA"}
    env={k:v for k,v in os.environ.items() if k.upper() in names}
    return dict(env,LANG="C.UTF-8",NO_COLOR="1")

def error_kind(msg):
    # Never echo vendor diagnostics or callback parameters.
    lower=msg.lower()
    if any(k in lower for k in ("unauthorized","token expired","invalid token","no session","no accio session","cannot read local session","expired","not logged","login first","log in first","please run","401","未登录","登录过期")):
        return "LOGIN_REQUIRED"
    if "eaddrinuse" in lower:return "PORT_IN_USE"
    if any(k in lower for k in ("fetch failed","timeout","network","econn","timed out")):return "UNREACHABLE"
    if "429" in lower:return "RATE_LIMITED"
    return "PROVIDER_FAILED"

def only(params,field):
    vals=params.get(field) or []
    valid(len(vals)==1 and vals[0] and len(vals[0])<4096,"BAD_CALLBACK")
    return vals[0]

def check_url(url,kind,port):
    valid(isinstance(url,str) and 15<len(url)<8100 and all(32<ord(c)<127 for c in url) and "\\" not in url,"BAD_LINK")
    u=urlsplit(url)
    valid(u.scheme=="https" and not u.fragment,"BAD_LINK")
    q=parse_qs(u.query,max_num_fields=50)
    state=only(q,"state")
    if kind=="login":
        valid(u.netloc=="www.accio.com" and u.path=="/login","BAD_LINK")
        cb=urlsplit(only(q,"return_url"))
        valid(cb.scheme=="http" and cb.netloc=="localhost:"+str(port) and cb.path=="/auth/callback" and not cb.fragment,"BAD_LINK")
        valid(q.get("code_challenge_method")==["S256"] and only(q,"code_challenge"),"BAD_LINK")
    else:
        valid(u.netloc=="member.1688.com" and u.path=="/auth/oauth2/authorize","BAD_LINK")
        cb=urlsplit(only(q,"redirect_uri"))
        valid(cb.scheme=="https" and cb.netloc=="phoenix-gw.alibaba.com" and cb.path=="/api/mcp/ali1688/callback" and not cb.fragment,"BAD_LINK")
    return state

READ_METHODS=frozenset("""
is_current_user_seller customer_list inquiry_data_batch_query
get_ad_channel_detail get_channel_traffic get_core_metrics get_customer_profile
get_industry_benchmark get_item_diagnosis_context get_product_status get_recommend_channel_detail
get_search_channel_detail get_traffic_overview get_traffic_structure get_traffic_trend
get_transaction_ranking offer_query_for_trade query_offer_price seller_activity_registered_info
seller_customer_business_province seller_import_abnormal_offer seller_top_offer seller_trade_code_index
skill_1688_item_select_get_item_detail skill_1688_item_select_get_item_overview
skill_1688_shop_daily_report_get_trade_data skill_1688_shop_daily_report_get_traffic_data
skill_1688_shop_daily_report_get_user_data tool_search_offer_by_keyword tool_shop_health_check
""".split())
READ_SLOTS=3

def shared_read(d):
    if d["op"]=="accounts":return True
    if d["op"]!="call" or not d.get("shop"):return False
    if d.get("name")=="1688_query_shop_data":
        args=d.get("args",{})
        return args.get("dataSource")=="AD" and args.get("apiPath") in (
            "/ad/customer","/ad/item","/ad/item/searchKeyword","/ad/crowd")
    return d.get("name") in READ_METHODS

class Broker:
    def __init__(self,node,client,pin,root,remote=False,existing=False):
        self.node=Path(node).resolve()
        self.client=Path(client).resolve()
        self.pin=pin
        self.root=Path(root)
        self.remote=remote
        self.existing=existing
        self.root.mkdir(parents=True,exist_ok=True,mode=0o700)
        self.lock=threading.RLock()
        self.slots=threading.BoundedSemaphore(READ_SLOTS)
        self.gate=threading.Condition()
        self.readers=self.writers=0
        self.live=None
        self.active=self.root/"selected"
        self.profile=self.active.read_text(encoding="ascii").strip() if self.active.is_file() else ("desktop" if existing else "")
        valid(not self.profile or re.fullmatch(r"[a-f0-9]{40}",self.profile) or (existing and self.profile=="desktop"),"CONFIG")

    def spawn(self,argv,profile):
        valid(self.client.is_file() and self.node.is_file() and self.client.stat().st_size<=1024*1024 and
              hmac.compare_digest(hashlib.sha256(self.client.read_bytes()).hexdigest(),self.pin),"CONFIG")
        env=restricted_env()
        if profile!="desktop":
            valid(re.fullmatch(r"[a-f0-9]{40}",profile or ""),"LOGIN_REQUIRED")
            env["ACCIO_STANDALONE_HOME"]=str(self.root/profile)
        else:valid(self.existing and not self.remote,"CONFIG")
        command=["--input-type=module","-"] if argv==[CATALOG_COMMAND] else [str(self.client),*argv]
        return subprocess.Popen([str(self.node),"--dns-result-order=ipv4first",*command],
            env=env,stdin=subprocess.PIPE,stdout=subprocess.DEVNULL if "--no-open" in argv else subprocess.PIPE,
            stderr=subprocess.PIPE,cwd=self.client.parent,
            creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0),shell=False)

    def invoke(self,argv,data=b"",profile=None,timeout=38):
        if not self.slots.acquire(timeout=3):raise Problem("BUSY")
        try:
            if argv==[CATALOG_COMMAND]:
                valid(not data,"BAD_REQUEST")
                source=self.client.read_bytes()
                valid(hmac.compare_digest(hashlib.sha256(source).hexdigest(),self.pin),"CONFIG")
                data=source+b"\n"+OFFICIAL_QUERY
            p=self.spawn(argv,self.profile if profile is None else profile)
            try:
                raw,err=p.communicate(input=data,timeout=timeout)
            except subprocess.TimeoutExpired:
                p.kill();p.communicate()
                raise Problem("TIMEOUT") from None
            valid(len(raw)<=MAX_BYTES,"TOO_LARGE")
            if p.returncode:raise Problem(error_kind(err[-2400:].decode("utf8","ignore")))
            return raw
        finally:self.slots.release()

    def accounts(self,profile=None):
        rows=json.loads(self.invoke(["authorizations"],profile=profile))
        valid(type(rows) is list and len(rows)<=200)
        result=[]
        for row in rows:
            if row.get("provider")!="ali1688" or row.get("status")!="connected":continue
            ref=row.get("connector_id")
            if not isinstance(ref,str) or not KEY.fullmatch(ref):continue
            def label(k):
                v=row.get(k)
                return v.strip()[:120] if type(v) is str and v.isprintable() else ""
            result.append(dict(key=ref,company=label("company_name"),title=label("shop_name")))
        return result

    def mcp(self,name=None,args=None,shop=""):
        params={}
        if name:
            valid(type(name) is str and NAME.fullmatch(name) and type(args) is dict and len(encode(args))<=32768)
            params={"name":name,"arguments":args}
            if shop:
                valid(KEY.fullmatch(shop))
                params["_meta"]={"connectId":"ali1688:"+shop}
        items=[
            dict(id=1,method="initialize",params=dict(protocolVersion="2025-06-18",capabilities={},clientInfo=dict(name="junru-shop",version="4.2.0"))),
            dict(method="notifications/initialized"),
            dict(id=2,method="tools/call" if name else "tools/list",params=params)]
        packet=b"".join(encode({"jsonrpc":"2.0",**r})+b"\n" for r in items)
        lines=self.invoke(["serve"],packet).splitlines()
        out={}
        for line in lines:
            if not line.strip():continue
            r=json.loads(line)
            valid(r.get("jsonrpc")=="2.0" and type(r.get("id")) is int and r["id"] in (1,2) and r["id"] not in out)
            if "error" in r:raise Problem(error_kind(str(r["error"])[:600]))
            out[r["id"]]=r.get("result")
        valid(out.get(1,{}).get("serverInfo",{}).get("name")=="accio-standalone-unofficial" and 2 in out)
        r=out[2]
        if not name:
            tools=r.get("tools")
            valid(type(tools) is list and 0<len(tools)<=10000 and not r.get("nextCursor"))
            return [dict(name=t["name"],description=str(t.get("description") or "")[:500],schema=t.get("inputSchema",{}),
                        readonly=(t.get("annotations") or {}).get("readOnlyHint") is True,
                        store_scoped=(t.get("_meta") or {}).get("toolkit")=="ali1688")
                    for t in tools if type(t) is dict and NAME.fullmatch(t.get("name",""))]
        ceiling=6*1024*1024 if name in ("1688_query_shop_data","skill_1688_item_select_get_item_detail") else MAX_CALL
        valid(isinstance(r,dict) and len(encode(r))<ceiling,"TOO_LARGE")
        if r.get("isError"):raise Problem(error_kind(str(r.get("content"))[:500]))
        if r.get("structuredContent") is not None:data=r["structuredContent"]
        else:
            texts=[b["text"] for b in r.get("content",[]) if b.get("type")=="text" and isinstance(b.get("text"),str)]
            valid(texts)
            parsed=[]
            for txt in texts:
                try:parsed.append(json.loads(txt))
                except ValueError:parsed.append(txt)
            data=parsed[0] if len(parsed)==1 else parsed
        for block in data if type(data) is list else [data]:
            if isinstance(block,dict) and (block.get("success") is False or block.get("isError") or block.get("error")):
                raise Problem(error_kind(str(block)[:500]))
        valid(data is not None)
        return data

    def clear(self):
        flow=self.live
        if flow:
            if flow["process"].poll() is None:
                flow["process"].kill()
                flow["process"].wait(timeout=4)
            self.live=None

    def begin(self,kind,owner):
        valid(kind in ("login","store") and KEY.fullmatch(owner),"BAD_REQUEST")
        with self.lock:
            if self.live and self.live["expires"]>time.monotonic():raise Problem("PENDING")
            self.clear()
            ref=opaque()
            port=17321 if self.remote else 4097
            profile=ref if kind=="login" else self.profile
            if kind=="login":(self.root/profile).mkdir(mode=0o700)
            p=self.spawn(["login" if kind=="login" else "authorize-1688","--no-open","--port",str(port),"--timeout-ms","300000"],profile)
            state=dict(kind=kind,owner=owner,ref=ref,process=p,profile=profile,expires=time.monotonic()+330,used=False)
            self.live=state
            ready=threading.Event()
            def listen():
                diagnostic=""
                try:
                    prefix=b"One-time login URL: " if kind=="login" else b"One-time 1688 authorization URL: "
                    for line in iter(lambda:p.stderr.readline(10000),b""):
                        if line.startswith(prefix) and "url" not in state:
                            url=line[len(prefix):].strip().decode("ascii")
                            state["state"]=check_url(url,kind,port)
                            state["url"]=url
                            ready.set()
                        else:
                            diagnostic=(diagnostic+line.decode("utf8","ignore"))[-2000:]
                    p.wait()
                    if p.returncode!=0 or "url" not in state:state["error"]=error_kind(diagnostic)
                except Exception:
                    state["error"]="BAD_LINK"
                    if p.poll() is None:p.kill()
                finally:ready.set()
            threading.Thread(target=listen,daemon=True).start()
            if not ready.wait(22) or state.get("error") or not state.get("url"):
                self.clear()
                raise Problem(state.get("error","TIMEOUT"))
            return dict(flow=ref,url=state["url"],kind=kind)

    def callback(self,query):
        # Only the cloud sidecar uses this path. The physical browser sees the
        # private forwarded localhost port. The CLI verifies state and PKCE.
        valid(self.remote and type(query) is str and len(query)<=8192 and all(32<ord(i)<127 for i in query),"BAD_CALLBACK")
        with self.lock:
            f=self.live
            valid(f and time.monotonic()<f["expires"] and not f["used"] and f["kind"]=="login"
                  and f["process"].poll() is None and f.get("state"),"BAD_CALLBACK")
            q=parse_qs(query,max_num_fields=16)
            valid(hmac.compare_digest(only(q,"state"),f["state"]) and only(q,"code") and not q.get("error"),"BAD_CALLBACK")
            f["used"]=True
            conn=http.client.HTTPConnection("127.0.0.1",17321,timeout=4)
            try:
                conn.request("GET","/auth/callback?"+query,headers={"Host":"localhost:17321"})
                response=conn.getresponse();response.read(4096)
                valid(response.status==200,"BAD_CALLBACK")
            finally:conn.close()
            return {"accepted":True}

    def progress(self,owner,flow,cancel=False):
        with self.lock:
            f=self.live
            valid(f and hmac.compare_digest(f["owner"],owner) and hmac.compare_digest(f["ref"],flow),"STALE")
            if cancel:
                self.clear()
                return dict(status="cancelled")
            if f["expires"]<time.monotonic():
                self.clear()
                raise Problem("TIMEOUT")
            if f["process"].poll() is None:return dict(status="pending")
            if f["process"].returncode!=0 or "error" in f:
                self.clear()
                raise Problem(f.get("error","PROVIDER_FAILED"))
            if f["kind"]=="login":
                valid(not self.remote or f["used"],"BAD_CALLBACK")
                # A failed re-login never displaces the previous working profile.
                self.accounts(f["profile"])
                tmp=self.root/(f["ref"]+".next")
                tmp.write_text(f["profile"],encoding="ascii")
                os.replace(tmp,self.active)
                self.profile=f["profile"]
            self.clear()
            return dict(status="done",kind=f["kind"],generation=self.profile)

    @contextmanager
    def access(self,read):
        # Prevent authorization changes and non-read calls from overlapping
        # readers. A waiting writer takes priority over newly arriving reads.
        with self.gate:
            if read:
                valid(self.gate.wait_for(lambda:not self.writers and self.readers<READ_SLOTS,12),"BUSY")
                self.readers+=1
            else:
                self.writers+=1
                if not self.gate.wait_for(lambda:not self.readers,12):
                    self.writers-=1
                    self.gate.notify_all()
                    raise Problem("BUSY")
        try:
            yield
        finally:
            with self.gate:
                if read:self.readers-=1
                else:self.writers-=1
                self.gate.notify_all()

    def dispatch(self,d):
        op=d["op"]
        if op=="status":
            return dict(available=self.client.is_file() and self.node.is_file(),configured=bool(self.profile),generation=self.profile)
        with self.access(shared_read(d)):
            return self._dispatch(d)

    def _dispatch(self,d):
        op=d["op"]
        if op=="start":return self.begin(d["kind"],d["owner"])
        if op in ("poll","cancel"):return self.progress(d["owner"],d["flow"],op=="cancel")
        if op=="callback":return self.callback(d["query"])
        valid(self.profile,"LOGIN_REQUIRED")
        with self.lock:
            valid(not self.live or self.live["expires"]<time.monotonic(),"PENDING")
            valid(self.profile==d.get("generation"),"STALE")
            if op=="catalog":return self.mcp()
            if op=="skills":return json.loads(self.invoke([CATALOG_COMMAND]))
            if op=="call" and not shared_read(d):return self.mcp(d["name"],d["args"],d.get("shop",""))
        if op=="accounts":return self.accounts()
        if op=="call":return self.mcp(d["name"],d["args"],d.get("shop",""))
        raise Problem("BAD_REQUEST")

    def respond(self,d):
        try:return {"data":self.dispatch(d)}
        except Problem as err:return {"error":str(err)}
        except Exception:return {"error":"BAD_RESPONSE"}

def serve():
    os.umask(0o077)
    root=Path("/opt/connector")
    broker=Broker(root/"node",root/"accio-standalone.mjs",(root/"approved.sha256").read_text("ascii").strip(),"/identity",True)
    pipe=Path("/ipc/provider.sock")
    if pipe.is_socket():pipe.unlink()
    class Handler(socketserver.StreamRequestHandler):
        def handle(self):
            self.connection.settimeout(45)
            line=self.rfile.readline(65537)
            if len(line)>65536 or not line.endswith(b"\n"):return
            try:response=encode(broker.respond(json.loads(line)))
            except Exception:response=b'{"error":"BAD_RESPONSE"}'
            if len(response)>MAX_BYTES:response=b'{"error":"TOO_LARGE"}'
            self.wfile.write(response+b"\n")
    class Server(socketserver.ThreadingMixIn,socketserver.UnixStreamServer):
        daemon_threads=True
        def handle_error(self,*_):pass
    with Server(str(pipe),Handler) as server:
        pipe.chmod(0o600)
        server.serve_forever()

if __name__=="__main__":serve()
