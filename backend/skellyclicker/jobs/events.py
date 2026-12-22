"""In-process event bus feeding the ``/ws`` WebSocket.

Events can be published from any thread. Each WebSocket client is a :class:`Subscription`
with an asyncio queue on the server's event loop. Clients that fall behind lose the oldest
events and get a ``resync`` event: missed state is recovered from REST snapshots, never by
replaying the socket (03 §Jobs and events).
"""

from __future__ import annotations

import asyncio
import threading
from typing import Any

from pydantic import BaseModel

from skellyclicker.core.models import iso_ms, utc_now

QUEUE_SIZE = 1000


class Event(BaseModel):
    type: str
    ts: str
    topics: list[str]
    job_id: str | None = None
    data: dict[str, Any] = {}


class Subscription:
    def __init__(self, loop: asyncio.AbstractEventLoop, topics: set[str] | None = None) -> None:
        self.loop = loop
        self.topics: set[str] = set(topics or ())
        self.queue: asyncio.Queue[Event] = asyncio.Queue(maxsize=QUEUE_SIZE)

    def matches(self, event: Event) -> bool:
        return bool(self.topics.intersection(event.topics)) or "*" in self.topics

    def _offer(self, event: Event) -> None:  # runs on the loop
        if self.queue.full():
            while not self.queue.empty():
                self.queue.get_nowait()
            self.queue.put_nowait(Event(type="resync", ts=event.ts, topics=event.topics))
        self.queue.put_nowait(event)


class EventBus:
    def __init__(self) -> None:
        self._subs: set[Subscription] = set()
        self._lock = threading.Lock()

    def subscribe(
        self, loop: asyncio.AbstractEventLoop, topics: set[str] | None = None
    ) -> Subscription:
        sub = Subscription(loop, topics)
        with self._lock:
            self._subs.add(sub)
        return sub

    def unsubscribe(self, sub: Subscription) -> None:
        with self._lock:
            self._subs.discard(sub)

    def publish(
        self,
        type: str,
        topics: list[str],
        data: dict[str, Any] | None = None,
        *,
        job_id: str | None = None,
    ) -> Event:
        event = Event(
            type=type, ts=iso_ms(utc_now()), topics=topics, job_id=job_id, data=data or {}
        )
        with self._lock:
            subs = [s for s in self._subs if s.matches(event)]
        for sub in subs:
            try:
                sub.loop.call_soon_threadsafe(sub._offer, event)
            except RuntimeError:  # loop closed: client is gone
                self.unsubscribe(sub)
        return event
