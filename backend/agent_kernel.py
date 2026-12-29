"""Generic Agent runtime primitives.

The kernel owns the model/tool loop vocabulary. Business modules contribute
ToolSpec instances and lifecycle hooks, but they do not decide user intent.
Authorization remains a callback so every turn and every tool invocation can
re-check the live session before doing work.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import inspect
import re
from typing import Any, Callable, Iterable

import anyio
from jsonschema import Draft202012Validator
from .core import Rule, need
from .write_policy import AccessMode, Decision, WriteDecision, operation


_PRIVATE = re.compile(r"token|secret|passw|authorization|cookie|key|credential|headers?", re.I)
_VALUE = re.compile(r"(?i)(bearer\s+|(?:token|password|secret|api[_-]?key)\s*[=:]\s*)[^\s,;]+")


def preview_arguments(values):
    """Only a display copy crosses the UI boundary. Execute the sealed original."""
    def clean(key, value, depth):
        if _PRIVATE.search(key):
            return "[已隐藏]"
        if key in {"code", "content", "data_json", "body", "markdown", "stdin"}:
            if isinstance(value, str):
                lines = value.count("\n") + (1 if value else 0)
                return f"[已隐藏 · {lines} 行 / {len(value)} 字]"
            return "[已隐藏]"
        if depth >= 4:
            return "…"
        if isinstance(value, dict):
            return {k: clean(k, v, depth + 1) for k, v in list(value.items())[:12]}
        if isinstance(value, list):
            return [clean("", v, depth + 1) for v in value[:10]]
        if isinstance(value, str):
            safe = _VALUE.sub(r"\1[已隐藏]", value)
            return safe[:300] + ("…" if len(safe) > 300 else "")
        return value

    return clean("", values, 0)


class ConfirmationRequired(Rule):
    """A single high-risk tool call that must be approved by the user."""

    def __init__(self, tool_name: str, arguments: dict[str, Any], reason: str,
                 approval_id: str, diff: dict[str, Any] | None = None):
        self.tool_name=tool_name
        self.arguments=dict(arguments)
        self.reason=reason
        self.approval_id=approval_id
        self.diff=diff or {}
        self.payload=dict(tool_name=tool_name,arguments=preview_arguments(arguments),reason=reason,
                          approval_id=approval_id,**({"diff":self.diff} if self.diff else {}))
        super().__init__("当前操作需要确认后才能继续。",409,"APPROVAL_REQUIRED")


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    schema: dict[str, Any]
    handler: Callable[..., Any]
    readonly: bool = False
    side_effect: bool = False
    coordinates: bool = False
    origin: str = "internal"
    group: str = "general"
    mutating: bool = False
    approval: str = ""
    tags: tuple[str, ...] = ()


class ToolRegistry:
    """One registry for local, business and remote adapters."""

    def __init__(self, *, authorize: Callable[[str], Any] | None = None):
        self._tools: dict[str, ToolSpec] = {}
        self._authorize = authorize

    def register(self, spec: ToolSpec) -> ToolSpec:
        need(spec.name and spec.name not in self._tools,
             "工具已经注册或名称为空。", 409, "TOOL_CONFLICT")
        self._tools[spec.name] = spec
        return spec

    def register_many(self, specs: Iterable[ToolSpec]) -> None:
        for spec in specs:
            self.register(spec)

    def get(self, name: str) -> ToolSpec:
        spec = self._tools.get(name)
        need(spec is not None, "当前任务没有该工具。", 403, "FORBIDDEN")
        return spec

    def names(self) -> tuple[str, ...]:
        return tuple(self._tools)

    def definitions(self) -> list[dict[str, Any]]:
        return [dict(type="function", function=dict(name=s.name,
                       description=s.description, parameters=s.schema))
                for s in self._tools.values()]

    def invoke(self, session, name, arguments, *, resolved=False, execution=None):
        spec = self.get(name)
        # Resolved arguments already passed a domain schema. They may contain
        # server-provided IDs that never appear in the model's public schema.
        if not resolved:
            need(Draft202012Validator(spec.schema).is_valid(arguments),
                 "工具参数不符合当前工具契约。", 422, "TASK_INPUT")
        if self._authorize:
            self._authorize(spec.name)
        if spec.coordinates:
            need(execution is not None, "当前调用缺少调度环境。", 422, "TASK_INPUT")
            return spec.handler(session, arguments, execution)
        return spec.handler(session, arguments)

    def execute(self, session: Any, name: str, arguments: dict[str, Any]) -> Any:
        return self.invoke(session, name, arguments)


@dataclass
class AgentSessionContext:
    """Small, serializable core state. Extensions stay outside this object."""

    session_id: str
    actor_id: str
    requests: int = 0
    attempts: int = 0
    tool_calls: int = 0
    records: list[dict[str, Any]] = field(default_factory=list)
    pending: list[dict[str, Any]] = field(default_factory=list)
    compacted: bool = False
    stopped: bool = False
    keep_records: bool = True


class AgentKernel:
    """Provider-neutral ReAct loop coordinator.

    The existing SSE graph can adopt these callbacks incrementally. The
    kernel does not inspect user text, choose a skill, or infer a business
    workflow. The model proposes calls, the registry validates them, and the
    lifecycle hooks decide only whether execution may continue.
    """

    def __init__(self, registry: ToolRegistry, *, authorize: Callable[[], Any],
                 before_tool: Callable[[str, dict[str, Any]], Any] | None = None,
                 after_tool: Callable[[str, dict[str, Any], Any], Any] | None = None,
                 compact: Callable[[AgentSessionContext], Any] | None = None):
        self.registry = registry
        self.authorize = authorize
        self.before_tool = before_tool
        self.after_tool = after_tool
        self.compact = compact

    @staticmethod
    def approval_id(session: Any, name: str, arguments: dict[str, Any]) -> str:
        from . import config
        return config.sign("agent-approval",config.serialize([
            getattr(session,"actor",getattr(session,"actor_id","")),
            getattr(session,"thread",getattr(session,"session_id","")),name,arguments,
            getattr(session, "policy", ""), getattr(session, "scope", ""),
            getattr(session, "directory_id", ""), getattr(session, "project_version", 0),
            getattr(session, "profile_stamp", ""), getattr(getattr(session, "archive", None), "key", "")
        ]))[:32]

    def check_policy(self, session, name, arguments):
        """Check for confirmation before marking a write in flight. Do not consume it here."""
        self.authorize()
        return self._policy(session, self.registry.get(name), name, arguments)

    def _policy(self, session: Any, spec: ToolSpec, name: str,
                arguments: dict[str, Any]) -> Any:
        policy = operation(spec, arguments)
        if policy.decision is Decision.DENY:
            raise Rule(policy.reason, 403, "FORBIDDEN")
        if policy.decision is Decision.ASK:
            # A pending one-shot confirmation must still match the sealed
            # action, even if the user switches modes while resuming it.
            confirmed = getattr(session, "confirmed_actions", ())
            if (not confirmed and getattr(session, "access_mode", None) is AccessMode.FULL
                    and not getattr(session, "collaborator", "")):
                return WriteDecision(Decision.ALLOW, "本次对话已选择完全访问", automatic=True)
            approval_id = self.approval_id(session, name, arguments)
            if approval_id not in confirmed:
                diff = None
                if name in {"business_command", "fill_business_table"} and hasattr(session, "actor"):
                    try:
                        from . import business_command
                        diff = business_command.preview(session, name, arguments)
                    except Exception:
                        # Preview is advisory.  A failed preview must not
                        # bypass the normal confirmation gate or disclose raw
                        # business data.
                        diff = None
                raise ConfirmationRequired(name, arguments, policy.reason, approval_id, diff)
            return WriteDecision(Decision.ALLOW, "已确认副作用操作", confirmed=True)
        return policy

    def _consume_approval(self, session: Any, name: str,
                          arguments: dict[str, Any], policy: Any) -> None:
        """Consume a confirmed side effect before its handler can run.

        The token is bound to the actor, thread, policy version, tool and
        arguments. Removing it before dispatch makes the approval one-shot,
        including when a handler raises or a model repeats the same call.
        """
        if not policy.confirmed:
            return
        actions=getattr(session, "confirmed_actions", None)
        if hasattr(actions, "discard"):
            actions.discard(self.approval_id(session,name,arguments))

    def dispatch(self, context: AgentSessionContext, name: str,
                 arguments: dict[str, Any], session: Any) -> Any:
        self.authorize()
        if self.before_tool:
            self.before_tool(name, arguments)
        spec = self.registry.get(name)
        policy=self._policy(session,spec,name,arguments)
        self._consume_approval(session,name,arguments,policy)
        result = self.registry.execute(session, name, arguments)
        context.tool_calls += 1
        if context.keep_records:
            context.records.append(dict(tool=name, arguments=arguments, policy=policy.decision.value, result=result))
        if self.after_tool:
            self.after_tool(name, arguments, result)
        if self.compact:
            value=self.compact(context)
            if inspect.isawaitable(value):
                close=getattr(value,"close",None)
                if close:close()
                raise RuntimeError("异步压缩回调必须通过 dispatch_async 调用")
        return result

    async def dispatch_async(self, context: AgentSessionContext, name: str,
                             arguments: dict[str, Any], session: Any, *,
                             resolved: bool = False, execution: Any = None) -> Any:
        # A live session check may perform database I/O. Do not block sibling
        # streams while checking the scope of a scheduled call.
        await anyio.to_thread.run_sync(self.authorize)
        if self.before_tool:
            self.before_tool(name, arguments)
        spec = self.registry.get(name)
        policy = self._policy(session, spec, name, arguments)
        self._consume_approval(session, name, arguments, policy)
        result = self.registry.invoke(session, name, arguments, resolved=resolved,
                                      execution=execution)
        if inspect.isawaitable(result):
            result = await result
        context.tool_calls += 1
        if context.keep_records:
            context.records.append(dict(tool=name, arguments=arguments, policy=policy.decision.value, result=result))
        if self.after_tool:
            self.after_tool(name, arguments, result)
        if self.compact:
            value=self.compact(context)
            if inspect.isawaitable(value):
                await value
        return result
