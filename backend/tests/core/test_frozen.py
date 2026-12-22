"""The desktop app's frozen backend finds its bundled resources (desktop/README.md)."""

import sys

from skellyclicker.app import default_frontend_dir
from skellyclicker.backends.envs import find_uv, workers_root
from skellyclicker.importers.opencv_frames import opencv_available


def test_frozen_backend_uses_bundled_resources(tmp_path, monkeypatch):
    bundle = tmp_path / "_internal"
    (bundle / "frontend").mkdir(parents=True)
    (bundle / "frontend" / "index.html").write_text("<!doctype html>")
    (bundle / "workers").mkdir()
    (bundle / "tools").mkdir()
    uv = bundle / "tools" / ("uv.exe" if sys.platform == "win32" else "uv")
    uv.write_text("")
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "_MEIPASS", str(bundle), raising=False)
    monkeypatch.delenv("SKELLYCLICKER_WORKERS_DIR", raising=False)
    monkeypatch.delenv("SKELLYCLICKER_UV", raising=False)

    assert default_frontend_dir() == bundle / "frontend"
    assert workers_root() == bundle / "workers"
    assert find_uv() == str(uv)
    assert opencv_available() is False  # no Python to run OpenCV in a subprocess


def test_source_checkout_is_unchanged(monkeypatch):
    monkeypatch.delattr(sys, "frozen", raising=False)
    monkeypatch.delenv("SKELLYCLICKER_WORKERS_DIR", raising=False)
    assert workers_root().name == "workers" and (workers_root() / "dlc").is_dir()
