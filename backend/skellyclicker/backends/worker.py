"""Running a worker process and reading its protocol (06 §Worker protocol).

The worker is ``<env python> -m <module> <command>``. We write the request as one JSON line on
its stdin and keep stdin open for commands (cancel). Its stdout carries only protocol messages;
its stderr (framework output) is forwarded line by line as logs and kept in a log file.

Cancel is cooperative first (a ``cancel`` message; the worker stops at its next check), then
SIGTERM to the whole process tree, then SIGKILL. The worker runs in its own process group /
session so that the tree (data loader processes etc.) goes with it.
"""

from __future__ import annotations

import contextlib
import json
import logging
import os
import queue
import signal
import subprocess
import sys
import threading
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, TextIO

log = logging.getLogger(__name__)

PROTOCOL_VERSION = 1
HEARTBEAT_S = 10.0
UNRESPONSIVE_S = 60.0
CANCEL_GRACE_S = 10.0

# Variables from the app's environment that would make the worker's Python load the wrong
# packages or the wrong interpreter's standard library.
_SCRUB = ("PYTHONPATH", "PYTHONHOME", "VIRTUAL_ENV", "CONDA_PREFIX", "PYTHONSTARTUP", "UV_RUN")


class WorkerError(Exception):
    """The worker reported an error, broke the protocol, died, or stopped responding."""

    def __init__(
        self,
        message: str,
        *,
        code: str = "worker_error",
        error_type: str | None = None,
        traceback: str | None = None,
        stderr_tail: list[str] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.error_type = error_type
        self.traceback = traceback
        self.stderr_tail = stderr_tail or []


class WorkerCancelled(Exception):
    pass


@dataclass
class WorkerOutcome:
    result: dict[str, Any]
    hello: dict[str, Any]
    returncode: int | None
    stderr_tail: list[str] = field(default_factory=list)


def worker_env(extra: dict[str, str] | None = None, *, heartbeat_s: float = HEARTBEAT_S) -> dict:
    env = {k: v for k, v in os.environ.items() if k not in _SCRUB}
    env["PYTHONUNBUFFERED"] = "1"
    env["PYTHONNOUSERSITE"] = "1"  # ~/.local packages must not shadow the env's
    env["PYTHONIOENCODING"] = "utf-8"
    env["SKELLYCLICKER_HEARTBEAT_S"] = str(heartbeat_s)
    env.update(extra or {})
    return env


class WorkerProcess:
    """One run of one worker command. Use :meth:`run` (start + wait), or :meth:`start` then
    :meth:`wait`; :meth:`cancel` may be called from another thread."""

    def __init__(
        self,
        python: str | Path,
        module: str,
        command: str,
        request: dict[str, Any] | None = None,
        *,
        cwd: str | Path | None = None,
        env: dict[str, str] | None = None,
        log_path: Path | None = None,
        on_message: Callable[[dict[str, Any]], None] | None = None,
        on_stderr: Callable[[str], None] | None = None,
        heartbeat_s: float = HEARTBEAT_S,
        unresponsive_s: float = UNRESPONSIVE_S,
        cancel_grace_s: float = CANCEL_GRACE_S,
        hello_check: Callable[[dict[str, Any]], None] | None = None,
    ) -> None:
        self.argv = [str(python), "-m", module, command]
        self.request = request or {}
        self.cwd = str(cwd) if cwd else None
        self.env = worker_env(env, heartbeat_s=heartbeat_s)
        self.log_path = log_path
        self.on_message = on_message
        self.on_stderr = on_stderr
        self.unresponsive_s = unresponsive_s
        self.cancel_grace_s = cancel_grace_s
        self.hello_check = hello_check
        self.proc: subprocess.Popen | None = None
        self.hello: dict[str, Any] | None = None
        self._messages: queue.Queue[dict[str, Any] | None] = queue.Queue()
        self._stderr_tail: deque[str] = deque(maxlen=40)
        self._cancel_requested = threading.Event()
        self._cancel_at: float | None = None
        self._terminated_at: float | None = None
        self._log_file: TextIO | None = None
        self._threads: list[threading.Thread] = []
        self._send_lock = threading.Lock()

    # -- lifecycle ------------------------------------------------------------------------

    def start(self) -> WorkerProcess:
        kwargs: dict[str, Any] = {}
        if sys.platform == "win32":
            kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
        else:
            kwargs["start_new_session"] = True
        if self.log_path is not None:
            self.log_path.parent.mkdir(parents=True, exist_ok=True)
            self._log_file = open(self.log_path, "a", encoding="utf-8")  # noqa: SIM115
        log.debug("starting worker: %s", " ".join(self.argv))
        try:
            self.proc = subprocess.Popen(
                self.argv,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                cwd=self.cwd,
                env=self.env,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
                **kwargs,
            )
        except OSError as e:
            self._close_log()
            raise WorkerError(
                f"could not start the worker ({self.argv[0]}): {e}", code="worker_start_failed"
            ) from e
        self._send(self.request)
        for target, name in ((self._read_stdout, "stdout"), (self._read_stderr, "stderr")):
            t = threading.Thread(target=target, name=f"worker-{name}", daemon=True)
            t.start()
            self._threads.append(t)
        return self

    def wait(self, cancel_check: Callable[[], bool] | None = None) -> WorkerOutcome:
        assert self.proc is not None, "start() first"
        last_seen = time.monotonic()
        result: dict[str, Any] | None = None
        try:
            while True:
                if cancel_check is not None and cancel_check():
                    self.cancel()
                self._escalate()
                try:
                    message = self._messages.get(timeout=0.1)
                except queue.Empty:
                    if time.monotonic() - last_seen > self.unresponsive_s:
                        self.kill()
                        raise WorkerError(
                            f"the worker sent nothing for {self.unresponsive_s:.0f} s",
                            code="worker_unresponsive",
                            stderr_tail=list(self._stderr_tail),
                        ) from None
                    continue
                last_seen = time.monotonic()
                if message is None:  # stdout closed
                    break
                kind = message.get("type")
                if self.hello is None:
                    if kind != "hello":
                        self.kill()
                        raise WorkerError(
                            f"the worker's first message was {kind!r}, not hello",
                            code="worker_protocol",
                        )
                    self._accept_hello(message)
                    continue
                if kind == "result":
                    # The last message. A worker that then hangs on exit (a framework's
                    # non-daemon thread) is stopped by _wait_exit; the result stands.
                    result = message.get("data") or {}
                    break
                if kind == "error":
                    self._wait_exit()
                    raise WorkerError(
                        message.get("message") or "the worker failed",
                        error_type=message.get("error_type"),
                        traceback=message.get("traceback"),
                        stderr_tail=list(self._stderr_tail),
                    )
                elif kind == "cancelled":
                    self._wait_exit()
                    raise WorkerCancelled()
                elif self.on_message is not None and kind != "heartbeat":
                    self.on_message(message)
            code = self._wait_exit()
            if self._cancel_requested.is_set() and result is None:
                raise WorkerCancelled()
            if result is None:
                if self.hello is None:
                    raise WorkerError(
                        f"the worker exited (code {code}) before it started; "
                        "its environment may be broken",
                        code="worker_start_failed",
                        stderr_tail=list(self._stderr_tail),
                    )
                raise WorkerError(
                    f"the worker exited (code {code}) without a result",
                    code="worker_died",
                    stderr_tail=list(self._stderr_tail),
                )
            return WorkerOutcome(result, self.hello or {}, code, list(self._stderr_tail))
        finally:
            if self.proc.poll() is None:
                self.kill()
            for t in self._threads:
                t.join(timeout=2)
            self._close_log()

    def run(self, cancel_check: Callable[[], bool] | None = None) -> WorkerOutcome:
        return self.start().wait(cancel_check)

    def cancel(self) -> None:
        """Ask the worker to stop; escalates to SIGTERM and SIGKILL if it doesn't."""
        if self._cancel_requested.is_set():
            return
        self._cancel_requested.set()
        self._cancel_at = time.monotonic()
        with contextlib.suppress(OSError, ValueError):
            self._send({"type": "cancel"})

    def send(self, message: dict[str, Any]) -> None:
        """Send a request to a long-lived command (``serve``); its replies come through
        ``on_message``. Raises WorkerError if the worker is gone."""
        try:
            self._send(message)
        except (OSError, ValueError, AssertionError) as e:
            raise WorkerError(f"the worker is not running: {e}", code="worker_died") from e

    def kill(self) -> None:
        self._signal_tree(force=True)
        if self.proc is not None:
            with contextlib.suppress(subprocess.TimeoutExpired):
                self.proc.wait(timeout=5)

    @property
    def pid(self) -> int | None:
        return self.proc.pid if self.proc else None

    @property
    def stderr_tail(self) -> list[str]:
        return list(self._stderr_tail)

    # -- internals ------------------------------------------------------------------------

    def _accept_hello(self, message: dict[str, Any]) -> None:
        if message.get("protocol") != PROTOCOL_VERSION:
            self.kill()
            raise WorkerError(
                f"the worker speaks protocol {message.get('protocol')}, the app {PROTOCOL_VERSION}; "
                "repair the environment",
                code="worker_protocol",
            )
        self.hello = message
        if self.hello_check is not None:
            try:
                self.hello_check(message)
            except WorkerError:
                self.kill()
                raise
        if self.on_message is not None:
            self.on_message(message)

    def _escalate(self) -> None:
        if self._cancel_at is None or self.proc is None or self.proc.poll() is not None:
            return
        now = time.monotonic()
        if self._terminated_at is None and now - self._cancel_at > self.cancel_grace_s:
            log.info("worker %s ignored cancel; terminating", self.proc.pid)
            self._terminated_at = now
            self._signal_tree(force=False)
        elif self._terminated_at is not None and now - self._terminated_at > self.cancel_grace_s:
            log.warning("worker %s ignored SIGTERM; killing", self.proc.pid)
            self._signal_tree(force=True)

    def _signal_tree(self, *, force: bool) -> None:
        if self.proc is None or self.proc.poll() is not None:
            return
        pid = self.proc.pid
        if sys.platform == "win32":
            if force:
                subprocess.run(
                    ["taskkill", "/T", "/F", "/PID", str(pid)], capture_output=True, check=False
                )
            else:
                with contextlib.suppress(OSError):
                    self.proc.send_signal(signal.CTRL_BREAK_EVENT)
            return
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.killpg(pid, signal.SIGKILL if force else signal.SIGTERM)

    def _wait_exit(self) -> int | None:
        assert self.proc is not None
        deadline = time.monotonic() + max(self.cancel_grace_s, 5.0)
        while self.proc.poll() is None and time.monotonic() < deadline:
            self._escalate()
            time.sleep(0.05)
        if self.proc.poll() is None:
            self.kill()
        # Children left in the group (data loaders) go with the worker.
        if sys.platform != "win32":
            with contextlib.suppress(ProcessLookupError, PermissionError):
                os.killpg(self.proc.pid, signal.SIGKILL)
        return self.proc.returncode

    def _send(self, message: dict[str, Any]) -> None:
        assert self.proc is not None and self.proc.stdin is not None
        with self._send_lock:
            self.proc.stdin.write(json.dumps(message) + "\n")
            self.proc.stdin.flush()

    def _read_stdout(self) -> None:
        assert self.proc is not None and self.proc.stdout is not None
        for line in self.proc.stdout:
            line = line.strip()
            if not line:
                continue
            try:
                message = json.loads(line)
            except ValueError:
                message = None
            if not isinstance(message, dict) or "type" not in message:
                # Shouldn't happen (the runtime moves stray output to stderr); keep it as a log.
                self._stderr_line(f"[stdout] {line}")
                continue
            self._messages.put(message)
        self._messages.put(None)

    def _read_stderr(self) -> None:
        assert self.proc is not None and self.proc.stderr is not None
        for line in self.proc.stderr:
            self._stderr_line(line.rstrip("\n"))

    def _stderr_line(self, line: str) -> None:
        # Progress bars redraw with \r: keep the last state of the line.
        line = line.rsplit("\r", 1)[-1].rstrip()
        if not line:
            return
        self._stderr_tail.append(line)
        if self._log_file is not None:
            with contextlib.suppress(ValueError):
                self._log_file.write(line + "\n")
                self._log_file.flush()
        if self.on_stderr is not None:
            self.on_stderr(line)

    def _close_log(self) -> None:
        if self._log_file is not None:
            with contextlib.suppress(OSError):
                self._log_file.close()
            self._log_file = None
