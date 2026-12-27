"""Checks the real SSE loop with fake model, synthetic MCP and a disposable worker stub."""
import base64
import json
import zlib

import pytest
from sqlalchemy import select
from backend import ai_access, cloud, db, remote_mcp
from backend.models import Audit, Draft, TaskRun, User, uid
from test_agent import ask, fn, post, provider
from test_agent_space import AGENT, assets, save, service
from test_commerce import platform
from test_shop_agent import shop
from test_skill_grants import grant
from test_store_analytics import allow3

OPERATIONS = {"import_skill", "read_skill_file", "add_mcp", "install_cli", "run_cli", "list_cli"}


@pytest.mark.parametrize("mode", ["general", "custom", "shop"])
def test_model_can_install_in_each_interactive_agent(web, provider, platform, mode):
    allow3(web)
    args = dict(profile=save(web, AGENT)["id"]) if mode == "custom" else {}
    send = shop if mode == "shop" else ask
    provider.reply(fn("import_skill", markdown="# 清单核对\n先列数量。"))
    provider.reply(fn("read_skill_file"))
    provider.reply("已保存。")
    reply = send(web, "请导入清单核对技能", access_mode="full", **args)
    assert not any(e["type"] == "approval_required" for e in reply["events"])
    assert OPERATIONS <= provider.tools(0)
    first, second = provider.facts()
    assert first["success"] and second["success"]
    assert first["data"]["id"] in {row["id"] for row in second["data"]["items"]}
    assert assets(web)[first["data"]["id"]]["channel"] == ("agent1688" if mode == "shop" else "chat")
    assert not platform.calls


def test_default_and_owner_only_role_user_controls(web, provider):
    p = web.state()["assistant_policy"]
    assert all(all(row[k] for k in ai_access.INSTALL_GRANTS) for row in p["defaults"].values())
    grant(web, roles={"sales":{"install_cli":False}}, users={"S01":{"install_skill":False,"install_mcp":False}})
    web.use("S01")
    provider.reply("核对完毕。")
    ask(web, "查看权限", access_mode="full")
    assert OPERATIONS & provider.tools() == {"read_skill_file"}
    web.use("S02")
    provider.reply("核对完毕。")
    ask(web, "查看权限", access_mode="full")
    assert OPERATIONS & provider.tools() == {"read_skill_file","import_skill","add_mcp"}
    web.launch()
    grant(web, users={"S01":{"install_cli":True}})
    web.use("S01")
    provider.reply("核对完毕。")
    ask(web, "查看权限", access_mode="full")
    assert OPERATIONS <= provider.tools()
    web.launch()
    admin = web.cmd("user", name="模拟系统管理", username="ext-manager", role="admin", team="管理组",
                    department_id="management", password=uid())["id"]
    with db.Session.begin() as s:
        s.get(User, admin).must_change = False
    web.use(admin)
    policy = web.state()["assistant_policy"]
    assert all(f["locked"] for f in policy["features"] if f["id"] in ai_access.INSTALL_GRANTS)
    web.cmd("assistant_policy", version=policy["version"], users={"S01":{}}, expect=403)
    web.cmd("assistant_policy", version=policy["version"],
            roles={"sales":policy["roles"]["sales"] | {"install_cli":True}}, expect=403)
    grant(web, users={"S01":{"install_cli":True, "skill_create":True}})


def test_revocation_blocks_waiting_install_despite_full_access(web, provider):
    web.use("S01")
    provider.reply(fn("install_cli", manager="pip", package="pyfiglet"))
    approval = next(e for e in post(web, "安装命令") if e["type"] == "approval_required")
    web.launch()
    grant(web, users={"S01":{"install_cli":False}})
    web.use("S01")
    url = "/api/tasks/" + approval["task_id"] + "/resume"
    result = web.c.post(url, json=dict(access_mode="full", version=approval["version"],
                                       approval_id=approval["approval_id"]))
    assert result.status_code in (403, 409)


