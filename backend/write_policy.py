"""Common Allow / Ask / Deny classification for side effects."""
from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
import re

from .core import need


class AccessMode(StrEnum):
    """An interactive user's choice, never a capability granted to a tool."""

    ASK = "ask"
    FULL = "full"

    @classmethod
    def parse(cls, value):
        need(isinstance(value, str) and value in (cls.ASK, cls.FULL),
             "请选择请求批准或完全访问。", 422, "INVALID_ACCESS_MODE")
        return cls(value)


class Decision(StrEnum):
    ALLOW="allow"
    ASK="ask"
    DENY="deny"


@dataclass(frozen=True)
class WriteDecision:
    decision: Decision
    reason: str
    confirmed: bool = False
    automatic: bool = False


READ_PREFIXES=("read_", "list_", "search_", "get_", "inspect_","cash_","sales_","inquiry_","receivables","get_")
HIGH_RISK=("delete", "remove", "send", "publish", "post", "pay", "approve", "write", "edit")


def classify(name: str, *, granted: bool, confirmed: bool=False,
             external_write: bool=False) -> WriteDecision:
    """Classify an operation without inspecting user wording.

    Permission and confirmation are supplied by the caller after live
    `turn.verify`. This function is intentionally independent of intent.
    """
    if not granted:
        return WriteDecision(Decision.DENY,"当前成员没有该工具权限")
    lowered=name.casefold()
    readonly=lowered.startswith(READ_PREFIXES) or lowered in {
        "run_python","project_files","project_command","inspect_tables",
        "search_capabilities","batch_read_tools","execute_script","task_plan",
        "prepare_business_draft","remember_preference","create_document","create_presentation","create_workbook","extend_workbook","draw_chart",
        "project_edit","project_export","project_shell","web_search","web_fetch","run_skill_script"}
    if readonly and not external_write:
        return WriteDecision(Decision.ALLOW,"只读或隔离计算")
    if confirmed:
        return WriteDecision(Decision.ALLOW,"已确认副作用操作", confirmed=True)
    return WriteDecision(Decision.ASK,"这项操作可能修改数据或运行命令。确认后仅执行本次操作。")


_SHELL_CHANGES = re.compile(
    r"(?:\brm\b|\bdel\b|\bmove\b|\bmv\b|\bchmod\b|\bchown\b|\bshutdown\b|\bgit\s+(?:push|reset|clean)\b"
    r"|\bdocker\b|\bpip3?\s+install\b|\bnpm\s+(?:install|i|publish)\b|\btee\s+"
    r"|os\.(?:remove|unlink|rmdir)\b|shutil\.rmtree\b|(?:unlink|rm)Sync\b"
    r"|(?:^|[^0-9&])>{1,2}\s*[^&\s]"
    r"|\bcurl\b[^\n]*(?:-X\s*(?:POST|PUT|DELETE|PATCH)\b|--data\b|-d\s)"
    r"|network\s*=\s*true)",
    re.I,
)


def operation(spec, args):
    """Choose a policy from the registered action and its resolved parameters."""
    name = spec.name
    effect = spec.side_effect
    if name == "project_edit":
        effect = any(isinstance(item, dict) and item.get("op") == "delete"
                     for item in args.get("files", ()))
    elif name == "project_shell":
        command = str(args.get("command", "")).casefold()
        effect = bool(args.get("network") or args.get("skill_id") or _SHELL_CHANGES.search(command))
    elif name == "project_export":
        effect = False
    elif name == "run_skill_script":
        from . import skill_hub
        effect = skill_hub.side_effect(str(args.get("skill_name", "")))
    if spec.approval == "auto":
        return WriteDecision(Decision.ALLOW, "工具注册声明允许自动执行")
    if spec.approval == "ask":
        return WriteDecision(Decision.ASK, "工具注册声明需要确认")
    if spec.readonly and not effect and not spec.side_effect:
        return WriteDecision(Decision.ALLOW, "工具声明为只读")
    return classify(name, granted=True, external_write=effect)
