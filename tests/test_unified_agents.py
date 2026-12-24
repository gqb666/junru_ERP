"""One chat API for enterprise queries, project work, private inputs and delivery."""
from decimal import Decimal
from io import BytesIO
import json

import pytest
from openpyxl import load_workbook
from backend import cloud,db,developer,remote_mcp
from backend.core import Rule
from developer_fixture import fixed_job,REPORT,ANALYZE
from test_agent import ask,fn,post,provider
from test_agent_data import worker,EXPORT
from test_agent_space import AGENT,SKILL,MCP,SPEC,save,probe,service
from test_commerce import platform
from test_personal_workspace import add
from test_projects import detail,seed
from test_shop_agent import shop
from test_store_analytics import allow3
from test_task_journal import tasks,resume


def create(path="report.py",content=REPORT):
    return fn("project_edit",files=[dict(path=path,content=content,op="create")])


def test_original_conversation_lazily_uses_folder_and_real_python_stdin(web,provider,monkeypatch):
    monkeypatch.setattr(cloud,"request",fixed_job)
    folder=add(web,"对账")["id"]
    provider.reply(fn("cash_summary",month="2027-09"))
    provider.reply("九月回款已核对。")
    first=ask(web,"查九月回款",folder=folder)
    assert not first.get("project") and not web.c.get("/api/projects").json()["items"]
    provider.reply(fn("cash_summary",month="2027-09"),create(),
                   fn("project_command",command="python report.py",source="results"))
    provider.reply("脚本已执行。")
    second=ask(web,"再查一次，创建并运行 report.py，直接处理本次回款查询结果",folder=folder,thread_id=first["thread_id"])
    assert second["thread_id"]==first["thread_id"] and not second.get("incomplete")
    assert "九月回款已核对。" in str(provider.requests[-2]["messages"])
    assert set(developer.LABELS)|{"cash_summary","execute_script","create_workbook"}<=provider.tools()
    assert provider.facts()[-1]["data"]["output"].strip()=="received 328000.00"
    item,=web.c.get("/api/projects").json()["items"]
    assert item["id"]==second["project"] and item["folder"]==folder and item["version"]==2
    assert "328000" not in str(detail(web,item))
    provider.reply(fn("project_files",op="list"),fn("cash_summary",month="2027-09"))
    provider.reply("保留现有脚本。")
    third=ask(web,"继续核对，保留脚本",thread_id=first["thread_id"])
    assert third["project"]==item["id"] and third["thread_id"]==first["thread_id"]
    assert "report.py" in str(provider.facts()[0]) and provider.facts()[1]["data"]["net_received"]=="328000.00"
    history,=web.c.get("/api/chat/history").json()["threads"]
    assert history["id"]==first["thread_id"] and len(history["messages"])==3


@pytest.mark.parametrize("custom",[False,True])
def test_shop_data_project_script_and_real_workbook_in_the_original_channel(web,provider,platform,worker,monkeypatch,custom):
    allow3(web)
    compute=cloud.request
    monkeypatch.setattr(cloud,"request",lambda job:fixed_job(job) if job["action"]=="project" else compute(job))
    profile=save(web,AGENT|dict(channel="agent1688",content="按店铺核对投放。"))["id"] if custom else ""
    provider.reply(fn("shop_1688_ad_compare",start="2026-12-14",end="2026-12-20"))
    provider.reply(create("ads.py",ANALYZE))
    provider.reply(fn("project_command",command="python ads.py",source="results",as_tables=True))
    provider.reply(fn("execute_script",source="current",code=EXPORT))
    provider.reply("已核对并导出。")
    result=shop(web,"查三店投放，创建并运行 ads.py 计算成本，将结果导出 Excel",profile=profile)
    assert result["type"]=="done" and not result.get("incomplete"),result
    assert set(developer.LABELS)|{"shop_1688_ad_compare","batch_shop_data","execute_script"}<=provider.tools(0)
    assert "cash_summary" not in provider.tools(0)
    if custom:assert "按店铺核对投放。" in provider.requests[0]["messages"][0]["content"]
    facts=provider.facts()
    assert all(r["success"] for r in facts),facts
    data=facts[0]["data"]
    assert len(data["rows"])==3
    spend=sum(Decimal(str(r[data["columns"].index("消耗")])) for r in data["rows"])
    count=sum(r[data["columns"].index("询盘")] for r in data["rows"])
    expected=[float(spend),count,float(round(spend/count,2)) if count else None]
    assert worker[-1]["data"]["input"][0]["rows"]==[expected]
    book,=[s for s in result["sources"] if s.get("file_kind")=="xlsx"]
    xlsx=load_workbook(BytesIO(web.c.get("/api/work/files/"+book["file_id"]).content),data_only=True)
    assert list(xlsx.active.values)[-1]==tuple(expected)
    assert not web.c.get("/api/chat/history").json()["threads"]
    thread,=web.c.get("/api/chat/1688/history?profile="+profile).json()["threads"]
    assert thread["id"]==result["thread_id"] and thread["project"]==result["project"]
    assert tasks(web)[0]["channel"]=="agent1688" and tasks(web)[0]["profile"]==profile