@pytest.mark.parametrize("custom", [True, False])
def test_add_mcp_with_encrypted_attachment_and_same_turn_call(web, provider, service, custom):
    profile = save(web, AGENT)["id"] if custom else ""
    secret = "test-" + uid()
    payload = {"mcpServers":{"流程资料":{"url":"https://example.org/mcp",
                                        "headers":{"Authorization":"Bearer " + secret}}}}
    fid = web.c.post("/api/work/upload", files={"file":("config.json",json.dumps(payload).encode())}).json()["file_id"]
    provider.reply(fn("read_file", offset=0, length=200))
    provider.reply(fn("add_mcp", attachment=1))
    provider.reply("已连接。")
    original = provider.stream
    async def follow(provider_data, model, messages, tools=None, streaming=True):
        if len(provider.requests) == 2:
            names = [item["function"]["name"] for item in tools if item["function"]["name"].startswith(remote_mcp.PREFIX)]
            assert len(names) == 2, names
            key = next(n for n in names if n.endswith("_query_project"))
            provider.outputs.insert(0, [fn(key, title="复核交期")])
        async for event in original(provider_data, model, messages, tools, streaming):
            yield event
    from backend import chat_model
    import unittest.mock
    with unittest.mock.patch.object(chat_model,"stream",follow):
        reply = ask(web, "接入该配置，查询交期", file_ids=[fid], profile=profile, access_mode="full")
    assert service == [(secret, "query_project", {"title":"复核交期"})]
    assert all(f["success"] for f in provider.facts())
    ident = provider.facts()[1]["data"]["id"]
    assert assets(web)[ident]["has_token"] and assets(web)[ident]["status"] == "仅自己"
    assert secret not in str([provider.requests, reply, assets(web)])
    with db.Session() as s:
        doc = s.get(Draft, ident)
        assert secret not in str([doc.payload_enc, doc.result])
    provider.reply("还在。")
    ask(web, "再确认一下", thread_id=reply["thread_id"], profile=profile)
    assert len([n for n in provider.tools() if n.startswith(remote_mcp.PREFIX)]) == 2
    web.use("S01")
    assert ident not in assets(web)


def test_mcp_probe_failure_saves_nothing(web, provider, monkeypatch):
    from backend.core import Rule
    async def unavailable(*a, **kw):
        raise Rule("模拟连接失败。")
    monkeypatch.setattr(remote_mcp, "probe", unavailable)
    provider.reply(fn("add_mcp", url="https://example.org/demo"))
    provider.reply("连接失败。")
    ask(web,"添加一个服务",access_mode="full")
    assert not provider.facts()[0]["success"] and not assets(web)


@pytest.fixture
def cli_jobs(monkeypatch):
    jobs = []
    def request(job):
        assert job["action"] == "shell"
        data = json.loads(zlib.decompress(base64.b64decode(job["payload"])))
        if data["cli"] != "list":
            with db.Session() as s:
                assert s.scalar(select(TaskRun).filter_by(state="running")).risk
        jobs.append(data)
        info = dict(package="demo-cli",manager="npm",version="1.2.3",commands=["demo"])
        reply = dict(engine="cli", network=data.get("network", data["cli"] == "install"),
                     exit_code=0, items=[info], installed=info)
        if data["cli"] == "run":
            reply.update(output="cli output", files=[dict(name="report.csv",body=base64.b64encode(b"ok\n42").decode())])
        return reply
    monkeypatch.setattr(cloud, "request", request)
    return jobs


def test_cli_is_local_to_actor_and_workspace_and_produces_download(web, provider, cli_jobs):
    install = fn("install_cli", manager="npm", package="demo-cli@1.2.3")
    provider.reply(install)
    provider.reply(fn("list_cli"))
    provider.reply(fn("run_cli",command="demo",args=["--report", "report.csv"],outputs=["report.csv"]))
    provider.reply("已交付。")
    reply = ask(web,"安装并调用 CLI",access_mode="full")
    assert [job["cli"] for job in cli_jobs] == ["install","list","run"]
    assert cli_jobs[0]["version"] == "1.2.3" and cli_jobs[0]["package"]=="demo-cli"
    assert all(r["success"] for r in provider.facts())
    assert len(set(job["environment"] for job in cli_jobs)) == 1
    assert any(item.get("file_kind") == "csv" for item in reply["sources"])
    with db.Session() as s:
        logs = list(s.scalars(select(Audit).filter_by(event="智能体自动批准")))
        assert {r.detail for r in logs} == {"install_cli", "run_cli"}
    from test_personal_workspace import add
    folder = add(web, "第二个工作区")
    provider.reply(fn("list_cli"))
    provider.reply("已核对。")
    ask(web, "查询工具",folder=folder["id"])
    web.use("S01")
    provider.reply(fn("list_cli"))
    provider.reply("已核对。")
    ask(web, "查询工具")
    assert len(set(job["environment"] for job in cli_jobs)) == 1


