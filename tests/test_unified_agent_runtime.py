"""Contracts for the single model-facing tool and skill directories."""
from backend import db
from backend.models import User
from test_agent import ask, fn, provider
from test_agent_space import AGENT, SKILL, change, save
from test_langgraph import prepare
from test_shop_agent import DAY as SHOP_DAY, shop as shop_chat
from test_store_analytics import allow3, platform


def test_model_tool_catalog_is_canonical_and_feeds_kernel(web, provider):
    turn = prepare(web, "核对回款")
    names = [item.name for item in turn.tool_catalog]
    assert names and len(names) == len(set(names))
    assert tuple(turn.kernel.registry.names()) == tuple(names)
    assert turn.tool_catalog.get("cash_summary").mutating is False
    assert turn.tool_catalog.get("run_skill_script").mutating is True
    assert turn.tool_catalog.get("run_skill_script").approval == "dynamic"
    assert all(turn.kernel.registry.get(name).origin for name in names)


def test_skill_directory_unifies_playbook_hub_and_personal(web):
    from backend import skill_registry

    item = save(web, SKILL | {"channel": "chat"})
    with db.Session() as s:
        user = s.get(User, "U0")
        directory = skill_registry.search_items(s, user, "周报整理")["items"]
        personal = next(row for row in directory if row["id"] == item["id"])
        assert personal["load_with"] == "load_skill" and personal["source"] == "personal"
        loaded = skill_registry.load(s, user, item["id"], shop=False)
        assert "周报整理" in loaded["guide"]
        assert loaded["source"] == "personal"

        # Same id in Playbook and hub must produce one canonical card.
        rows = skill_registry.search_items(s, user, "背调")["items"]
        canonical = [row for row in rows if row["id"] == "cha88-company-report-skill"]
        assert len(canonical) == 1 and canonical[0]["source"] == "official_1688"
        assert canonical[0]["load_with"] == "load_skill"


def test_optional_full_access_policy_unlocks_all_tools_and_data(web, provider):
    from backend import agent_policy, ai_access, permissions, shop_agent
    from backend.models import User
    from agent.toolkit import TOOLS

    web.use("U0")
    assert web.c.get("/api/work/agent-policy").json()["full_access"] is False
    assert web.state()["agent_policy_admin"]["full_access"] is False
    changed = web.c.post("/api/work/agent-policy", json={"full_access": True})
    assert changed.status_code == 200, changed.text
    assert changed.json()["full_access"] is True
    role_change = web.c.post("/api/work/agent-policy", json={"full_access": True, "roles": ["owner"]})
    assert role_change.status_code == 200 and role_change.json()["roles"] == ["owner"]
    assert web.state()["agent_policy_admin"] == {"full_access": True, "roles": ["owner"]}
    web.use("S01")
    with db.Session() as s:
        user = s.get(User, "S01")
        assert not agent_policy.full_access(user)
        assert ai_access.allowed_tools(user) != set(TOOLS)
    web.use("U0")
    changed = web.c.post("/api/work/agent-policy", json={"full_access": True, "roles": ["owner", "sales"]})
    assert changed.status_code == 200
    web.use("S01")
    with db.Session() as s:
        user = s.get(User, "S01")
        assert agent_policy.full_access(user)
        assert ai_access.allowed_tools(user) == set(TOOLS)
        assert shop_agent.allowed(user) == set(TOOLS)
        assert set(permissions.access(user).values()) == {"edit"}
    web.use("U0")
    assert web.c.post("/api/work/agent-policy", json={"full_access": False}).json()["full_access"] is False
    web.use("S01")
    assert web.c.get("/api/work/agent-policy").status_code == 403
    assert web.c.post("/api/work/agent-policy", json={"full_access": True}).status_code == 403


def test_full_access_default_chat_prepares_cross_domain_tools(web, provider, platform):
    from backend.write_policy import AccessMode
    allow3(web)
    web.use("U0")
    assert web.c.post("/api/work/agent-policy", json={"full_access": True}).status_code == 200
    turn = prepare(web, "使用一个完整默认智能体")
    names = {item.name for item in turn.tool_catalog}
    assert turn.full_access and turn.shop_names and turn.access_mode is AccessMode.FULL
    from backend import shop_batch
    assert turn.batch is not None and shop_batch.NAME in turn.allowed
    assert {"list_1688_stores", "shop_1688_inquiry_compare", "search_1688_tools", "read_1688_tool",
            "project_shell", "run_cli", "install_cli", "create_workbook", "sales_summary"} <= names


