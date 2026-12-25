"""Access is selected by the interactive client, never inferred from model text."""
import base64
import json
import zlib

import pytest
from sqlalchemy import select

from backend import chat, cloud, db, remote_mcp, skill_hub
from backend.agent_kernel import AgentKernel, ConfirmationRequired, ToolRegistry, ToolSpec
from backend.core import Rule
from backend.models import Audit, TaskRun, User, uid
from backend.workflows import Identity
from backend.write_policy import AccessMode, Decision, WriteDecision
from test_agent import ask, fn, post, provider
from test_agent_space import AGENT, MCP, SPEC, change, global_mcp, save, service
from test_approval_continuity import trigger
from test_commerce import platform
from test_shop_agent import shop
from test_store_analytics import allow3
from test_task_journal import tasks


def shell_stub(monkeypatch):
    jobs = []

    def run(job):
        assert job["action"] == "shell"
        values = json.loads(zlib.decompress(base64.b64decode(job["payload"])))
        with db.Session() as s:
            row = s.scalar(select(TaskRun).filter_by(state="running"))
            assert row and row.risk
        jobs.append(values)
        return dict(exit_code=0, output="ok", network=values["network"])

    monkeypatch.setattr(cloud, "request", run)
    return jobs


def test_client_mode_is_validated_before_model(web, provider):
    for mode in ("allow", True, 1, None, ["full"], {"mode": "full"}):
        result = post(web, "执行", 422, access_mode=mode)
        assert result["code"] == "INVALID_ACCESS_MODE"
    assert not provider.requests


def test_full_network_defaults_and_explicit_offline(web, provider, monkeypatch):
    jobs = shell_stub(monkeypatch)
    provider.reply(fn("project_shell", command="python online.py"))
    provider.reply(fn("project_shell", command="python local.py", network=False))
    provider.reply("均已完成。")
    ask(web, "检查网络和本地输出", access_mode="full")
    assert [job["network"] for job in jobs] == [True, False]
    assert [job["repair"] for job in jobs] == [False, True]
    assert all("hosts" not in job for job in jobs)


def test_scheduled_execution_cannot_inherit_full_access(web, provider, monkeypatch):
    monkeypatch.setattr(Identity, "resolve", lambda self, s: (s.get(User, self.actor), None, None))
    with db.Session() as s, pytest.raises(Rule) as err:
        chat.prepare(s, Identity("U0", "synthetic"), {
            "access_mode": "full", "text": "处理项目", "key": uid(), "month": "2027-09"
        })
    assert err.value.code == "FORBIDDEN" and err.value.status == 403
    assert not provider.requests


def test_full_cannot_resume_another_users_task_or_a_revoked_service(web, provider, service, monkeypatch):
    monkeypatch.setitem(SPEC, "readonly", False)
    item = global_mcp(web)
    provider.reply("检查工具。")
    ask(web, "查询任务")
    name = next(t for t in provider.tools() if t.startswith(remote_mcp.PREFIX))
    provider.reply(fn(name, title="等待批准"))
    approval = next(e for e in post(web, "模拟写入") if e["type"] == "approval_required")
    path = f"/api/tasks/{approval['task_id']}/resume"
    args = dict(version=approval["version"], approval_id=approval["approval_id"], access_mode="full")
    web.use("S01")
    assert web.c.post(path, json=args).status_code == 404
    web.launch()
    change(web, item, "mcp", "disable")
    assert web.c.post(path, json=args).status_code in (403, 404, 409)
    assert not service


@pytest.mark.parametrize("channel", ["chat", "shop", "custom"])
def test_full_runs_authorized_online_action_once_and_ask_is_still_default(
        web, provider, platform, monkeypatch, channel):
    allow3(web)
    extra = {"profile": save(web, AGENT)["id"]} if channel == "custom" else {}
    jobs = shell_stub(monkeypatch)
    tool = fn("project_shell", command="python report.py", network=True)
    provider.reply(tool)
    provider.reply("已执行。")
    send = shop if channel == "shop" else ask
    reply = send(web, "读取公开资料", access_mode="full", **extra)
    assert reply["type"] == "done" and len(jobs) == 1
    assert all(event["type"] != "approval_required" for event in reply["events"])
    assert not platform.calls
    with db.Session() as session:
        log = session.scalars(select(Audit).filter_by(event="智能体自动批准")).all()
        assert len(log) == 1 and log[0].detail == "project_shell"
        assert "report.py" not in str(log[0].detail)

    provider.reply(tool)
    opts = dict(thread_id=reply["thread_id"], **extra)
    if channel == "shop":
        events = shop(web, "完全访问，自动批准", **opts)["events"]
    else:
        events = post(web, "完全访问，自动批准", **opts)
    assert any(event["type"] == "approval_required" for event in events)
    assert len(jobs) == 1


