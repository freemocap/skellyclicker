"""Camera math, triangulation, calibration reading and matching (docs/rewrite/components/05 §Testing)."""

from __future__ import annotations

import math
import tomllib
from pathlib import Path

import numpy as np
import pytest
from skellyclicker.core.models import Video
from skellyclicker.geometry.calibration import (
    Calibration,
    CameraAssignment,
    auto_assign,
    match_by_name,
)
from skellyclicker.geometry.calibration_io import (
    CalibrationFormatError,
    parse_calibration,
    read_calibration,
)
from skellyclicker.geometry.camera import Camera, rodrigues, scale_intrinsics, uniform_scale
from skellyclicker.geometry.matching import (
    MatchTestError,
    MultiViewPoints,
    collect_points,
    score_assignments,
)
from skellyclicker.geometry.testing import (
    RATIONAL_DIST,
    camera,
    camera_toml,
    rig,
    rotation_vector,
    scene_points,
)
from skellyclicker.geometry.triangulate import leave_one_out, triangulate

REAL_CALIBRATIONS = sorted((Path.home() / "freemocap_data" / "calibrations").glob("*.toml"))


def numeric(models):
    return [Camera.from_model(m) for m in models]


# -- camera ------------------------------------------------------------------------


def test_rodrigues_matches_axis_angle():
    R = rodrigues([0, 0, math.pi / 2])
    assert np.allclose(R @ [1, 0, 0], [0, 1, 0])
    assert np.allclose(rodrigues([0, 0, 0]), np.eye(3))
    r = np.array([0.3, -1.1, 0.4])
    assert np.allclose(rotation_vector(rodrigues(r)), r)


@pytest.mark.parametrize(
    "dist", [[0, 0, 0, 0, 0], [-0.28, 0.09, 0.0012, -0.0009, -0.012], RATIONAL_DIST]
)
def test_undistort_inverts_distort(dist):
    cam = Camera.from_model(camera("c", (2000, 0, 800), dist=dist))
    rng = np.random.default_rng(1)
    normalized = rng.uniform(-0.45, 0.45, size=(500, 2))
    back = cam.undistort(cam.distort(normalized))
    assert np.max(np.abs(back - normalized)) < 1e-9


def test_project_behind_camera_is_nan():
    cam = Camera.from_model(camera("c", (2000, 0, 800)))
    behind = cam.center + (cam.center - 0) * 0.5  # further away from the origin than the camera
    px = cam.project(np.array([[0, 0, 0], behind]))
    assert np.all(np.isfinite(px[0])) and np.all(np.isnan(px[1]))


def test_principal_point_projects_to_cx_cy():
    model = camera("c", (2000, 0, 800))
    cam = Camera.from_model(model)
    on_axis = cam.center + 1000 * cam.R[2]  # camera z axis in world
    assert np.allclose(cam.project(on_axis[None])[0], [model.K[0][2], model.K[1][2]])


def test_rescaled_intrinsics_follow_pixel_edges():
    """Half-size video: a point at full-size pixel (x, y) is at ((x + 0.5)/2 - 0.5, …)."""
    model = camera("c", (2000, 0, 800), size=(1280, 720))
    full = Camera.from_model(model)
    half = Camera.from_model(model, (640, 360))
    pts = scene_points(20)
    assert np.allclose(half.project(pts), (full.project(pts) + 0.5) / 2 - 0.5, atol=1e-9)
    assert uniform_scale((1280, 720), (640, 360)) == 0.5
    assert uniform_scale((1280, 720), (640, 480)) is None
    assert uniform_scale((1920, 1080), (853, 480)) is not None  # encoder rounding
    with pytest.raises(ValueError, match="uniform rescale"):
        Camera.from_model(model, (640, 480))
    assert np.allclose(scale_intrinsics(np.eye(3), 1.0), np.eye(3))


# -- triangulation -------------------------------------------------------------------


def test_triangulation_recovers_points_exactly():
    cams = numeric(rig(4))
    pts = scene_points(50)
    pixels = np.stack([c.project(pts) for c in cams], axis=1)
    tri = triangulate(cams, pixels)
    assert tri.valid.all()
    assert np.max(np.linalg.norm(tri.points - pts, axis=1)) < 1e-6
    assert np.nanmax(tri.errors) < 1e-6


