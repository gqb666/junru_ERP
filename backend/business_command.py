"""Unified bridge for first-party business write endpoints.

The browser and the agent now share the same command handlers.  This module
only supplies the turn/MCP adapter, idempotency envelope and current-user
authorization.  Validation and business rules remain in the existing command
implementations.
"""
from __future__ import annotations

import re

from sqlalchemy import select

from agent.extended_schemas import BUSINESS_ACTIONS
from . import config, db
from .core import get, need, require, trace
from .models import Draft, RequestLog, User, uid


def _actor(session, actor: str):
    user = session.get(User, actor)
    need(user and user.enabled and not user.must_change, "登录账号已失效。", 401, "UNAUTHENTICATED")
    return user


def _check_action(session, user, action: str, data: dict):
    """Apply the same command-level authorization used by /api/command."""
    from . import app, agent_space, assistant, permissions, skills

    need(action in BUSINESS_ACTIONS and action in app.COMMANDS, "未知业务接口。", 404, "NOT_FOUND")
    if action in skills.TRANSITIONS:
        skills.authorize(session, user, action, data)
    elif action in ("personal_save", "personal_change"):
        if data.get("id"):
            doc = get(session, Draft, str(data["id"]))
            need(doc.kind in agent_space.KINDS.values() and agent_space.managed(doc, user),
                 "只能管理自己的项目。", 403, "FORBIDDEN")
    elif action == "table_note":
        permissions.require_note(user, data)
    elif action in ("draft_save", "draft_confirm"):
        assistant.read_draft(session, user, data.get("id"), write=True)
    else:
        right = app.COMMAND_RIGHTS.get(action)
        need(right, "该业务接口没有授权映射。", 403, "FORBIDDEN")
        require(user, right)


def preview(turn, tool_name: str, args: dict) -> dict:
    """Build a bounded write-ahead diff without changing business tables.

    The preview is advisory and is regenerated under the current user's live
    grants.  The actual handler still validates versions inside its write lock.
    """
    action=args.get("action")
    data=args.get("data")
    if not isinstance(action,str) or not isinstance(data,dict):
        return {}
    with db.Session() as session:
        user=_actor(session, turn.actor)
        _check_action(session,user,action,data)
        if action != "ad_batch":
            return dict(action=action,summary="将执行一项已授权的业务变更",changes=[
                {"field":key,"after":value} for key,value in list(data.items())
                if key not in {"confirmed","progress"}
            ][:20])
        from . import operations
        month=operations.period(data.get("month"))
        fields=("kind","store","start","end","tool","spend","clicks","leads","note")
        writable=set(fields)
        requested=[]
        for item in data.get("rows",[])[:50]:
            if not isinstance(item,dict):continue
            raw={key:value for key,value in item.items() if key in writable}
            try:requested.append(operations.clean(raw))
            except Exception:continue
        existing=operations.entries(session,user,month,month,conflicts=True)
        def same(left,right):return all(left.get(k)==right.get(k) for k in fields)
        changes=[]
        for row in requested:
            old=next((item for item in existing if same(item,row)),None)
            changes.append(dict(status="unchanged" if old else "new",after=row,
                                before=old if old else None))
        counts={"new":sum(x["status"]=="new" for x in changes),
                "unchanged":sum(x["status"]=="unchanged" for x in changes)}
        return dict(action=action,month=month,count=len(requested),counts=counts,
                    summary=f"将新增 {counts['new']} 行，重复 {counts['unchanged']} 行",
                    changes=changes)


