"""The store UI, API, CLI and MCP all use the same approved command vocabulary."""
from io import BytesIO
import json
import base64
import pytest
from openpyxl import Workbook,load_workbook
from agent import merchant
from agent.extended_schemas import SHOP
from agent.toolkit import TOOLS,check
from backend import cloud,playbooks,db
from backend.models import Workspace
from cloud import runner,install_more,install_shop,workbook_review
from test_worktools import SHOP as STORE,issued
from test_identity import agent
from test_agent import provider,fn,ask

def test_all_declared_actions_have_pinned_cli_and_matching_schema():
    assert len(merchant.SPECS)==39
    assert merchant.REVISIONS=={merchant.CORE:install_shop.REV,**{k:v["rev"] for k,v in install_more.MANIFEST.items()}}
    assert set(SHOP)=={"list_1688_stores",*("shop_1688_"+k for k in merchant.SPECS)}
    for k,op in merchant.SPECS.items():
        flags=merchant.options(k)
        payload={"store":STORE}
        if flags["days"]:payload["days"]=30
        if flags["item"]:payload["item"]="12345"
        if flags["keyword"]:payload["keyword"]="管道"
        if flags["device"]:payload["device"]="WIRELESS"
        if flags["date"]:payload["date"]="2027-09-30"
        tool="shop_1688_"+k
        check(tool,payload)
        assert set(payload)==set(TOOLS[tool]["inputSchema"]["properties"])
        line=merchant.argv(dict(action=k,**payload))
        assert line[0]==op.command and all(not x.startswith("-") for x in line[2::2])
        assert not any(part in op.command for part in ("submit","configure","attr_add","apply","oauth","publish"))
    assert merchant.argv(dict(action="product",item="42"))==["alibaba.1688.get.offer.data","--offer_id","42"]
    assert merchant.argv(dict(action="abnormal",device="WIRELESS"))[-1]=="APP"
    assert merchant.argv(dict(action="trade_index",device="WIRELESS"))[-1]=="WIRELESS"
    assert merchant.argv(dict(action="traffic_trend",date="2027-03-01"))[-2:]==["--days","7"]
    with pytest.raises(ValueError):merchant.argv(dict(action="product_search",keyword="--help"))
    with pytest.raises(ValueError):merchant.argv(dict(action="top_paid",days=1))

def test_crm_never_returns_customer_rows_or_contact_info(tmp_path,monkeypatch):
    args=merchant.argv(dict(action="crm_inquiries",date="2026-12-31"))
    filters=json.loads(args[args.index("--filters")+1])
    assert [x["value"] for x in filters]==["2026-12-31 00:00:00","2027-01-01 00:00:00"]
    assert [x["op"] for x in filters]==[">=","<"]
    assert "--raw" not in args
    monkeypatch.setattr(runner,"ROOT",tmp_path)
    base=tmp_path/"bind"/"store-example"/"workspace"/".1688-AK"
    base.mkdir(parents=True);(base/".ak_store.json").touch()
    result=dict(recordCount=7,items=[dict(buyer_nick="用户代称",phone="不要显示")])
    monkeypatch.setattr(runner,"execute_read",lambda *a:json.dumps(dict(success=True,data=result)))
    data=runner.store_job(dict(action="crm_inquiries",store_key="store-example"))["data"]
    assert data["当日咨询客户数"]==7 and "items" not in data and "不要显示" not in str(data)
    result["recordCount"]=-1
    assert not runner.store_job(dict(action="crm_inquiries",store_key="store-example"))["ok"]

def test_store_coverage_and_token_capabilities(web,monkeypatch):
    events=[]
    def request(job):
        if job["action"]=="bind":return dict(configured=True)
        events.append(job)
        return dict(ok=True,data=dict(values=[1,2]),at="2026-12-08T09:00:00+08:00")
    monkeypatch.setattr(cloud,"request",request)
    web.post("work/bind",dict(store=STORE,ak="DemoStoreForSimulatedTestingOnly0000"))
    token=issued(web,"shop")
    state=web.state()
    assert len(state["work"]["store_actions"])==39
    assert all(x["category"] for x in state["mcp_catalog"])
    for row in state["work"]["store_actions"]:
        k=row["id"]
        args={"store":STORE}
        if row["date"]:args["date"]="2026-12-19"
        if row["days"]:args["days"]=30
        if row["item"]:args["item"]="1354"
        if row["keyword"]:args["keyword"]="测试"
        if row["device"]:args["device"]="PC"
        data=agent(web,token,"shop_1688_"+k,**args)
        assert events[-1]["action"]==k
        assert data["days"]==(30 if row["days"] else 1 if row["date"] else 0)
        assert json.loads(data["report_json"])["values"]==[1,2]
    agent(web,token,"shop_1688_traffic_trend",422,store=STORE,date="2026-11-31")
    agent(web,token,"shop_1688_product_search",422,store=STORE,keyword="--help")
    agent(web,token,"shop_1688_crm_inquiries",422,store=STORE,date="2026-12-08",filters="[]")
    assert len(events)==39
    web.use("F01")
    assert not web.state()["work"]["store_actions"]