def test_triangulation_with_two_views_and_missing_views():
    cams = numeric(rig(4))
    pts = scene_points(30)
    pixels = np.stack([c.project(pts) for c in cams], axis=1)
    pixels[:10, 2:] = np.nan  # two views only
    pixels[10:20, [0, 3]] = np.nan
    pixels[20:, 1:] = np.nan  # one view: not enough
    tri = triangulate(cams, pixels)
    assert tri.valid[:20].all() and not tri.valid[20:].any()
    assert np.max(np.linalg.norm(tri.points[:20] - pts[:20], axis=1)) < 1e-6
    assert np.isnan(tri.errors[:10, 2:]).all()
    assert np.isnan(tri.points[20:]).all()


def test_triangulation_under_noise_stays_bounded():
    cams = numeric(rig(4))
    pts = scene_points(200, seed=3)
    rng = np.random.default_rng(4)
    pixels = np.stack([c.project(pts) for c in cams], axis=1) + rng.normal(0, 1.0, (200, 4, 2))
    tri = triangulate(cams, pixels)
    assert tri.valid.all()
    assert np.median(np.linalg.norm(tri.points - pts, axis=1)) < 3.0  # mm, ~2 m away, f≈1100
    assert np.median(tri.mean_errors) < 1.5


def test_leave_one_out_finds_the_wrong_view():
    cams = numeric(rig(4))
    pts = scene_points(5)
    pixels = np.stack([c.project(pts) for c in cams], axis=1)
    pixels[:, 2] += [25.0, -18.0]  # view 2 is off
    loo, others = leave_one_out(cams, pixels)
    assert (np.argmax(loo, axis=1) == 2).all()
    # The good views' errors rise too (the bad view is in their triangulation), but without
    # the bad view the others agree exactly.
    assert np.all(loo[:, 2] > 25)
    assert (np.argmin(others, axis=1) == 2).all() and np.all(others[:, 2] < 1e-6)
    # With 3 views loo alone can mislead; others still finds it.
    three = pixels[:, :3]
    _, others3 = leave_one_out(cams[:3], three)
    assert (np.argmin(others3, axis=1) == 2).all()


# -- reading calibration files -------------------------------------------------------


def test_reads_anipose_and_freemocap_layouts():
    models = rig(3)
    old = parse_calibration(
        tomllib.loads(camera_toml(models, metadata="[metadata]\ncharuco_square_size = 58.0\n"))
    )
    assert old.source_format == "freemocap_anipose" and old.units == "mm"
    new = parse_calibration(
        tomllib.loads(
            camera_toml(models, world=True, metadata="[metadata]\nreprojection_error_px = 0.4\n")
        )
    )
    assert new.source_format == "freemocap" and new.reprojection_error_px == 0.4
    plain = parse_calibration(tomllib.loads(camera_toml(models)))
    assert plain.source_format == "anipose" and plain.units == "arbitrary"
    for parsed in (old, new, plain):
        for got, want in zip(parsed.cameras, models, strict=True):
            assert got.camera_id == want.camera_id and got.image_size == want.image_size
            assert np.allclose(got.R, want.R, atol=1e-12) and np.allclose(got.t, want.t)
            assert got.K == want.K and got.dist == want.dist


def test_inconsistent_world_position_fails(tmp_path):
    text = camera_toml(rig(2), world=True)
    doc = tomllib.loads(text)
    first = next(iter(doc))
    doc[first]["world_position"][0] += 50
    with pytest.raises(CalibrationFormatError, match="world_position"):
        parse_calibration(doc)
    doc = tomllib.loads(text)
    doc[first]["world_orientation"] = np.eye(3).tolist()
    with pytest.raises(CalibrationFormatError, match="world_orientation"):
        parse_calibration(doc)


@pytest.mark.parametrize(
    "mutate, message",
    [
        (lambda c: c.update(fisheye=True), "fisheye"),
        (lambda c: c.update(distortions=[0] * 3), "distortion"),
        (lambda c: c.update(matrix=[[900, 2, 300], [0, 900, 200], [0, 0, 1]]), "skew"),
        (lambda c: c.update(size=[1280]), "size"),
        (lambda c: c.update(rotation=[[1, 0, 0], [0, 1, 0], [0, 0, 2]]), "not a rotation"),
        (lambda c: c.pop("translation"), "missing translation"),
    ],
)
def test_bad_camera_tables_fail_with_a_reason(mutate, message):
    doc = tomllib.loads(camera_toml(rig(2)))
    mutate(doc[next(iter(doc))])
    with pytest.raises(CalibrationFormatError, match=message):
        parse_calibration(doc)