def test_personal_skill_custom_agent_mcp_attachment_and_repo_coexist(web,provider,service,monkeypatch):
    monkeypatch.setattr(cloud,"request",fixed_job)
    conn=save(web,MCP|dict(probe=probe(web)))
    skill=save(web,SKILL)
    profile=save(web,AGENT|dict(skills=[skill["id"]],connections={conn["id"]:[SPEC["name"]]}))
    doc=web.c.post("/api/work/upload",files={"file":("records.csv",b"name,qty\nA,2\nB,5","text/csv")}).json()["file_id"]
    provider.reply(create(),fn("project_command",command="python report.py",source="documents"))
    provider.reply("收到了表格。")
    first=ask(web,"处理文档，写入并运行 report.py",file_ids=[doc],profile=profile["id"])
    assert provider.facts()[-1]["data"]["output"].strip()=="table 2"
    assert set(developer.LABELS)|{"read_file","cash_summary"}<=provider.tools()
    name,=[n for n in provider.tools() if n.startswith(remote_mcp.PREFIX)]
    provider.reply(fn("project_files",op="list"),fn(name,title="资料复核"))
    provider.reply("看到了资料。")
    result=ask(web,"查项目资料",profile=profile["id"],thread_id=first["thread_id"])
    system=provider.requests[-2]["messages"][0]["content"]
    assert AGENT["content"] in system and SKILL["content"] in system and "project_command" in system
    assert result["thread_id"]==first["thread_id"] and result["project"]==first["project"]
    assert len(service)==1 and MCP["token"] not in str(provider.requests)
    assert not web.c.get("/api/chat/history").json()["threads"]
    post(web,"换成默认",403,thread_id=first["thread_id"])


def test_lazy_creation_rollback_and_multiple_project_disambiguation(web,provider):
    provider.reply(fn("project_files",op="list"))
    provider.reply("工作区还没有代码。")
    ask(web,"列出当前项目文件")
    provider.reply(create("../invalid.py"))
    provider.reply("不能使用这个路径。")
    ask(web,"请用这个路径")
    assert web.c.get("/api/projects").json()["items"]==[]
    a,b=[web.post("projects",dict(name=label)) for label in ["付款核对","趋势复盘"]]
    provider.reply(fn("project_files",op="list"))
    provider.reply("请说明要看哪个项目。")
    ambiguous=ask(web,"查一下代码库")
    assert not ambiguous.get("project") and not provider.facts()[-1]["success"]
    provider.reply(create())
    provider.reply("已保存。")
    answer=ask(web,"在趋势复盘里保存脚本",thread_id=ambiguous["thread_id"])
    assert answer["project"]==b["id"]
    assert detail(web,a)["version"]==1 and detail(web,b)["version"]==2


def test_merchant_only_grant_and_project_revocation(web,provider,platform):
    allow3(web)
    with db.write() as (s,ws):
        grants=ws.options.get("assistants",{})
        ws.options={**ws.options,"assistants":{**grants,"users":{"P01":{"chat":False,"developer":True,"compute":True}}}}
    web.use("P01")
    provider.reply(create())
    provider.reply("已完成。")
    result=shop(web,"保存脚本")
    assert result["type"]=="done" and result["project"]
    assert set(developer.LABELS)<=provider.tools() and "cash_summary" not in provider.tools()
    assert web.c.get("/api/chat/history").status_code==403
    with db.write() as (s,ws):
        grants=ws.options["assistants"]
        ws.options={**ws.options,"assistants":{**grants,"users":{"P01":{"chat":False,"developer":False,"compute":True}}}}
    assert web.c.get("/api/projects").status_code==403
    assert not web.c.get("/api/chat/1688/history").json()["threads"]
    shop(web,"读一下脚本",403,project=result["project"])
    provider.reply("只能查询授权数据。")
    shop(web,"查店铺")
    assert not set(developer.LABELS)&provider.tools()


def test_new_project_resume_in_custom_agent_without_repeating_query_or_edit(web,provider,monkeypatch):
    monkeypatch.setattr(cloud,"request",fixed_job)
    profile=save(web,AGENT)["id"]
    provider.reply(fn("cash_summary",month="2027-09"),create())
    provider.reply(Rule("模拟连接中断",503))
    events=post(web,"查询九月回款，写入并运行 report.py",profile=profile)
    assert events[-1]["type"]=="error"
    task,=tasks(web)
    assert task["status"]=="paused" and task["channel"]=="chat" and task["profile"]==profile
    provider.reply(fn("project_command",command="python report.py",source="results"))
    provider.reply("已核对。")
    done=resume(web,task)[-1]
    assert done["type"]=="done" and done["thread_id"]==task["thread"] and done["project"]==task["project"]
    assert "received 328000.00" in str(provider.facts())
    assert [r["tool"] for r in done["steps"] if r.get("tool")]==["cash_summary","project_edit","project_command"]
    assert detail(web,{"id":task["project"]})["version"]==2


