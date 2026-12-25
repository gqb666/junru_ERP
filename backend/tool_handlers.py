"""Handler registry for runtime-owned tools.

Tool definitions describe *what the model may call*; this registry owns *which
implementation runs it*. Providers register a callable by tool name once at
import time. The generic runtime only validates and delegates, so adding a new
runtime tool no longer requires editing a chain of name comparisons.
"""
from __future__ import annotations

from typing import Callable

from .core import Rule, need


Handler = Callable[[object, str, dict, list], object]
HANDLERS: dict[str, Handler] = {}


def register(name: str, handler: Handler) -> None:
    need(isinstance(name, str) and name and callable(handler), "无效的工具处理器。", 500)
    need(name not in HANDLERS, "工具处理器重复注册。", 500)
    HANDLERS[name] = handler


def register_many(names, handler: Handler) -> None:
    for name in names:
        register(name, handler)


def dispatch(turn, name: str, args: dict, records: list):
    handler = HANDLERS.get(name)
    need(handler is not None, "未开放该操作。", 403, "FORBIDDEN")
    return handler(turn, name, args, records)