def test_file_without_cameras_fails(tmp_path):
    (tmp_path / "x.toml").write_text('[metadata]\nname = "x"\n')
    with pytest.raises(CalibrationFormatError, match="no camera tables"):
        read_calibration(tmp_path / "x.toml")
    (tmp_path / "y.toml").write_text("not toml = = =")
    with pytest.raises(CalibrationFormatError, match="not a TOML"):
        read_calibration(tmp_path / "y.toml")


@pytest.mark.skipif(not REAL_CALIBRATIONS, reason="no FreeMoCap calibrations in ~/freemocap_data")
@pytest.mark.parametrize("path", REAL_CALIBRATIONS, ids=lambda p: p.name)
def test_real_freemocap_calibrations(path):
    parsed = read_calibration(path)
    cams = numeric(parsed.cameras)
    # Points in front of the first camera, ~2 m out, must triangulate back from all cameras
    # that see them.
    c0 = cams[0]
    pts = (
        c0.center
        + (np.array([[0.1, 0.05, 1.0], [-0.2, 0.1, 1.0], [0.0, -0.15, 1.0]]) * 2000) @ c0.R
    )
    pixels = np.stack([c.project(pts) for c in cams], axis=1)
    seen = np.all(np.isfinite(pixels), axis=2).sum(axis=1)
    tri = triangulate(cams, pixels)
    ok = seen >= 2
    assert np.max(np.linalg.norm(tri.points[ok] - pts[ok], axis=1)) < 1e-4


# -- matching ------------------------------------------------------------------------


def video(vid: str, path: str, size=(1280, 720), camera_id=None) -> Video:
    return Video(
        video_id=vid,
        group_id="g",
        camera_id=camera_id,
        path=path,
        fingerprint="x",
        width=size[0],
        height=size[1],
        frame_count=100,
        fps_nominal=30.0,
        codec="h264",
    )


def test_match_by_name():
    cams = [
        camera("cam_0", (2000, 0, 800), name="sesh_synced_Cam2"),
        camera("cam_1", (0, 2200, 900), name="sesh_synced_Cam3"),
        camera("Cam_0.mp4", (-1800, -1500, 1000)),
        camera("7", (1500, -1900, 600)),
    ]
    vids = [
        video("a", "/r/sesh_synced_Cam3.mp4"),
        video("b", "/r/synchronized_videos/sesh_synced_Cam2.mp4"),
        video("c", "/r/Cam_0.mp4"),
        video("d", "/r/rec_cam17.mp4"),  # camera "7" must not match "…17"
        video("e", "/r/other.mp4", camera_id="7"),
    ]
    assert match_by_name(cams, vids) == {"a": "cam_1", "b": "cam_0", "c": "Cam_0.mp4", "e": "7"}
    # Suffix match: "Cam1" ↔ "…_Cam1.mp4"; ambiguous suffixes stay unmatched.
    cams = [camera("Cam1", (2000, 0, 800)), camera("Cam2", (0, 2200, 900))]
    vids = [
        video("a", "/r/rec_Cam1.mp4"),
        video("b", "/r/rec_Cam2.mp4"),
        video("c", "/r/x_Cam2.mp4"),
    ]
    assert match_by_name(cams, vids) == {"a": "Cam1"}


def test_auto_assign_keeps_earlier_choices():
    cams = rig(3)
    cal = Calibration(
        source_path="x", source_hash="h", source_format="anipose", units="mm", cameras=cams
    )
    vids = [video("a", "/r/cam_0.mp4"), video("b", "/r/cam_1.mp4"), video("c", "/r/zzz.mp4")]
    keep = {"c": CameraAssignment(camera_id="cam_0"), "gone": CameraAssignment(camera_id="cam_2")}
    out = auto_assign(cal, vids, keep=keep)
    assert {k: a.camera_id for k, a in out.items()} == {"c": "cam_0", "b": "cam_1"}
    assert out["b"].matched_by == "name"


def test_permutation_test_recovers_shuffled_assignment():
    models = rig(4)
    cal = Calibration(
        source_path="x", source_hash="h", source_format="anipose", units="mm", cameras=models
    )
    cams = numeric(models)
    truth = {"v0": "cam_2", "v1": "cam_0", "v2": "cam_3", "v3": "cam_1"}
    vids = [video(v, f"/r/{v}.mp4") for v in truth]
    pts = scene_points(6, seed=7)
    rng = np.random.default_rng(8)
    rows = {}
    for vid, cid in truth.items():
        cam = cams[int(cid[-1])]
        px = cam.project(pts) + rng.normal(0, 0.7, (len(pts), 2))
        for k, (x, y) in enumerate(px):
            # offsets: v1 runs 5 frames ahead
            frame = 10 + (5 if vid == "v1" else 0)
            rows[(vid, frame, f"kp_{k}")] = {
                "x": x,
                "y": y,
                "visibility": "visible",
                "origin": "human",
            }
    rows[("v0", 10, "kp_pred")] = {
        "x": 1.0,
        "y": 1.0,
        "visibility": "visible",
        "origin": "accepted_prediction",
    }
    points = collect_points(rows, vids, {"v1": 5})
    assert len(points.keys) == len(pts)
    scores = score_assignments(cal, vids, points)
    assert scores[0].assignment == truth
    assert scores[0].median_error_px < 2 and scores[1].median_error_px > 10


