"""Shared query slots for both chat endpoints in the workspace web process."""
import asyncio
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from threading import Lock


# The deployed store bridge has three subprocess slots. Wait here, before
# starting an MCP session or borrowing a database connection for the tool.
STORE_SLOTS = 3
_active = Counter()
_stores = 0
_guard = Lock()
_waiting = []
_current = ContextVar("store_query", default=None)


@dataclass(eq=False)
class _Ticket:
    actor: str
    limit: int
    shop: bool
    loop: asyncio.AbstractEventLoop = field(default_factory=asyncio.get_running_loop)
    ready: asyncio.Event = field(default_factory=asyncio.Event)
    granted: bool = False


def _reserve(actor, limit, shop):
    global _stores
    if _active[actor] >= limit or (shop and _stores >= STORE_SLOTS):
        return False
    _active[actor] += 1
    _stores += int(shop)
    return True


def _release(actor, shop):
    global _stores
    with _guard:
        _active[actor] -= 1
        if not _active[actor]:
            del _active[actor]
        _stores -= int(shop)
        # Reserve before waking a waiter. Broadcasting to all waiters races
        # them against one another and reshuffles the execution timeline.
        for ticket in _waiting[:]:
            if ticket.loop.is_closed():
                _waiting.remove(ticket)
            elif _reserve(ticket.actor, ticket.limit, ticket.shop):
                _waiting.remove(ticket)
                ticket.granted = True
                ticket.loop.call_soon_threadsafe(ticket.ready.set)


@asynccontextmanager
async def slot(actor, limit, shop):
    ticket = _Ticket(actor, limit, shop)
    with _guard:
        ticket.granted = _reserve(actor, limit, shop)
        if not ticket.granted:
            _waiting.append(ticket)
    try:
        if not ticket.granted:
            await ticket.ready.wait()
        token = _current.set((actor, limit) if shop else None)
        try:
            yield
        finally:
            _current.reset(token)
    finally:
        # Cancellation can arrive either before or just after reservation.
        with _guard:
            if not ticket.granted:
                _waiting.remove(ticket)
        if ticket.granted:
            _release(actor, shop)


def by_store(stores, read):
    """Borrow only idle slots for a multi-shop tool. Never wait for a nested
    lease. The caller owns one slot and each additional shop consumes one.
    The non-chat store view keeps its existing execution policy.
    """
    owner = _current.get()
    if not owner or len(stores)<2:
        return [read(store) for store in stores]
    actor, limit = owner
    workers = 1
    try:
        with _guard:
            while workers<len(stores) and _reserve(actor, limit, True):
                workers += 1
        if workers==1:
            return [read(store) for store in stores]
        # Consume results in store order, regardless of response times.
        with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="shop-read") as pool:
            return list(pool.map(read, stores))
    finally:
        for _ in range(workers-1):
            _release(actor, True)
