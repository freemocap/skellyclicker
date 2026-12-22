"""Our camera math against OpenCV itself (docs/rewrite/components/05 §Testing).

``camera.py`` reimplements OpenCV's formulas in numpy, and ``camera-geometry.ts`` ports them to
the browser; the shared test vectors only show that those two agree with each other. These tests
compute the same cases with OpenCV and compare both our Python and the committed vectors file
(which vitest holds the browser port to) against it.

OpenCV runs in a subprocess, as in the legacy importer: its bundled FFmpeg clashes with PyAV's
in one process. It is a dev dependency (``skellyclicker[legacy-import]``); without it these skip.
"""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from functools import cache
from typing import Any

import numpy as np
import pytest
from skellyclicker.geometry.camera import Camera, rodrigues
from skellyclicker.geometry.epipolar import epipolar_polylines, pixel_ray
from skellyclicker.geometry.test_vectors import DEFAULT_PATH, _cameras
from skellyclicker.geometry.testing import scene_points
from skellyclicker.geometry.triangulate import triangulate

pytestmark = pytest.mark.skipif(
    importlib.util.find_spec("cv2") is None, reason="needs opencv (skellyclicker[legacy-import])"
)

# Same convergence target as camera.UNDISTORT_*; plain cv2.undistortPoints stops after 5 steps.
_OPENCV = r"""
import json, sys
import cv2
import numpy as np

req = json.load(sys.stdin)
cams = {c["camera_id"]: c for c in req["cameras"]}

def arrays(c):
    return (np.array(c["K"]), np.array(c["dist"]), np.array(c["R"]), np.array(c["t"]))

def project(c, points):
    K, dist, R, t = arrays(c)
    rvec, _ = cv2.Rodrigues(R)
    px, _ = cv2.projectPoints(np.array(points, dtype=float).reshape(-1, 1, 3), rvec, t, K, dist)
    return px.reshape(-1, 2).tolist()

def undistort(c, pixels, P=None):
    K, dist, _, _ = arrays(c)
    criteria = (cv2.TERM_CRITERIA_COUNT | cv2.TERM_CRITERIA_EPS, 100, 1e-14)
    pts = np.array(pixels, dtype=float).reshape(-1, 1, 2)
    if hasattr(cv2, "undistortPointsIter"):  # OpenCV 4
        out = cv2.undistortPointsIter(pts, K, dist, None, P, criteria)
    else:  # OpenCV 5 folded the criteria into undistortPoints
        out = cv2.undistortPoints(pts, K, dist, None, None, P, criteria)
    return out.reshape(-1, 2).tolist()

out = {}
out["project"] = [project(cams[case["camera"]], case["points"]) for case in req["project"]]
out["undistort"] = [undistort(cams[case["camera"]], case["pixels"]) for case in req["undistort"]]
out["rodrigues"] = [cv2.Rodrigues(np.array(r, dtype=float))[0].tolist() for r in req["rvecs"]]

out["triangulate"] = []
for case in req["triangulate"]:
    a, b = (cams[i] for i in case["cameras"])
    na = np.array(undistort(a, case["pixels_a"])).T
    nb = np.array(undistort(b, case["pixels_b"])).T
    Pa = np.hstack([np.array(a["R"]), np.array(a["t"])[:, None]])
    Pb = np.hstack([np.array(b["R"]), np.array(b["t"])[:, None]])
    h = cv2.triangulatePoints(Pa, Pb, na, nb)
    out["triangulate"].append((h[:3] / h[3]).T.tolist())
    # The same with the t column in units of the rig's size, as our solver conditions it.
    s = (np.linalg.norm(a["t"]) + np.linalg.norm(b["t"])) / 2
    Pa[:, 3] /= s
    Pb[:, 3] /= s
    h = cv2.triangulatePoints(Pa, Pb, na, nb)
    out.setdefault("conditioned", []).append((s * h[:3] / h[3]).T.tolist())

# Epipolar geometry from OpenCV alone: F from correspondences (8-point, exact synthetic data),
# in ideal (undistorted) pixels, then the curve's samples undistorted back onto F's line.
out["epipolar"] = []
for case in req["epipolar"]:
    src, tgt = cams[case["source"]], cams[case["target"]]
    Ks, Kt = np.array(src["K"]), np.array(tgt["K"])
    ideal_s = np.array(undistort(src, project(src, req["scene"]), Ks))
    ideal_t = np.array(undistort(tgt, project(tgt, req["scene"]), Kt))
    F, _ = cv2.findFundamentalMat(ideal_s, ideal_t, cv2.FM_8POINT)
    seed = np.array(undistort(src, [case["pixel"]], Ks))
    line = cv2.computeCorrespondEpilines(seed.reshape(-1, 1, 2), 1, F).reshape(3).tolist()
    curves, roundtrip = [], []
    for samples in case["lines"]:
        curves.append(undistort(tgt, samples, Kt))
        # How far OpenCV's own undistortion lands from the sample once distorted again.
        normalized = np.array(undistort(tgt, samples))
        back = project(tgt | {"R": np.eye(3).tolist(), "t": [0.0, 0.0, 0.0]},
                       np.column_stack([normalized, np.ones(len(normalized))]))
        roundtrip.append(np.linalg.norm(np.array(back) - np.array(samples), axis=1).tolist())
    out["epipolar"].append({"line": line, "curves": curves, "roundtrip": roundtrip})

json.dump(out, sys.stdout)
"""


