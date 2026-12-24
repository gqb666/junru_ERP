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
from cloud import runner,workbook_review
from test_worktools import SHOP as STORE,issued
from test_identity import agent
from test_agent import provider,fn,ask

def test_shop_contract_has_no_raw_provider_or_legacy_control(web):
    assert set(SHOP)=={"list_1688_stores",*("shop_1688_"+k for k in merchant.SPECS)}
    state=web.state()
    assert {a["id"] for a in state["work"]["store_actions"]}==set(merchant.SPECS)
    for k,op in merchant.SPECS.items():
        tool="shop_1688_"+k
        schema=TOOLS[tool]["inputSchema"]
        assert "store" in schema["required"] or k in merchant.COMPARE
        assert not {"ak","body","params","apiPath","dataSource","shop_id","loginId","command","provider"}&set(schema["properties"])
        assert TOOLS[tool]["annotations"]["readOnlyHint"] and TOOLS[tool]["annotations"]["openWorldHint"]
        assert not any(x in op.provider for x in ("submit","delete","apply","execute","update","oauth","publish"))
        with pytest.raises(ValueError):check(tool,{"store":STORE,"connectorId":"wrong"})
    web.use("F01")
    assert not web.state()["work"]["store_actions"]

def test_skill_discovery_respects_actual_token_grant(web,monkeypatch):
    key="1688-shop-crm-customer-filter"
    row=dict(id=key,title="筛选",mode="dependency",guide="测试",summary="客户筛选",category="1688",tools=[])
    monkeypatch.setattr(playbooks,"index",lambda:{key:row})
    # Keep this legacy catalog test independent from the unified next-1688 hub.
    from backend import skill_hub
    monkeypatch.setattr(skill_hub,"scan",lambda **kwargs:[])
    a=issued(web,"playbooks");b=issued(web,"shop","playbooks")
    assert not agent(web,a,"load_skill",id=key)["tools"]
    approved=agent(web,b,"load_skill",id=key)
    assert "shop_1688_customers" in approved["tools"] and approved["mode"]=="mapped"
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
