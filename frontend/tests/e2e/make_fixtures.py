"""Barcode videos for the e2e tests: a synchronized group of 3 views (README M0 acceptance).

Usage: uv run python frontend/tests/e2e/make_fixtures.py OUT_DIR  -> prints JSON paths.
Same frame count and fps; different codecs/GOPs so seeking differs per view.
"""

import dataclasses
import json
import sys
from pathlib import Path

from skellyclicker_frames.testing.barcode import STANDARD_VARIANTS, generate

FRAMES = 150
VARIANTS = {spec.name: spec for spec in STANDARD_VARIANTS}
NAMES = ["h264_cfr", "h264_bframes_long_gop", "hevc"]

out = Path(sys.argv[1])
paths = [
    str(generate(dataclasses.replace(VARIANTS[n], frame_count=FRAMES), out).path) for n in NAMES
]
print(json.dumps({"frames": FRAMES, "paths": paths}))
