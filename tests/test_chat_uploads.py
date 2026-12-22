"""Private attachments and the user's instruction remain separate in all assistants."""
import base64
import pytest
from sqlalchemy import select
from backend import db,shop_agent,chat_uploads
from backend.models import Provider,Draft,uid
from test_agent import provider,fn,ask,post
from test_commerce import platform
from test_shop_agent import shop
from test_agent_space import AGENT,save,change
from test_store_analytics import allow3
from test_assistant import ORDER_FIELDS,EXAMPLE
from test_skill_grants import grant


def upload(web,name,text):
    res=web.c.post('/api/work/upload',files={'file':(name,text.encode('utf8'),'text/plain')})
    assert res.status_code==200,res.text[:120]
    return res.json()['file_id']


@pytest.mark.parametrize("is_shop",[True,False])
def test_two_documents_in_requested_order_do_not_escape_turn(web,platform,provider,is_shop):
    if is_shop:allow3(web)
    query=shop if is_shop else ask
    root="/api/chat/1688/" if is_shop else "/api/chat/"
    ids=[upload(web,"第一份.csv","店铺,数量\n甲,5"),upload(web,"第二份.md","第二份资料共七项")]
    question="请对照这两份文件，计算差额。"
    provider.reply(fn("read_file",attachment=2),fn("read_file",attachment=1))
    provider.reply("相差两项。")
    message=query(web,question,file_ids=ids)
    assert message["type"]=="done",message
    assert provider.requests[0]["messages"][-1]["content"]==question
    tools=provider.tools(0)
    assert "read_file" in tools and not {"list_files","download_file"}&tools
    fn_def=next(t["function"] for t in provider.requests[0]["tools"] if t["function"]["name"]=="read_file")
    assert fn_def["parameters"]["required"]==["attachment"] and "file_id" not in str(fn_def)
    assert [f["data"]["text"] for f in provider.facts()]==["第二份资料共七项","店铺,数量\n甲,5"]
    assert all(i not in str(provider.requests) for i in ids)
    ui=web.c.get(root+"history").json()["threads"][0]["messages"][0]
    assert [r["name"] for r in ui["attachments"]]==["第一份.csv","第二份.md"]
    assert "第二份资料共七项" not in str(ui) and not any(i in str(ui) for i in ids)
    step=next(r for r in ui["steps"] if r.get("tool")=="read_file")
    detail=web.c.post(root+"step",json=dict(turn=step["inspect"],step=step["id"])).json()
    assert detail["result"]["characters"]==len("第二份资料共七项") and "第二份资料共七项" not in str(detail)
    provider.reply("请重新附上文件。")
    query(web,"还能读文件吗",thread_id=message["thread_id"])
    assert "read_file" not in provider.tools() and "第二份资料共七项" not in str(provider.requests[-1])


def test_attachments_are_bound_to_current_actor_and_grant(web,platform,provider):
    allow3(web)
    fid=upload(web,"不可跨账号.txt","private document")
    shop(web,"查一下",status=422,file_ids=[fid,fid])
    shop(web,"查一下",status=422,file_id=fid,file_ids=[fid])
    web.use("P01")
    shop(web,"查一下",status=404,file_ids=[fid])
    web.launch()
    grant(web,users={"P01":{"files":False}})
    web.use("P01")
    shop(web,"查一下",status=403,file_ids=[fid])
    assert not provider.requests


def test_cannot_address_unselected_files_or_shelf(web,provider,platform):
    allow3(web)
    a=upload(web,"本轮.txt","selected")
    b=upload(web,"其他.txt","not-selected")
    for raw in (dict(file_id=b),dict(attachment=2)):
        provider.reply(fn("read_file",**raw))
        result=shop(web,"核对文件",file_ids=[a])
        assert result["type"]=="error" and "not-selected" not in str(result)
    assert b not in str(provider.requests)


@pytest.mark.parametrize("is_shop",[False,True])
def test_image_only_goes_to_vision_model_and_not_history(web,provider,is_shop):
    query=shop if is_shop else ask
    image="data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jRZkAAAAASUVORK5CYII="
    if is_shop:shop(web,"图里是什么",image=image,status=422)
    with db.Session.begin() as s:s.scalar(select(Provider)).vision=True
    provider.reply("已查看图片。")
    msg=query(web,"请核对图上的月份",image=image,image_name="截图.png")
    assert msg["type"]=="done" and msg["attachments"]==[dict(name="截图.png",kind="image")]
    prompt=provider.requests[-1]["messages"][-1]["content"]
    assert prompt[0]["text"]=="请核对图上的月份" and prompt[1]["image_url"]["url"]==image
    assert image not in str(msg)
    provider.reply("收到。")
    query(web,"知道了",thread_id=msg["thread_id"])
    assert image not in str(provider.requests[-1])


