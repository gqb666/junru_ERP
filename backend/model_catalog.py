"""Compact tool advertisements. The full registered schemas remain authoritative."""
from __future__ import annotations

from agent.extended_schemas import REPORTS, SHOP
from . import config

# Non-strict native adapters commonly have a fixed function-count budget.
# Every tool remains searchable and can be promoted in the next response.
DIRECT_LIMIT = 128
DETAIL = frozenset({
    "create_presentation", "create_document", "create_workbook", "read_file", "execute_script", "task_plan", "batch_shop_data",
    "draw_chart", "run_skill_script", "load_skill", "search_skills", "search_capabilities",
    "web_search", "web_fetch", "delegate_tasks", "shop_1688_inquiry_details",
    "shop_1688_inquiry_compare", "shop_1688_ad_compare", "shop_1688_ad_matrix",
    "project_shell", "list_orders", "list_payments", "find_subjects", "run_python",
    "sales_summary", "cash_summary", "import_skill", "read_skill_file", "add_mcp", "install_cli", "list_cli", "run_cli",
})


def requested(records):
    """Expand tools the model chose, including names from trusted catalog hits."""
    hits = []
    for row in reversed(records):
        name = row["tool"]
        hits.append(name)
        if name == "search_accio_tools":
            hits.append("describe_accio_tool")
        if name == "request_accio_action":
            hits.append("get_accio_action")
        if name == "add_mcp" and row["result"].get("success"):
            hits.extend(t["name"] for t in row["result"].get("data", {}).get("tools", ()))
        if name == "search_capabilities" and row["result"].get("success"):
            for hit in row["result"].get("data", {}).get("items", ()):
                if hit.get("kind") in {"tool", "mcp"}:
                    hits.append(hit["name"])
                elif hit.get("kind") == "bundle":
                    hits.extend(hit.get("tools", ()))
    return list(dict.fromkeys(hits))


def brief(tool):
    fn = tool["function"]
    name = fn["name"]
    params = fn["parameters"]
    fields = params.get("properties", {})
    # Keep field names and types, especially enum/date constraints. The model
    # can expand any long description by name. Nested write schemas stay intact.
    compact = (name in SHOP or name in REPORTS)
    props = {}
    for key, field in fields.items():
        if key == "progress":
            props[key] = {"type": "string", "maxLength": 28}
        elif compact and field.get("type") in {"string","integer","number","boolean"}:
            props[key] = {k:v for k,v in field.items() if k != "description"}
        else:
            props[key] = field
    if compact:
        title = SHOP.get(name) or REPORTS[name][3]
    else:
        title = fn.get("description", "")
    return dict(type="function",function=fn | {"description":title,"parameters":params | {"properties":props}})


def select(definitions, records, *, limit=None):
    """No question text, routing score, or role heuristics enter this choice."""
    limit = DIRECT_LIMIT if limit is None else limit
    indexed = {entry["function"]["name"]:entry for entry in definitions}
    hits = requested(records)
    detailed = set(hits) | DETAIL
    if len(indexed) > limit:
        # Preserve the agent's mounted tools and runtime. Large domain catalogs
        # stay searchable, and an explicit discovery always promotes a match.
        mounted = [n for n in indexed if n.startswith(("jr_mcp_", "project_"))]
        related = {"describe_accio_tool", "get_accio_action"}
        primary = [n for n in indexed if n not in related]
        general = [n for n in primary if n not in SHOP and n not in REPORTS]
        ordered = ["search_capabilities", *hits, *sorted(DETAIL), *mounted, *general, *primary, *indexed]
        names = list(dict.fromkeys(n for n in ordered if n in indexed))[:limit]
    else:
        names = list(indexed)
    # Expose full native JSON schemas directly to the model instead of
    # stripping parameter descriptions with brief(), eliminating extra
    # discovery round-trips.
    tools = [indexed[n] for n in names]
    # Keep deterministic tool ordering across rounds for provider KV-cache stability.
    from .agent_core.cache import stable_tool_order
    tools = stable_tool_order(tools)
    hidden = [key for key in indexed if key not in names]
    note = ""
    if hidden:
        note = "\n另有已授权工具，按名调用 search_capabilities 展开。"+config.serialize(hidden)
    return tools, note