def test_permutation_test_needs_labels_and_compatible_sizes():
    models = rig(2)
    cal = Calibration(
        source_path="x", source_hash="h", source_format="anipose", units="mm", cameras=models
    )
    vids = [video("a", "/r/a.mp4"), video("b", "/r/b.mp4")]
    empty = MultiViewPoints(keys=[], pixels=np.zeros((0, 2, 2)))
    with pytest.raises(MatchTestError, match="label at least one keypoint"):
        score_assignments(cal, vids, empty)
    vids[1] = video("b", "/r/b.mp4", size=(640, 480))
    pts = MultiViewPoints(keys=[(0, "k")], pixels=np.ones((1, 2, 2)))
    with pytest.raises(MatchTestError) as exc:
        score_assignments(cal, vids, pts)
    assert exc.value.code == "no_compatible_camera"


def test_calibration_state():
    cams = [
        camera("c0", (2000, 0, 800), size=(1280, 720)),
        camera("c1", (0, 2200, 900), size=(1280, 720)),
    ]
    cal = Calibration(
        source_path="x", source_hash="h", source_format="anipose", units="mm", cameras=cams
    )
    a, b, c = video("a", "/a.mp4"), video("b", "/b.mp4", size=(640, 360)), video("c", "/c.mp4")
    cal.assignment = {"a": CameraAssignment(camera_id="c0"), "b": CameraAssignment(camera_id="c1")}
    assert [cal.camera_state(v) for v in (a, b, c)] == [
        "calibrated",
        "size_mismatch",
        "needs_match",
    ]
    cal.assignment = {**cal.assignment, "b": CameraAssignment(camera_id="c1", rescale=True)}
    assert cal.camera_state(b) == "calibrated"
    with pytest.raises(ValueError, match="more than one video"):
        cal.assignment = {
            "a": CameraAssignment(camera_id="c0"),
            "b": CameraAssignment(camera_id="c0"),
        }


# -- epipolar curves and the shared vectors --------------------------------------------


def test_epipolar_curve_passes_through_the_matching_pixel():
    from skellyclicker.geometry.epipolar import depth_range, epipolar_polylines, pixel_ray

    cams = numeric(rig(3))
    target = np.array([40.0, -60.0, 250.0])
    pa, pb = cams[0].project(target[None])[0], cams[1].project(target[None])[0]
    origin, direction = pixel_ray(cams[0], (pa[0], pa[1]))
    near, far = depth_range(cams)
    lines = epipolar_polylines(cams[1], origin, direction, near, far, 2048)
    assert len(lines) == 1
    line = lines[0]
    seg = line[1:] - line[:-1]
    t = np.clip(np.einsum("ij,ij->i", pb - line[:-1], seg) / np.einsum("ij,ij->i", seg, seg), 0, 1)
    assert np.min(np.linalg.norm(line[:-1] + t[:, None] * seg - pb, axis=1)) < 0.5


def test_shared_vectors_are_current():
    """The checked-in vectors are what the backend computes now (regenerate with
    ``uv run python -m skellyclicker.geometry.test_vectors``)."""
    import json

    from skellyclicker.geometry.test_vectors import DEFAULT_PATH, build

    stored = json.loads(DEFAULT_PATH.read_text())
    fresh = json.loads(json.dumps(build()))

    def same(a, b, path="$"):
        if isinstance(a, dict):
            assert a.keys() == b.keys(), path
            for k in a:
                same(a[k], b[k], f"{path}.{k}")
        elif isinstance(a, list):
            assert len(a) == len(b), path
            for i, (x, y) in enumerate(zip(a, b, strict=True)):
                same(x, y, f"{path}[{i}]")
        elif isinstance(a, float) and isinstance(b, float):
            assert abs(a - b) <= 1e-9 * max(1.0, abs(b)), path
        else:
            assert a == b, path

    same(stored, fresh)