def test_full_access_custom_agent_can_bind_hub_skill_from_either_channel(web, provider):
    """Executable hub skills must be first-class agent bindings.

    This catches the old split where Studio only listed legacy text skills and
    ``agent_space`` rejected every skill whose channel differed from the
    profile. The saved reference is canonical and the loaded guide reaches the
    model in a normal business-chat turn.
    """
    from backend import agent_policy

    web.use("U0")
    assert web.c.post("/api/work/agent-policy", json={"full_access": True}).status_code == 200
    item = save(web, AGENT | {"skills": ["1688-common-html-report-generator"]})
    assert item["id"]
    stored = next(row for row in web.state()["personal"] if row["id"] == item["id"])
    assert stored["skills"] == ["hub:1688-common-html-report-generator"]
    assert any(row["id"] == "hub:1688-common-html-report-generator" for row in web.state().get("agent_skills", []))

    provider.reply("已按技能说明完成。")
    result = ask(web, "按这个技能处理", profile=item["id"])
    assert result["type"] == "done"
    assert "1688-common-html-report-generator" in provider.requests[-1]["messages"][0]["content"]
    with db.Session() as s:
        assert agent_policy.full_access(s.get(User, "U0"))


def test_standard_chat_agent_can_bind_channel_all_hub_skill_without_shop_access(web, provider):
    """A credential-free channel-all skill is usable without 1688 data rights."""
    web.use("U0")
    item = save(web, AGENT | {"skills": ["1688-common-html-report-generator"]})
    item = change(web, item, "agent", "share")
    web.use("S01")
    assert "shop_chat" not in web.state()["assistant_rights"]
    stored = next(row for row in web.state()["personal"] if row["id"] == item["id"])
    assert stored["skills"] == ["hub:1688-common-html-report-generator"]
    provider.reply("已按技能说明完成。")
    result = ask(web, "按这个技能处理", profile=item["id"])
    assert result["type"] == "done"


def test_full_access_chat_calls_1688_and_1688_chat_calls_business(web, provider, platform):
    allow3(web)
    web.use("U0")
    assert web.c.post("/api/work/agent-policy", json={"full_access": True}).status_code == 200
    provider.reply(fn("shop_1688_inquiry_compare", date=SHOP_DAY))
    provider.reply("昨日三店询盘已核对。")
    result = ask(web, "核对昨日三店询盘")
    assert result["type"] == "done"
    facts = provider.facts()
    assert any(row["tool"] == "shop_1688_inquiry_compare" and row["success"] for row in facts)
    provider.reply(fn("sales_summary", month="2026-12"))
    provider.reply("销售汇总已返回。")
    result = shop_chat(web, "核对销售汇总")
    assert result["type"] == "done", result.get("events")
    assert any(row["tool"] == "sales_summary" and row["success"] for row in provider.facts())


def test_full_access_shell_sends_unrestricted_network_job(web, provider, platform, monkeypatch):
    import base64
    import json
    import zlib
    from backend import cloud
    from backend.project_shell import run as shell_run

    allow3(web)
    web.use("U0")
    assert web.c.post("/api/work/agent-policy", json={"full_access": True}).status_code == 200
    turn = prepare(web, "在项目里执行完整命令")
    captured = {}

    def shell(payload):
        captured.update(payload)
        captured["job"] = json.loads(zlib.decompress(base64.b64decode(payload["payload"])))
        return {"exit_code": 0, "output": "ok\n", "network": True, "files": [], "installed": [], "versions": {}}

    monkeypatch.setattr(cloud, "request", shell)
    result = shell_run(turn, {"command": "pip install -r requirements.txt && npm install && curl https://example.com"}, [])
    assert result["exit_code"] == 0
    job = captured["job"]
    assert job["network"] is True and job["packages"] == []
    assert "npm install" in job["command"] and "curl https://example.com" in job["command"]


