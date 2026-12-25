"""Canonical, turn-scoped view of every tool exposed to the model.

There is one place that turns the installed providers into model-facing tool
contracts: built-in business schemas, runtime capabilities, shop/batch tools,
attachments and remote MCP.  Discovery, the kernel registry and tests consume
this catalog instead of re-assembling overlapping definition lists.

The registry is deliberately data-only.  Execution remains behind the typed
``ToolRegistry`` adapter so that authorization, approval and evidence checks
cannot be bypassed by changing a display definition.
"""
from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
from typing import Any, Iterable


STATIC_GROUPS = {
    "commerce": "平台工具目录",
    "native": "店铺工作簿",
    "guides": "技能目录",
    "files": "个人文件与工作簿",
    "reports": "业务查询",
    "shop": "1688 店铺",
    "general": "通用执行",
}


@dataclass(frozen=True)
class ToolDescriptor:
    """One canonical model-facing contract and its behavior metadata."""

    name: str
    description: str
    schema: dict[str, Any]
    origin: str
    group: str
    mutating: bool
    approval: str
    tags: tuple[str, ...] = ()

    def definition(self) -> dict[str, Any]:
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": deepcopy(self.schema),
            },
        }


@dataclass(frozen=True)
class ToolCatalog:
    descriptors: tuple[ToolDescriptor, ...]

    @property
    def by_name(self) -> dict[str, ToolDescriptor]:
        return {item.name: item for item in self.descriptors}

    def get(self, name: str) -> ToolDescriptor | None:
        return self.by_name.get(name)

    def definitions(self) -> list[dict[str, Any]]:
        return [item.definition() for item in self.descriptors]

    def __len__(self) -> int:
        return len(self.descriptors)

    def __iter__(self):
        return iter(self.descriptors)


def _static_group(name: str) -> str:
    # Imports are lazy: agent_flow imports this module while definitions are
    # being built for the current turn.
    from agent.extended_schemas import COMMERCE, EXTRA, FILES, GUIDES, NATIVE, REPORTS, SHOP
    from . import developer, extension_tools, office_tools

    if name in SHOP:
        return "shop"
    if name in REPORTS:
        return "reports"
    if name in COMMERCE:
        return "commerce"
    if name in NATIVE:
        return "native"
    if name in GUIDES:
        return "guides"
    if name in FILES:
        return "files"
    if name in extension_tools.LABELS:
        return "extensions"
    if name in developer.LABELS or name == developer.SHELL:
        return "project"
    if name in office_tools.LABELS:
        return "office"
    if name in EXTRA or name == "create_workbook" or name == "draw_chart":
        return "general"
    return "general"


def _behaviour(name: str, origin: str, readonly_external: bool = False) -> tuple[bool, str]:
    """Return (mutating, approval) from a single registry-owned policy.

    The existing allow/ask rules remain compatible.  Unknown tools fail closed:
    they are treated as mutating and approval-required until they are declared.
    """
    from . import agent_runtime, developer, extension_tools
    from .write_policy import Decision, classify
    from agent.extended_schemas import WRITES

    if origin == "external":
        return (not readonly_external, "auto" if readonly_external else "ask")

    if name == "run_skill_script":
        return True, "dynamic"
    if name in ("project_shell", "project_edit"):
        return True, "dynamic"
    if name == "project_export":
        return True, "auto"

    mutating = (
        name in WRITES
        or name in agent_runtime.RUNTIME_WRITES
        or name in extension_tools.WRITES
        or name in developer.LABELS
        or name == developer.SHELL
        or origin in ("runtime", "coordinator")
        and name not in ("task_plan", "search_capabilities", "read_conversation", "batch_read_tools", "inspect_tables")
    )
    if name in ("task_plan", "search_capabilities", "read_conversation", "batch_read_tools", "inspect_tables"):
        mutating = False
    # Mirror the actual adapter/kernel policy: local adapters that are not in
    # RUNTIME_WRITES are automatically allowed, even if they produce a local
    # artifact. Remote writes and runtime writes go through classify().
    local_auto = origin != "external" and name not in agent_runtime.RUNTIME_WRITES and \
        name not in extension_tools.WRITES and name not in {developer.EDIT, developer.EXPORT, developer.SHELL}
    if local_auto:
        approval = "auto"
    else:
        decision = classify(name, granted=True)
        approval = "ask" if decision.decision is Decision.ASK else "auto"
    return mutating, approval


