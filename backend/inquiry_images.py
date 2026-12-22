"""Load an image only from the selected message in an authorized conversation."""
import base64
import re
import time
from threading import BoundedSemaphore

import httpx

from .core import Rule,need

_IMAGE=re.compile(r"https://img\.alicdn\.com/[^\s\\?#]+\.(?:jpe?g|png|webp|gif)(?:\?[^\s\\#]*)?",re.I|re.ASCII)
_LIMIT=6*1024*1024
_slots=BoundedSemaphore(4)

def is_image(text):
    return (isinstance(text,str) and len(text)<=4096 and text.isascii() and text.isprintable()
            and _IMAGE.fullmatch(text.strip()) is not None)

def image_mime(data):
    if data.startswith(b"\xff\xd8\xff"):return "image/jpeg"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):return "image/png"
    if data.startswith((b"GIF87a",b"GIF89a")):return "image/gif"
    if data.startswith(b"RIFF") and data[8:12]==b"WEBP":return "image/webp"
    return None

def load(text):
    # No browser-supplied URLs, cookies, Accio credentials or redirects.
    need(is_image(text),"这条消息没有可预览的图片。",404,"NOT_FOUND")
    need(_slots.acquire(blocking=False),"正在加载其他图片，请稍后重试。",429)
    try:
        expiry=time.monotonic()+15
        with httpx.Client(trust_env=False,follow_redirects=False,timeout=8) as client:
            with client.stream("GET",text.strip(),headers={"Accept":"image/webp,image/jpeg,image/png,image/gif",
                                                         "Accept-Encoding":"identity"}) as response:
                need(response.status_code==200,"原图无法读取，链接可能已过期。",502)
                data=bytearray()
                for chunk in response.iter_raw(65536):
                    need(time.monotonic()<expiry,"图片加载超时，请稍后重试。",504)
                    need(len(data)+len(chunk)<=_LIMIT,"图片超过 6 MB，请查看消息中的原始链接。",413)
                    data.extend(chunk)
                mime=image_mime(data)
                need(mime and mime==response.headers.get("content-type","").split(";")[0].strip().lower(),
                     "该文件无法直接预览，请核对原始链接。",422)
                return {"mime":mime,"base64":base64.b64encode(data).decode("ascii")}
    except (httpx.HTTPError,httpx.InvalidURL,ValueError):
        raise Rule("图片暂时无法读取，请稍后重试。",502) from None
    finally:
        _slots.release()
