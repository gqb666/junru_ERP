"""Durable approval pauses, exact continuation and read/write isolation."""
import json

import pytest
from backend import task_journal, db
from backend.agent_kernel import preview_arguments
from backend.core import Rule
from backend.models import TaskRun
from test_agent import provider, fn, ask, post
from test_agent_space import service, SPEC, MCP, global_mcp, remote
from test_task_journal import tasks


def trigger(web, provider, monkeypatch, existing=False):
    monkeypatch.setitem(SPEC, "readonly", False)
    global_mcp(web)
    provider.reply("已准备。")
    first = ask(web, "查看工具")
    name = next(k for k in provider.tools() if k.startswith(remote.PREFIX))
    if existing:
        provider.reply(fn("cash_summary", month="2027-09"))
    provider.reply(fn(name, title="测试项目"))
    events = post(web, "处理测试项目", thread_id=first["thread_id"] if existing else "")
    approval = next(e for e in events if e["type"] == "approval_required")
    assert events[-1]["type"] == "error" and MCP["token"] not in str(approval)
    row = tasks(web)[0]
    assert row["status"] == "approval" and row["id"] == approval["task_id"]
    with db.Session() as s:
        rec = s.get(TaskRun, row["id"])
        assert not rec.risk and rec.checkpoint
        assert "测试项目" not in str(rec.checkpoint)
        assert MCP["token"] not in str(task_journal.unseal(rec.checkpoint))
    return name, approval, row


@pytest.mark.parametrize("existing", [True, False])
def test_approval_continues_same_task_without_model_reproposal(web, provider, service, monkeypatch, existing):
    name, approval, row = trigger(web, provider, monkeypatch, existing)
    assert not service
    request = dict(thread_id=row["thread"], approval_id=approval["approval_id"])
    post(web, "改成另一项", 409, **request)
    assert not service
    provider.reply("已执行。")
    events = post(web, "处理测试项目", **request)
    assert events[-1]["type"] == "done", events[-1]
    assert events[-1]["thread_id"] == row["thread"]
    assert len(service) == 1 and service[0][-1] == {"title":"测试项目"}
    assert [r["tool"] for r in provider.facts()] == (["cash_summary",name] if existing else [name])
    assert [r["id"] for r in tasks(web) if r["title"] == "处理测试项目"] == [row["id"]]
    post(web, "处理测试项目", 409, **request)
    assert len(service) == 1


def test_only_owner_can_review_and_confirm_from_task_center(web, provider, service, monkeypatch):
    name, approval, row = trigger(web, provider, monkeypatch)
    path = "/api/tasks/" + row["id"]
    payload = dict(version=row["version"], approval_id=approval["approval_id"])
    web.use("S01")
    assert web.c.get(path + "/detail").status_code == 404
    assert web.c.post(path + "/resume", json=payload).status_code == 404
    web.launch()
    assert web.c.get(path + "/detail").json()["approval"]["tool_name"] == name
    assert web.c.post(path + "/resume", json=dict(version=row["version"])).status_code == 409
    assert not service
    provider.reply("完成。")
    response = web.c.post(path + "/resume", json=payload).raise_for_status()
    assert json.loads(response.text.strip().splitlines()[-1][5:])["type"] == "done"
    assert len(service) == 1
    assert web.c.post(path + "/resume", json=payload).status_code == 409


def test_declined_operation_never_executes(web, provider, service, monkeypatch):
    _, approval, row = trigger(web, provider, monkeypatch)
    web.post("tasks/" + row["id"] + "/cancel", dict(version=row["version"]))
    post(web, "处理测试项目", 409, thread_id=row["thread"], approval_id=approval["approval_id"])
    assert not service


def test_unknown_effect_is_not_replayed(web, provider, service, monkeypatch):
    _, approval, row = trigger(web, provider, monkeypatch)
    original = remote.exchange
    async def lost(*args, **kwargs):
        await original(*args, **kwargs)
        raise Rule("结果未返回", 502, "MCP_FAILED")
    monkeypatch.setattr(remote, "exchange", lost)
    provider.reply("请先核对状态。")
    request = dict(thread_id=row["thread"], approval_id=approval["approval_id"])
    result = post(web, "处理测试项目", **request)[-1]
    assert result["delivery"]["status"] == "unknown" and len(service) == 1
    assert tasks(web)[0]["status"] == "blocked"
    post(web, "处理测试项目", 409, **request)
    assert len(service) == 1


def test_approval_only_contains_display_copy():
    preview = preview_arguments(dict(files=[dict(path="a.txt", content="hidden!")],
                                     headers={"Authorization":"Bearer hidden!"}, token="hidden!",
                                     command="example --password=hidden!"))
    assert "hidden!" not in str(preview) and "a.txt" in str(preview)