@pytest.mark.parametrize("raw", ["../cli", "--prefix", "arg;echo hi", "https://example.org/tool"])
def test_invalid_package_is_editable_error_and_never_dispatched(web, provider, cli_jobs, raw):
    provider.reply(fn("install_cli", manager="npm",package=raw))
    provider.reply("请更正包名。")
    ask(web,"安装 CLI",access_mode="full")
    assert not cli_jobs and not provider.facts()[0]["success"]


def test_library_install_failure_points_to_native_office_tools(monkeypatch):
    from types import SimpleNamespace
    from backend import workspace_cli
    from backend.core import Rule

    monkeypatch.setattr(workspace_cli, "prepare", lambda turn, name, args: {"cli": "install"})
    monkeypatch.setattr(workspace_cli.cloud, "request", lambda job: {
        "engine": "cli", "network": True, "exit_code": 1,
        "output": "此包未提供 CLI 命令。请使用提供控制台入口的发行包。",
    })
    with pytest.raises(Rule) as error:
        workspace_cli.run(SimpleNamespace(unknown_effect=False), "install_cli", {})
    assert "create_presentation" in error.value.message


def test_failed_cli_install_keeps_agent_scope_open_for_native_tools():
    from types import SimpleNamespace
    from backend import tool_recovery

    turn = SimpleNamespace(
        scope_state=SimpleNamespace(blocked=False),
        external={},
        unknown_effect=False,
    )
    job = SimpleNamespace(name="install_cli", repair=False)
    assert not tool_recovery.stops_scope(turn, job, "CLI_FAILED")


def test_legacy_cli_failure_scope_reopens_on_resume():
    from types import SimpleNamespace
    from backend import tool_recovery

    turn = SimpleNamespace(
        scope_state=SimpleNamespace(blocked=True),
        unknown_effect=False,
    )
    records = [{
        "tool": "install_cli",
        "result": {"success": False, "error_code": "CLI_FAILED"},
    }]
    assert tool_recovery.reopen_after_safe_failure(turn, records)
    assert not turn.scope_state.blocked


def test_cli_failure_allows_native_presentation_retry(web, provider, monkeypatch):
    from backend import cloud

    monkeypatch.setattr(cloud, "request", lambda job: {
        "engine": "cli", "network": True, "exit_code": 1,
        "output": "此包未提供 CLI 命令。请使用提供控制台入口的发行包。",
    })
    provider.reply(fn("install_cli", manager="pip", package="python-pptx"))
    provider.reply(fn("create_presentation", title="培训案例", slides=[
        {"layout": "cover", "title": "培训案例", "body": "昨日询盘复盘"},
    ]))
    provider.reply("PPT 已生成。")
    reply = ask(web, "制作培训案例 PPT", access_mode="full")
    assert any(item.get("file_id") for item in reply["sources"])
    assert all(row["success"] for row in provider.facts() if row["tool"] == "create_presentation")

def test_skill_and_cli_listing_after_mutation_is_fresh(web, provider, cli_jobs):
    provider.reply(fn("read_skill_file"))
    provider.reply(fn("import_skill", markdown="# 验收技能\n整理项目验收单。"))
    provider.reply(fn("read_skill_file"))
    provider.reply(fn("list_cli"))
    provider.reply(fn("install_cli", manager="npm", package="demo-cli@1.2.3"))
    provider.reply(fn("list_cli"))
    provider.reply("已完成。")
    ask(web, "配置两个扩展，完成后再检查", access_mode="full")
    assert [job["cli"] for job in cli_jobs] == ["list", "install", "list"]
    assert [r["data"]["total"] for r in provider.facts() if r["tool"] == "read_skill_file"] == [0, 1]


def test_old_pause_restores_without_new_abilities(web, provider, monkeypatch):
    from backend import task_journal, extension_tools, office_tools
    from backend.core import Rule
    from test_task_journal import tasks, resume
    additions = set(extension_tools.LABELS) | set(office_tools.LABELS)
    original = task_journal.stamp
    monkeypatch.setattr(task_journal, "stamp", lambda turn: original(turn, turn.allowed - additions))
    provider.reply(fn("cash_summary",month="2027-09"))
    provider.reply(Rule("模拟中断",503))
    assert post(web,"查看九月汇总")[-1]["type"] == "error"
    monkeypatch.setattr(task_journal, "stamp", original)
    task, = tasks(web)
    with db.write() as (s, _):
        row = s.get(TaskRun, task["id"])
        checkpoint = task_journal.unseal(row.checkpoint)
        checkpoint["runtime_version"] = 1
        row.checkpoint = task_journal.seal(checkpoint)
    provider.reply("已恢复。")
    assert resume(web,task)[-1]["type"] == "done"
    assert not additions.intersection(provider.tools())
