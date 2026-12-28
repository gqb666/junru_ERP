"""Prefix-stable prompt and tool assembly for high KV-cache hit rates.

OpenCode / pi-agent keep the system prompt and tool declarations byte-identical
across rounds within a turn.  Dynamic per-round reminders (repair hints, task
checklist status, doom-loop nudges, retry instructions) belong at the *tail* of
the message list rather than mutating ``messages[0]`` and invalidating the
provider's prompt cache.
"""
from __future__ import annotations

from typing import Any


def append_runtime_note(messages: list[dict[str, Any]], note: str) -> list[dict[str, Any]]:
    """Attach a per-round runtime note without invalidating KV-cache on tool rounds.

    When the conversation ends with a ``tool`` message (multi-round native tool
    calling, where KV-cache reuse matters most), append a trailing ``user``
    advisory so ``messages[0]`` remains byte-identical across rounds.
    When the conversation ends with a ``user`` message (first round, plain
    fallback, or multimodal vision request), preserve the user message verbatim
    and attach the note to ``messages[0]``.
    """
    text = (note or "").strip()
    if not text or not messages:
        return messages
    if messages[-1].get("role") == "tool":
        return [*messages, {"role": "user", "content": "[运行提示]\n" + text}]
    head = dict(messages[0])
    head["content"] = str(head.get("content", "")) + "\n" + text
    return [head, *messages[1:]]


def stable_tool_order(tools: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Return tools sorted deterministically by function name for cache stability."""
    return sorted(tools, key=lambda item: item.get("function", {}).get("name", ""))