def run_in_session(session, user, args: dict):
    """Execute inside an existing workspace write transaction."""
    action = args.get("action")
    key = args.get("key")
    data = args.get("data")
    # Keep the model-only caption out of the business payload even when a
    # provider bypasses the compact-call adapter and includes it at the top
    # level.  It has no business meaning and must not affect idempotency.
    args = {k:v for k,v in args.items() if k!="progress"}
    data = args.get("data")
    need(isinstance(action, str) and action in BUSINESS_ACTIONS, "未知业务接口。", 404, "NOT_FOUND")
    need(isinstance(key, str) and re.fullmatch(r"\S{1,96}", key), "请求号无效。", 422, "INVALID_ARGUMENT")
    need(isinstance(data, dict), "业务接口 data 必须是对象。", 422, "INVALID_ARGUMENT")
    from . import app

    planned_diff = None
    if action == "ad_batch":
        try:
            planned_diff = preview(type("PreviewTurn", (), {"actor": user.id})(), "fill_business_table", args)
        except Exception:
            planned_diff = None
    before_marketing_ids=set(session.scalars(select(Draft.id).filter_by(
        actor_id=user.id,origin="marketing"))) if action == "ad_batch" else set()

    fingerprint = config.hash_body(dict(action=action, key=key, data=data))
    existing = session.scalar(select(RequestLog).filter_by(actor_id=user.id, key="agent:" + key))
    if existing:
        need(existing.payload_hash, "原请求已关闭，请核对后再提交。", 409, "KEY_CLOSED")
        need(existing.payload_hash == fingerprint, "请求号已使用，请换一个新的请求号。", 409, "CONFLICT")
        return dict(action=action, key=key, **existing.reply, replayed=True)
    _check_action(session, user, action, data)
    # A model may re-read the current advertising rows and submit the same
    # batch while trying to satisfy a "fill this table" request. Treat exact
    # matches as an idempotent no-op, but leave changed overlapping rows to the
    # normal business validator so the model must choose ad_save explicitly.
    if action == "ad_batch":
        from . import operations
        month = operations.period(data.get("month"))
        # The model may carry harmless display metadata beside the batch
        # payload.  The business endpoint accepts only these three fields.
        # Strip that metadata before the strict command validator so a valid
        # batch is not rejected after the data has already been read.
        data = {k:v for k,v in data.items() if k in {"month", "confirmed", "rows"}}
        existing = operations.entries(session, user, month, month, conflicts=True)
        fields = ("kind", "store", "start", "end", "tool", "spend", "clicks", "leads", "note")
        writable = {"kind", "store", "start", "end", "tool", "spend", "clicks", "leads", "note"}
        # Read projections often carry display-only columns such as cpc,
        # ctr, source or label. They are useful for reasoning but cannot be
        # written to the ledger. Keep the writable subset before applying the
        # normal business validator.
        # Keep the raw writable row for save_batch.  `operations.clean` adds a
        # derived month field, which is valid in its return projection but is
        # intentionally rejected when passed back as an input row.
        raw_rows = [{k: v for k, v in item.items() if k in writable}
                    for item in data.get("rows", [])]
        normalized = [operations.clean(item) for item in raw_rows]
        def same(left, right):
            return all(left.get(k) == right.get(k) for k in fields)
        fresh = [raw for raw, item in zip(raw_rows, normalized)
                 if not any(same(item, row) for row in existing)]
        if not fresh:
            result = dict(count=0, date=month+"-01", message="相同投放记录已存在，无需重复登记")
        else:
            data = dict(data, rows=fresh)
            result = app.COMMANDS[action](session, user, data)
    else:
        result = app.COMMANDS[action](session, user, data)
    reply = dict(result or {})
    if action == "ad_batch":
        # Capture the exact records created by this request for a later batch
        # undo.  The business handler has already run inside this transaction.
        session.flush()
        from .models import Draft
        rows=[row for row in session.scalars(select(Draft).filter_by(
            actor_id=user.id,origin="marketing",status="已登记"))
              if row.id not in before_marketing_ids and row.created_at and
              row.model_name == str(data.get("month", ""))]
        # The key is idempotent, so returning a bounded undo manifest is safe.
        reply["undo"]={"action":"ad_void","ids":[row.id for row in rows]}
        if planned_diff:
            reply["diff"] = planned_diff
    record = RequestLog(id=uid(), actor_id=user.id, key="agent:" + key,
                        payload_hash=fingerprint, reply=reply)
    session.add(record)
    trace(session, user, "智能体业务接口", str(reply.get("id", record.id)), action)
    out = dict(action=action, key=key, **reply, replayed=False)
    out.setdefault("summary", str(reply.get("message") or "业务操作已完成"))
    return out


def run(turn, args: dict):
    """Execute one authorized first-party business command from a chat turn."""
    with db.write() as (session, _):
        user = _actor(session, turn.actor)
        return run_in_session(session, user, args)

