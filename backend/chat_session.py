"""Local operator diagnostics for one supplied conversation. No HTTP route or ID enumeration."""
import argparse
import json
import re
from sqlalchemy import select
from sqlalchemy.orm import defer

from . import agent_space, chat, db, shop_agent
from .core import Rule, need
from .models import Audit, Draft, User

MISSING = "会话不存在、已删除或当前不可见。"


def lookup(s, session_id, *, messages=False):
    need(re.fullmatch(r"[a-f0-9]{32}", session_id), "请提供完整的 SessionID。")
    turns = list(s.scalars(select(Draft).options(defer(Draft.result)).where(
        Draft.kind.in_((chat.KIND, shop_agent.KIND)), Draft.model_name == session_id
    ).order_by(Draft.created_at, Draft.id)))
    events = list(s.scalars(select(Audit).where(
        Audit.target == session_id, Audit.event.in_(("会话未完成", "删除个人会话"))
    ).order_by(Audit.at)))
    owners = {item.actor_id for item in [*turns, *events]}
    need(len(owners) == 1 and all(e.event != "删除个人会话" for e in events), MISSING, 404)
    user = s.get(User, owners.pop())
    need(user and user.enabled, MISSING, 404)
    out = dict(session_id=session_id, turns=[], errors=[dict(at=e.at, code=e.detail) for e in events])
    if not turns:
        return out
    first = turns[0]
    shop = first.kind == shop_agent.KIND
    need(all(t.kind == first.kind and t.origin == first.origin for t in turns), MISSING, 404)
    _, _, _, _, scope = chat.member_context(s, user, shop)
    out["channel"] = "agent1688" if shop else "chat"
    if first.origin.startswith("ap:"):
        profile = next((doc for doc, _ in agent_space.visible(s, user, "agent", active=True)
                        if agent_space.thread_origin(doc.id, shop) == first.origin), None)
        need(profile, MISSING, 404)
        active = agent_space.available(s, user, profile.id, "agent")
        need(agent_space.unpack(active)["channel"] == out["channel"], MISSING, 404)
        out["profile"] = profile.id
    for doc, msg in chat.visible_messages(s, user, turns, scope, shop):
        row = dict(at=doc.created_at, model=msg.get("model"), steps=[
            {k:step[k] for k in ("tool", "status", "duration_ms") if k in step}
            for step in msg.get("steps", [])
        ])
        if messages:
            row.update(question=msg["question"], answer=msg["answer"])
        out["turns"].append(row)
    need(out["turns"], MISSING, 404)
    return out


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="按 SessionID 核对单段会话，默认只显示执行概况")
    parser.add_argument("session_id")
    parser.add_argument("--messages", action="store_true", help="仅在获授权排查原文时使用")
    opts = parser.parse_args()
    try:
        with db.Session() as session:
            report = lookup(session, opts.session_id, messages=opts.messages)
        print(json.dumps(report, ensure_ascii=False))
    except Rule as error:
        parser.exit(1, error.message+"\n")
