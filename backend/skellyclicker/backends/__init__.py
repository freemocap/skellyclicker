"""Model backend adapters (docs/rewrite/components/06). Adapters run in the main process and
never import a deep-learning framework; framework work happens in worker environments."""

from __future__ import annotations

from skellyclicker.backends.base import ModelBackend


def get_backend(name: str) -> ModelBackend:
    from skellyclicker.backends.dlc.adapter import DlcBackend

    backends: dict[str, ModelBackend] = {"dlc": DlcBackend()}
    try:
        return backends[name]
    except KeyError:
        raise ValueError(f"unknown backend {name!r} (known: {', '.join(backends)})") from None


BACKEND_NAMES = ("dlc",)