def test_entry_keeps_instruction_and_document_separate_before_confirmation(web,scripted_model):
    scripted_model.reply=dict(kind="order",records=[ORDER_FIELDS])
    policy=web.state()["model"]
    count=len(web.state()["orders"])
    draft=web.parse("请按签约日期录单",file_text=EXAMPLE,consent=True,
                    policy=[policy["id"],policy["version"],policy["provider_version"]])
    payload=scripted_model.calls[-1][-1]["content"]
    assert payload.index("请按签约日期录单")<payload.index(EXAMPLE)
    assert draft["status"]=="待确认" and len(web.state()["orders"])==count


def enable_vision():
    with db.Session.begin() as s:s.scalar(select(Provider)).vision=True


def photo(image=b"\x89PNG\r\n\x1a\nsample",mime="png"):
    return f"data:image/{mime};base64,"+base64.b64encode(image).decode("ascii")


JPEG=b"\xff\xd8\xff\xe0preview\xff\xd9"
SOURCES=[photo(),photo(b"\xff\xd8\xff\xe0second\xff\xd9","jpeg"),photo(b"RIFF0000WEBPthird","webp")]


def stage(web,key,source,channel="chat",expect=200,**opts):
    body=dict(key=key,name="image.png",image=source,channel=channel)
    if channel!="entry":body["preview"]=photo(JPEG,"jpeg")
    result=web.post("chat/upload-image",body|opts,expect)
    return result.get("id")


@pytest.mark.parametrize("channel",["chat","agent1688"])
@pytest.mark.parametrize("custom",[False,True])
def test_mixed_photos_and_files_preserve_order_and_private_thumbnails(web,platform,provider,channel,custom):
    if channel=="agent1688":allow3(web)
    enable_vision()
    actor=save(web,AGENT|dict(channel=channel)) if custom else None
    profile=actor["id"] if actor else ""
    key=uid()
    ids=[stage(web,key,x,channel) for x in SOURCES]
    docs=[upload(web,"一.csv","数据甲"),upload(web,"二.md","数据乙")]
    refs=[{"image_id":ids[0]},{"file_id":docs[0]},{"image_id":ids[1]},{"image_id":ids[2]},{"file_id":docs[1]}]
    provider.reply(fn("read_file",attachment=2),fn("read_file",attachment=1))
    provider.reply("已逐张核对。")
    send=shop if channel=="agent1688" else ask
    base="chat/1688/" if channel=="agent1688" else "chat/"
    result=send(web,"按顺序核对",profile=profile,key=key,attachments=refs)
    assert result["type"]=="done",result
    assert all(i not in chat_uploads._PENDING for i in ids)
    assert len(provider.requests)==2
    for r in provider.requests:
        msg=next(m for m in r["messages"] if m["role"]=="user")["content"]
        assert msg[0]==dict(type="text",text="按顺序核对")
        assert [p["image_url"]["url"] for p in msg[1:]]==SOURCES
        assert "图片1、文档1（CSV）、图片2、图片3、文档2（MD）" in r["messages"][0]["content"]
        assert "preview" not in str(msg) and photo(JPEG,"jpeg") not in str(r)
    assert [e["data"]["text"] for e in provider.facts()]==["数据乙","数据甲"]
    attachments=result["attachments"]
    assert [e["name"] for e in attachments]==["image.png","一.csv","image.png","image.png","二.md"]
    assert [e["kind"] for e in attachments]==["image","csv","image","image","md"]
    urls=[e["preview"] for e in attachments if e["kind"]=="image"]
    assert len(set(urls))==3
    assert not any(i in str(result) for i in [*ids,*docs,*SOURCES])
    history=web.c.get("/api/"+base+"history",params={"profile":profile}).json()
    assert history["threads"][0]["messages"][0]["attachments"]==attachments
    assert "base64," not in str(history)
    for url in urls:
        response=web.c.get(url)
        assert response.status_code==200 and response.content==JPEG
        assert response.headers["content-type"]=="image/jpeg" and response.headers["cache-control"]=="no-store"
    with db.Session() as s:
        doc=s.get(Draft,urls[0].split("/")[-2])
        assert not any(i in str(doc.result) for i in [*SOURCES,base64.b64encode(JPEG).decode()])
    prefix,_,query=urls[0].partition("?")
    document_url=prefix.rsplit("/",1)[0]+"/1"+("?"+query if query else "")
    assert web.c.get(document_url).status_code==404
    provider.reply("已收到。")
    send(web,"继续",profile=profile,thread_id=result["thread_id"])
    assert not any(i in str(provider.requests[-1]) for i in [*SOURCES,"/thumbnail/"])
    web.use("S01")
    assert web.c.get(urls[0]).status_code in (403,404)
    web.launch()
    if custom:
        assert web.c.get(urls[0].split("?")[0]).status_code==404
        change(web,actor,"agent","disable")
        assert web.c.get(urls[0]).status_code==403
    web.post(base+"delete",{"id":result["thread_id"]})
    with db.Session() as s:assert s.get(Draft,urls[0].split("/")[-2]).result is None
    if not custom:assert web.c.get(urls[0]).status_code==404


