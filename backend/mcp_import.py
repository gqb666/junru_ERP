"""Normalize the same MCP connection for import, probe, storage and calls."""
from __future__ import annotations

import json
import re
from urllib.parse import urlsplit

from .core import Rule, need
from .remote_mcp import endpoint

TRANSPORTS = {"sse","http","https","streamable_http","streamable-http","streamablehttp"}
RESERVED = {"host","cookie","set-cookie","content-length","transfer-encoding","connection",
            "proxy-authorization","proxy-connection","accept-encoding","mcp-session-id","upgrade"}


def fields(headers, token=""):
    need(isinstance(headers, dict) and len(headers) <= 32, "请使用 JSON 对象填写请求头。",422,"MCP_JSON")
    clean = {}
    seen = set()
    for key, value in headers.items():
        need(isinstance(key,str) and re.fullmatch(r"[a-zA-Z0-9_.-]{1,96}",key)
             and isinstance(value,str) and 0 < len(value) <= 4096 and value.isascii() and value.isprintable(),
             "请核对请求头名称与内容。",422,"MCP_JSON")
        lower = key.lower()
        need(lower not in seen and lower not in RESERVED, "请求头重复或由系统管理。",422,"MCP_JSON")
        seen.add(lower)
        if lower == "authorization":
            if re.fullmatch(r"Bearer [!-~]+", value, re.I) and not token:
                token = value[7:]
            else:
                # Preserve non-Bearer schemes (Basic, ApiKey, Token, etc.) as a raw header.
                clean[key] = value
        elif lower not in ("content-type","accept"):
            clean[key] = value
    return token,clean


def _strip_jsonc(raw: str) -> str:
    return re.sub(r"(?m)^\s*//[^\n]*$", "", raw)


def parse(value):
    if isinstance(value,str):
        try:
            value=json.loads(_strip_jsonc(value))
        except (ValueError,TypeError):
            raise Rule("MCP JSON 格式无效。",422,"MCP_JSON") from None
    need(isinstance(value,dict),"请输入有效的 MCP JSON 配置。",422,"MCP_JSON")
    # Accept Claude/Cursor (mcpServers), VS Code (servers), OpenCode (mcp),
    # or a single server object {name?, url, headers?}.
    mapping = value.get("mcpServers") or value.get("servers") or value.get("mcp")
    if mapping is None and any(k in value for k in ("url", "serverUrl", "baseUrl")):
        fallback = str(value.get("name") or urlsplit(str(value.get("url") or value.get("serverUrl") or value.get("baseUrl"))).hostname or "mcp").strip()
        mapping = {fallback: value}
    need(isinstance(mapping,dict) and 0 < len(mapping) <= 64,
         "请输入包含 mcpServers / servers / mcp 或单个 url 的 MCP JSON。",422,"MCP_JSON")
    result=[]
    for name,raw in mapping.items():
        need(isinstance(name,str) and 1<=len(name.strip())<=80 and isinstance(raw,dict),
             "MCP 服务项格式无效。",422,"MCP_JSON")
        address = raw.get("url") or raw.get("serverUrl") or raw.get("baseUrl")
        need(isinstance(address,str),"当前仅支持远端 HTTP(S)/SSE MCP（需要 url）；本地 stdio command 暂不支持直接接入。",422,"MCP_JSON")
        url = endpoint(address)
        parsed = urlsplit(url)
        protocol = raw.get("transport") or raw.get("type")
        if isinstance(protocol,dict):
            protocol = protocol.get("type")
        protocol = str(protocol or ("sse" if parsed.path.rstrip("/").endswith("/sse") else "streamable_http")).casefold()
        need(protocol in TRANSPORTS, "仅支持 Streamable HTTP 与 SSE。",422,"MCP_TRANSPORT")
        token, headers = fields(raw.get("headers", {}))
        result.append(dict(name=name.strip(),url=url,token=token,headers=headers,
                           transport="sse" if protocol=="sse" else parsed.scheme))
    return result
