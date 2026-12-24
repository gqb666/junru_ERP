"""No live stores, providers, histories or customer data."""
from datetime import date
from io import BytesIO
from types import SimpleNamespace

import pytest
from openpyxl import load_workbook

from backend import chat, inquiry_overlap as overlap, shop_agent, query_runtime
from backend.core import Rule
from test_agent import fn, provider
from test_commerce import platform
from test_shop_agent import shop
from test_store_analytics import allow3, STORES

QUESTION="帮我查一下上个月，三个店询盘重复率，就是同一个客户在其他店也询盘了。制作一个excel"


def compare(start="2026-11-01", end="2026-11-30", *, buyers="shared", view="overlap", stores=STORES):
    return dict(stores=list(stores), start=start, end=end, view=view, buyers=buyers)


def readonly_report(web,provider,monkeypatch,question,*,start="2026-11-01",end="2026-11-30"):
    """Exercise the legacy seven-tab report as a member with no script permission."""
    original=overlap.ai_access.permitted
    with monkeypatch.context() as scope:
        scope.setattr(overlap.ai_access,"permitted",lambda u,t:t!="run_python" and original(u,t))
        provider.reply(fn("batch_shop_data", inquiries=compare(start,end), export="跨店询盘重复率"))
        provider.reply(f"{start} 至 {end}，重复率 100.00%。")
        return shop(web,question)


def test_real_graph_full_month_to_private_file(web,platform,provider,monkeypatch):
    allow3(web)
    monkeypatch.setattr(chat,"day",lambda:"2026-12-23")
    result=readonly_report(web,provider,monkeypatch,QUESTION)
    assert result["type"]=="done",result["events"][-2:]
    assert len(provider.requests)==2 and "batch_shop_data" in provider.tools(0)
    assert "create_workbook" in provider.tools() and "execute_script" not in provider.tools()
    body="".join(x["text"] for x in result["events"] if x["type"]=="delta")
    assert "2026-11-01 至 2026-11-30" in body and "100.00%" in body and len(body)<750
    assert [x["tool"] for x in result["steps"] if x.get("tool")]==["batch_shop_data"]
    assert provider.facts()[0]["data"]["reads"]==90
    assert query_runtime._stores==0
    source,=result["sources"]
    assert source["tool"]=="create_workbook"
    response=web.c.get("/api/work/files/"+source["file_id"])
    book=load_workbook(BytesIO(response.content),data_only=True)
    assert len(book.sheetnames)==7
    assert book["取数核对"].max_row==93
    assert [c.value for c in book.worksheets[0][4]][1:6]==[5,5,1,3,0]
    assert book.worksheets[0]["D4"].number_format=="0.00%"
    assert len(book["全部买家"]["C4"].value.splitlines())==30
    assert book["跨店买家"].max_row==8 and book.active.title=="跨店买家"
    assert all("13800000000" not in str(row) and "请问有现货" not in str(row)
               for sheet in book for row in sheet.values)
    msg=web.c.get("/api/chat/1688/history").json()["threads"][0]["messages"][0]
    assert msg["answer"]==body and msg["sources"]==result["sources"]


def test_intersections_and_repeated_days():
    a,b,c=STORES
    req=overlap.Request(STORES,date(2026,11,1),date(2026,11,2),True)
    def sample(store,day,keys,crm=()):
        return overlap.Sample(store,"2026-11-0"+str(day),set(keys),set(crm),True,True)
    report=overlap.Report(req,[sample(a,1,"AB","A"),sample(a,2,"AC"),sample(b,1,"AD"),
           sample(b,2,"B"),sample(c,1,"a","A"),sample(c,2,[])])
    assert report.total==5 and report.repeated==2 and report.all_stores==1
    assert list(report.breakdown())==[(a,3,2),(b,3,2),(c,2,1)]
    assert report.sheets()[2].rows[0][2:5]==[2,4,.5]
    assert "40.00%" in report.answer()


def test_denial_and_partial_sources(web,platform,provider,monkeypatch):
    allow3(web)
    monkeypatch.setattr(overlap.mi,"customers",lambda *a:({},False))
    out=readonly_report(web,provider,monkeypatch,"2026年11月 三店询盘重合率，导出Excel")
    assert out["type"]=="done"
    assert "不能据此确定全期" in str(provider.facts()) and "已核样本" in str(out) and "已核样本" in out["sources"][0]["title"]
    def deny(*a):raise Rule("权限已变更",403,"FORBIDDEN")
    monkeypatch.setattr(overlap.mi,"customers",deny)
    blocked=readonly_report(web,provider,monkeypatch,QUESTION)
    assert blocked["type"]=="error" and "权限已变更" in blocked["message"]
    assert len(web.c.get("/api/work/files").json()["items"])==1 and query_runtime._stores==0


def test_explicit_period_and_scope_are_verified():
    today=date(2027,1,3)
    turn=SimpleNamespace(shop=True,shop_names=STORES,allowed={shop_agent.DETAIL})
    req=overlap.request(turn,compare("2026-12-01","2026-12-31"),True,today)
    assert req.period=="2026-12-01 至 2026-12-31"
    assert "无法计算" in overlap.Report(req,[]).answer()
    req=overlap.request(turn,compare("2026-12-01","2026-12-16",stores=STORES[1:]),False,today)
    assert req.days==16 and req.stores==STORES[1:] and not req.export
    with pytest.raises(Rule):
        overlap.request(turn,compare(stores=(STORES[0],"其他店")),False,today)
    with pytest.raises(Rule):
        overlap.request(turn,compare(end="2030-02-01"),False,today)
    turn.shop=False
    with pytest.raises(Rule):
        overlap.request(turn,compare(),False,today)


def test_even_exact_old_trigger_does_not_run_before_model(web,platform,provider):
    allow3(web)
    provider.reply("请确认是否使用上月数据。")
    answer=shop(web,QUESTION)
    assert answer["type"]=="done" and len(provider.requests)==1
    assert not platform.calls and not answer["sources"]
    assert "batch_shop_data" in provider.tools()


def test_safe_source_retry():
    def timeout(*args):
        calls.append(1)
        if len(calls)==1:raise Rule("忙",502,"CONNECTOR_BUSY")
        return [],True
    calls=[]
    assert overlap.read_source(timeout,None,"2026-11-01")==([],True)
    assert len(calls)==2


@pytest.mark.parametrize("period",["11月1日到11月30日","2026年11月1日至30日","11.1-11.30","2026-11-01至2026-11-30"])
def test_date_ranges(period):
    assert overlap.window(period,date(2026,12,23))==(date(2026,11,1),date(2026,11,30))


def test_unknown_store_does_not_become_zero():
    a,b=STORES[:2]
    request=overlap.Request((a,b),date(2026,11,1),date(2026,11,1),False)
    report=overlap.Report(request,[overlap.Sample(a,"2026-11-01",{"Buyer"},set(),True,True),
                                   overlap.Sample(b,"2026-11-01",set(),set(),False,False)])
    assert report.sheets()[1].rows[1][1:]==[None]*4
    assert report.sheets()[2].rows[0][2:]==[None]*5
    assert "已核样本" in report.answer()
