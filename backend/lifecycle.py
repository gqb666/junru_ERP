"""Optional domain lifecycle hooks consumed by the generic graph."""
from __future__ import annotations

import anyio
from . import agent_runtime,inquiry_overlap,shop_batch,task_journal


async def cross_store(ctx,runtime):
    if isinstance(ctx.overlap,str):
        ctx.masked=ctx.overlap
        ctx.delta(runtime.stream_writer,ctx.masked)
        return dict(decision="reply")
    report=await inquiry_overlap.execute(ctx,runtime.stream_writer)
    if not ctx.turn.batch.compute:
        if report.request.export:
            await anyio.to_thread.run_sync(task_journal.before_effect,ctx.turn)
        text=await inquiry_overlap.standard(ctx,runtime.stream_writer,report)
        await anyio.to_thread.run_sync(agent_runtime.deliverables.check_files,ctx.turn)
        ctx.records.append(dict(tool=shop_batch.NAME,id="jr_summary",args={},round=0,
            result=dict(success=True,data=dict(summary=text,tables=shop_batch.preview(ctx.turn.batch.tables,0,6)))))
        await anyio.to_thread.run_sync(task_journal.checkpoint,ctx)
        return dict(allow_tools=False,decision="retry",stage="核对报表与本次要求")
    ctx.turn.batch.planned=None
    await anyio.to_thread.run_sync(task_journal.checkpoint,ctx)
    return dict(decision="tools")



