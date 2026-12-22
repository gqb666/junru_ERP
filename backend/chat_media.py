"""Same-origin image previews for Markdown in a user's saved chat replies."""
import asyncio
import html
import re
from urllib.parse import urlencode

import httpx
from . import config,inquiry_images,remote_mcp
from .core import need,Rule

LOCAL_ROUTES=config.HOME/"chat-media.protected"
_SLOTS=asyncio.Semaphore(6)
MISSING="这条消息没有可预览的图片。"
# Only index destinations. CommonMark/GFM rendering (including which images
# are actually displayed) is handled by the Markdown parser in the browser.
_DESTINATION=re.compile(r"(?:\]\(\s*|^(?:>\s*)* {0,3}\[[^]\n]+\]:\s*)(<?)(?=https?://)",re.I|re.M)


def destination(text,match):
    start=match.end()
    if match[1]:
        end=text.find(">",start)
        return text[start:end] if end>=0 else ""
    # Stop at this destination, even when several images share a line.
    # Parentheses inside a URL may be balanced or backslash-escaped.
    depth=0
    escape=False
    for i in range(start,len(text)):
        c=text[i]
        if escape:
            escape=False
            continue
        if c.isspace() or c in "<>" or c==")" and not depth:return text[start:i]
        if c=="\\":escape=True
        if c=="(":depth+=1
        if c==")":depth-=1
    return text[start:]


def sources(answer):
    if "![" not in answer:return {}
    urls={}
    for match in _DESTINATION.finditer(answer):
        raw=destination(answer,match)
        value=re.sub(r"\\([!-/:-@\[-\x60{-~])",r"\1",raw)
        # Markdown entities require a semicolon. Never decode e.g. '&copy=1'.
        value=re.sub(r"&(?:[A-Za-z0-9]+|#[0-9]+|#[xX][\da-fA-F]+);",lambda m:html.unescape(m[0]),value)
        if len(value)>8192 or "\\" in value or not value.isprintable():continue
        try:
            url=httpx.URL(value)
            if not url.host or url.userinfo or url.scheme not in ("http","https"):continue
            if url.port is not None and not 1<=url.port<=65535:continue
            urls[str(url)]=config.sign("chat.media",str(url))[:24]
        except (ValueError,httpx.InvalidURL,UnicodeError):
            continue
    return urls


def channel_query(shop,profile):
    query={}
    if shop:query["shop"]="1"
    if profile:query["profile"]=profile
    return "?"+urlencode(query) if query else ""


def public(answer,turn,shop,profile):
    media=sources(answer)
    if not media:return {}
    suffix=channel_query(shop,profile)
    return {"media":{src:f"/api/chat/image/{turn}/{key}{suffix}" for src,key in media.items()}}


def local_image(url):
    # A site may serve its own published HTTP image host on this machine.
    # Map only the configured static directory, never a user-chosen local URI.
    if url.scheme!="http" or not LOCAL_ROUTES.exists():return False
    origin=str(url.copy_with(path="/",query=None,fragment=None)).rstrip("/")
    prefix=config.read_secret(LOCAL_ROUTES)["origins"].get(origin)
    if not prefix:return False
    need(re.fullmatch(r"/(?:[a-zA-Z0-9_-]+/)+",prefix) and url.raw_path.startswith(prefix.encode())
         and re.fullmatch(rb"(?:[a-z0-9_-]+/)*[a-z0-9_-]+\.(?:jpe?g|png|gif|webp)",
                          url.raw_path[len(prefix):],re.I),MISSING,404)
    return True


async def load(source):
    """No caller headers, cookies, credentials, proxies or redirects on image requests."""
    try:
        url=httpx.URL(source).copy_with(fragment=None)
        need(url.scheme in ("http","https") and url.host and not url.userinfo,MISSING)
        async with _SLOTS,asyncio.timeout(20):
            address="127.0.0.1" if local_image(url) else await remote_mcp.resolve(url)
            transport=remote_mcp.BoundTransport(url,address)
            async with httpx.AsyncClient(transport=transport,trust_env=False,follow_redirects=False,timeout=12) as client:
                async with client.stream("GET",url,headers={"Accept":"image/jpeg,image/png,image/webp,image/gif",
                                                            "Accept-Encoding":"identity"}) as response:
                    need(response.status_code==200 and response.headers.get("content-encoding","identity")=="identity",MISSING)
                    data=await response.aread()
                    mime=inquiry_images.image_mime(data)
                    need(mime and mime==response.headers.get("content-type","").split(";")[0].strip().lower(),MISSING)
                    return data,mime
    except (Rule,OSError,ValueError,KeyError,httpx.HTTPError,httpx.InvalidURL):
        raise Rule("图片暂时无法预览，请打开原链接。",502,"IMAGE_UNAVAILABLE") from None
