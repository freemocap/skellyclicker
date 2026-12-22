from __future__ import annotations

import os
from pathlib import Path

import pytest
from skellyclicker_frames.testing.barcode import STANDARD_VARIANTS, BarcodeVideo, generate

FIXTURE_CACHE = Path(
    os.environ.get("SKELLYCLICKER_FIXTURE_CACHE", Path(__file__).parent / "fixtures" / ".cache")
)
VARIANTS = {spec.name: spec for spec in STANDARD_VARIANTS}


@pytest.fixture(scope="session")
def barcode_videos() -> dict[str, BarcodeVideo]:
    return {name: generate(spec, FIXTURE_CACHE / "barcode") for name, spec in VARIANTS.items()}


@pytest.fixture(scope="session")
def fixture_cache() -> Path:
    return FIXTURE_CACHE
