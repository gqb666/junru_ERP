"""Unified title index for an employee. Conversation bodies stay in their original channel."""
from __future__ import annotations

from sqlalchemy import func, or_, select
from sqlalchemy.orm import defer

from . import agent_space, auth, chat, shop_agent
from .core import Rule, need, only, txt
from .models import Draft, uid

PIN = "conversation_pin"
MISSING = "会话不存在或已不可见。"


def profiles(session, user):
    """Map private origin hashes only to roles currently available to this actor."""
    origins = {"chat":{}, "agent1688":{}}
    for doc, _ in agent_space.visible(session, user, "agent", active=True):
        meta = agent_space.unpack(doc)
        if doc.origin=="global" and not agent_space.applies(meta,user):
            continue
        channel = meta["channel"]
        origin = agent_space.thread_origin(doc.id, channel=="agent1688")
        origins[channel][origin] = doc.id
    return origins


def channel_rows(session, user, shop, roles, thread=""):
    try:
        _, _, _, _, scope = chat.member_context(session, user, shop)
    except Rule as exc:
        if exc.status == 403:
            return
        raise
    scopes = [scope] if shop else [scope, session.info.get("legacy_chat_scope")]
    channel = "agent1688" if shop else "chat"
    # Select only the first title and latest update. Full expressions, answer
    # bodies and attachment blocks do not belong in a sidebar response.
    kind = shop_agent.KIND if shop else chat.KIND
    clause = [Draft.actor_id==user.id, Draft.kind==kind, Draft.fingerprint.in_(scopes),
              or_(~Draft.origin.startswith("ap:"), Draft.origin.in_(tuple(roles)))]
    if thread:
        clause.append(Draft.model_name==thread)
    rank = select(
        Draft.id,
        func.row_number().over(partition_by=Draft.model_name,
            order_by=(Draft.created_at, Draft.id)).label("first_row"),
        func.row_number().over(partition_by=Draft.model_name,
            order_by=(Draft.created_at.desc(), Draft.id.desc())).label("last_row")
    ).where(*clause).subquery()
    query = (select(Draft).join(rank, Draft.id==rank.c.id)
             .where(or_(rank.c.first_row==1,rank.c.last_row==1))
             .order_by(Draft.model_name, Draft.created_at, Draft.id).options(defer(Draft.result)))
    rows = {}
    offset = 0
    while True:
        docs = list(session.scalars(query.limit(40).offset(offset)))
        if not docs:
            break
        visible = {item.id:msg for item,msg in chat.visible_messages(session,user,docs,scope,shop)}
        for doc in docs:
            item = visible.get(doc.id)
            if not item:
                rows[doc.model_name] = None
                continue
            row = rows.setdefault(doc.model_name, dict(
                id=doc.model_name, channel=channel, profile=roles.get(doc.origin, ""),
                title=" ".join(item["question"].split())[:60], updated_at=doc.created_at))
            if row:
                row["updated_at"] = doc.created_at
        offset += len(docs)
        if len(docs)<40:
            break
    yield from (r for r in rows.values() if r)


def resumable(session, req, user, channel, roles, thread=""):
    """A waiting first turn has a sealed task but no transcript row yet.

    Never surface the title of a superseded request or give a client an
    approval token in the navigation index. Reuse the task checks on open.
    """
    from . import config, task_journal
    from .models import TaskRun

    candidates = select(TaskRun.id, func.row_number().over(
        partition_by=TaskRun.thread,
        order_by=(TaskRun.created_at.desc(), TaskRun.id.desc())
    ).label("position")).filter_by(actor_id=user.id, channel=channel)
    if thread:
        candidates = candidates.where(TaskRun.thread == thread)
    heads = candidates.subquery()
    pending = select(TaskRun).join(heads, heads.c.id == TaskRun.id).where(
        heads.c.position == 1, TaskRun.state.in_(("running", "approval", "paused")), TaskRun.risk.is_(False))
    # Finish the metadata query before checking references, so the per-row
    # lookups also work with drivers that prohibit two unbuffered cursors.
    for row in session.scalars(pending.options(defer(TaskRun.checkpoint))).all():
        if not row.checkpoint or (row.profile and row.profile not in roles.values()):
            continue
        try:
            task_journal.visible(session, req, row.id)
            data = task_journal.unseal(row.checkpoint)
            task_journal.require_visible_refs(session, user, data)
        except Rule as exc:
            if exc.status in (403, 404, 409):
                continue
            raise
        yield row, data, " ".join(config.decrypt(row.label_enc).split())[:60]