def test_no_code_obligations_for_business_text_or_wrong_directory_in_history(web,provider):
    project=seed(web)
    provider.reply("请查看商品资料。")
    answer=ask(web,"新增商品代码后，打包发货需要哪些单据？",project=project["id"])
    assert not answer.get("incomplete")
    provider.reply("已切换。")
    follow=ask(web,"请在根目录做一份报价",folder="",project="",thread_id=answer["thread_id"])
    assert not follow.get("project")
    thread,=web.c.get("/api/chat/history").json()["threads"]
    assert not thread.get("project")
    assert "请查看商品资料。" not in str(provider.requests[-1]["messages"])
    provider.reply(fn("project_files",op="list"))
    provider.reply("根目录没有代码。")
    ask(web,"列出文件",thread_id=answer["thread_id"])
    assert not provider.facts()[0]["data"]["items"]


def test_original_project_threads_and_pre_upgrade_checkpoints_reopen_in_chat(web,provider):
    from backend import config,task_journal
    from backend.models import Draft,TaskRun
    project=seed(web)
    key=project["id"]
    provider.reply(fn("project_files",op="list"))
    provider.reply("有两个计算器文件。")
    initial=ask(web,"查看项目文件",project=key)
    provider.reply(fn("project_files",op="read",path="totals.py"))
    provider.reply(Rule("测试中断",503))
    assert post(web,"再读加法",project=key,thread_id=initial["thread_id"])[-1]["type"]=="error"
    with db.write() as (s,_):
        for t in s.query(TaskRun).filter_by(thread=initial["thread_id"]):
            t.channel="developer"
            t.profile=key
            progress=json.loads(config.decrypt(t.progress_enc))
            progress.pop("project")
            t.progress_enc=config.encrypt(config.serialize(progress))
            doc=s.get(Draft,t.id)
            if doc:doc.origin=developer.origin(key)
            if t.checkpoint:
                state=task_journal.unseal(t.checkpoint)
                state.pop("project")
                t.checkpoint=task_journal.seal(state)
                t.control=config.hash_body([t.actor_id,t.fingerprint,state["policy"],"","",None,t.folder,
                                            sorted(developer.LABELS),[],None,key,project["version"]])
    old,=web.c.get("/api/chat/history").json()["threads"]
    assert old["project"]==key and old["folder"]==project["folder"]
    task,=[r for r in tasks(web) if r["status"]=="paused"]
    assert task["channel"]=="chat" and not task["profile"] and task["project"]==key
    provider.reply("加法实现有错。")
    assert resume(web,task)[-1]["type"]=="done"
    provider.reply(fn("cash_summary",month="2027-09"))
    provider.reply("已查账。")
    next_turn=ask(web,"九月收款多少",thread_id=initial["thread_id"])
    assert next_turn["project"]==key
    assert "有两个计算器文件。" in str(provider.requests[-1]["messages"])
    thread,=web.c.get("/api/chat/history").json()["threads"]
    assert len(thread["messages"])==3 and thread["id"]==initial["thread_id"]


def test_reuse_tracks_input_changes_separately_from_code(web,provider,monkeypatch):
    monkeypatch.setattr(cloud,"request",fixed_job)
    query=fn("cash_summary",month="2027-09")
    command=fn("project_command",command="python report.py",source="results")
    provider.reply(query,create(),command)
    # Editing a file does not invalidate the first ledger read. A genuinely new
    # read does require a new calculation even with the exact same command.
    provider.reply(query,fn("cash_summary",month="2027-08"),command)
    provider.reply("两期已对比。")
    output=ask(web,"对比九月和八月回款，用 report.py 核对两期数据")
    assert [s["tool"] for s in output["steps"] if s.get("tool")]==[
        "cash_summary","project_edit","project_command","cash_summary","project_command"]
    assert provider.facts()[-1]["data"]["output"].count("received ")==2


def test_selected_project_does_not_widen_scoped_skill(web,provider):
    project=seed(web)
    from test_skill_grants import FIELDS,advance
    draft=web.cmd("skill_create",**(FIELDS|dict(tools=["cash_summary"])))
    skill=advance(web,"skill_publish",draft)
    provider.reply("按技能处理。")
    ask(web,"本月回款",skill=skill["id"],project=project["id"])
    assert set(developer.LABELS)<=provider.tools() and "cash_summary" in provider.tools()
