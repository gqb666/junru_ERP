"""Business exports, cost denominators, MCP grants, files, charts and cloud boundaries."""
import base64
from io import BytesIO
import json
import pytest
from openpyxl import load_workbook
from backend import db,cloud,grids,operations,permissions,artifacts
from backend.models import User,uid
from backend.core import Rule
from agent.toolkit import TOOLS
from test_agent import provider,ask,post,fn
from test_identity import agent
M="2027-09"
SHOP="1688君如"

def issued(web,*scopes):
    return web.post("agent/token",dict(days=1,label="工作文件",scopes=list(scopes)))["token"]

def ad(web,**extra):
    return web.cmd("ad_save",**(dict(kind="ad",store=SHOP,start=M+"-01",end=M+"-07",tool="首位展示",spend="480.00",clicks=240,leads=12)|extra))

def test_ads_periods_and_contract_roi(web):
    web.use("P01")
    ad(web)
    ad(web,start=M+"-07",expect=409)
    ad(web,end="2027-10-01",expect=422)
    ad(web,clicks=1.8,expect=422)
    ad(web,tool="搜索展播",spend="360",clicks=160,leads=0)
    web.cmd("ad_save",kind="plan",store=SHOP,month=M,target=40,unit_goal="90",budget="1000",platform_fee="260",
            ad_discount="100",platform_discount="0",phone_leads=10,wangwang_leads=30)
    state=web.state()
    board=state["ad_monitor"]
    assert len(board["rows"])==2 and len(board["stages"])==1
    assert board["rows"][0]["lead_cost"] is None or board["rows"][1]["lead_cost"] is None
    assert board["totals"]==dict(spend=84000,clicks=400,leads=12,cpc=210,lead_cost=7000,ctr=.03,
        target=40,budget=100000,completion=.3,variance=-.16,unit_goal=9000,cost_gap=2000,platform_fee=26000)
    paid=next(r for r in state["online"]["stores"] if r["label"]==SHOP)
    assert paid["net_cost"]==100000 and paid["full_cost"]==2750 and paid["ad_cost"]==2100
    assert paid["platform_count"]==40 and paid["progress"]==1
    assert not web.state("2027-10")["ad_monitor"]["rows"]
    r=board["rows"][0]
    ad(web,tool=r["tool"],id=r["id"],version=r["version"],spend="240")
    ad(web,tool=r["tool"],id=r["id"],version=r["version"],expect=409)
    web.cmd("ad_void",id=r["id"],version=2)
    assert len(web.state()["ad_monitor"]["rows"])==1
    web.use("S01")
    assert "ad_monitor" not in web.state()
    ad(web,expect=403)
    web.post("work/export",dict(module="ads",month=M),403)

def test_roi_and_unclassified_values_are_not_invented():
    view=dict(users=[dict(id="S",name="销")],inquiries=[
      dict(store=SHOP,date=M+"-03",owner_id="S",status=k,phone_mask="***") for k in ("有效","重复","无效")])
    order=dict(channel="1688",category="首购",amount=100000,signed_on=M+"-07",owner_id="S",
               deal=dict(extra=dict(store=SHOP,rate="30")),changes=[dict(effective_on="2027-10-01",amount=-20000)])
    view["contract_orders"]=[order,order|dict(category="复购",amount=50000,changes=[]),order|dict(channel="线下开发")]
    rows=[dict(kind="plan",store=SHOP,month=M,platform_fee=2000,ad_discount=500),dict(kind="ad",store=SHOP,month=M,spend=8500)]
    report=operations.online(view,rows,M,{"view_online","view_ads","view_contracts","view_inquiries"})
    total=report["totals"]
    assert total["roi"]==4.5 and total["new_roi"]==3 and total["sales"]==150000 and total["net_cost"]==10000
    assert total["effective"]==1 and total["duplicates"]==1 and total["orders"]==2
    assert report["comparisons"][0]["sales"] is None
    assert "net_cost" not in report["sellers"][0] and len(report["weeks"])==1
    assert operations.online(view,rows,"2027-10",{"view_contracts"})["totals"]["sales"]==-20000
    order["deal"]["extra"].pop("rate")
    assert operations.online(view,rows,M,{"view_ads","view_contracts"})["totals"]["roi"] is None
    assert "sales" not in operations.online(view,rows,M,{"view_ads","view_inquiries"})["totals"]

