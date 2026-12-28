"""Per-task monotonic event broker for live SSE streaming and reconnect replay.

A browser tab is only a subscriber to a running task.  Every emitted SSE frame
is assigned a monotonic integer ``event_id`` and kept in a bounded in-memory
ring buffer for the lifetime of the run plus a short grace window after finish,
so refreshing or switching tabs can resume live streaming from ``after=<id>``
without losing intermediate steps or text deltas.
"""
from __future__ import annotations

import asyncio
from collections import deque
from dataclasses import dataclass, field
import time
from typing import AsyncIterator


@dataclass
class TaskStream:
    task_id: str
    actor_id: str
    thread_id: str
    max_events: int = 2000
    events: deque[tuple[int, str]] = field(default_factory=deque)
    next_id: int = 1
    done: bool = False
    finished_at: float = 0.0
    subscribers: set[asyncio.Queue[tuple[int, str] | None]] = field(default_factory=set)

    def publish(self, frame: str) -> int:
        event_id = self.next_id
        self.next_id += 1
        tagged = f"id: {event_id}\n{frame}" if not frame.startswith("id:") else frame
        self.events.append((event_id, tagged))
        while len(self.events) > self.max_events:
            self.events.popleft()
        for queue in list(self.subscribers):
            queue.put_nowait((event_id, tagged))
        return event_id

    def close(self) -> None:
        if self.done:
            return
        self.done = True
        self.finished_at = time.monotonic()
        for queue in list(self.subscribers):
            queue.put_nowait(None)

    async def subscribe(self, *, after: int = 0) -> AsyncIterator[str]:
        queue: asyncio.Queue[tuple[int, str] | None] = asyncio.Queue()
        self.subscribers.add(queue)
        last_sent = max(0, int(after))
        try:
            # Replay missed frames already in the ring buffer.
            for event_id, frame in list(self.events):
                if event_id > last_sent:
                    last_sent = event_id
                    yield frame
            if self.done:
                return
            while True:
                item = await queue.get()
                if item is None:
                    return
                event_id, frame = item
                if event_id > last_sent:
                    last_sent = event_id
                    yield frame
        finally:
            self.subscribers.discard(queue)


class EventStreamBroker:
    """Registry of active and recently-finished task event streams."""

    def __init__(self, *, retention_seconds: float = 600.0, max_streams: int = 256):
        self._streams: dict[str, TaskStream] = {}
        self._retention = retention_seconds
        self._max_streams = max_streams

    def _prune(self) -> None:
        now = time.monotonic()
        expired = [
            key for key, stream in self._streams.items()
            if stream.done and (now - stream.finished_at) >= self._retention
        ]
        for key in expired:
            self._streams.pop(key, None)
        if len(self._streams) > self._max_streams:
            finished = sorted(
                ((s.finished_at, k) for k, s in self._streams.items() if s.done),
                key=lambda pair: pair[0],
            )
            for _, key in finished[: len(self._streams) - self._max_streams]:
                self._streams.pop(key, None)

    def open(self, task_id: str, *, actor_id: str, thread_id: str) -> TaskStream:
        self._prune()
        stream = TaskStream(task_id=task_id, actor_id=actor_id, thread_id=thread_id)
        self._streams[task_id] = stream
        return stream

    def get(self, task_id: str) -> TaskStream | None:
        self._prune()
        return self._streams.get(task_id)

    def close(self, task_id: str) -> None:
        stream = self._streams.get(task_id)
        if stream is not None:
            stream.close()


broker = EventStreamBroker()
