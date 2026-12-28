"""Testing original requests, receipts, workflow barriers, dynamic tools and the shell bridge."""
import base64
from io import BytesIO
import json
import zlib

import pytest
from openpyxl import Workbook,load_workbook
from backend import cloud,project_shell,read_plan
from backend.core import Rule
from test_agent import provider,ask,fn
from test_shop_agent import shop
from test_task_journal import tasks
from test_commerce import platform
from test_agent_space import global_mcp,service,remote,SPEC,MCP
from test_store_analytics import allow3
import test_workflows as workflow


def finish(provider):
    provider.reply("任务已完成。")
    provider.reply("全部已完成。")


def test_missing_stores_after_replanning(web,provider,platform):
    allow3(web)
    items=[dict(title="核对"+s+"数据",proof="query",store=s) for s in ["君如","智洁","君梦"]]
    provider.reply(fn("task_plan",items=items))
    provider.reply(fn("shop_1688_inquiry_details",store="君如",date="2026-12-20"))
    provider.reply(fn("task_plan",items=items[:1]))
    finish(provider)
    out=shop(web,"核对君如、智洁、君梦三家店的经营情况")
    row=tasks(web)[0]
    assert out["type"]=="done" and row["status"]=="incomplete"
    assert [i["done"] for i in row["progress"]["plan"][:3]]==[True,False,False]
    assert not row["progress"].get("recipe")


def test_directory_does_not_fulfill_query_or_registry(web,provider,platform):
    allow3(web)
    provider.reply(fn("task_plan",items=[dict(title=t,proof="query") for t in ("查询店铺经营","工商核查")]))
    provider.reply(fn("list_1688_stores"))
    finish(provider)
    shop(web,"请查询授权店铺的经营情况和企业资料，提供结果")
    row=tasks(web)[0]
    assert row["status"]=="incomplete"
    assert not any(p["done"] for p in row["progress"]["plan"])


@pytest.mark.parametrize("items",[
    [],[dict(title="汇总表",proof="file",file="xlsx"),dict(title="明细表",proof="file",file="xlsx")],
    [dict(title="买家详情",proof="file",file="xlsx",sheets=["买家详情"],columns=["旺旺账号"])],
])
def test_missing_workbooks_and_fields(web,provider,platform,items):
    allow3(web)
    if items:provider.reply(fn("task_plan",items=items))
    provider.reply(fn("create_workbook",title="测试汇总",columns=["店铺","数量"],rows=[["测试店",1]]))
    finish(provider)
    out=shop(web,"将汇总和明细分别导出为两份独立的Excel文件" if len(items)!=1 else "导出买家详情 Excel")
    assert len([s for s in out["sources"] if s.get("file_id")])==1
    row=tasks(web)[0]
    if not items:
        assert row["status"]=="done"
    else:
        assert row["status"]=="incomplete" and not row["progress"]["plan"][-1]["done"]


def test_flow_does_not_advance_without_all_read_and_file_receipts(web,provider,platform):
    allow3(web)
    item=workflow.save(web,workflow.spec(channel="agent1688",steps=["查三家店的询盘明细并导出 Excel","整理报告"]))
    provider.reply(fn("shop_1688_inquiry_details",store="君如",date="2026-12-20"))
    finish(provider)
    job=workflow.run(web,item)
    assert job["status"]=="done" and job["progress"]==2,job
    assert "project_shell" not in provider.tools(0)


def test_runtime_discovered_readonly_mcp_and_model_generated_batch(web,provider,service,monkeypatch):
    global_mcp(web)
    provider.reply("列出工具。")
    ask(web,"核对可用工具")
    name,=[k for k in provider.tools() if k.startswith(remote.PREFIX)]
    program="import json\nprint(json.dumps([dict(name="+repr(name)+",arguments=dict(title=t)) for t in data]))"
    def execute(job):
        assert job["code"]==program and job["data"]==["甲","乙","甲"]
        return dict(stdout=json.dumps([dict(name=name,arguments=dict(title=t)) for t in job["data"]]))
    monkeypatch.setattr(cloud,"request",execute)
    provider.reply(fn(read_plan.NAME,code=program,data_json='["甲","乙","甲"]'))
    provider.reply("两个项目已查。")
    out=ask(web,"按项目名批量读取甲乙两个项目的进度")
    assert [r["tool"] for r in out["steps"] if r.get("tool")]==[read_plan.NAME,name,name]
    assert sorted(v[-1]["title"] for v in service)==["乙","甲"]
    assert MCP["token"] not in str(provider.requests)
    assert SPEC["name"] in str(tasks(web)[0]["progress"]["recipe"])