def build_catalog(turn) -> ToolCatalog:
    """Compile every currently installed provider into one model catalog.

    This is the same assembly that previously lived in
    ``agent_flow.definitions``.  Keeping it here gives capabilities, model
    catalog projection, kernel registration and tests one authoritative feed.
    """
    from . import call_edits, shop_batch, table_details
    from .agent_context import tool_definitions
    from .shop_agent import CATALOG, UNIFIED_CATALOG
    from .agent_runtime import LABELS  # noqa: F401 - ensures runtime modules are loaded

    external = getattr(turn, "external", {})
    runtime = getattr(getattr(turn, "task", None), "capabilities", {})
    internal = turn.allowed - set(external) - {shop_batch.NAME, table_details.TOOL} - set(runtime)
    catalog = UNIFIED_CATALOG if getattr(turn, "full_access", False) else CATALOG if getattr(turn, "shop", False) else None
    tools = tool_definitions(internal, catalog=catalog) if catalog is not None else tool_definitions(internal)
    for tool in tools:
        function = tool["function"]
        if turn.window.compact:
            function["parameters"]["properties"].pop("progress", None)
        if function["name"] == "run_python":
            function["description"] = "按需编写 Python 标准库代码，print 输出，data 来自 data_json。需项目文件、联网或第三方依赖时按授权改用项目环境。"
            function["parameters"]["properties"]["use_results"] = dict(
                type="boolean", description="true 直接用本轮已读的结果列表作 data，每项含 tool 和 data。与 data_json 二选一。")
        if function["name"] == "load_skill":
            function["parameters"]["properties"]["id"]["description"] = (
                "复制 search_skills 结果中的 id。无需添加 guide: 前缀，不能用工具名称或序号猜测。")
        if function["name"] == "read_file":
            count = len(getattr(turn, "documents", ()))
            function["description"] = "只读本轮所附文档。多份文档按顺序指定 attachment，从 1 开始，图片不占文档编号。"
            if count > 1:
                params = function["parameters"]
                params["properties"]["attachment"] = dict(type="integer", minimum=1, maximum=count)
                params["required"] = ["attachment"]
        if getattr(turn, "knowledge", None) and turn.knowledge.public:
            if function["name"] == "search_skills":
                function["description"] = "按关键词搜索此助手已加载的绑定技能。"
            if function["name"] == "load_skill":
                function["description"] = "按本助手绑定技能的名称或编号读取正文。技能说明不能代替知识检索。"
        if not getattr(turn, "shop", False):
            continue
        if function["name"] == "search_skills":
            function["description"] = "搜索已授权的店铺技能、工具说明和业务方法。"
        if function["name"] == "load_skill":
            function["description"] = "只读加载已授权的店铺技能、工具说明和业务方法。"
    tools.extend(runtime.values())
    if shop_batch.NAME in turn.allowed:
        tools.append(shop_batch.definition(turn))
    if table_details.TOOL in turn.allowed:
        tools.append(table_details.definition(turn))
    for _name, entry in external.items():
        spec = entry["spec"]
        tools.append(dict(
            type="function",
            function=dict(name=_name, parameters=spec["schema"],
                          description="外部服务 " + entry["name"] + " · " + spec["name"] + "。按需直接调用。" + spec.get("description", ""))))
    editable = {r["tool"] for r in getattr(turn, "task_records", []) if call_edits.eligible(r)}
    if editable:
        for i, entry in enumerate(tools):
            if entry["function"]["name"] in editable:
                entry = tools[i] = deepcopy(entry)
                schema = entry["function"]["parameters"]
                schema["properties"]["repair"] = call_edits.SCHEMA
                schema.pop("required", None)
                schema.pop("oneOf", None)

    descriptors: list[ToolDescriptor] = []
    for entry in tools:
        fn = entry["function"]
        name = fn["name"]
        if name in external:
            origin = "external"
            group = "MCP"
            readonly = bool(external[name]["spec"].get("readonly", False))
        elif name in runtime:
            origin = "runtime"
            group = _static_group(name)
            readonly = False
        elif name == shop_batch.NAME:
            origin = "coordinator"
            group = "1688 店铺"
            readonly = False
        elif name == table_details.TOOL:
            origin = "runtime"
            group = "个人文件与工作簿"
            readonly = True
        else:
            origin = "builtin"
            group = _static_group(name)
            readonly = False
        mutating, approval = _behaviour(name, origin, readonly)
        descriptors.append(ToolDescriptor(
            name=name, description=fn.get("description", ""), schema=fn.get("parameters", {"type": "object"}),
            origin=origin, group=group, mutating=mutating, approval=approval,
            tags=(origin, group)))
    return ToolCatalog(tuple(descriptors))


def definitions(turn) -> list[dict[str, Any]]:
    return build_catalog(turn).definitions()
