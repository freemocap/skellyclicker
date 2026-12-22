"""The worker runtime: protocol output, heartbeat, cancel, and stdout isolation.

A long-lived command (``serve``) reads requests with :meth:`Context.next_command` and answers
each with :meth:`Context.reply` (``{"type": "reply", "id": ..., "data": ...}``) or
:meth:`Context.reply_error`. It ends when stdin closes or on cancel."""

from __future__ import annotations

import io
import json
import math
import os
import platform
import queue
import sys
import threading
import time
import traceback
from collections.abc import Callable
from typing import Any

PROTOCOL_VERSION = 1
HEARTBEAT_ENV = "SKELLYCLICKER_HEARTBEAT_S"


class Cancelled(Exception):
    """Raised by :meth:`Context.check_cancelled` after the parent asked to cancel."""


class _Channel:
    """Protocol messages on the original stdout file descriptor, one JSON object per line."""

    def __init__(self, fd: int) -> None:
        self._out = open(fd, "w", buffering=1, encoding="utf-8", closefd=True)  # noqa: SIM115
        self._lock = threading.Lock()

    def send(self, message: dict[str, Any]) -> None:
        message.setdefault("ts", time.time())
        line = json.dumps(message, default=str, allow_nan=False)
        with self._lock:
            self._out.write(line + "\n")
            self._out.flush()


class Context:
    """What a command handler gets: report progress, logs, metrics and artifacts; see cancel."""

    def __init__(self, channel: _Channel, request: dict[str, Any]) -> None:
        self._channel = channel
        self.request = request
        self.cancel_event = threading.Event()
        self._commands: queue.Queue[dict[str, Any] | None] = queue.Queue()

    def progress(self, fraction: float | None, message: str = "") -> None:
        self._channel.send({"type": "progress", "fraction": fraction, "message": message})

    def log(self, text: str, level: str = "info") -> None:
        self._channel.send({"type": "log", "level": level, "text": text})

    def metric(self, name: str, value: float, step: int | None = None, **tags: Any) -> None:
        if not math.isfinite(value):
            # JSON has no NaN; send it as null with a flag so health rules can see it.
            self._channel.send(
                {
                    "type": "metric",
                    "name": name,
                    "value": None,
                    "nan": True,
                    "step": step,
                    "tags": tags,
                }
            )
            return
        self._channel.send(
            {"type": "metric", "name": name, "value": value, "step": step, "tags": tags}
        )

    def artifact(self, kind: str, path: str, **info: Any) -> None:
        self._channel.send({"type": "artifact", "kind": kind, "path": path, "info": info})

    def next_command(self, timeout: float | None = None) -> dict[str, Any] | None:
        """The next request the parent sent (not cancel), or None once stdin closed or the
        run was cancelled. Raises ``queue.Empty`` after ``timeout`` seconds without one."""
        if self.cancel_event.is_set():
            return None
        return self._commands.get(timeout=timeout)

    def reply(self, request_id: Any, data: dict[str, Any]) -> None:
        self._channel.send({"type": "reply", "id": request_id, "data": data})

    def reply_error(self, request_id: Any, message: str, error_type: str = "Error") -> None:
        self._channel.send(
            {"type": "reply", "id": request_id, "error": message, "error_type": error_type}
        )

    @property
    def cancelled(self) -> bool:
        return self.cancel_event.is_set()

    def check_cancelled(self) -> None:
        if self.cancel_event.is_set():
            raise Cancelled()


Handler = Callable[[Context], dict[str, Any] | None]


def _isolate_stdout() -> int:
    """Keep fd 1 for the protocol only: return a private copy of it, and point fd 1 (and
    ``sys.stdout``) at stderr so prints and C-level writes become log lines."""
    sys.stdout.flush()
    protocol_fd = os.dup(1)
    os.dup2(2, 1)
    sys.stdout = io.TextIOWrapper(
        io.FileIO(1, "w", closefd=False), encoding="utf-8", line_buffering=True
    )
    return protocol_fd


def _read_commands(ctx: Context) -> None:
    for line in sys.stdin:
        try:
            message = json.loads(line)
        except ValueError:
            continue
        if not isinstance(message, dict):
            continue
        if message.get("type") == "cancel":
            ctx.cancel_event.set()
            ctx._commands.put(None)
        else:
            ctx._commands.put(message)
    # stdin closed: the parent is gone or done talking.
    ctx._commands.put(None)


def run(
    handlers: dict[str, Handler],
    *,
    framework: str,
    framework_version: Callable[[], str | None] = lambda: None,
    device: Callable[[], dict[str, Any]] = dict,
    argv: list | None = None,
) -> int:
    """Run one command: ``python -m <package> <command>`` with the request on stdin's first line.
    Returns the process exit code (0 result, 1 error, 2 cancelled, 64 usage)."""
    argv = list(sys.argv[1:] if argv is None else argv)
    channel = _Channel(_isolate_stdout())
    command = argv[0] if argv else ""
    first = sys.stdin.readline()
    try:
        request = json.loads(first) if first.strip() else {}
    except ValueError:
        request = {}
    ctx = Context(channel, request)

    try:
        version = framework_version()
    except Exception as e:  # noqa: BLE001 - report what we can; the check says what's wrong
        version = None
        print(f"could not read the {framework} version: {e}", file=sys.stderr)
    try:
        dev = device()
    except Exception as e:  # noqa: BLE001
        dev = {"error": str(e)}
    channel.send(
        {
            "type": "hello",
            "protocol": PROTOCOL_VERSION,
            "framework": framework,
            "framework_version": version,
            "python": platform.python_version(),
            "platform": platform.platform(),
            "pid": os.getpid(),
            "device": dev,
            "command": command,
        }
    )

    interval = float(os.environ.get(HEARTBEAT_ENV, "10"))
    stop = threading.Event()

    def beat() -> None:
        while not stop.wait(interval):
            channel.send({"type": "heartbeat"})

    threading.Thread(target=beat, name="heartbeat", daemon=True).start()
    threading.Thread(target=_read_commands, args=(ctx,), name="commands", daemon=True).start()

    handler = handlers.get(command)
    if handler is None:
        channel.send(
            {
                "type": "error",
                "error_type": "UsageError",
                "message": f"unknown command {command!r}; known: {', '.join(sorted(handlers))}",
                "traceback": None,
            }
        )
        stop.set()
        return 64
    try:
        result = handler(ctx)
    except Cancelled:
        channel.send({"type": "cancelled"})
        code = 2
    except BaseException as e:  # noqa: BLE001 - every failure is reported to the parent
        channel.send(
            {
                "type": "error",
                "error_type": type(e).__name__,
                "message": str(e),
                "traceback": traceback.format_exc(),
            }
        )
        code = 1
    else:
        channel.send({"type": "result", "data": result or {}})
        code = 0
    stop.set()
    sys.stdout.flush()
    return code
