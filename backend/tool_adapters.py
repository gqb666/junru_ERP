"""Adapters that connect the generic tool registry to Junru's tool hosts.

The AgentKernel only knows about ToolSpec and lifecycle callbacks. This module
owns transport details for a resolved call, including direct local calls,
task runtime and remote MCP adapter. It never receives credentials from the
model. The Turn resolves and re-checks every argument before this boundary.
"""
from __future__ import annotations

from uuid import uuid4

import anyio

from . import agent_runtime, agent_space, db, remote_mcp, table_details, tool_recovery
from .core import Rule, need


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
