"""The event stream on the SDK WebSocket, ``/websocket/connect`` (03 §Jobs and events).

The FreeMoCap SDK server accepts the socket, answers heartbeats and serializes sends. Every
server message is a CBOR map with the SDK envelope (``kind``, ``version``, ``timestamp``,
``sequence``). SkellyClicker sends two kinds:

- ``skellyclicker_event`` (version 1): an :class:`~skellyclicker.jobs.events.Event`; payload
  fields ``type``, ``ts``, ``topics``, ``job_id``, ``data``. Includes ``subscribed`` replies.
- ``log`` (the SDK's own kind): backend log records from :class:`freemocap_sdk.logs.LogHub`.

Client messages are JSON text: ``{"op": "subscribe" | "unsubscribe", "topics": [...]}``.
Topics: ``jobs``, ``job:<id>``, ``labels:<group_id>``, ``videos``, ``group:<group_id>``,
``project``, or ``*``.
"""

from __future__ import annotations

import asyncio
import contextlib
import time
from typing import TYPE_CHECKING

from skellyclicker.core.models import iso_ms, utc_now
from skellyclicker.jobs.events import Event

if TYPE_CHECKING:
    from freemocap_sdk.logs import LogHub
    from freemocap_sdk.server import Connection

    from skellyclicker.api.state import AppState

EVENT_KIND = "skellyclicker_event"
EVENT_VERSION = 1


def make_handler(state: AppState, log_hub: LogHub | None):
    async def handler(connection: Connection) -> None:
        sub = state.bus.subscribe(asyncio.get_running_loop())
        sequence = 0

        async def send(event: Event) -> None:
            nonlocal sequence
            await connection.send_message(
                EVENT_KIND,
                event.model_dump(),
                timestamp=time.time(),
                sequence=sequence,
                version=EVENT_VERSION,
            )
            sequence += 1

        async def pump() -> None:
            while True:
                await send(await sub.queue.get())

        tasks = [asyncio.create_task(pump())]
        if log_hub is not None:
            tasks.append(asyncio.create_task(log_hub.forward(connection)))
        try:
            while True:  # the one receive/heartbeat owner
                msg = await connection.receive_json()
                if not isinstance(msg, dict):
                    continue
                topics = set(msg.get("topics") or [])
                if msg.get("op") == "subscribe":
                    sub.topics |= topics
                elif msg.get("op") == "unsubscribe":
                    sub.topics -= topics
                await send(
                    Event(
                        type="subscribed",
                        ts=iso_ms(utc_now()),
                        topics=[],
                        data={"topics": sorted(sub.topics)},
                    )
                )
        finally:
            state.bus.unsubscribe(sub)
            for task in tasks:
                task.cancel()
            for task in tasks:
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await task

    return handler
