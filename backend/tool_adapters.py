"""Adapters that connect the generic tool registry to Junru's tool hosts.

The AgentKernel only knows about ToolSpec and lifecycle callbacks. This module
owns transport details for a resolved call, including the local MCP bridge,
task runtime and remote MCP adapter. It never receives credentials from the
model. The Turn resolves and re-checks every argument before this boundary.
"""
from __future__ import annotations

import json
from datetime import timedelta

import anyio
from mcp.shared.memory import create_connected_server_and_client_session
from agent import server
from agent.toolkit import check

from . import agent_runtime, agent_space, db, remote_mcp, shop_agent, table_details, tool_recovery
from .core import Rule, need


class LocalTool:
    """An isolated local MCP call with a typed, sanitized failure."""

    def __init__(self, turn):
        self.turn = turn
        self.failure = None

    async def execute(self, tool, args, trace_id):
        try:
            return await anyio.to_thread.run_sync(
                self.turn.execute_sync, tool, args, trace_id
            )
        except Rule as exc:
            self.failure = tool_recovery.safe_failure(tool, exc)
            raise ValueError(exc.code) from None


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

    call = LocalTool(turn)
    # Leave the MCP cancellation scope before emitting anything to the browser.
    async with create_connected_server_and_client_session(
        server.build(
            call,
            False,
            turn.allowed - set(turn.external),
            catalog=shop_agent.CATALOG if turn.shop else None,
        ),
        read_timeout_seconds=timedelta(seconds=75),
    ) as client:
        result = await client.call_tool(name, args)
    if result.isError:
        if call.failure:
            raise call.failure
        err = json.loads(result.content[0].text)
        message = "有重名或条件冲突，请先选定具体对象。" if err["code"] == "CONFLICT" else err["message"]
        if err["code"] == "INVALID_ARGUMENT":
            message = "查询参数不符合该工具要求，请核对字段及日期。"
        raise Rule(message, 403 if err["code"] == "FORBIDDEN" else 422, err["code"])
    data = result.structuredContent
    check(name, data, True)
    return data["data"]
