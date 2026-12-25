"""Amend a failed, local computation using its model-authored input only."""
from copy import deepcopy
import json

from .core import Rule, need
from . import config

# An input patch is never a write replay or a shortcut to another capability.
EDITABLE = frozenset({"create_document", "create_presentation", "create_workbook", "extend_workbook", "draw_chart", "run_python", "execute_script"})
SCHEMA = {
    "type": "object",
    "description": "只改本轮同一工具的失败请求。ref 取错误回执的 repair_ref，path 优先使用 location.path（JSON 指针，数组下标从零起）。value_json 写更正值的 JSON 字符串。只传 repair 即可。",
    "properties": {
        "ref": {"type": "string", "maxLength": 64},
        "edits": {"type": "array", "minItems": 1, "maxItems": 80, "items": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "minLength": 2, "maxLength": 260},
                "value_json": {"type": "string", "maxLength": 64000},
                "remove": {"type": "boolean"},
            },
            "required": ["path"],
            "additionalProperties": False,
        }},
    },
    "required": ["ref", "edits"],
    "additionalProperties": False,
}


def eligible(record):
    return (record["tool"] in EDITABLE and record.get("repairable")
            and not record["result"].get("success")
            and "repair" not in record["args"]
            and not (record.get("step") or {}).get("recovered"))


def expand(name, raw, records):
    if name not in EDITABLE or "repair" not in raw:
        return raw
    from jsonschema import Draft202012Validator
    patch = raw["repair"]
    need(set(raw) == {"repair"} and Draft202012Validator(SCHEMA).is_valid(patch),
         "局部修正只需提供 repair.ref 和 repair.edits。", 422, "TASK_INPUT")
    old = next((r for r in records if r["id"] == patch["ref"] and r["tool"] == name and eligible(r)), None)
    need(old, "未找到本轮可修改的失败请求，请核对 repair_ref。", 422, "TASK_INPUT")
    data = deepcopy(old["args"])
    for change in patch["edits"]:
        path = change["path"]
        parts = path.split("/")
        need(not parts[0] and len(parts) <= 14, "局部修正路径需要从 / 开始。", 422, "TASK_INPUT")
        target = data
        try:
            for i, part in enumerate(parts[1:], start=1):
                key = part.replace("~1", "/").replace("~0", "~")
                if isinstance(target, list) and key.isdecimal():
                    key = int(key)
                if i < len(parts) - 1:
                    target = target[key]
                elif change.get("remove"):
                    del target[key]
                else:
                    target[key] = json.loads(change["value_json"], parse_constant=reject_non_number)
        except (ValueError, IndexError, KeyError, TypeError, RecursionError):
            raise Rule("无法修改该位置，请核对路径、下标和 JSON 值。", 422, "TASK_INPUT") from None
    need("repair" not in data and len(config.serialize(data)) <= 1000000,
         "修正请求过大或嵌套了另一项修正。", 422, "TASK_INPUT")
    return data


def reject_non_number(_):
    raise ValueError("non-finite number")
