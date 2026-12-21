"""Only synthetic identifiers. The platform sometimes sends an escaped login ID."""
from base64 import b64encode
from urllib.parse import quote

import pytest

from backend import merchant_inquiries as inquiries,shop_agent,wangwang


def wrapped(name):
    return "LOGINID_"+b64encode(name.encode("utf-8")).decode("ascii")+"_LOGINID"


@pytest.mark.parametrize("name",["云海采购01","testBuyer_02","张三丰", "金属制品仓", "海边工厂123", "收货组-甲"])
def test_valid_account_names_are_preserved(name):
    encoded=wrapped(name)
    for field in (name,encoded,encoded.replace("=",""),quote(encoded,safe="")):
        assert wangwang.account(field)==name


@pytest.mark.parametrize("value",["","*",None,9001,"LOGINID_","LOGINID_test","LOGINID_@@_LOGINID",
    "LOGINID_%ZZ_LOGINID","LOGINID_/w==_LOGINID","LOGINID_dR==_LOGINID","LOGINID_eg===_LOGINID",
    wrapped("客户\n第二行"),wrapped(" 采购员"),wrapped("姓名***"),wrapped("匿名"),wrapped("a"*201),
    wrapped(wrapped("采购员"))])
def test_invalid_names_are_not_presented_as_searchable_accounts(value):
    assert not wangwang.account(value)


def test_store_chat_and_crm_use_one_exact_account(monkeypatch):
    day="2026-12-19"
    name="Demo采购A"
    dialogue=day+" 13:01:33 买家："+wrapped("普通文本")
    def batch(*args,**kwargs):
        return dict(total=1,hasMore=False,returnedCount=1,inquiries=[
            dict(dialogueComplete=True,idx="1",dialogueOffset=0,
                 inquiry_data=repr({"买家名":wrapped(name),"日期":"20261219","对话":dialogue}))])
    def provider(*args,**kwargs):
        return dict(success=True,total=2,pageNo=1,totalPage=1,
                    data=[dict(buyerNick=n,lastInquiryTime=day+" 13:01:33",id="999999999999999999")
                          for n in (name,name.lower())])
    monkeypatch.setattr(inquiries,"batch_data",batch)
    monkeypatch.setattr(inquiries,"trade_count",lambda *a:1)
    monkeypatch.setattr(inquiries.c,"rpc",provider)
    monkeypatch.setattr(inquiries.c,"verify_snapshot",lambda *a:None)
    link=dict(key="shop",generation="1")
    previews={}
    args=dict(date=day)
    data=inquiries.details(link,"店铺",args,previews,original=True)
    assert [(r[0],r[7]) for r in data["rows"]]==[(name,"对话和 CRM"),(name.lower(),"仅 CRM")]
    assert previews[name]["messages"][0]["text"]==wrapped("普通文本")
    for value in (name,wrapped(name)):
        report=inquiries.message_report(link,"店铺",args|dict(buyer_id=value))
        assert report["rows"][0][0]==name and report["rows"][0][-1]==wrapped("普通文本")
    restricted=inquiries.details(link,"店铺",args)
    assert name not in str(restricted) and "LOGINID_" not in str(restricted)


def test_historical_shop_reply_links_only_names_on_its_verified_page():
    name="采购员张三"
    raw=wrapped(name)
    unrelated=wrapped("其他文本")
    msg=dict(answer=f"账号 `{raw}`，备注 `{unrelated}`",masked=raw,question=raw,
             sources=[dict(tool=shop_agent.DETAIL,stores=["1688君如"],period="2026-12-19",buyer=raw)],
             prior=dict(calls=[[shop_agent.DETAIL,dict(store="君如",date="2026-12-19",buyer_ids=[raw],buyer_id=raw)]]))
    shop_agent.buyer_links(msg)
    assert msg["answer"]==f"账号 `{name}`，备注 `{unrelated}`"
    assert msg["question"]==raw and msg["masked"]==name
    assert msg["sources"][0]["buyer"]==name and msg["sources"][0]["buyers"]==[name]
    assert msg["prior"]["calls"][0][1]["buyer_ids"]==[name]
