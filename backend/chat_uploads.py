"""One-shot, in-process image uploads for a single chat turn or entry request."""
import asyncio
import base64
import re
from threading import Lock
from jsonschema import Draft202012Validator
from agent.extended_schemas import IMAGE_STYLE

from . import admin,ai_access,auth,db
from .core import Rule,need,only,require,txt
from .inquiry_images import image_mime
from .models import uid

# The gateway enforces a per-request body limit. Keep original photos only
# in memory between upload and consumption by the same account and turn.
_PENDING={}
_LOCK=Lock()
_CAPACITY=64*1024*1024
STYLE=Draft202012Validator({"type":"object","properties":IMAGE_STYLE,"additionalProperties":False})


def validate(image):
    need(isinstance(image,str) and len(image)<6500000,"请选择 4 MB 内的图片")
    prefix,_,payload=image.partition(",")
    need(prefix in ("data:image/jpeg;base64","data:image/png;base64","data:image/webp;base64"),
         "图片只支持 PNG、JPEG、WebP")
    try:raw=base64.b64decode(payload,validate=True)
    except ValueError:raise Rule("图片读取失败") from None
    mime=prefix.removeprefix("data:").removesuffix(";base64")
    need(len(raw)<=4*1024**2 and image_mime(raw)==mime,"图片格式或大小不符合要求")
    return len(raw)


def content(text,images):
    if not images:return text
    return [dict(type="text",text=text),*(dict(type="image_url",image_url=dict(url=image)) for image in images)]


def target(d):
    channel=d.get("channel")
    key=txt(d.get("key"),"请求号",96)
    need(channel in ("chat","agent1688","entry") and re.fullmatch("[-a-zA-Z0-9_]{8,96}",key),"请核对图片所属会话。")
    return channel,key


def check(req,d):
    with db.Session() as s:
        u=auth.current(req,s)
        only(d,("key","channel","image","name","preview","sheet_style"))
        channel,key=target(d)
        model,_=admin.effective(s,u)
        flags=ai_access.flags(u,model)
        if channel=="entry":
            require(u,"draft")
            ai_access.require_flag(u,"entry",model)
        else:
            need({"files","query","shop_chat" if channel=="agent1688" else "chat"}<=flags,
                 "此账号未开启图片读取。",403,"FORBIDDEN")
        need(model["mode"]=="remote" and model.get("vision"),"请先启用支持图片的模型。")
        owner=(u.id,u.auth_version,channel,key)
    name=txt(d.get("name") or "图片","图片名称",255)
    size=validate(d.get("image"))
    preview=d.get("preview","")
    need(isinstance(preview,str) and len(preview)<=65536,"缩略图读取失败。")
    if preview:
        need(channel!="entry" and preview.startswith("data:image/jpeg;base64,") and validate(preview),
             "缩略图读取失败。")
    style=d.get("sheet_style",{})
    need(STYLE.is_valid(style) and not (style and channel=="entry"),"表格样式不符合要求。")
    return owner,dict(name=name,size=size,image=d["image"],preview=preview,style=style)


def discard(key):
    with _LOCK:_PENDING.pop(key,None)


def cancel(req,d):
    only(d,("channel","key"))
    with db.Session() as s:
        u=auth.current(req,s)
        owner=(u.id,u.auth_version,*target(d))
    with _LOCK:
        for key in [i for i,v in _PENDING.items() if v[0]==owner]:_PENDING.pop(key)
    return {"ok":True}


async def stage(req,d):
    owner,photo=await asyncio.to_thread(check,req,d)
    handle=uid()
    with _LOCK:
        size=len(photo["image"])+len(photo["preview"])
        need(size+sum(v[2] for v in _PENDING.values())<=_CAPACITY,
             "待发送的图片较多，请稍后重试或分批发送。",413)
        _PENDING[handle]=(owner,photo,size)
    # Failed or interrupted sends cannot leave photos behind indefinitely.
    asyncio.get_running_loop().call_later(600,discard,handle)
    return {"id":handle}


def take(actor,version,channel,key,ids):
    need(isinstance(ids,list) and all(isinstance(i,str) for i in ids) and len(set(ids))==len(ids),
         "请核对所选图片。")
    owner=(actor,version,channel,key)
    with _LOCK:
        need(all(i in _PENDING and _PENDING[i][0]==owner for i in ids),
             "图片已失效，请重新发送。",404,"NOT_FOUND")
        return [_PENDING.pop(i)[1] for i in ids]