def test_photo_requests_can_exceed_ingress_size_together(web,provider):
    enable_vision()
    key=uid()
    # Two originals each fit the existing per-file limit but exceed the HTTP envelope together.
    images=[photo(b"\x89PNG\r\n\x1a\n"+letter*3000000) for letter in (b"x",b"y")]
    refs=[{"image_id":stage(web,key,source)} for source in images]
    provider.reply("核对完成")
    result=ask(web,"两张图",key=key,attachments=refs)
    assert result["type"]=="done" and [v["size"] for v in result["attachments"]]==[3000008]*2
    assert [x["image_url"]["url"] for x in provider.requests[0]["messages"][-1]["content"][1:]]==images


def test_staged_image_belongs_to_one_actor_request_and_channel(web,provider,platform):
    enable_vision()
    allow3(web)
    key=uid()
    ident=stage(web,key,SOURCES[0])
    refs=[{"image_id":ident}]
    post(web,key=uid(),attachments=refs,status=404)
    shop(web,key=key,attachments=refs,status=404)
    post(web,key=key,attachments=refs+refs,status=422)
    post(web,key=key,attachments=refs,image=SOURCES[1],status=422)
    post(web,key=key,attachments=[dict(file_id="x",image_id=ident)],status=422)
    web.use("S01")
    post(web,key=key,attachments=refs,status=404)
    web.launch()
    assert not provider.requests
    provider.reply("收到了。")
    ask(web,key=key,attachments=refs)
    assert ident not in chat_uploads._PENDING
    post(web,key=uid(),attachments=refs,status=404)


def test_photo_validation_and_no_vision_or_file_grant(web,provider):
    key=uid()
    stage(web,key,SOURCES[0],expect=422)
    enable_vision()
    for data in ("https://example.org/image.png",photo(b"RIFFnot-webp","webp"),photo(b"\xff\xd8\xff","png"),"data:image/jpeg;base64,@"):
        stage(web,key,data,expect=422)
    stage(web,key,SOURCES[0],preview=SOURCES[0],expect=422)
    stage(web,key,SOURCES[0],name="x"*256,expect=422)
    grant(web,users={"S01":{"files":False}})
    web.use("S01")
    stage(web,key,SOURCES[0],expect=403)
    assert not provider.requests


def test_abandoned_batch_does_not_clear_another_upload(web,provider):
    enable_vision()
    key=uid()
    first=stage(web,key,SOURCES[0])
    second=stage(web,key,SOURCES[1])
    other_key=uid()
    other=stage(web,other_key,SOURCES[2])
    request=dict(key=key,channel="chat")
    web.use("S01")
    web.post("chat/discard-images",request)
    assert first in chat_uploads._PENDING
    web.launch()
    web.post("chat/discard-images",request)
    assert first not in chat_uploads._PENDING and second not in chat_uploads._PENDING
    assert other in chat_uploads._PENDING
    chat_uploads.discard(other)
    post(web,key=other_key,attachments=[{"image_id":other}],status=404)
    assert not provider.requests


def test_entry_multiple_images_documents_keep_consent_and_draft(web,scripted_model):
    enable_vision()
    scripted_model.reply=dict(kind="order",records=[ORDER_FIELDS])
    model=web.state()["model"]
    key=uid()
    ids=[stage(web,key,source,"entry") for source in SOURCES]
    count=len(web.state()["orders"])
    request=dict(key=key,text="按合同录单",file_texts=[EXAMPLE,"合同第二页"],image_ids=ids,
                 kind="order",month="2027-09",policy=[model["id"],model["version"],model["provider_version"]])
    web.post("assistant/parse",request,422)
    assert not scripted_model.calls
    result=web.post("assistant/parse",request|{"consent":True})
    assert result["status"]=="待确认" and len(web.state()["orders"])==count
    prompt=scripted_model.calls[0][-1]["content"]
    assert prompt[0]["text"].index(EXAMPLE)<prompt[0]["text"].index("合同第二页")
    assert [p["image_url"]["url"] for p in prompt[1:]]==SOURCES
    assert all(x not in str(result) for x in [*SOURCES,*ids])
    assert web.post("assistant/parse",request|{"consent":True})["id"]==result["id"]
    assert len(scripted_model.calls)==1
