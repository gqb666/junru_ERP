"""Contracts for the single model-facing tool and skill directories."""
from backend import db
from backend.models import User
from test_agent import provider
from test_agent_space import SKILL, save
from test_langgraph import prepare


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
