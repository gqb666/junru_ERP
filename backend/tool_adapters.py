"""Adapters that connect the generic tool registry to Junru's tool hosts.

The AgentKernel only knows about ToolSpec and lifecycle callbacks. This module
owns transport details for a resolved call, including direct local calls,
task runtime and remote MCP adapter. It never receives credentials from the
model. The Turn resolves and re-checks every argument before this boundary.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable
from uuid import uuid4

import anyio

from . import agent_runtime, agent_space, db, remote_mcp, table_details, tool_recovery
from .core import Rule, need


@dataclass(frozen=True, repr=False)
class Execution:
    """Live scheduler handles, never serialized into arguments or history."""
    context: Any
    job: Any
    emit: Callable


async def delegate(turn, args, execution):
    from . import agent_team
    return await agent_team.Group(execution.context, execution.job, execution.emit).run()


async def batch(turn, args, execution):
    from . import chat, shop_batch

    def progress(message):
        execution.job.step["summary"] = message
        execution.emit(chat.event("step", step=execution.job.step))

    turn.batch.results = execution.context.records
    return await shop_batch.execute(turn, args, progress, context=execution.context)


def register(turn, definitions, *, registry=None):
    """Bind each definition once to a family handler.

    The registry no longer stores one generic dispatcher for every tool: each
    provider gets a closure for its own execution host. The model-facing
    descriptor therefore and the kernel handler are registered together.
    """
    from . import agent_team, developer, shop_batch
    from .agent_kernel import ToolRegistry, ToolSpec

    coordinators = {agent_team.NAME: delegate, shop_batch.NAME: batch}
    catalog = getattr(turn, "tool_catalog", None)
    if registry is None:
        registry = ToolRegistry()
    for definition in definitions:
        spec = definition["function"]
        name = spec["name"]
        remote = turn.external.get(name)
        writing = bool(remote and not remote["spec"].get("readonly", False))
        handler = coordinators.get(name)
        if handler is None and name in {"business_command","fill_business_table"}:
            def handler(session, values):
                from . import business_command
                return anyio.to_thread.run_sync(business_command.run, turn, values)
        elif handler is None and remote:
            def handler(session, values, key=name):
                return dispatch(session, key, values)
        elif handler is None and name in turn.task.capabilities:
            def handler(session, values, key=name):
                return anyio.to_thread.run_sync(agent_runtime.run, turn, key, values, turn.task_records)
        elif handler is None and name == table_details.TOOL:
            def handler(session, values):
                return anyio.to_thread.run_sync(table_details.previous_page, turn, values)
        elif handler is None:
            def handler(session, values, key=name):
                return anyio.to_thread.run_sync(local_result, turn, key, values)
        descriptor = catalog.get(name) if catalog is not None else None
        metadata = (dict(origin=descriptor.origin, group=descriptor.group,
                         mutating=descriptor.mutating, approval=descriptor.approval, tags=descriptor.tags)
                    if descriptor is not None else {})
        registry.register(ToolSpec(
            name, spec.get("description", "当前会话已授权工具"),
            spec.get("parameters", {"type": "object"}), handler,
            readonly=not writing and name not in agent_runtime.RUNTIME_WRITES,
            side_effect=writing or name in agent_runtime.extension_tools.WRITES or name in {developer.EDIT, developer.EXPORT, developer.SHELL},
            coordinates=name in coordinators,
            **metadata,
        ))
    return registry


def local_result(turn, name, args):
    """Turn.execute_sync validates input, verifies the actor and wraps checked output."""
    try:
        payload = turn.execute_sync(name, args, uuid4().hex)
    except Rule as error:
        raise tool_recovery.safe_failure(name, error) from None
    except ValueError as error:
        if str(error) == "BAD_RESPONSE":
            raise Rule("工具返回的内容与字段定义不一致。", 502, "BAD_RESPONSE") from None
        raise Rule("查询参数不符合当前工具定义。", 422, "INVALID_ARGUMENT") from None
    return payload["data"]


async def dispatch(turn, name, args):
    """Dispatch one already-resolved ToolSpec through its domain adapter."""
    if name in turn.task.capabilities:
        return await anyio.to_thread.run_sync(
            agent_runtime.run, turn, name, args, turn.task_records
        )
    if name == table_details.TOOL and turn.prior_book and name in turn.allowed:
        return await anyio.to_thread.run_sync(table_details.previous_page, turn, args)
    if name in turn.external:
        spec = turn.external[name]

        def load_connection():
            with db.Session() as session:
                user = turn.verify(session)
                doc, current = agent_space.service(session, user, spec["service"])
                need(doc.version == spec["version"],
                     "MCP 连接已经变化，请重新提问。", 409, "STALE_VERSION")
                return current

        current = await anyio.to_thread.run_sync(load_connection)

        async def before_call():
            await anyio.to_thread.run_sync(turn.checkpoint)

        return await remote_mcp.exchange(
            current, (spec["spec"], args), before_call=before_call
        )

    return await anyio.to_thread.run_sync(local_result, turn, name, args)
