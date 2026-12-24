"""Generic Agent runtime primitives.

The kernel owns the model/tool loop vocabulary. Business modules contribute
ToolSpec instances and lifecycle hooks, but they do not decide user intent.
Authorization remains a callback so every turn and every tool invocation can
re-check the live session before doing work.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import inspect
from typing import Any, Callable, Iterable

from jsonschema import Draft202012Validator
from .core import Rule, need
from .write_policy import Decision, classify


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    schema: dict[str, Any]
    handler: Callable[[Any, dict[str, Any]], Any]
    readonly: bool = False
    side_effect: bool = False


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

    def execute(self, session: Any, name: str, arguments: dict[str, Any]) -> Any:
        spec = self.get(name)
        need(Draft202012Validator(spec.schema).is_valid(arguments),
             "工具参数不符合当前工具契约。", 422, "TASK_INPUT")
        if self._authorize:
            self._authorize(name)
        # The adapter validates the complete schema and performs the final
        # turn.verify call. The kernel never receives credentials or SQL.
        return spec.handler(session, arguments)


@dataclass
class AgentSessionContext:
    """Small, serializable core state. Extensions stay outside this object."""

    session_id: str
    actor_id: str
    requests: int = 0
    tool_calls: int = 0
    records: list[dict[str, Any]] = field(default_factory=list)
    pending: list[dict[str, Any]] = field(default_factory=list)
    compacted: bool = False
    stopped: bool = False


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

    def dispatch(self, context: AgentSessionContext, name: str,
                 arguments: dict[str, Any], session: Any) -> Any:
        self.authorize()
        if self.before_tool:
            self.before_tool(name, arguments)
        spec = self.registry.get(name)
        policy = classify(name, granted=True, confirmed=bool(getattr(session, "write_confirmed", False)),
                          external_write=spec.side_effect)
        if policy.decision is Decision.DENY:
            raise Rule(policy.reason,403,"FORBIDDEN")
        result = self.registry.execute(session, name, arguments)
        context.tool_calls += 1
        context.records.append(dict(tool=name, arguments=arguments, policy=policy.decision.value, result=result))
        if self.after_tool:
            self.after_tool(name, arguments, result)
        if self.compact:
            self.compact(context)
        return result

    async def dispatch_async(self, context: AgentSessionContext, name: str,
                             arguments: dict[str, Any], session: Any) -> Any:
        self.authorize()
        if self.before_tool:
            self.before_tool(name, arguments)
        spec = self.registry.get(name)
        # Chat graph nodes already passed the model proposal through the
        # session's resolver.  That resolver adds server-side defaults and
        # opaque display aliases, so validating the compact public schema a
        # second time would reject legitimate resolved arguments.  Standalone
        # registry users still get strict validation through `execute`.
        if not hasattr(session, "resolve_sync"):
            need(Draft202012Validator(spec.schema).is_valid(arguments),
                 "工具参数不符合当前工具契约。", 422, "TASK_INPUT")
        policy = classify(name, granted=True, confirmed=bool(getattr(session, "write_confirmed", False)),
                          external_write=spec.side_effect)
        if policy.decision is Decision.DENY:
            raise Rule(policy.reason,403,"FORBIDDEN")
        result = spec.handler(session, arguments)
        if inspect.isawaitable(result):
            result = await result
        context.tool_calls += 1
        context.records.append(dict(tool=name, arguments=arguments, policy=policy.decision.value, result=result))
        if self.after_tool:
            self.after_tool(name, arguments, result)
        if self.compact:
            self.compact(context)
        return result
