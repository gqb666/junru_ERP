"""Rendering URLs are tied to a saved, visible reply. Network calls here are synthetic."""
import asyncio
import json

import httpx
import pytest

from backend import chat_media as media,config,remote_mcp
from backend.core import Rule
from test_agent import ask,provider
from test_agent_space import AGENT,change,save
from test_commerce import platform
from test_shop_agent import shop
from test_store_analytics import allow3

PHOTO="http://gallery.example.org:8082/i/2026/12/22/abc.jpg"
SECOND="https://cdn.example.org/photos/a(2).png?x=2&copy=1"
THIRD="https://cdn.example.org/%E5%90%9B%20%E5%A6%82.png"
ANSWER=f'厂区实拍一\n![厂区实拍]({PHOTO})\n\n厂区实拍二\n![细节]({SECOND} "车间")\n\n厂区实拍三\n![成品][三]\n\n[三]: <https://cdn.example.org/君 如.png>'
JPEG=b"\xff\xd8\xff\xdbphoto"


@pytest.fixture
def photos(monkeypatch):
    fetches=[]
    async def fake(url):
        fetches.append(url)
        return JPEG,"image/jpeg"
    monkeypatch.setattr(media,"load",fake)
    return fetches


def test_native_photo_handles_keep_original_reply_in_stream_and_history(web,provider,photos):
    provider.reply(ANSWER[:13],ANSWER[13:])
    turn=ask(web,"介绍一下你们工厂")
    system=provider.requests[-1]["messages"][0]["content"]
    assert "标准 Markdown" in system and "禁止输出原始 HTML、外链" not in system
    assert turn["body"]==ANSWER
    assert set(turn["media"])=={PHOTO,SECOND,THIRD}
    assert not photos
    message=web.c.get("/api/chat/history").json()["threads"][0]["messages"][0]
    assert message["answer"]==ANSWER and message["media"]==turn["media"]
    url=message["media"][PHOTO]
    assert url.startswith("/api/chat/image/") and "gallery" not in url
    response=web.c.get(url)
    assert response.status_code==200 and response.content==JPEG
    assert response.headers["content-type"]=="image/jpeg"
    assert response.headers["x-content-type-options"]=="nosniff" and response.headers["cache-control"]=="no-store"
    assert response.headers["cross-origin-resource-policy"]=="same-origin"
    assert web.c.get(url+"?shop=1").status_code==404
    assert web.c.get(url.rsplit("/",1)[0]+"/"+"a"*24).status_code==404
    assert web.c.get(url,headers={"sec-fetch-site":"cross-site"}).status_code==403
    web.use("S01")
    assert web.c.get(url).status_code==404
    web.launch()
    web.post("chat/delete",{"id":turn["thread_id"]})
    assert web.c.get(url).status_code==404
    assert photos==[PHOTO]


@pytest.mark.parametrize("channel",["chat","agent1688"])
def test_agent_profile_image_history_and_disabled_profile(web,provider,photos,platform,channel):
    allow3(web)
    assistant=save(web,AGENT|dict(channel=channel))
    provider.reply(ANSWER)
    send=shop if channel=="agent1688" else ask
    turn=send(web,"图片",profile=assistant["id"])
    assert turn["type"]=="done"
    assert "标准 Markdown" in provider.requests[-1]["messages"][0]["content"]
    api="/api/chat/"+("1688/" if channel=="agent1688" else "")
    saved=web.c.get(api+"history?profile="+assistant["id"]).json()["threads"][0]["messages"][0]
    assert saved["media"]==turn["media"]
    url=saved["media"][THIRD]
    assert web.c.get(url).status_code==200
    assert web.c.get(url.split("?")[0]).status_code==404
    change(web,assistant,"agent","disable")
    assert web.c.get(url).status_code==403
    assert photos==[THIRD]


def test_invalid_destinations_do_not_break_history_or_issue_fetches(web,provider,photos):
    answer="![协议](file:///private) ![脚本](javascript:alert) ![登录](http://user:pass@example.org/) ![地址](http://bad.example:65577/a)"
    provider.reply(answer)
    turn=ask(web,"资料")
    saved=web.c.get("/api/chat/history").json()["threads"][0]["messages"][0]
    assert "media" not in turn and "media" not in saved and saved["answer"]==answer
    assert not media.sources("[文档](https://example.com/doc)")
    assert not photos


