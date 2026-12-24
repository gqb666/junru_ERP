"""Common Allow / Ask / Deny classification for side effects."""
from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum


class Decision(StrEnum):
    ALLOW="allow"
    ASK="ask"
    DENY="deny"


@dataclass(frozen=True)
class WriteDecision:
    decision: Decision
    reason: str
    confirmed: bool = False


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
        "prepare_business_draft","remember_preference","create_workbook","extend_workbook","draw_chart",
        "project_edit","project_export","project_shell","web_search","web_fetch","run_skill_script"}
    if readonly and not external_write:
        return WriteDecision(Decision.ALLOW,"只读或隔离计算")
    if confirmed:
        return WriteDecision(Decision.ALLOW,"已确认副作用操作", confirmed=True)
    return WriteDecision(Decision.ASK,"这项操作可能修改数据或运行命令。确认后仅执行本次操作。")
