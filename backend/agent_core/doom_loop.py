"""Generic doom-loop detection for autonomous agent tool loops.

Inspired by OpenCode / pi-agent: instead of hard-blocking an entire turn on
tool-name whitelists, observe consecutive failures and repeated tool patterns
so the model gets an explicit pivot signal before burning its entire budget.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import json
from typing import Any


@dataclass(frozen=True)
class LoopAlert:
    kind: str  # "repeat_call" | "tool_streak" | "global_streak"
    tool: str
    count: int
    guidance: str
    hard_stop: bool = False


def _stable_signature(tool: str, args: Any) -> str:
    try:
        encoded = json.dumps(args, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    except (TypeError, ValueError):
        encoded = repr(args)
    return f"{tool}:{encoded}"


@dataclass
class DoomLoopDetector:
    """Detects identical retries, same-tool failure streaks, and global stalls."""

    repeat_threshold: int = 3
    tool_failure_threshold: int = 4
    global_failure_threshold: int = 8
    same_error_warn_threshold: int = 4
    same_error_stop_threshold: int = 6
    _call_counts: dict[str, int] = field(default_factory=dict)
    _tool_fail_streak: dict[str, int] = field(default_factory=dict)
    _error_totals: dict[tuple[str, str], int] = field(default_factory=dict)
    _global_fail_streak: int = 0

    def observe(self, tool: str, args: Any, *, success: bool, error_code: str = "") -> LoopAlert | None:
        sig = _stable_signature(tool, args)
        self._call_counts[sig] = self._call_counts.get(sig, 0) + 1

        if success:
            self._tool_fail_streak[tool] = 0
            self._global_fail_streak = 0
            if self._call_counts[sig] >= self.repeat_threshold:
                return LoopAlert(
                    kind="repeat_call",
                    tool=tool,
                    count=self._call_counts[sig],
                    guidance=(
                        f"工具 {tool} 已使用相同参数连续调用 {self._call_counts[sig]} 次。"
                        "请直接使用已返回的回执推进下一步或作答，不要重复同一调用。"
                    ),
                    hard_stop=False,
                )
            return None

        self._tool_fail_streak[tool] = self._tool_fail_streak.get(tool, 0) + 1
        self._global_fail_streak += 1
        err_key = (tool, error_code or "ERROR")
        err_total = self._error_totals.get(err_key, 0) + 1
        self._error_totals[err_key] = err_total

        if self._global_fail_streak >= self.global_failure_threshold:
            return LoopAlert(
                kind="global_streak",
                tool=tool,
                count=self._global_fail_streak,
                guidance=(
                    f"已连续发生 {self._global_fail_streak} 次工具失败（最近错误 {error_code or 'ERROR'}）。"
                    "请停止无效重试，基于目前已核实的事实说明阻塞原因和下一步建议。"
                ),
                hard_stop=True,
            )

        if err_total >= self.same_error_stop_threshold:
            return LoopAlert(
                kind="error_budget",
                tool=tool,
                count=err_total,
                guidance=(
                    f"工具 {tool} 本轮已累计 {err_total} 次因同类错误（{error_code or 'ERROR'}）失败。"
                    "请立即停止重复尝试，直接向用户说明阻塞原因和已完成的进度。"
                ),
                hard_stop=True,
            )

        if err_total >= self.same_error_warn_threshold:
            return LoopAlert(
                kind="error_budget",
                tool=tool,
                count=err_total,
                guidance=(
                    f"工具 {tool} 本轮已累计 {err_total} 次出现同类错误（{error_code or 'ERROR'}）。"
                    "请勿继续微调重跑，必须排查根因、改用其他已授权方案，或直接说明缺口。"
                ),
                hard_stop=False,
            )

        if self._call_counts[sig] >= self.repeat_threshold:
            return LoopAlert(
                kind="repeat_call",
                tool=tool,
                count=self._call_counts[sig],
                guidance=(
                    f"工具 {tool} 使用相同参数已失败 {self._call_counts[sig]} 次。"
                    "禁止再次发送完全相同的参数；请根据原始错误修改参数或切换其他已授权工具。"
                ),
                hard_stop=False,
            )

        if self._tool_fail_streak[tool] >= self.tool_failure_threshold:
            return LoopAlert(
                kind="tool_streak",
                tool=tool,
                count=self._tool_fail_streak[tool],
                guidance=(
                    f"工具 {tool} 已连续失败 {self._tool_fail_streak[tool]} 次（最近错误 {error_code or 'ERROR'}）。"
                    "请先停下重新检查前置条件、权限或输入格式，换用另一种方法，或向用户说明具体缺口。"
                ),
                hard_stop=False,
            )

        return None