def test_sheets_native_formats_and_scope(web):
    ad(web,note="=1+1")
    for module in ["inquiries","clients","sales","cash","deals","plans","insights","approval","drafts",
                   "ads","online","files","stores","agents","skills","staff","audit","models","permissions","assistant_access"]:
        r=web.c.post("/api/work/export",json=dict(module=module,month=M))
        assert r.status_code==200,(module,r.status_code)
        book=load_workbook(BytesIO(r.content),keep_links=False)
        for tab in book:
            assert tab.freeze_panes and tab.auto_filter.ref
            assert all(c.data_type!="f" for row in tab for c in row)
        if module=="ads":
            assert len(book.sheetnames)==6 and book.worksheets[0]["E4"].value==480
            assert book["广告来源明细"]["C4"].value==480
            assert book.worksheets[0]["K4"].value=="=1+1" and book.worksheets[2]._charts
    web.use("F01")
    for table in ("online","details","daily","permissions","inquiries","models","staff"):
        web.post("work/export",dict(module=table,month=M),403)
    web.post("work/tool",dict(tool="create_workbook",args=dict(dataset="daily",month=M)),403)
    book=load_workbook(BytesIO(web.c.post("/api/work/export",json=dict(module="cash",month=M)).content))
    assert all("线上" not in str(cell.value) for tab in book for row in tab for cell in row)

def test_file_controls_and_mcp_chart(web):
    tok=issued(web,"files")
    bad=issued(web)
    agent(web,bad,"write_file",403,name="report.md",content="example")
    agent(web,tok,"write_file",422,name="../a.txt",content="example")
    agent(web,tok,"write_file",422,name="test.exe",content="example")
    a=agent(web,tok,"write_file",name="数据.md",content="hello\nworld")
    b=agent(web,tok,"write_file",name="数据.md",content="下一版")
    assert a!=b and agent(web,tok,"read_file",file_id=a["file_id"])["text"]=="hello\nworld"
    params=dict(title="转化趋势",columns=["月份","数量"],rows=[["8月",15],["9月",20]],x="月份",y="数量",kind="line")
    info=agent(web,tok,"draw_chart",**params)
    ident=info["file_id"]
    doc=web.c.get("/api/work/files/"+ident+"/preview").json()
    assert doc["chart"]["points"][0]["value"]==15
    raw=agent(web,tok,"download_file",file_id=ident)
    book=load_workbook(BytesIO(base64.b64decode(raw["base64"])))
    assert len(book.active._charts)==1 and book.active["B4"].value==15
    agent(web,tok,"draw_chart",422,**(params|dict(kind="pie",rows=[["负数",-1]])))
    assert agent(web,tok,"list_files")["total"]==3
    web.use("S02")
    assert web.c.get("/api/work/files/"+ident).status_code==404
    assert web.c.get("/api/work/files").json()["items"]==[]
    web.launch()
    web.post("work/remove",dict(id=ident))
    assert web.c.get("/api/work/files/"+ident).status_code==404

def test_external_inquiry_and_slip_only_create_drafts(web):
    web.use("P01")
    tok=issued(web,"intake")
    before=web.state()
    q=dict(request_id=uid(),account="模拟客户",platform=SHOP,owner_id="S01",team="一组",date=M+"-21")
    r=agent(web,tok,"create_inquiry_draft",**q)
    assert agent(web,tok,"create_inquiry_draft",**q)["replayed"]
    agent(web,tok,"create_inquiry_draft",409,**(q|dict(account="其他")))
    agent(web,tok,"create_slip_draft",request_id=uid(),placed_on=M+"-11",name="模拟单位",product="水箱",amount="12.00")
    after=web.state()
    assert len(after["drafts"])==len(before["drafts"])+2 and after["inquiries"]==before["inquiries"]
    draft=web.c.get("/api/drafts/"+r["draft_id"]).json()
    web.confirm(draft)
    assert len(web.state()["inquiries"])==len(before["inquiries"])+1

def test_chat_artifact_read_only_attachment(web,provider):
    a=web.post("work/tool",dict(tool="write_file",args=dict(name="来源.md",content="本月三组样例")) )
    provider.reply(fn("read_file"))
    provider.reply(fn("draw_chart",title="对比",columns=["区域","数量"],rows=[["一组",20],["二组",32]],kind="bar"))
    provider.reply("图表已经生成。")
    result=ask(web,"请读取文件，绘制柱状图",file_id=a["file_id"])
    assert "read_file" in provider.tools(0) and "list_files" not in provider.tools(0)
    assert a["file_id"] not in str(provider.requests)
    ref=next(x for x in result["sources"] if x.get("file_id"))
    assert web.c.get('/api/work/files/'+ref["file_id"]).content[:2]==b'PK'
    assert web.c.get('/api/chat/history').json()['threads'][0]["messages"][0]["sources"][-1]==ref
    provider.reply("你好")
    ask(web,"另一个问题")
    assert not {"list_files","read_file","download_file"}.intersection(provider.tools())