def test_batch_rejects_control_and_mcp_without_read_hint(web,provider,service,monkeypatch):
    monkeypatch.setitem(SPEC,"readonly",False)
    global_mcp(web)
    provider.reply("工具目录。")
    ask(web,"看看可用的项目工具")
    name,=[k for k in provider.tools() if k.startswith(remote.PREFIX)]
    malicious=[dict(name=name,arguments=dict(title="甲")),dict(name="project_shell",arguments=dict(command="pwd"))]
    monkeypatch.setattr(cloud,"request",lambda job:dict(stdout=json.dumps(malicious)))
    provider.reply(fn(read_plan.NAME,code="print(data)"))
    provider.reply("不能按这份清单批量调用。")
    ask(web,"核对项目")
    assert not service and not provider.facts()[-1]["success"]


def test_shell_verifies_project_output_and_pins(web,provider,monkeypatch):
    book=Workbook()
    book.active.append(["项目","数量"])
    book.active.append(["测试",12])
    target=BytesIO()
    book.save(target)
    def execute(job):
        assert job["action"]=="shell"
        raw=json.loads(zlib.decompress(base64.b64decode(job["payload"])))
        assert len(raw["environment"])==64 and raw["network"] is False and raw["repair"]
        assert "hosts" not in raw
        assert raw["outputs"]==["result.xlsx"]
        return dict(exit_code=0,network=False,installed=["openpyxl"],versions={"openpyxl":"openpyxl==3.1.5"},
                    files=[dict(name="result.xlsx",body=base64.b64encode(target.getvalue()).decode())],output="ok")
    monkeypatch.setattr(cloud,"request",execute)
    provider.reply(fn("project_shell",command="python main.py",outputs=["result.xlsx"]))
    provider.reply("测试结果已生成。")
    out=ask(web,"执行 Shell 命令并导出 Excel")
    assert not out.get("incomplete")
    file=out["sources"][0]["file_id"]
    assert load_workbook(BytesIO(web.c.get("/api/work/files/"+file).content)).active["B2"].value==12
    assert tasks(web)[0]["progress"]["recipe"]["versions"]==["openpyxl==3.1.5"]


def test_shell_auto_registers_worker_discovered_pptx_without_outputs(web,provider,monkeypatch):
    body=base64.b64encode(b"worker-discovered-pptx").decode()
    monkeypatch.setattr("backend.deliverables.check_files",lambda *args,**kwargs: [])
    monkeypatch.setattr("backend.office_files.contents",lambda *args,**kwargs: ["training"])
    def execute(job):
        raw=json.loads(zlib.decompress(base64.b64decode(job["payload"])))
        assert raw["outputs"]==[]
        return dict(exit_code=0,network=False,installed=[],versions={},
                    files=[dict(name="training.pptx",body=body)],output="created")
    monkeypatch.setattr(cloud,"request",execute)
    provider.reply(fn("project_shell",command="python build_ppt.py"))
    provider.reply("PPT 已生成并登记。")
    out=ask(web,"制作销售培训 PPT")
    assert not out.get("incomplete")
    assert out["sources"] and out["sources"][0]["file_kind"]=="pptx"


def test_repeated_shell_discovery_deduplicates_same_artifact(web,provider,monkeypatch):
    body=base64.b64encode(b"same-pptx").decode()
    monkeypatch.setattr("backend.deliverables.check_files",lambda *args,**kwargs: [])
    monkeypatch.setattr("backend.office_files.contents",lambda *args,**kwargs: ["training"])
    monkeypatch.setattr(cloud,"request",lambda job:dict(
        exit_code=0,network=False,installed=[],versions={},
        files=[dict(name="training.pptx",body=body)],output="created"))
    provider.reply(fn("project_shell",command="python build_ppt.py"))
    provider.reply(fn("project_shell",command="python build_ppt.py"))
    provider.reply("PPT 已完成。")
    out=ask(web,"制作销售培训 PPT")
    files=[s for s in out["sources"] if s.get("file_id")]
    assert len(files)==1 and files[0]["title"]=="training.pptx"


def test_missing_shell_word_output_keeps_delivery_partial():
    from types import SimpleNamespace
    from backend import deliverables

    turn=SimpleNamespace(task=SimpleNamespace(file_gaps={}))
    job=SimpleNamespace(name="project_shell",error=None,
                        data={"missing_outputs":["报告.docx"]},outputs=[])
    deliverables.observe(turn,job)
    assert turn.task.file_gaps=={"docx/报告.docx":"「报告.docx」文件未生成"}


