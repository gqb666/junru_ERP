"""User-authored changes to a running task. One application process per workspace."""
from dataclasses import dataclass, field
from typing import Any

from . import auth, db
from .core import need, only, txt


@dataclass
class Inbox:
    turn: Any
    pending: list[dict] = field(default_factory=list)
    accepting: bool = True


_live: dict[str, Inbox] = {}


def register(turn):
    from .workflows import Identity
    if not isinstance(turn.req, Identity):
        with db._write_lock:
            _live[turn.archive.key] = Inbox(turn)


def release(turn):
    with db._write_lock:
        box = _live.get(turn.archive.key)
        if box and box.turn is turn:
            del _live[turn.archive.key]


def pending(turn):
    box = _live.get(turn.archive.key)
    return list(box.pending) if box and box.turn is turn else []


def consume(turn, *, close=False):
    """Atomically close before effects or a final answer, or return the late input."""
    with db._write_lock:
        box = _live.get(turn.archive.key)
        if not box or box.turn is not turn:
            return []
        edits = box.pending
        box.pending = []
        box.accepting = not close or bool(edits)
        if edits:
            turn.task.updates.extend(edits)
            turn.task.queued.clear()
            turn.work_pending = "用户刚补充了要求。保留已核实的结果，依据最新补充继续，不要重复成功的写入。"
        return edits


def submit(req, key, data):
    from . import task_journal as journal
    only(data, ("thread", "text", "key"))
    extra = txt(data.get("text"), "补充要求", 16000)
    ident = txt(data.get("key"), "请求号", 96)
    with journal.transaction() as session:
        user = auth.current(req, session)
        box = _live.get(key)
        need(box and box.turn.actor == user.id and data.get("thread") == box.turn.thread,
             "该任务不存在或已结束。", 404)
        turn = box.turn
        turn.verify(session)
        row = journal.active(session, turn)
        known = turn.task.updates + box.pending
        for item in known:
            if item["id"] == ident:
                need(extra == item["text"], "这条补充已经改变。", 409)
                return {"accepted": True}
        from . import agent_flow
        need(box.accepting and not row.risk and row.checkpoint and turn.requests < agent_flow.MAX_REQUESTS - 1,
             "这一步已在执行或即将结束，请稍后补充。", 409)
        need(sum(len(item["text"]) for item in known) + len(extra) <= 64000,
             "本次补充较长，请另发一条消息。")
        item = {"id": ident, "text": extra}
        state = journal.unseal(row.checkpoint)
        state["updates"] = known + [item]
        row.checkpoint = journal.seal(state)
        session.flush()
        box.pending.append(item)
    return {"accepted": True}
