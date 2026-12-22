"""Entry point of the frozen backend in the desktop app (docs/rewrite/components/11).

The Tauri shell starts this executable, waits for the SDK's ready line on stdout (the
loopback URL, on a free port) and opens its window on that URL. The backend stops when the
shell sends ``shutdown`` or closes stdin. Logs also go to ``<home>/logs/desktop.log`` (home
= ``SKELLYCLICKER_HOME`` or ``~/.skellyclicker``), so a tester has something to send."""

import logging
import logging.handlers
import sys
from time import perf_counter

if __name__ == "__main__":
    started = perf_counter()
    import skellyclicker
    from freemocap_sdk.desktop import run_desktop_server
    from skellyclicker.app import create_app
    from skellyclicker.core.settings import user_home

    logs = user_home() / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    handler = logging.handlers.RotatingFileHandler(
        logs / "desktop.log", maxBytes=5_000_000, backupCount=3, encoding="utf-8"
    )
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    stderr = logging.StreamHandler(sys.stderr)
    stderr.setFormatter(handler.formatter)
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    root.addHandler(handler)
    root.addHandler(stderr)
    log = logging.getLogger("skellyclicker.desktop")
    log.info(
        "SkellyClicker %s desktop backend (Python %s, %s); imports took %.1fs",
        skellyclicker.__version__,
        sys.version.split()[0],
        sys.platform,
        perf_counter() - started,
    )
    try:
        run_desktop_server(create_app())
    except Exception:
        log.exception("the desktop backend stopped with an error")
        raise
