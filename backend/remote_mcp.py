"""User-managed Streamable HTTP and SSE MCP connections. No shell or model-chosen URLs."""
import asyncio
import ipaddress
import re
import socket
import time
from contextlib import asynccontextmanager
from urllib.parse import urlsplit

import httpx

from . import config
from .core import need, Rule, txt
from .models import uid

PREFIX="jr_mcp_"
PROBES={}
LOCAL_ROUTES=config.HOME/"mcp-local.protected"


def endpoint(raw):
    value=txt(raw,"MCP 地址",1024)
    try:
        parsed=urlsplit(value)
        valid=(value.isascii() and not re.search(r"[\s\\?#@]",value) and parsed.scheme in ("http","https")
               and parsed.hostname and re.fullmatch(r"[a-zA-Z0-9.-]+",parsed.hostname)
               and parsed.port!=0)
        url=httpx.URL(value)
        need(valid and parsed.hostname==url.host,"请填写完整的 HTTP 或 HTTPS 服务地址，密钥单独填写。")
    except (ValueError,httpx.InvalidURL):
        raise Rule("MCP 地址格式不正确。") from None
    return str(url)


def transport_mode(value):
    """A service operator may map a published MCP origin back to this host.

    The account cannot choose an internal host or port. Only the public
    origin's existing port and the exact MCP endpoint path are eligible.
    """
    url=httpx.URL(value)
    if url.scheme!="http" or not LOCAL_ROUTES.exists():return url.scheme
    try:
        origins=config.read_secret(LOCAL_ROUTES)["origins"]
        if not isinstance(origins,list) or not all(isinstance(o,str) for o in origins):raise ValueError
    except Exception:
        raise Rule("本机 MCP 连接配置暂不可用，请联系管理员。",503,"MCP_ROUTE") from None
    origin=str(url.copy_with(path="/")).rstrip("/")
    if origin not in origins:return "http"
    need(re.fullmatch(rb"/mcp(?:/[a-zA-Z0-9_-]+)?/?",url.raw_path),
         "请填写这个服务提供的完整 MCP 地址。")
    return "local"


def public_address(raw):
    ip=ipaddress.ip_address(raw)
    return (ip.is_global and not ip.is_multicast and not ip.is_reserved and
            not ip.is_unspecified and not ip.is_loopback and not ip.is_link_local and
            (ip.version==4 or (not ip.ipv4_mapped and not ip.teredo and not ip.sixtofour
             and ip not in ipaddress.ip_network("64:ff9b::/96"))))


async def resolve(url):
    port=url.port or (80 if url.scheme=="http" else 443)
    records=await asyncio.get_running_loop().getaddrinfo(url.host,port,type=socket.SOCK_STREAM)
    addresses=list(dict.fromkeys(r[4][0] for r in records))
    need(addresses and all(map(public_address,addresses)),"请使用可访问的公网 MCP 服务地址。",403)
    return next((ip for ip in addresses if ":" not in ip),addresses[0])


class ResponseStream(httpx.AsyncByteStream):
    """Bound the wire payload before the SDK parses a remote response."""
    def __init__(self,stream):
        self.stream=stream

    async def __aiter__(self):
        total=0
        async for chunk in self.stream:
            total+=len(chunk)
            need(total<=8*1024*1024,"MCP 响应过大，请分批查询。",502,"MCP_FAILED")
            yield chunk

    async def aclose(self):
        await self.stream.aclose()


class BoundTransport(httpx.AsyncHTTPTransport):
    """Resolve once, preserve the original Host and TLS name, refuse redirects."""
    def __init__(self,url,address,*,sse=False):
        super().__init__(trust_env=False)
        self.endpoint=url
        self.address=address
        self.sse = sse

    async def handle_async_request(self,request):
        # SSE advertises a per-session POST path. The request origin and
        # resolved address must still match the authenticated entry point.
        url = request.url
        same_origin = (url.scheme, url.host, url.port) == (self.endpoint.scheme, self.endpoint.host, self.endpoint.port)
        allowed_post = self.sse and request.method == "POST" and same_origin and not url.userinfo
        need(request.url==self.endpoint or allowed_post,"MCP 地址已变化，请重新测试。",409)
        if self.endpoint.scheme=="https":request.extensions["sni_hostname"]=self.endpoint.host
        request.url=request.url.copy_with(host=self.address)
        response=await super().handle_async_request(request)
        if response.is_redirect:
            await response.aclose()
            raise Rule("请填写重定向后的 MCP 地址。")
        if request.method=="POST" and response.status_code in (401,403,404):
            await response.aclose()
            reason={401:"已连接到 MCP 服务，请核对访问密钥是否正确或已过期。",
                    403:"MCP 服务拒绝访问，请核对密钥的使用权限。",
                    404:"已连接到服务器，请核对 MCP 地址中的路径。"}
            raise Rule(reason[response.status_code],422,"MCP_REJECTED")
        response.stream=ResponseStream(response.stream)
        return response


def tool_spec(item):
    name=txt(item.name,"工具名",128)
    need(re.fullmatch(r"[\w.:-]+",name),"MCP 服务返回了不支持的工具名。")
    schema=item.inputSchema
    need(isinstance(schema,dict) and schema.get("type")=="object","MCP 工具需要对象参数。")
    # Never follow a reference outside the supplied schema.
    def local(node):
        if isinstance(node,dict):
            return all((k not in ("$ref","$dynamicRef","$recursiveRef") or isinstance(v,str) and v.startswith("#"))
                       and local(v) for k,v in node.items())
        return not isinstance(node,list) or all(local(v) for v in node)
    need(local(schema) and local(item.outputSchema),"不支持远程引用的参数定义。")
    return dict(name=name,description=(item.description or "")[:600],schema=schema,
                readonly=bool(item.annotations and item.annotations.readOnlyHint is True))


