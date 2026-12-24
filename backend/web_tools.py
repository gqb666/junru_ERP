"""Native public web search and fetch tools.

External pages are untrusted evidence.  They are fetched outside the project
shell, with DNS/IP checks at every hop, bounded responses, and no credentials
or cookies.  Callers still pass the result through the normal Evidence layer.
"""
from __future__ import annotations

from html.parser import HTMLParser
import ipaddress
import json
import os
import re
import socket
from urllib.parse import parse_qs, urljoin, urlsplit

import httpx

from .core import Rule, need

TOOLS = {"web_search", "web_fetch"}
MAX_RESPONSE = 4 * 1024 * 1024
TIMEOUT = httpx.Timeout(15.0, connect=5.0)


def _public_addresses(host: str, port: int | None = None) -> list[tuple]:
    try:
        addresses = socket.getaddrinfo(host, port or 443, type=socket.SOCK_STREAM)
    except OSError:
        raise Rule("网页地址无法解析。", 422, "WEB_ADDRESS") from None
    if not addresses:
        raise Rule("网页地址没有可用地址。", 422, "WEB_ADDRESS")
    for item in addresses:
        address = ipaddress.ip_address(item[4][0])
        if (not address.is_global or address.is_loopback or address.is_private
                or address.is_link_local or address.is_reserved or address.is_multicast
                or address.is_unspecified):
            raise Rule("为保护内网，不能访问该网页地址。", 403, "WEB_SSRF")
    return addresses


def validate_url(value: str) -> str:
    need(isinstance(value, str) and len(value) <= 2048, "网页地址无效。", 422, "WEB_ADDRESS")
    parsed = urlsplit(value.strip())
    need(parsed.scheme in ("http", "https") and parsed.hostname and not parsed.username and not parsed.password,
         "只支持公开 HTTP 或 HTTPS 网页地址。", 422, "WEB_ADDRESS")
    host = parsed.hostname.casefold()
    need(host not in ("localhost", "localhost.localdomain"), "不能访问本机地址。", 403, "WEB_SSRF")
    try:
        port = parsed.port
    except ValueError:
        raise Rule("网页端口无效。", 422, "WEB_ADDRESS") from None
    need(port in (None, 80, 443), "网页端口不在允许范围内。", 403, "WEB_SSRF")
    _public_addresses(host, port or (443 if parsed.scheme == "https" else 80))
    return parsed.geturl()


def _request(url: str, *, params=None, headers=None) -> tuple[str, httpx.Response]:
    current = validate_url(url)
    with httpx.Client(timeout=TIMEOUT, trust_env=False, follow_redirects=False,
                      headers={"User-Agent": "JunruWorkspace/4.3"}) as client:
        for _ in range(4):
            parsed = urlsplit(current)
            _public_addresses(parsed.hostname, parsed.port or (443 if parsed.scheme == "https" else 80))
            response = client.get(current, params=params if _ == 0 else None, headers=headers)
            if response.status_code not in (301, 302, 303, 307, 308):
                if len(response.content) > MAX_RESPONSE:
                    raise Rule("网页内容超过大小限制。", 413, "WEB_TOO_LARGE")
                response.raise_for_status()
                return current, response
            location = response.headers.get("location")
            need(location, "网页重定向地址缺失。", 422, "WEB_ADDRESS")
            destination = validate_url(urljoin(current, location))
            if headers and urlsplit(destination).netloc != parsed.netloc:
                raise Rule("搜索服务地址已变更。", 502, "WEB_REDIRECT")
            current = destination
    raise Rule("网页重定向次数过多。", 422, "WEB_REDIRECT")


def result_url(value):
    """Keep the public page URL, not the provider redirect or embedded credentials."""
    if not isinstance(value, str) or not value.strip() or len(value)>2048:
        return ""
    try:
        parsed = urlsplit(value)
        if parsed.hostname in ("duckduckgo.com", "html.duckduckgo.com") and parsed.path.startswith("/l/"):
            value = parse_qs(parsed.query).get("uddg", [""])[0]
            parsed = urlsplit(value)
        if parsed.scheme in ("http", "https") and parsed.hostname and not parsed.username and not parsed.password:
            return parsed.geturl()
    except ValueError:
        return ""
    return ""


def _json_results(payload, source):
    rows = payload.get("results", []) if isinstance(payload, dict) else []
    result = []
    if not isinstance(rows, list):
        raise ValueError("Invalid search provider payload")
    for row in rows[:20]:
        if not isinstance(row, dict):
            continue
        url = result_url(row.get("url") or row.get("link"))
        title = row.get("title") or row.get("name")
        if url and isinstance(title, str) and title.strip():
            result.append(dict(title=title[:300], url=url[:2048], snippet=str(row.get("snippet") or row.get("content") or "")[:1000],
                               source=source, published_at=str(row.get("published_at") or row.get("datePublished") or row.get("date") or "")[:64]))
    return result


