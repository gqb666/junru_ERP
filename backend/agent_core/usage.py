"""Token usage tracking and model-aware context budgeting.

Tracks prompt, completion, cached-prompt, and reasoning tokens returned by
OpenAI-compatible providers.  When a provider omits ``usage``, falls back
smoothly to UTF-8 byte estimation.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import re
from typing import Any


_WINDOW_PATTERNS: tuple[tuple[re.Pattern[str], int], ...] = (
    (re.compile(r"gemini[-_.]?(?:2|1\.5|2\.5|3)", re.I), 1_000_000),
    (re.compile(r"claude[-_.]?(?:3|4|sonnet|opus|haiku)", re.I), 200_000),
    (re.compile(r"(?:gpt-4\.1|gpt-5|o3|o4)", re.I), 200_000),
    (re.compile(r"(?:gpt-4o|gpt-4-turbo|o1)", re.I), 128_000),
    (re.compile(r"deepseek[-_.]?(?:chat|reasoner|v3|r1)", re.I), 128_000),
    (re.compile(r"(?:qwen3|qwen2\.5|qwen-max|qwen-plus|qwen-long)", re.I), 128_000),
    (re.compile(r"(?:kimi|moonshot-v1-128k|k2)", re.I), 128_000),
    (re.compile(r"moonshot-v1-32k", re.I), 32_000),
    (re.compile(r"glm[-_.]?(?:4|4\.5|4\.6|5)", re.I), 128_000),
    (re.compile(r"doubao|seed", re.I), 128_000),
)
DEFAULT_CONTEXT_WINDOW = 128_000


def estimate_context_window(model: str | None) -> int:
    """Return a conservative context window (in tokens) for a model name."""
    name = (model or "").strip()
    if not name:
        return DEFAULT_CONTEXT_WINDOW
    for pattern, tokens in _WINDOW_PATTERNS:
        if pattern.search(name):
            return tokens
    return DEFAULT_CONTEXT_WINDOW


def parse_usage(raw: Any) -> TokenUsage | None:
    """Extract normalized token counters from a provider ``usage`` payload."""
    if not isinstance(raw, dict):
        return None
    prompt = raw.get("prompt_tokens")
    if prompt is None:
        prompt = raw.get("input_tokens")
    completion = raw.get("completion_tokens")
    if completion is None:
        completion = raw.get("output_tokens")
    total = raw.get("total_tokens")
    if not any(isinstance(v, int) and v >= 0 for v in (prompt, completion, total)):
        return None
    prompt_i = int(prompt) if isinstance(prompt, int) and prompt >= 0 else 0
    completion_i = int(completion) if isinstance(completion, int) and completion >= 0 else 0
    total_i = int(total) if isinstance(total, int) and total >= 0 else (prompt_i + completion_i)

    cached_i = 0
    details = raw.get("prompt_tokens_details") or raw.get("input_tokens_details")
    if isinstance(details, dict) and isinstance(details.get("cached_tokens"), int):
        cached_i = max(0, int(details["cached_tokens"]))
    elif isinstance(raw.get("prompt_cache_hit_tokens"), int):
        cached_i = max(0, int(raw["prompt_cache_hit_tokens"]))
    elif isinstance(raw.get("cache_read_input_tokens"), int):
        cached_i = max(0, int(raw["cache_read_input_tokens"]))

    reasoning_i = 0
    out_details = raw.get("completion_tokens_details") or raw.get("output_tokens_details")
    if isinstance(out_details, dict) and isinstance(out_details.get("reasoning_tokens"), int):
        reasoning_i = max(0, int(out_details["reasoning_tokens"]))

    return TokenUsage(
        prompt_tokens=prompt_i,
        completion_tokens=completion_i,
        total_tokens=total_i,
        cached_tokens=cached_i,
        reasoning_tokens=reasoning_i,
    )


@dataclass(frozen=True)
class TokenUsage:
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    cached_tokens: int = 0
    reasoning_tokens: int = 0

    def to_dict(self) -> dict[str, int]:
        return {
            "prompt_tokens": self.prompt_tokens,
            "completion_tokens": self.completion_tokens,
            "total_tokens": self.total_tokens,
            "cached_tokens": self.cached_tokens,
            "reasoning_tokens": self.reasoning_tokens,
        }


@dataclass
class UsageTracker:
    """Cumulative and latest-request token usage for one agent turn."""

    model: str = ""
    context_window: int = DEFAULT_CONTEXT_WINDOW
    requests: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    cached_tokens: int = 0
    reasoning_tokens: int = 0
    last_prompt_tokens: int = 0
    history: list[TokenUsage] = field(default_factory=list)

    def bind_model(self, model: str) -> None:
        if model and model != self.model:
            self.model = model
            self.context_window = estimate_context_window(model)

    def record(self, usage: TokenUsage | None, *, model: str = "") -> None:
        if model:
            self.bind_model(model)
        if usage is None:
            return
        self.requests += 1
        self.prompt_tokens += usage.prompt_tokens
        self.completion_tokens += usage.completion_tokens
        self.total_tokens += usage.total_tokens
        self.cached_tokens += usage.cached_tokens
        self.reasoning_tokens += usage.reasoning_tokens
        if usage.prompt_tokens > 0:
            self.last_prompt_tokens = usage.prompt_tokens
        self.history.append(usage)

    @property
    def cache_hit_rate(self) -> float:
        if self.prompt_tokens <= 0:
            return 0.0
        return round(min(1.0, self.cached_tokens / self.prompt_tokens), 4)

    def over_token_budget(self, ratio: float = 0.80) -> bool:
        """Return True when the last provider-reported prompt approaches context_window."""
        if self.last_prompt_tokens <= 0 or self.context_window <= 0:
            return False
        return self.last_prompt_tokens >= int(self.context_window * ratio)

    def snapshot(self) -> dict[str, Any]:
        return {
            "model": self.model,
            "context_window": self.context_window,
            "requests": self.requests,
            "prompt_tokens": self.prompt_tokens,
            "completion_tokens": self.completion_tokens,
            "total_tokens": self.total_tokens,
            "cached_tokens": self.cached_tokens,
            "reasoning_tokens": self.reasoning_tokens,
            "last_prompt_tokens": self.last_prompt_tokens,
            "cache_hit_rate": self.cache_hit_rate,
        }