@asynccontextmanager
async def streams(url, mode, protocol, headers):
    sse = protocol == "sse"
    transport = BoundTransport(url, "127.0.0.1" if mode == "local" else await resolve(url), sse=sse)
    if sse:
        need(mode != "local", "本机专用连接只支持 Streamable HTTP。", 409)
        def client(**kwargs):
            return httpx.AsyncClient(transport=transport,trust_env=False,follow_redirects=False,**kwargs)
        from mcp.client.sse import sse_client
        async with sse_client(str(url), headers=headers, timeout=25, sse_read_timeout=60,
                              httpx_client_factory=client) as pair:
            yield pair
    else:
        async with httpx.AsyncClient(transport=transport, trust_env=False, headers=headers,
                                     follow_redirects=False, timeout=35) as client:
            from mcp.client.streamable_http import streamable_http_client
            async with streamable_http_client(str(url), http_client=client) as (reader, writer, _):
                yield reader, writer


async def exchange(connection,call=None,*,before_call=None):
    """Discover the session's tools and run the selected tool once if still available."""
    url=httpx.URL(endpoint(connection["url"]))
    mode=transport_mode(str(url))
    need(connection.get("transport",mode)==mode,"MCP 连接方式已变化，请重新测试。",409,"MCP_ROUTE")
    secret=connection.get("token","")
    headers = {**connection.get("headers", {}), "Accept-Encoding":"identity"}
    protocol = connection.get("protocol","streamable_http")
    secrets = {v for k,v in connection.get("headers",{}).items() if re.search("token|key|auth|secret|pass", k, re.I)}
    if secret:secrets.add(secret)
    if secret:headers["Authorization"]="Bearer "+secret
    try:
        async with asyncio.timeout(60 if call else 25):
            async with streams(url,mode,protocol,headers) as (r,w):
                from mcp import ClientSession
                async with ClientSession(r,w) as session:
                    await session.initialize()
                    tools={}
                    cursor=None
                    seen=set()
                    size=0
                    while True:
                        page=await session.list_tools(cursor)
                        for raw in page.tools:
                            spec=tool_spec(raw)
                            encoded=config.serialize(spec)
                            size+=len(encoded.encode())
                            need(not any(v and v in encoded for v in secrets),"工具清单包含连接密钥，已停止。")
                            need(spec["name"] not in tools and size<=1024*1024,"工具清单过大或重名。")
                            tools[spec["name"]]=spec
                        cursor=page.nextCursor
                        if not cursor:break
                        need(cursor not in seen,"工具清单分页重复。")
                        seen.add(cursor)
                    if not call:return list(tools.values())
                    spec,args=call
                    need(tools.get(spec["name"])==spec,"工具定义已更新，请重新测试连接。",409)
                    # A service can be disabled while the remote catalogue is loading.
                    if before_call is not None:await before_call()
                    reply=await session.call_tool(spec["name"],args)
                    need(not reply.isError,"MCP 服务报告工具执行失败。",409)
                    data=reply.structuredContent
                    value=(config.serialize(data) if data is not None else
                           "\n".join(v.text for v in reply.content if v.type=="text"))
                    for credential in secrets:
                        if credential:value=value.replace(credential,"[凭据已隐藏]")
                    return dict(text=value[:24000],truncated=len(value)>24000,source=connection["name"],method=spec["name"])
    except Rule:raise
    except Exception as exc:
        # TaskGroup wrappers must never expose HTTP headers, remote error text, or stack traces.
        def find_rule(e):
            if isinstance(e,Rule):return e
            for child in getattr(e,"exceptions",()):
                if (reason:=find_rule(child)):return reason
        error=find_rule(exc)
        if error:raise error from None
        raise Rule("MCP 请求未完成，请核对地址、凭据和服务状态。",502,"MCP_FAILED") from None


def summary(tools):
    return [{k:entry[k] for k in ("name","description","readonly")} for entry in tools]


def fingerprint(actor,connection):
    return config.sign("mcp.probe",config.serialize([actor,connection["url"],connection.get("token",""),
                                                     connection.get("transport"),connection.get("protocol","streamable_http"),
                                                     sorted(connection.get("headers",{}).items())]))


async def probe(actor,connection):
    started = time.monotonic()
    tools=await exchange(connection)
    elapsed = round((time.monotonic()-started)*1000)
    need(tools,"连接成功，但服务未提供工具。")
    key=uid()
    now=time.monotonic()
    for k in list(PROBES):
        if PROBES[k][0]<now:PROBES.pop(k,None)
    while len(PROBES)>=32:PROBES.pop(next(iter(PROBES)))
    PROBES[key]=(now+900,fingerprint(actor,connection),tools)
    return dict(probe=key,tools=summary(tools),transport=connection.get("transport"),
                protocol=connection.get("protocol","streamable_http"),duration_ms=elapsed)


def verified(actor,connection,ticket):
    cached=PROBES.get(txt(ticket,"连接测试",48,False))
    need(cached and cached[0]>=time.monotonic() and cached[1]==fingerprint(actor,connection),
         "请先测试当前地址和凭据，再保存服务。",409)
    return cached[2]


def validate(tool,args):
    schema=tool["spec"]["schema"]
    props=schema.get("properties",{})
    required=schema.get("required",[])
    need(isinstance(args,dict) and len(config.serialize(args).encode())<=48000,"请精简 MCP 请求参数。")
    need(isinstance(props,dict) and isinstance(required,list) and all(isinstance(k,str) and k in args for k in required),
         "MCP 参数不完整，请核对工具定义。")
    if schema.get("additionalProperties") is False:
        need(set(args)<=set(props),"MCP 参数包含未声明字段。")
    return args