def _provider(query: str, count: int, freshness: str):
    providers = [
        ("bocha", os.getenv("BOCHA_API_KEY")),
        ("tavily", os.getenv("TAVILY_API_KEY")),
        ("serper", os.getenv("SERPER_API_KEY")),
        ("bing", os.getenv("BING_SEARCH_API_KEY")),
    ]
    for name, key in providers:
        if not key:
            continue
        try:
            if name == "bocha":
                url = "https://api.bochaai.com/v1/web-search"
                validate_url(url)
                body = {"query": query, "count": count, "summary": True}
                if freshness:
                    body["freshness"] = freshness
                with httpx.Client(timeout=TIMEOUT, trust_env=False) as client:
                    response = client.post(url, headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"}, json=body)
                response.raise_for_status()
                payload = response.json()
                values = payload["data"]["webPages"]["value"]
                return _json_results(dict(results=[dict(title=x.get("name"), url=x.get("url"), snippet=x.get("snippet"),
                                                        datePublished=x.get("datePublished")) for x in values if isinstance(x, dict)]), "bocha")
            if name == "tavily":
                url = "https://api.tavily.com/search"
                with httpx.Client(timeout=TIMEOUT, trust_env=False) as client:
                    response = client.post(url, json={"api_key": key, "query": query, "max_results": count,
                                                      "topic": "general", "time_range": freshness or None})
                response.raise_for_status()
                return _json_results({"results":response.json()["results"]}, "tavily")
            if name == "serper":
                with httpx.Client(timeout=TIMEOUT, trust_env=False) as client:
                    response = client.post("https://google.serper.dev/search", headers={"X-API-KEY": key},
                                           json={"q": query, "num": count})
                response.raise_for_status()
                return _json_results(dict(results=response.json()["organic"]), "serper")
            if name == "bing":
                _, response = _request("https://api.bing.microsoft.com/v7.0/search",
                                       params={"q": query, "count": count, "freshness": freshness or None},
                                       headers={"Ocp-Apim-Subscription-Key": key})
                data=response.json()["webPages"]
                return _json_results(dict(results=data["value"]), "bing")
        except Exception:
            # A stale key or a transient provider error must not block the next provider.
            continue
    return None


class _DuckParser(HTMLParser):
    def __init__(self):
        super().__init__(); self.rows=[]; self.href=""; self.title=""; self.text=[]; self.in_result=False
    def handle_starttag(self, tag, attrs):
        attrs=dict(attrs)
        if tag == "a" and "result__a" in attrs.get("class", ""):
            self.in_result=True; self.href=attrs.get("href", ""); self.title=""; self.text=[]
    def handle_data(self, data):
        if self.in_result:self.text.append(data)
    def handle_endtag(self, tag):
        if tag == "a" and self.in_result:
            title=" ".join("".join(self.text).split())
            page = result_url(self.href)
            if page and title:
                self.rows.append(dict(title=title[:300],url=page,snippet="",source="duckduckgo",published_at=""))
            self.in_result=False


def search(query: str, count=8, freshness=""):
    need(isinstance(query, str) and 1 <= len(query.strip()) <= 500, "请提供搜索关键词。", 422, "WEB_QUERY")
    need(type(count) is int and 1 <= count <= 20, "搜索条数应在 1 到 20 之间。", 422, "WEB_QUERY")
    need(isinstance(freshness, str) and len(freshness) <= 20, "时间筛选无效。", 422, "WEB_QUERY")
    found=_provider(query.strip(), count, freshness)
    if found is not None:
        return dict(query=query.strip(),results=found[:count],source="configured_provider")
    try:
        _, response = _request("https://html.duckduckgo.com/html/", params={"q": query.strip()})
    except (httpx.HTTPError, OSError, TimeoutError, Rule) as exc:
        if isinstance(exc, Rule) and exc.status == 403:
            raise
        return dict(query=query.strip(),results=[],source="public_search_unavailable")
    parser=_DuckParser(); parser.feed(response.text[:MAX_RESPONSE])
    return dict(query=query.strip(),results=parser.rows[:count],source="duckduckgo")


class _TextParser(HTMLParser):
    SKIP={"script","style","noscript","svg","template"}
    def __init__(self):super().__init__();self.depth=0;self.title=[];self.parts=[];self.in_title=False
    def handle_starttag(self,tag,attrs):
        if tag in self.SKIP:self.depth+=1
        if tag=="title":self.in_title=True
    def handle_endtag(self,tag):
        if tag in self.SKIP and self.depth:self.depth-=1
        if tag=="title":self.in_title=False
    def handle_data(self,data):
        if self.in_title:self.title.append(data)
        elif not self.depth:
            value=" ".join(data.split())
            if value:self.parts.append(value)


def fetch(url: str, max_chars=12000):
    url=validate_url(url)
    need(type(max_chars) is int and 500 <= max_chars <= 50000, "网页正文长度应在 500 到 50000 之间。", 422, "WEB_FETCH")
    try:
        final,response=_request(url)
    except (httpx.HTTPError, OSError, TimeoutError) as exc:
        raise Rule("公开网页暂时无法访问，请稍后重试。",503,"WEB_UNAVAILABLE") from exc
    parser=_TextParser(); parser.feed(response.text[:MAX_RESPONSE])
    text="\n".join(parser.parts)
    need(text.strip(), "网页可访问，但没有可读取的正文。", 422, "WEB_NO_CONTENT")
    return dict(url=final,title=(" ".join("".join(parser.title).split()) or urlsplit(final).hostname)[:300],text=text[:max_chars],
                markdown=text[:max_chars],truncated=len(text)>max_chars,source="web_fetch")


def run(name, args):
    if name == "web_search":
        result = search(args.get("query",""),args.get("count",8),args.get("freshness",""))
        if result["source"] == "public_search_unavailable":
            raise Rule("搜索服务暂时不可用，未获得检索结果。", 503, "WEB_UNAVAILABLE")
        return result
    if name == "web_fetch": return fetch(args.get("url",""),args.get("max_chars",12000))
    raise Rule("不支持的网页工具。",404,"NOT_FOUND")