def pending_message(session, req, user, shop, profile, key, last):
    from . import task_journal

    channel = "agent1688" if shop else "chat"
    roles = profiles(session, user)[channel]
    for row, data, title in resumable(session, req, user, channel, roles, key):
        if row.profile != profile or data.get("last", "") != last:
            continue
        proposal = data.get("waiting") if row.state == "approval" else None
        # Reading a paused task must remain possible even when its execution
        # control stamp is stale. The continuation endpoint performs the full
        # version check immediately before resuming. Re-running prepare here
        # used to turn a visible paused row into an empty conversation after a
        # browser reconnect or deployment.
        if row.state == "approval":
            try:
                task_journal.prepare(session, req, row.id, row.version, proposal["id"] if proposal else None)
            except Rule as exc:
                if exc.status in (403, 404, 409, 422):
                    return None
                raise
        question = "\n\n补充要求\n".join(
            [data["text"], *(item["text"] for item in data.get("updates", ()))])
        # Old inspection handles are not usable until the task is committed.
        steps = [{k:v for k,v in step.items() if k != "inspect"} for step in data.get("steps", ())]
        info = dict(id=row.id, version=row.version, status=row.state, question=question, steps=steps)
        if proposal:
            info["approval"] = proposal["preview"] | dict(task_id=row.id, version=row.version,
                                                          thread_id=row.thread)
        return dict(id=row.thread, title=title, updated_at=row.updated, messages=[], pending=info,
                    project=task_journal.project_of(row), folder=row.folder)
    return None


def index(session, req):
    user=auth.current(req,session)
    by_role=profiles(session,user)
    rows=[]
    for channel, roles in by_role.items():
        saved = {item["id"]:item for item in channel_rows(session, user, channel=="agent1688", roles)}
        for row, data, title in resumable(session, req, user, channel, roles):
            if row.thread not in saved and data.get("last"):
                continue
            item = saved.setdefault(row.thread, dict(id=row.thread, channel=channel, profile=row.profile,
                                                      title=title, updated_at=row.updated))
            if item["profile"] == row.profile and item["updated_at"] <= row.updated:
                item.update(pending=row.state, updated_at=row.updated)
        rows.extend(saved.values())
    pins=dict(session.execute(select(Draft.model_name, Draft.created_at).where(
        Draft.actor_id==user.id,Draft.kind==PIN,Draft.status=="已置顶")).all())
    for row in rows:
        row["pinned_at"]=pins.get(row["id"],"")
    rows.sort(key=lambda r:(r["pinned_at"],r["updated_at"],r["id"]),reverse=True)
    return dict(threads=rows)


def pin(session,req,data):
    from .models import now
    only(data,("channel","id","pinned"))
    user=auth.current(req,session)
    channel=data.get("channel")
    flag=data.get("pinned")
    need(channel in ("chat","agent1688") and type(flag) is bool,"请核对会话设置。",422)
    key=txt(data.get("id"),"会话",48)
    match=next(channel_rows(session,user,channel=="agent1688",profiles(session,user)[channel],key),None)
    need(match,MISSING,404,"NOT_FOUND")
    saved=session.scalar(select(Draft).filter_by(actor_id=user.id,kind=PIN,model_name=key))
    if not saved:
        saved=Draft(id=uid(),actor_id=user.id,kind=PIN,origin=channel,model_name=key,
                    payload_enc="",fingerprint="",request_key="conversation-pin:"+key)
        session.add(saved)
    saved.status="已置顶" if flag else "未置顶"
    saved.created_at=now()
    return dict(id=key,pinned_at=saved.created_at if flag else "")