def test_markdown_image_url_escapes_and_exact_queries():
    answer=r"![img](https://example.org/a\(b\).png?name=x&amp;copy=3&key=2) 和 ![img](https://example.org/a\(b\).png?name=x&amp;copy=3&key=2)"
    assert list(media.sources(answer))==["https://example.org/a(b).png?name=x&copy=3&key=2"]


def test_adjacent_photos_and_blockquote_reference():
    answer=f'![厂区]({PHOTO})![车间]({SECOND}) ![设备][三]\n\n> [三]: {THIRD}'
    assert list(media.sources(answer))==[PHOTO,SECOND,THIRD]


def test_deleted_while_fetching_never_serves_bytes(web,provider,monkeypatch):
    from backend import db
    from backend.models import Draft
    provider.reply(ANSWER)
    url=ask(web,"图文")["media"][PHOTO]
    async def deleted(_):
        with db.Session.begin() as s:
            doc=s.get(Draft,url.split("/")[-2])
            doc.kind="chat_removed"
        return JPEG,"image/jpeg"
    monkeypatch.setattr(media,"load",deleted)
    assert web.c.get(url).status_code==404


def test_image_pinned_origin_no_credentials_and_static_routes_only(monkeypatch,tmp_path):
    monkeypatch.setattr(media,"LOCAL_ROUTES",tmp_path/"chat-media.protected")
    config.write_private(media.LOCAL_ROUTES,json.dumps({"origins":{"http://gallery.example.org:8082":"/i/"}}).encode())
    fetched=[]
    async def resolve(url):
        assert url.host=="cdn.example.org"
        return "1.1.1.1"
    async def get(self,request):
        for header in ("cookie","authorization","referer","x-junru-edge"):
            assert header not in request.headers
        assert request.method=="GET"
        fetched.append((request.url.host,request.url.port,request.headers["Host"],request.extensions.get("sni_hostname")))
        return httpx.Response(200,headers={"content-type":"image/jpeg"},stream=httpx.ByteStream(JPEG))
    monkeypatch.setattr(remote_mcp,"resolve",resolve)
    monkeypatch.setattr(httpx.AsyncHTTPTransport,"handle_async_request",get)
    assert asyncio.run(media.load(PHOTO))==(JPEG,"image/jpeg")
    assert asyncio.run(media.load(SECOND))==(JPEG,"image/jpeg")
    assert fetched==[("127.0.0.1",8082,"gallery.example.org:8082",None),("1.1.1.1",None,"cdn.example.org","cdn.example.org")]
    for value in (PHOTO.replace("/i/","/admin/"),PHOTO+"?path=/",PHOTO.replace("/i/","/i/%2f/"),PHOTO+".svg"):
        with pytest.raises(Rule):asyncio.run(media.load(value))
    assert len(fetched)==2


@pytest.mark.parametrize("status,mime,data",[(301,"image/jpeg",JPEG),(403,"image/jpeg",JPEG),
                         (200,"image/jpeg",b"<html>"),(200,"text/html",JPEG),(200,"image/svg+xml",b"<svg/>"),
                         (200,"image/jpeg",JPEG+b"0"*(8*1024*1024))],ids=["redirect","denied","html","mismatch","svg","size"])
def test_bad_source_is_unavailable_and_never_embedded(monkeypatch,status,mime,data):
    async def wire(self,request):
        return httpx.Response(status,headers={"Content-Type":mime,"Location":"http://127.0.0.1/"},stream=httpx.ByteStream(data))
    async def resolve(url):return "1.1.1.1"
    monkeypatch.setattr(remote_mcp,"resolve",resolve)
    monkeypatch.setattr(httpx.AsyncHTTPTransport,"handle_async_request",wire)
    with pytest.raises(Rule) as err:asyncio.run(media.load(SECOND))
    assert err.value.code=="IMAGE_UNAVAILABLE"


def test_local_hosts_are_not_arbitrary_image_sources(monkeypatch):
    async def never(*args,**kwargs):raise AssertionError("unexpected fetch")
    monkeypatch.setattr(httpx.AsyncHTTPTransport,"handle_async_request",never)
    for source in ("http://127.0.0.1:8082/i/a.jpg","http://[::1]/a.png","http://169.254.169.254/foo"):
        with pytest.raises(Rule):asyncio.run(media.load(source))
