from __future__ import annotations

import os
import shutil
from pathlib import Path

import pytest

from skellyclicker_frames.testing.barcode import STANDARD_VARIANTS, BarcodeVideo, generate

# Shared with backend/tests; override when running inside a worker env.
FIXTURE_CACHE = Path(
    os.environ.get(
        "SKELLYCLICKER_FIXTURE_CACHE",
        Path(__file__).resolve().parents[3] / "tests" / "fixtures" / ".cache",
    )
)
HAVE_FFMPEG = shutil.which("ffmpeg") is not None


def _variant_params():
    for spec in STANDARD_VARIANTS:
        marks = []
        if spec.needs_ffmpeg_cli and not HAVE_FFMPEG:
            marks.append(pytest.mark.skip(reason="needs ffmpeg CLI"))
        yield pytest.param(spec, id=spec.name, marks=marks)


@pytest.fixture(scope="session", params=list(_variant_params()))
def barcode_video(request) -> BarcodeVideo:
    return generate(request.param, FIXTURE_CACHE / "barcode")
