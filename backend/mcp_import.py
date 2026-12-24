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
            need(not token and re.fullmatch(r"Bearer [!-~]+",value,re.I),
                 "Authorization 请使用 Bearer 访问密钥，避免重复填写。",422,"MCP_AUTH")
            token = value[7:]
        elif lower not in ("content-type","accept"):
            clean[key] = value
    return token,clean


def parse(value):
    if isinstance(value,str):
        try:
            value=json.loads(value)
        except (ValueError,TypeError):
            raise Rule("MCP JSON 格式无效。",422,"MCP_JSON") from None
    need(isinstance(value,dict) and isinstance(value.get("mcpServers"),dict)
         and 0 < len(value["mcpServers"]) <= 64,
         "请输入包含 mcpServers 的标准 MCP JSON。",422,"MCP_JSON")
    result=[]
    for name,raw in value["mcpServers"].items():
        need(isinstance(name,str) and 1<=len(name.strip())<=80 and isinstance(raw,dict),
             "MCP 服务项格式无效。",422,"MCP_JSON")
        address = raw.get("url") or raw.get("serverUrl") or raw.get("baseUrl")
        need(isinstance(address,str),"导入远端 MCP 服务需要 URL。",422,"MCP_JSON")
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
