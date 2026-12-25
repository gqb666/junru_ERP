"""One logical directory for every skill visible in a conversation.

Legacy storages remain behind providers while the UI and model-facing APIs
resolve through this module.  Each entry has a canonical id and a ``load_with``
field; lookups accept the historical aliases (``guide:``, ``jr_`` and raw
enterprise ids) so existing links continue to work during migration.
"""
from __future__ import annotations

def _personal_item(item, query_terms):
    line = " ".join((item["id"], item["name"], item.get("description", ""))).casefold()
    if not all(term in line for term in query_terms):
        return None
    return dict(
        id=item["id"], title=item["name"], name=item["name"],
        summary=item.get("description", ""),
        category="个人技能", mode="guide", tools=[], status=item.get("status", "已发布"),
        access="readonly", missing=[], source="personal", channel=item.get("channel", "chat"),
        load_with="load_skill",
    )


def _hub_item(item):
    from . import skill_hub
    public = skill_hub.guide(item)
    public.update(name=item.get("name", public.get("title", "")),
                  source=item.get("source", "hub"),
                  channel=item.get("channel", "all"), load_with="load_skill")
    return public


def _decorate_legacy(item, shop, unified=False):
    value = dict(item)
    value.setdefault("title", value.get("name", value.get("id", "")))
    value.setdefault("summary", "")
    value.update(name=value.get("title", ""), source="playbook",
                 channel="all" if unified else "agent1688" if shop else "chat", load_with="load_skill")
    return value


def search_items(s, u, query="", *, shop=False, limit=1000, offset=0, store="", unified=False):
    """Return deduplicated cards from playbooks, hub and personal skills.

    Ordering follows the old ``skill_hub.search`` contract: exact id first,
    then dependency-gated entries, then alphabetical id. Hub replaces a
    same-id playbook card; a single canonical card is returned per id.
    """
    from . import agent_space, playbooks, shop_agent, skill_hub

    terms = query.strip().casefold().split()
    legacy = (playbooks.list_for(s, u, query, limit=10000)["items"] if unified else
              shop_agent.guides(u, query, limit=10000)["items"] if shop else
              playbooks.list_for(s, u, query, limit=10000)["items"])
    rows = {}
    for item in legacy:
        rows[item["id"]] = _decorate_legacy(item, shop, unified)

    # Hub is executable and is the canonical provider when two historical
    # sources used the same id.
    channel = "agent1688" if shop else "chat"
    for item in skill_hub.available(s, u, store, None if unified else channel):
        line = " ".join((item["id"], item["name"], item["description"], item.get("category", ""))).casefold()
        if all(term in line for term in terms):
            rows[item["id"]] = _hub_item(item)

    for item in agent_space.skills_for(s, u):
        if not unified and item.get("channel", "chat") != channel:
            continue
        row = _personal_item(item, terms)
        if row is not None:
            rows.setdefault(item["id"], row)

    ranked = sorted(rows.values(), key=lambda row: (
        row["id"].casefold() != query.strip().casefold(),
        row.get("mode") == "dependency", row["id"].casefold()))
    total = len(ranked)
    return dict(items=ranked[offset:offset + limit], total=total)


def search(s, u, query="", *, shop=False, limit=10, offset=0, store="", unified=False):
    """Model-facing search with one common schema for every skill provider."""
    data = search_items(s, u, query, shop=shop, limit=limit, offset=offset, store=store, unified=unified)
    return data


def _personal_skill(s, u, identifier, shop, unified=False):
    from . import agent_space
    channel = "agent1688" if shop else "chat"
    return next((item for item in agent_space.skills_for(s, u)
                 if item["id"] == identifier and (unified or item.get("channel", "chat") == channel)), None)


def personal_id(s, u, identifier, shop, unified=False):
    item = _personal_skill(s, u, identifier, shop, unified)
    return item["id"] if item else ""


def _load_personal(s, u, item, offset, reference=""):
    from . import skill_packages
    from .models import Draft
    from .core import Rule, need as _need
    body = item.get("content", "")
    path = reference or ""
    if path and path.lower() != "skill.md":
        doc = s.get(Draft, item["id"])
        resources = skill_packages.resources(doc.actor_id, (doc.result or {}).get("package", ""))
        _need(path in resources, "请使用技能资源列表里的完整相对路径。", 422, "TASK_INPUT")
        body = skill_packages.decode(resources[path])
    _need(type(offset) is int and 0 <= offset <= len(body), "技能段落位置无效，请用有效 offset 读取。", 422, "GUIDE_LOOKUP")
    chunk = body[offset:offset + 8000]
    return dict(id=item["id"], title=item["name"], summary=item["name"][:240], category="个人技能",
                mode="guide", tools=[], status="ready", access="readonly", missing=[],
                guide=chunk, offset=offset, total=len(body), more=offset + len(chunk) < len(body),
                references=list(item.get("resources", ()))[:200], scripts=[],
                provider_tools=[], source="personal", load_with="load_skill")


def load(s, u, identifier, *, offset=0, reference="", shop=False, unified=False):
    """Load a skill body/reference through the same contract for every source."""
    from .core import Rule
    from . import playbooks, skill_hub

    sid = str(identifier or "").strip()
    if sid.startswith("guide:"):
        sid = sid[6:]
    # Existing hub resolution supports ``guide:`` aliases and returns the
    # executable skill's controlled reference list.
    try:
        hub = skill_hub.get(sid, user=u)
    except Rule:
        hub = None
    if hub is not None:
        if not unified and hub.get("channel", "all") not in ("all", "agent1688" if shop else "chat"):
            raise Rule("此技能不属于当前智能体。", 403, "FORBIDDEN")
        return skill_hub.load(sid, offset, reference, item=hub)

    personal = _personal_skill(s, u, sid, shop, unified)
    if personal is not None:
        return _load_personal(s, u, personal, offset, reference)

    # The legacy playbook index already understands raw ids, titles and
    # their original aliases. It remains the text-method provider.
    try:
        legacy_id = playbooks.chat_guide_id(s, u, sid, shop)
    except Rule:
        if reference:
            raise Rule("当前技能没有该参考文件。", 422, "GUIDE_LOOKUP") from None
        raise
    if reference:
        raise Rule("当前技能没有该参考文件。", 422, "GUIDE_LOOKUP")
    return playbooks.read_page(s, u, legacy_id, offset)


def resolve_alias(s, u, identifier, *, shop=False):
    """Return a canonical id for a model/user supplied skill identifier."""
    from .core import Rule
    from . import playbooks, skill_hub
    sid = str(identifier or "").strip().removeprefix("guide:")
    try:
        return skill_hub.get(sid, user=u)["id"]
    except Rule:
        pass
    try:
        return playbooks.chat_guide_id(s, u, sid, shop)
    except Rule:
        pass
    return personal_id(s, u, sid, shop)
