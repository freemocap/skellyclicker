"""Worker side of the SkellyClicker worker protocol (docs/rewrite/components/06 §Worker protocol).

A worker is started as ``python -m <handler package> <command>``. The request is one JSON line
on stdin; after it, stdin carries commands (``{"type": "cancel"}``). Stdout carries only
protocol messages, one JSON object per line:

- ``hello`` first: protocol version, framework and its version, Python, platform, device.
- ``heartbeat`` every few seconds while the worker lives.
- ``progress``, ``log``, ``metric``, ``artifact`` while the command runs.
- exactly one of ``result``, ``error`` (with traceback) or ``cancelled`` at the end.

Anything else written to stdout (framework prints, progress bars, C libraries writing to fd 1)
is moved to stderr, which the parent forwards as log lines, so it can't corrupt the protocol.

Python 3.10-compatible and dependency-free: installed into every framework environment.
"""

from skellyclicker_worker.runtime import PROTOCOL_VERSION, Cancelled, Context, run

__all__ = ["PROTOCOL_VERSION", "Cancelled", "Context", "run"]
