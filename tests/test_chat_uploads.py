"""Private attachments and the user's instruction remain separate in all assistants."""
import pytest
from sqlalchemy import select
from backend import db,shop_agent
from backend.models import Provider
from test_agent import provider,fn,ask
from test_commerce import platform
from test_shop_agent import shop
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
