"""Decoupled generic Agent runtime primitives.

This package intentionally has NO dependency on FastAPI, SQLAlchemy, ERP
tables, or 1688 business adapters.  It provides reusable, testable building
blocks inspired by OpenCode / pi-agent:

- ``usage``: provider token usage tracking and model-aware context budgeting
- ``doom_loop``: generic repeated-failure / oscillation detection
- ``events``: durable-in-memory task event broker with monotonic IDs for SSE reconnect
- ``cache``: prefix-stable prompt & tool assembly for high KV-cache hit rates
"""
from .cache import append_runtime_note, stable_tool_order
from .doom_loop import DoomLoopDetector, LoopAlert
from .events import EventStreamBroker, TaskStream, broker
from .usage import TokenUsage, UsageTracker, estimate_context_window

__all__ = [
    "DoomLoopDetector",
    "EventStreamBroker",
    "LoopAlert",
    "TaskStream",
    "TokenUsage",
    "UsageTracker",
    "append_runtime_note",
    "broker",
    "estimate_context_window",
    "stable_tool_order",
]