def _camera_json(c: Camera) -> dict[str, Any]:
    return {
        "camera_id": c.camera_id,
        "K": c.K.tolist(),
        "dist": c.dist.tolist(),
        "R": c.R.tolist(),
        "t": c.t.tolist(),
    }


RVECS = [[0.0, 0.0, 0.0], [1e-9, 0.0, 0.0], [0.3, -1.2, 0.5], [np.pi, 0.0, 0.0], [-2.0, 1.0, 2.5]]
SCENE = scene_points(40, seed=5)  # correspondences for OpenCV's fundamental matrix


@cache
def vectors() -> dict[str, Any]:
    return json.loads(DEFAULT_PATH.read_text())


@cache
def reference() -> dict[str, Any]:
    v = vectors()
    cams = {c.camera_id: c for c in _cameras()}
    two_view = []
    for case in v["triangulate"]:
        for a, b in zip(case["cameras"], case["cameras"][1:], strict=False):
            ia, ib = case["cameras"].index(a), case["cameras"].index(b)
            rows = [i for i, row in enumerate(case["pixels"]) if row[ia] and row[ib]]
            two_view.append(
                {
                    "cameras": [a, b],
                    "rows": rows,
                    "case": v["triangulate"].index(case),
                    "pixels_a": [case["pixels"][i][ia] for i in rows],
                    "pixels_b": [case["pixels"][i][ib] for i in rows],
                }
            )
    request = {
        "cameras": [_camera_json(c) for c in cams.values()],
        "project": v["project"],
        "undistort": v["undistort"],
        "rvecs": RVECS,
        "triangulate": two_view,
        "scene": SCENE.tolist(),
        "epipolar": v["epipolar"],
    }
    done = subprocess.run(
        [sys.executable, "-c", _OPENCV],
        input=json.dumps(request),
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    if done.returncode:
        raise AssertionError(f"OpenCV reference failed:\n{done.stderr[-2000:]}")
    out = json.loads(done.stdout)
    out["two_view"] = two_view
    return out


def _cams() -> dict[str, Camera]:
    return {c.camera_id: c for c in _cameras()}


def test_projection_matches_cv2_project_points():
    cams = _cams()
    for case, expected in zip(vectors()["project"], reference()["project"], strict=True):
        expected = np.array(expected)
        ours = cams[case["camera"]].project(np.array(case["points"]))
        committed = np.array([[np.nan] * 2 if p is None else p for p in case["pixels"]])
        # OpenCV projects points behind the camera too; we give no pixel.
        front = np.isfinite(ours).all(axis=1)
        assert np.array_equal(front, np.isfinite(committed).all(axis=1))
        np.testing.assert_allclose(ours[front], expected[front], atol=1e-6, rtol=0)
        np.testing.assert_allclose(committed[front], expected[front], atol=1e-6, rtol=0)


def test_undistortion_matches_cv2_undistort_points():
    """Where a pixel has an undistorted point, ours and OpenCV's are the same one.

    A few of the "portrait" camera's corner pixels lie beyond where its barrel distortion folds
    back: no point distorts onto them, so there is no right answer to compare (``valid_radius``
    keeps the epipolar curves away from there)."""
    cams = _cams()
    compared = 0
    for case, expected in zip(vectors()["undistort"], reference()["undistort"], strict=True):
        cam = cams[case["camera"]]
        pixels = np.array(case["pixels"])
        ours = cam.undistort(pixels)
        solved = np.linalg.norm(cam.distort(ours) - pixels, axis=1) < 1e-6
        if case["camera"] != "portrait":
            assert solved.all(), case["camera"]
        compared += solved.sum()
        # Normalized coordinates: 1e-9 is ~1e-6 px at these focal lengths.
        np.testing.assert_allclose(ours[solved], np.array(expected)[solved], atol=1e-9, rtol=0)
        np.testing.assert_allclose(
            np.array(case["normalized"])[solved], np.array(expected)[solved], atol=1e-9, rtol=0
        )
    assert compared >= len(vectors()["undistort"]) * 20 - 3


def test_rodrigues_matches_cv2():
    for rvec, expected in zip(RVECS, reference()["rodrigues"], strict=True):
        np.testing.assert_allclose(rodrigues(rvec), expected, atol=1e-12)


def test_two_view_triangulation_matches_cv2_triangulate_points():
    """Exact pixels triangulate to the same point. With noise the DLT's answer depends on how
    the system is scaled (we condition the t column; OpenCV doesn't), so there the check is
    that both reproject about as well (within 5%: a few hundredths of a pixel here)."""
    cams = _cams()
    v = vectors()
    for spec, cv_points in zip(reference()["two_view"], reference()["triangulate"], strict=True):
        group = [cams[i] for i in spec["cameras"]]
        pixels = np.stack([np.array(spec["pixels_a"]), np.array(spec["pixels_b"])], axis=1)
        tri = triangulate(group, pixels)
        cv_points = np.array(cv_points)
        assert tri.valid.all()
        exact = spec["case"] == 0
        if exact:
            np.testing.assert_allclose(tri.points, cv_points, atol=1e-6)
        else:
            cv_err = np.stack(
                [
                    np.linalg.norm(c.project(cv_points) - pixels[:, j], axis=1)
                    for j, c in enumerate(group)
                ],
                axis=1,
            )
            np.testing.assert_allclose(tri.errors, cv_err, rtol=0.05, atol=1e-3)
        committed = v["triangulate"][spec["case"]]
        if len(committed["cameras"]) == 2:
            pts = np.array([committed["points"][i] for i in spec["rows"]])
            np.testing.assert_allclose(pts, tri.points, atol=1e-9)


def test_dlt_is_cv2_triangulate_points():
    """Given the same conditioned system, our solver and OpenCV's DLT agree to rounding."""
    cams = _cams()
    for spec, cv_points in zip(reference()["two_view"], reference()["conditioned"], strict=True):
        group = [cams[i] for i in spec["cameras"]]
        pixels = np.stack([np.array(spec["pixels_a"]), np.array(spec["pixels_b"])], axis=1)
        np.testing.assert_allclose(
            triangulate(group, pixels).points, cv_points, rtol=1e-9, atol=1e-9
        )


def test_epipolar_curves_lie_on_cv2_epipolar_lines():
    """Every sample of every committed curve, undistorted by OpenCV, lies on the line OpenCV's own
    fundamental matrix gives for the source pixel.

    Except where OpenCV can't undistort the sample: right at ``valid_radius`` of a camera whose
    distortion folds back, the lens curve is flat and OpenCV's iteration stops short."""
    cams = _cams()
    checked = 0
    for case, ref in zip(vectors()["epipolar"], reference()["epipolar"], strict=True):
        a, b, c = ref["line"]
        norm = np.hypot(a, b)
        assert ref["curves"], case
        for samples, roundtrip in zip(ref["curves"], ref["roundtrip"], strict=True):
            pts = np.array(samples)
            undistorted = np.array(roundtrip) < 1e-6
            if case["target"] != "portrait":
                assert undistorted.all(), case
            assert undistorted.mean() > 0.95, case
            distance = np.abs(a * pts[:, 0] + b * pts[:, 1] + c) / norm
            worst = distance[undistorted].max()
            assert worst < 1e-4, (case["source"], case["target"], worst)
            checked += undistorted.sum()
        # And the committed curves are what our Python draws now.
        src, tgt = cams[case["source"]], cams[case["target"]]
        origin, direction = pixel_ray(src, tuple(case["pixel"]))
        lines = epipolar_polylines(
            tgt, origin, direction, case["near"], case["far"], case["samples"]
        )
        assert len(lines) == len(case["lines"])
        for ours, committed in zip(lines, case["lines"], strict=True):
            np.testing.assert_allclose(ours, committed, atol=1e-6)
    total = sum(len(line) for case in vectors()["epipolar"] for line in case["lines"])
    assert checked >= total - 5, (checked, total)
