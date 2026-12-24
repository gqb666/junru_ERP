"""Safe import of Claude Desktop/Cursor style MCP JSON."""
from __future__ import annotations
import json
from urllib.parse import urlsplit
from .core import Rule, need

def parse(value):
    if isinstance(value,str):
        try:value=json.loads(value)
        except (ValueError,TypeError):raise Rule("MCP JSON 格式无效。",422,"MCP_JSON") from None
    need(isinstance(value,dict) and isinstance(value.get("mcpServers"),dict) and value["mcpServers"],"请输入包含 mcpServers 的标准 MCP JSON。",422,"MCP_JSON")
    result=[]
    for name,raw in value["mcpServers"].items():
        need(isinstance(name,str) and 1<=len(name)<=80 and isinstance(raw,dict),"MCP 服务项格式无效。",422,"MCP_JSON")
        url=raw.get("url") or raw.get("serverUrl") or raw.get("baseUrl")
        need(isinstance(url,str),f"MCP 服务 {name} 缺少 URL。",422,"MCP_JSON")
        parsed=urlsplit(url)
        need(parsed.scheme in ("http","https") and parsed.hostname and not parsed.username and not parsed.password,
             "MCP URL 仅支持公开 HTTP/HTTPS 地址。",422,"MCP_URL")
        headers=raw.get("headers",{})
        need(isinstance(headers,dict) and all(isinstance(k,str) and isinstance(v,str) for k,v in headers.items()),"MCP headers 格式无效。",422,"MCP_JSON")
        transport=str(raw.get("transport") or raw.get("type") or ("sse" if parsed.path.endswith("/sse") else "streamable_http")).casefold()
        need(transport in ("sse","http","https","streamable_http","streamable-http"),"不支持的 MCP transport。",422,"MCP_TRANSPORT")
        token=headers.get("Authorization","") or headers.get("authorization","")
        if token.lower().startswith("bearer "):token=token[7:]
        result.append(dict(name=name,url=url,transport="sse" if transport=="sse" else "https" if parsed.scheme=="https" else "http",token=token,headers={k:v for k,v in headers.items() if k.lower() not in ("authorization","x-api-key")}))
    return result