def test_skill_discovery_respects_actual_token_grant(web,monkeypatch):
    key="1688-shop-crm-customer-filter"
    row=dict(id=key,title="筛选",mode="dependency",guide="测试",summary="客户筛选",category="1688",tools=[])
    monkeypatch.setattr(playbooks,"index",lambda:{key:row})
    a=issued(web,"playbooks");b=issued(web,"shop","playbooks")
    assert not agent(web,a,"load_skill",id=key)["tools"]
    approved=agent(web,b,"load_skill",id=key)
    assert "shop_1688_crm_inquiries" in approved["tools"] and approved["mode"]=="mapped"
    assert not agent(web,a,"search_skills",query=key)["items"][0]["tools"]
    assert not row["tools"]

def sample_book():
    book=Workbook();ws=book.active;ws.title="汇总"
    ws["A1"]="=正常!A1";ws["A2"]="=缺失!C3";ws["A3"]="='明细停'!A1"
    ws["A4"]="=#REF!";ws["A5"]='="#REF!"';ws["A6"]="=未列示!B3"
    book.create_sheet("正常")["A1"]=5
    book.create_sheet("明细停")["A3"]="=#REF!"
    hidden=book.create_sheet("未列示");hidden.sheet_state="hidden";hidden["A5"]="=#REF!"
    out=BytesIO();book.save(out)
    return out.getvalue()

def test_workbook_lint_skips_retired_tabs_but_counts_references(tmp_path):
    def check_cli(key,folder,name):
        doc=load_workbook(folder/name)
        assert key=="workbook" and doc.sheetnames==["汇总","正常"]
        return json.dumps(dict(status="success",summary=dict(errors=0,warnings=0,infos=0),issues=[]))
    d=workbook_review.inspect(sample_book(),tmp_path,check_cli)["review"]
    assert d["sheets"]==2 and d["skipped"]==2 and d["formulas"]==6
    assert d["errors"]==2 and d["warnings"]==2 and not d["truncated"]
    assert {r[1]:r[2] for r in d["issues"]}=={"汇总!A2":"F_MISSING","汇总!A3":"F_OFF","汇总!A4":"F_REF","汇总!A6":"F_OFF"}

def test_workbook_lint_chat_and_download(web,provider,monkeypatch,tmp_path):
    def answer(job):
        assert job["entry"]=="workbook" and "file_id" not in job
        lint=lambda *args:json.dumps(dict(status="success",summary=dict(errors=0,warnings=0,infos=0),issues=[]))
        return dict(ok=True,engine="accio-cli",network=False,entry="workbook",**workbook_review.review(job,tmp_path,lint))
    monkeypatch.setattr(cloud,"request",answer)
    raw=sample_book()
    inp=web.c.post("/api/work/upload",files={"file":("原文件.xlsx",raw)}).json()
    provider.reply(fn("accio_workbook_check"));provider.reply("检查完成。")
    result=ask(web,"请检查这个文件",file_id=inp["file_id"])
    assert "accio_workbook_check" in provider.tools(0) and "accio_inquiry_files" not in provider.tools(0)
    assert "2 项错误" in str(provider.requests) and "明细停" not in str(provider.requests)
    ref=result["sources"][0]["file_id"]
    assert inp["file_id"] not in str(provider.requests) and ref not in str(provider.requests)
    assert web.c.get("/api/work/files/"+inp["file_id"]).content==raw
    doc=load_workbook(BytesIO(web.c.get("/api/work/files/"+ref).content))
    assert doc["检查明细"]["E4"].value=="=缺失!C3"
    assert not any(c.data_type=="f" for sheet in doc for row in sheet for c in row)
    a=issued(web,"native")
    agent(web,a,"accio_workbook_check",403,file_id=inp["file_id"])
    b=issued(web,"native","files")
    got=agent(web,b,"accio_workbook_check",file_id=inp["file_id"])
    assert "2 项错误" in got["summary"]