def test_shell_raw_failure_is_left_for_model_judgment(web,provider,monkeypatch):
    attempts=iter([0,1])
    monkeypatch.setattr(cloud,"request",lambda job:dict(exit_code=next(attempts),network=False,output="test"))
    provider.reply(fn("project_shell",command="pwd"))
    provider.reply(fn("project_shell",command="false"))
    finish(provider)
    ask(web,"执行 Shell 命令")
    assert tasks(web)[0]["status"]=="done"


def test_shell_result_leaves_success_judgment_to_model():
    from backend import project_shell
    source=project_shell.__dict__["run"].__code__.co_names
    assert "passed" not in source


def test_package_and_public_address_constraints(monkeypatch):
    from backend import web_tools
    from cloud import https_relay

    assert project_shell.packages("python -m pip install openpyxl==3.1.5")==["openpyxl==3.1.5"]
    with pytest.raises(Rule):project_shell.packages("pip install --target=/tmp another")
    monkeypatch.setattr(https_relay.socket, "getaddrinfo", lambda *a, **kw: [(2,1,6,"",("93.184.216.34",443))])
    assert web_tools.validate_url("https://example.org/info") == "https://example.org/info"
    with pytest.raises(Rule):
        web_tools.validate_url("https://example.org@elsewhere.invalid/")
    with pytest.raises(ValueError):
        https_relay.destination(b"CONNECT example.org@elsewhere.invalid:443 HTTP/1.1")


def test_workflow_resumes_only_unfinished_instruction(web,provider,monkeypatch):
    from backend import chat
    calls=[]
    original=chat.query_one
    async def track(turn,name,args):
        calls.append(name)
        return await original(turn,name,args)
    monkeypatch.setattr(chat,"query_one",track)
    item=workflow.save(web,workflow.spec())
    provider.reply(fn("cash_summary",month="2026-12"))
    provider.reply(Rule("模拟临时中断",503))
    provider.reply("第一步已核对。")
    provider.reply("交接清单已完成。")
    job=workflow.run(web,item)
    assert job["status"]=="done" and job["progress"]==2,job
    assert calls==["cash_summary"]
    assert len(tasks(web))==2 and len({row["thread"] for row in tasks(web)})==1


def test_range_holes_cannot_be_filled_by_a_workbook(web,provider,platform):
    allow3(web)
    q="查君如、君梦两店 2026-12-19 至 2026-12-20 询盘明细"
    provider.reply(fn("shop_1688_inquiry_details",store="君如",date="2026-12-20"),
                   fn("shop_1688_inquiry_details",store="君梦",date="2026-12-19"))
    finish(provider)
    out=shop(web,q)
    assert not out.get("incomplete")


def test_new_mcp_discovered_via_unified_search(web,provider,service):
    global_mcp(web)
    provider.reply(fn("search_capabilities",query="项目资料"))
    provider.reply("目录已更新。")
    ask(web,"查找可用的项目资料接口")
    entry,=[i for i in provider.facts()[-1]["data"]["items"] if i["kind"]=="mcp"]
    assert entry["required"]==["title"] and entry["name"] in provider.tools()
    assert not service and MCP["token"] not in str(entry)
    provider.reply(fn(entry["name"],title="模拟工程"))
    provider.reply("已查询交付进度。")
    ask(web,"查模拟工程")
    assert len(service)==1


def test_no_shell_for_employee_by_default(web,provider):
    web.use("S01")
    provider.reply("未开通项目命令。")
    ask(web,"执行 Shell")
    assert "project_shell" not in provider.tools()


def test_legacy_pause_does_not_gain_shell_or_new_tools(web,provider,monkeypatch):
    from backend import db,task_journal,developer,capabilities
    from backend.models import TaskRun
    from test_agent import post
    from test_task_journal import resume
    old=task_journal.stamp
    additions={developer.SHELL,capabilities.NAME,read_plan.NAME}
    monkeypatch.setattr(task_journal,"stamp",lambda turn:old(turn,turn.allowed-additions))
    provider.reply(fn("cash_summary",month="2027-09"))
    provider.reply(Rule("模拟中断",503))
    assert post(web,"核对九月回款")[-1]["type"]=="error"
    monkeypatch.setattr(task_journal,"stamp",old)
    task,=tasks(web)
    with db.write() as (s,_):
        row=s.get(TaskRun,task["id"])
        data=task_journal.unseal(row.checkpoint)
        data.pop("runtime_version")
        row.checkpoint=task_journal.seal(data)
    provider.reply("沿用已核实结果。")
    assert resume(web,task)[-1]["type"]=="done"
    assert not additions.intersection(provider.tools()) and provider.facts()[0]["tool"]=="cash_summary"