def test_cloud_and_store_scope_checked(web,monkeypatch):
    plain=issued(web)
    agent(web,plain,"run_python",403,code="print(1)")
    tok=issued(web,"shop","compute")
    agent(web,tok,"shop_1688_metrics",409,store=SHOP)
    agent(web,tok,"shop_1688_rank",422,store=SHOP,days=1)
    calls=[]
    def run(job):
        calls.append(job)
        if job["action"]=="bind":return dict(ok=True,configured=True)
        if job["action"]=="python":return dict(stdout="42",engine="cloud-python")
        return dict(ok=True,at="2027-09-15",data={"visitor":30})
    monkeypatch.setattr(cloud,'request',run)
    secret=uid()
    web.post("work/bind",dict(store=SHOP,ak=secret))
    report=agent(web,tok,"shop_1688_metrics",store=SHOP)
    assert json.loads(report["report_json"])=={"visitor":30} and secret not in json.dumps(web.state())
    assert agent(web,tok,"run_python",code="print(42)")["stdout"]=="42"
    assert calls[0]["store_key"]==calls[1]["store_key"]
    web.use("F01")
    web.post("work/tool",dict(tool="run_python",args=dict(code="print(1)")),403)
    web.post("work/tool",dict(tool="shop_1688_metrics",args=dict(store=SHOP)),403)

def test_wps_stage_import_previews_before_commit_and_omits_retired_sheet(web):
    from openpyxl import Workbook
    b=Workbook();b.active.title="广告九月停"
    target=b.create_sheet("广告9月  ")
    target.append(["8月投放监测表"])
    target.append(["日期","工具","消耗","点击次数","点击成本","询盘量","询盘转化率","询盘成本"])
    target.append(["9.1-9.7","全站推店",200,80,"=C3/D3","8 ","#REF!",None])
    target.append([None,"首位展示",50,"30 ",None,2])
    target.append([None,"总计",250,110,None,10])
    target.append(["8.8-8.14","联营",8,20,None,4])
    target.append(["9.8-9.14","联营","=C4",10,None,1])
    empty=b.create_sheet("备份");empty.sheet_state="hidden"
    buf=BytesIO();b.save(buf)
    def preview():
        reply=web.c.post("/api/work/ad-preview",params=dict(month=M,store=SHOP),files={"file":("ads.xlsx",buf.getvalue())})
        assert reply.status_code==200,reply.text[:60]
        return reply.json()
    out=preview()
    assert len(out["sheets"])==1 and len(out["rows"])==2 and len(out["warnings"])==2
    assert not web.state()["ad_monitor"]["rows"]
    rows=[r["record"] for r in out["rows"]]
    assert rows[0]["spend"]=="200.00" and rows[1]["end"]=="2027-09-07"
    web.cmd("ad_batch",month=M,confirmed=True,rows=rows+[rows[0]],expect=409)
    assert not web.state()["ad_monitor"]["rows"]
    web.cmd("ad_batch",month=M,confirmed=True,rows=rows)
    assert web.state()["ad_monitor"]["totals"]["leads"]==10 and not preview()["rows"]

def test_guide_library_permissions_and_merchant_flow(web,provider,monkeypatch):
    from backend import playbooks
    rows=[dict(id="ad-spend-planner",title="投放分析",summary="广告预算",category="投放",mode="mapped",tools=["ad_monitor"],guide="核对成本。"),
          dict(id="external-report",title="依赖",summary="需要专用账号",category="经营",mode="dependency",tools=[],guide="整理材料")]
    monkeypatch.setattr(playbooks,"index",lambda:{x["id"]:x for x in rows})
    plain=issued(web)
    agent(web,plain,"search_skills",403,query="投放")
    t=issued(web,"playbooks","shop")
    assert agent(web,t,"search_skills",query="预算")["total"]>=1
    assert agent(web,t,"load_skill",id="ad-spend-planner")["guide"]=="核对成本。"
    provider.reply(fn("ad_monitor",month=M));provider.reply("本月尚无投放记录。")
    r=ask(web,"广告消耗",skill="guide:ad-spend-planner")
    assert r["skill"]=="投放分析" and "核对成本。" in provider.requests[0]["messages"][0]["content"]
    assert provider.tools(0)=={"ad_monitor","draw_chart","create_workbook","write_file"}
    assert "agent" not in provider.facts()[0]["data"]
    web.use("F01")
    assert web.c.get("/api/work/playbooks").status_code==403
    post(web,skill="guide:ad-spend-planner",status=403)

def test_dates_and_read_only_official_commands(web,monkeypatch):
    tok=issued(web,"shop")
    secret=uid();jobs=[]
    def request(job):
        jobs.append(job)
        if job["action"]=="bind":return dict(ok=True,configured=True)
        return dict(ok=True,at="2026-12-19",data=dict(today=dict(spend=35,clicks=15,inquiries=4)))
    monkeypatch.setattr(cloud,"request",request)
    web.post("work/bind",dict(store=SHOP,ak=secret))
    result=agent(web,tok,"shop_1688_daily_ads",date="2026-12-18",store=SHOP)
    assert result["days"]==1 and result["date"]=="2026-12-18" and json.loads(result["report_json"])["today"]["spend"]==35
    assert jobs[-1]["date"]=="2026-12-18"
    agent(web,tok,"shop_1688_title",store=SHOP,item="123456")
    assert jobs[-1]["item"]=="123456"
    agent(web,tok,"shop_1688_product",422,store=SHOP,item="product name")
    assert "1688_enroll_submit_item" not in TOOLS