def test_full_does_not_grant_shell_or_accept_a_model_supplied_mode(web, provider, monkeypatch):
    jobs = shell_stub(monkeypatch)
    provider.reply(fn("project_shell", network=True, command="pwd", access_mode="full"))
    provider.reply("工具参数不符合要求。")
    post(web, "完全访问")
    assert not jobs
    web.use("S01")
    provider.reply("无此权限。")
    ask(web, "完全访问", access_mode="full")
    assert "project_shell" not in provider.tools()
    assert not jobs


def test_full_applies_to_multiple_writes_and_records_receipts(web, provider, service, monkeypatch):
    monkeypatch.setitem(SPEC, "readonly", False)
    global_mcp(web)
    provider.reply("查询工具。")
    ask(web, "工具清单")
    name = next(t for t in provider.tools() if t.startswith(remote_mcp.PREFIX))
    provider.reply(fn(name, title="甲"), fn(name, title="乙"), fn(name, title="甲"))
    provider.reply("已完成两项。")
    reply = ask(web, "处理两个项目", access_mode="full")
    assert [call[-1]["title"] for call in service] == ["甲", "乙"]
    assert MCP["token"] not in str(reply)
    assert tasks(web)[0]["status"] == "done"


def test_switch_while_waiting_requires_exact_token_then_continues(web, provider, service, monkeypatch):
    name, approval, row = trigger(web, provider, monkeypatch)
    path = f"/api/tasks/{row['id']}/resume"
    payload = dict(version=row["version"], access_mode="full")
    for args in [payload, dict(payload, approval_id="e" * 32)]:
        assert web.c.post(path, json=args).status_code == 409
    assert not service
    provider.reply(fn(name, title="后续项目"))
    provider.reply("已完成。")
    args = dict(payload, approval_id=approval["approval_id"])
    response = web.c.post(path, json=args).raise_for_status()
    assert '"approval_required"' not in response.text
    assert [call[-1]["title"] for call in service] == ["测试项目", "后续项目"]
    assert web.c.post(path, json=args).status_code == 409 and len(service) == 2


def test_full_keeps_unknown_effect_blocked(web, provider, service, monkeypatch):
    monkeypatch.setitem(SPEC, "readonly", False)
    global_mcp(web)
    provider.reply("已查看。")
    ask(web, "查资料")
    name = next(t for t in provider.tools() if t.startswith(remote_mcp.PREFIX))
    original = remote_mcp.exchange

    async def lost(*args, **kwargs):
        await original(*args, **kwargs)
        raise Rule("模拟回执丢失", 502, "MCP_FAILED")

    monkeypatch.setattr(remote_mcp, "exchange", lost)
    provider.reply(fn(name, title="甲"))
    provider.reply("需要核对结果。")
    result = ask(web, "处理项目", access_mode="full")
    assert result["delivery"]["status"] == "unknown" and len(service) == 1
    row = tasks(web)[0]
    assert row["status"] == "blocked"
    assert web.c.post(f"/api/tasks/{row['id']}/resume",
                      json={"version": row["version"], "access_mode": "full"}).status_code == 409
    assert len(service) == 1


def test_full_never_overrides_deny_or_readonly_delegation(monkeypatch):
    registry = ToolRegistry()
    registry.register(ToolSpec("delete_file", "x", {}, lambda s, a: None, side_effect=True))
    kernel = AgentKernel(registry, authorize=lambda: None)
    session = type("Session", (), {"access_mode": AccessMode.FULL, "collaborator": "review"})()
    with pytest.raises(ConfirmationRequired):
        kernel.check_policy(session, "delete_file", {})
    session.collaborator = ""
    monkeypatch.setattr("backend.agent_kernel.operation", lambda *_: WriteDecision(Decision.DENY, "拒绝"))
    with pytest.raises(Rule) as denied:
        kernel.check_policy(session, "delete_file", {})
    assert denied.value.status == 403


def test_full_controls_write_skills(web, provider, monkeypatch):
    calls = []

    def simulate(*args):
        calls.append(args)
        return dict(success=True, exit_code=0, files=[], stdout="ok", stderr="")

    monkeypatch.setattr(skill_hub, "run", simulate)
    monkeypatch.setattr(skill_hub, "side_effect", lambda *_: True)
    provider.reply(fn("run_skill_script", skill_name="1688-common-html-report-generator", script_path="cli.py", args=["--help"]))
    provider.reply("工具已完成。")
    ask(web, "演示操作", access_mode="full")
    assert len(calls) == 1