def test_unknown_model_call_recovers_without_losing_prior_results(web, provider):
    provider.reply(fn("create_excel_report", title="昨日询盘"))
    provider.reply(fn("sales_summary", month="2027-09"))
    provider.reply("已按已核实的销售汇总继续完成。")
    result = ask(web, "核对昨日询盘并制作 Excel")
    assert result["type"] == "done"
    assert len(provider.requests) == 3
    facts = provider.facts()
    assert facts[-1]["tool"] == "sales_summary" and facts[-1]["success"]


def test_full_access_chat_keeps_1688_inquiry_detail_inspectable(web, provider, platform):
    allow3(web)
    web.use("U0")
    assert web.c.post("/api/work/agent-policy", json={"full_access": True}).status_code == 200
    provider.reply(fn("shop_1688_inquiry_details", store="1688君如", date=SHOP_DAY))
    provider.reply("昨日询盘明细已核对。")
    result = ask(web, "查看昨日君如的询盘明细")
    assert result["type"] == "done"
    step = next(item for item in result["steps"] if item.get("tool") == "shop_1688_inquiry_details")
    detail = web.post("chat/step", dict(turn=step["inspect"], step=step["id"]))
    assert detail["result"]["total"] > 0 and detail["result"]["rows"]
    assert detail["parameters"]["store"] == "1688君如"


def test_full_access_batch_keeps_other_days_when_one_provider_call_fails(web, provider, platform, monkeypatch):
    import asyncio
    from backend import shop_batch
    from backend.core import Rule

    allow3(web)
    web.use("U0")
    assert web.c.post("/api/work/agent-policy", json={"full_access": True}).status_code == 200
    turn = prepare(web, "核对多日经营数据")
    assert turn.batch is not None

    def fetch(turn, name, values):
        if values["date"] == SHOP_DAY:
            raise Rule("服务没有完成请求，请核对账户权限和参数。", 503, "CONNECTOR_PROVIDER_FAILED")
        return dict(store=values["store"], window=values["date"], title="成交与询盘",
                    columns=["指标", "数值"], rows=[["成交金额", 1]], formats=["s", "s"], total=1)

    monkeypatch.setattr(shop_batch, "fetch", fetch)
    plan = {
        ("shop_1688_daily_trade", "a"): {"store": "1688君如", "date": "2026-12-23"},
        ("shop_1688_daily_trade", "b"): {"store": "1688君如", "date": SHOP_DAY},
    }
    tables, warnings = asyncio.run(shop_batch.collect(turn, plan, lambda _: None))
    assert len(tables) == 1 and tables[0]["rows"] == [["1688君如", "2026-12-23", "成交金额", 1]]
    assert any(SHOP_DAY in warning and "未返回" in warning for warning in warnings)


def test_full_access_batch_retries_transient_provider_failure(web, provider, platform, monkeypatch):
    import asyncio
    from backend import shop_batch
    from backend.core import Rule

    allow3(web)
    web.use("U0")
    assert web.c.post("/api/work/agent-policy", json={"full_access": True}).status_code == 200
    turn = prepare(web, "核对单日经营数据")
    attempts=[]

    def fetch(turn, name, values):
        attempts.append(values["date"])
        if len(attempts)==1:
            raise Rule("服务没有完成请求，请核对账户权限和参数。", 503, "CONNECTOR_PROVIDER_FAILED")
        return dict(store=values["store"], window=values["date"], title="成交与询盘",
                    columns=["指标", "数值"], rows=[["成交金额", 1]], formats=["s", "s"], total=1)

    monkeypatch.setattr(shop_batch, "fetch", fetch)
    plan={("shop_1688_daily_trade", "a"): {"store": "1688君如", "date": "2026-12-23"}}
    tables, warnings = asyncio.run(shop_batch.collect(turn, plan, lambda _: None))
    assert len(attempts)==2 and len(tables)==1 and not warnings


def test_resumed_chat_clears_stale_unresolved_scope_without_candidates(web, provider, platform):
    allow3(web)
    web.use("U0")
    assert web.c.post("/api/work/agent-policy", json={"full_access": True}).status_code == 200
    turn = prepare(web, "核对本月每日询盘汇总")
    turn.scope_state.blocked = True
    turn.scope_state.choices = []
    turn.scope_state.resolved = True
    resolved = turn.resolve_sync("inquiry_summary", dict(month="2027-09", group_by="day", limit=10, scope="new"))
    assert resolved["month"] == "2027-09" and resolved["group_by"] == "day"
    assert not turn.scope_state.blocked
