import json

import pytest
from skellyclicker.core import migrations
from skellyclicker.core.labeling import (
    AuthorRequiredError,
    GroupBlockedError,
    Labeling,
    LabelingError,
)
from skellyclicker.core.labels import history as hist
from skellyclicker.core.lock import ProjectLockedError
from skellyclicker.core.models import BoundingBox, ProjectSettings, Skeleton, SyncInfo
from skellyclicker.core.project import Project, ReAddDecisionNeeded, SyncCheckError
from skellyclicker_frames.testing.barcode import BarcodeVideoSpec, generate

SYNC_OK = ["h264_cfr", "odd_resolution", "rotation_90"]  # 90 frames, 30 fps each


@pytest.fixture
def skeleton():
    sk = Skeleton.from_names(["nose", "left eye", "tail"])
    return sk.model_copy(update={"bbox_classes": ["mouse"]})


@pytest.fixture
def project(tmp_path, skeleton):
    p = Project.create(tmp_path / "proj", "test", skeleton=skeleton, author="philip")
    yield p
    p.close()


def paths(barcode_videos, names):
    return [barcode_videos[n].path for n in names]


def sync_group(project, barcode_videos, names=SYNC_OK, **kw):
    g = project.create_group("rec1", "synchronized", **kw)
    vids = project.add_videos(g.group_id, paths(barcode_videos, names))
    return g.group_id, [v.video_id for v in vids]


# -- project lifecycle -------------------------------------------------------------


def test_create_open_and_lock(tmp_path, skeleton):
    root = tmp_path / "proj"
    p = Project.create(root, "test", skeleton=skeleton, author="philip")
    with pytest.raises(ProjectLockedError):
        Project.open(root)
    p.close()
    with Project.open(root, author="philip") as p2:
        assert p2.file.name == "test"
        assert [k.keypoint_id for k in p2.skeleton.keypoints] == [
            "kp_nose",
            "kp_left_eye",
            "kp_tail",
        ]
    sessions = [json.loads(line) for line in (root / "sessions.jsonl").read_text().splitlines()]
    assert len(sessions) == 2 and all(s["ended_at"] for s in sessions)


def test_create_refuses_non_empty_folder(tmp_path):
    (tmp_path / "x.txt").write_text("hi")
    with pytest.raises(FileExistsError):
        Project.create(tmp_path, "test")


def test_crashed_session_has_no_end(tmp_path):
    root = tmp_path / "proj"
    p = Project.create(root, "test")
    p._lock.release()  # the process died: OS drops the lock, nothing else runs
    with Project.open(root) as p2:
        first, second = p2.sessions()
        assert first.ended_at is None and second.ended_at is None


def test_author_change_starts_new_session(project, barcode_videos):
    gid, (v1, *_) = sync_group(project, barcode_videos)
    lab = Labeling(project)
    lab.place(gid, v1, 0, "kp_nose", 10.0, 100.0)
    first = project.session.session_id
    project.set_author("someone")
    assert project.session.session_id != first
    lab.place(gid, v1, 0, "kp_tail", 20.0, 100.0)
    authors = sorted(
        hist.read_history_file(p).header.author
        for p in hist.list_history_files(project.group_dir(gid))
    )
    assert authors == ["philip", "someone"]
    old = next(s for s in project.sessions() if s.session_id == first)
    assert old.ended_at is not None


def test_require_author(tmp_path, skeleton, barcode_videos):
    with Project.create(
        tmp_path / "p", "t", skeleton=skeleton, settings=ProjectSettings(require_author=True)
    ) as p:
        g = p.create_group("g", "single")
        (v,) = p.add_videos(g.group_id, paths(barcode_videos, ["h264_cfr"]))
        with pytest.raises(AuthorRequiredError):
            Labeling(p).place(g.group_id, v.video_id, 0, "kp_nose", 1.0, 1.0)
        p.set_author("me")
        assert Labeling(p).place(g.group_id, v.video_id, 0, "kp_nose", 1.0, 1.0)


# -- groups and sync ---------------------------------------------------------------


def test_synchronized_group(project, barcode_videos):
    gid, vids = sync_group(project, barcode_videos)
    gf = project.groups[gid]
    assert [gf.videos[v].camera_id for v in vids] == ["cam_0", "cam_1", "cam_2"]
    assert all(
        gf.videos[v].frame_count == 90 and gf.videos[v].index_status == "ready" for v in vids
    )
    assert all(project.index_path(v).exists() for v in vids)
    assert project.shared_frame_range(gid) == (0, 90)
    assert project.group_problems(gid) == []


def test_frame_count_mismatch_found_by_index_is_refused(project, barcode_videos):
    gid, _vids = sync_group(project, barcode_videos)
    # The container claims 90 frames, so the metadata check passes; the index finds 83.
    with pytest.raises(SyncCheckError) as e:
        project.add_videos(gid, paths(barcode_videos, ["h264_edit_list"]))
    assert "83 frames, others 90" in e.value.problems[0]
    assert len(project.groups[gid].videos) == 3
    assert len(list((project.root / "video_index").iterdir())) == 3


def test_allow_length_mismatch_uses_intersection(project, barcode_videos):
    gid, _vids = sync_group(project, barcode_videos, allow_length_mismatch=True)
    (v,) = project.add_videos(gid, paths(barcode_videos, ["h264_edit_list"]))
    assert project.shared_frame_range(gid) == (0, 83)
    project.set_sync(gid, SyncInfo(method="offsets", offsets={v.video_id: -7}))
    assert project.shared_frame_range(gid) == (7, 90)


def test_frame_rate_mismatch_is_refused(project, barcode_videos, fixture_cache):
    v25 = generate(
        BarcodeVideoSpec(name="h264_25fps", fps=25, codec_options=(("crf", "18"),)),
        fixture_cache / "barcode",
    )
    gid, _ = sync_group(project, barcode_videos)
    with pytest.raises(SyncCheckError) as e:
        project.add_videos(gid, [v25.path])
    assert any("25 fps" in p for p in e.value.problems)


def test_changing_kind_to_synchronized_is_checked(project, barcode_videos):
    g = project.create_group("loose", "unsynchronized")
    project.add_videos(g.group_id, paths(barcode_videos, ["h264_cfr", "h264_bframes_long_gop"]))
    with pytest.raises(SyncCheckError):
        project.set_group_kind(g.group_id, "synchronized")
    assert project.groups[g.group_id].group.kind == "unsynchronized"


def test_blocked_group_refuses_labels(project, barcode_videos):
    gid, vids = sync_group(project, barcode_videos)
    # Simulate a re-index that found a different frame count.
    project.groups[gid].videos[vids[0]].frame_count = 80
    with pytest.raises(GroupBlockedError):
        Labeling(project).place(gid, vids[1], 0, "kp_nose", 1.0, 1.0)


def test_groups_and_labels_survive_reopen(tmp_path, skeleton, barcode_videos):
    root = tmp_path / "proj"
    with Project.create(root, "t", skeleton=skeleton) as p:
        gid, vids = sync_group(p, barcode_videos)
        Labeling(p).place(gid, vids[2], 89, "kp_tail", 612.25, 388.5)
    with Project.open(root) as p:
        assert p.groups[gid].group.video_ids == vids
        (obs,) = Labeling(p).observations(gid)
        assert (obs.video_id, obs.frame_index, obs.x, obs.y) == (vids[2], 89, 612.25, 388.5)
        csv_text = (p.group_dir(gid) / "labels.csv").read_text()
        assert ",cam_2,89,kp_tail,tail,612.25,388.5,visible,human,," in csv_text


# -- labeling rules ----------------------------------------------------------------


def test_frame_status_follows_observations(project, barcode_videos):
    gid, (v, *_) = sync_group(project, barcode_videos)
    lab = Labeling(project)
    lab.place(gid, v, 5, "kp_nose", 1.0, 100.0)
    assert lab.frames(gid)[0].status == "in_progress"
    with pytest.raises(LabelingError, match="missing"):
        lab.set_status(gid, v, 5, "complete")
    lab.mark_absent(gid, v, 5, "kp_left_eye")
    lab.place(gid, v, 5, "kp_tail", 3.0, 100.0)
    (frame,) = lab.frames(gid)
    assert frame.status == "complete" and not lab.is_stale(frame)
    lab.clear(gid, v, 5, ["kp_tail"])
    assert lab.frames(gid)[0].status == "in_progress"
    lab.place(gid, v, 5, "kp_tail", 3.0, 100.0)
    project.add_keypoint("whisker")
    frame = lab.frames(gid)[0]
    assert frame.status == "complete" and lab.is_stale(frame)


def test_flagged_and_skipped_are_left_alone(project, barcode_videos):
    gid, (v, *_) = sync_group(project, barcode_videos)
    lab = Labeling(project)
    lab.set_status(gid, v, 1, "flagged", note="blurry?")
    for kp in ("kp_nose", "kp_left_eye", "kp_tail"):
        lab.place(gid, v, 1, kp, 1.0, 100.0)
    (frame,) = lab.frames(gid)
    assert frame.status == "flagged" and frame.note == "blurry?"


def test_one_action_per_click_and_undo_restores_status(project, barcode_videos):
    gid, (v, *_) = sync_group(project, barcode_videos)
    lab = Labeling(project)
    r = lab.place(gid, v, 0, "kp_nose", 1.0, 100.0)
    assert r.lines == 2  # observation + new frame row, one action
    project.store.undo(gid)
    assert lab.observations(gid) == [] and lab.frames(gid) == []


def test_point_validation(project, barcode_videos):
    gid, (v, *_) = sync_group(project, barcode_videos)  # 640x480
    lab = Labeling(project)
    lab.place(gid, v, 0, "kp_nose", -0.5, 479.5)  # image edges are allowed
    with pytest.raises(LabelingError):
        lab.place(gid, v, 0, "kp_nose", 639.6, 10.0)
    with pytest.raises(LabelingError):
        lab.place(gid, v, 90, "kp_nose", 1.0, 1.0)
    with pytest.raises(LabelingError):
        lab.place(gid, v, 0, "kp_unknown", 1.0, 1.0)
    project.set_keypoint_archived("kp_tail", True)
    with pytest.raises(LabelingError, match="archived"):
        lab.place(gid, v, 0, "kp_tail", 1.0, 1.0)


def test_rename_keypoint_keeps_labels(project, barcode_videos):
    gid, (v, *_) = sync_group(project, barcode_videos)
    lab = Labeling(project)
    lab.place(gid, v, 0, "kp_nose", 1.0, 100.0)
    sk = project.skeleton
    renamed = [
        k.model_copy(update={"name": "snout"}) if k.keypoint_id == "kp_nose" else k
        for k in sk.keypoints
    ]
    project.update_skeleton(sk.model_copy(update={"keypoints": renamed}))
    project.store.flush()
    assert ",kp_nose,snout," in (project.group_dir(gid) / "labels.csv").read_text()
    assert lab.observations(gid)[0].keypoint_id == "kp_nose"
    with pytest.raises(ValueError, match="archived but not removed"):
        project.update_skeleton(sk.model_copy(update={"keypoints": renamed[1:]}))


def test_boxes(project, barcode_videos):
    gid, (v, *_) = sync_group(project, barcode_videos)
    lab = Labeling(project)
    box = BoundingBox(
        video_id=v, frame_index=0, class_name="mouse", x_min=-0.5, y_min=-0.5, x_max=0.5, y_max=0.5
    )
    lab.put_box(gid, box)
    assert len(project.store.rows(gid, "boxes")) == 1
    with pytest.raises(LabelingError):
        lab.put_box(gid, box.model_copy(update={"class_name": "cat"}))
    lab.delete_box(gid, v, 0, box.box_id)
    assert len(project.store.rows(gid, "boxes")) == 0


# -- removing and re-adding videos -------------------------------------------------


def test_remove_video_ignore_then_restore(project, barcode_videos):
    gid, vids = sync_group(project, barcode_videos)
    lab = Labeling(project)
    lab.place(gid, vids[1], 3, "kp_nose", 1.0, 100.0)
    project.remove_video(gid, vids[1], data="ignore")
    assert lab.observations(gid) == []
    assert [p.video_id for p in lab.progress(gid)] == [vids[0], vids[2]]
    project.store.flush()
    assert vids[1] in (project.group_dir(gid) / "labels.csv").read_text()  # rows kept on disk

    with pytest.raises(ReAddDecisionNeeded):
        project.add_videos(gid, paths(barcode_videos, ["odd_resolution"]))
    (restored,) = project.add_videos(
        gid, paths(barcode_videos, ["odd_resolution"]), on_match="restore"
    )
    assert restored.video_id == vids[1]
    assert [o.video_id for o in lab.observations(gid)] == [vids[1]]


def test_remove_video_ignore_then_start_fresh(project, barcode_videos):
    gid, vids = sync_group(project, barcode_videos)
    lab = Labeling(project)
    lab.place(gid, vids[1], 3, "kp_nose", 1.0, 100.0)
    project.remove_video(gid, vids[1], data="ignore")
    (fresh,) = project.add_videos(gid, paths(barcode_videos, ["odd_resolution"]), on_match="fresh")
    assert fresh.video_id != vids[1]
    assert vids[1] not in project.groups[gid].videos
    assert lab.observations(gid) == []
    project.store.flush()
    labels_csv = project.group_dir(gid) / "labels.csv"
    assert not labels_csv.exists() or vids[1] not in labels_csv.read_text()


def test_remove_video_delete_cannot_be_undone(project, barcode_videos):
    gid, vids = sync_group(project, barcode_videos)
    lab = Labeling(project)
    lab.place(gid, vids[0], 3, "kp_nose", 1.0, 100.0)
    lab.place(gid, vids[1], 3, "kp_nose", 1.0, 100.0)
    project.remove_video(gid, vids[1], data="delete")
    assert vids[1] not in project.groups[gid].videos
    assert not project.index_path(vids[1]).exists()
    project.store.undo(gid)  # undoes vids[0]'s placement; skips the deletion and vids[1]'s rows
    assert lab.observations(gid) == []
    assert all(k[0] != vids[1] for k in project.store.rows(gid, "labels"))
    assert not project.store.can_undo(gid)


def test_remove_group_delete(project, barcode_videos):
    gid, vids = sync_group(project, barcode_videos)
    Labeling(project).place(gid, vids[0], 3, "kp_nose", 1.0, 100.0)
    project.remove_group(gid, data="delete")
    assert gid not in project.groups and not project.group_dir(gid).exists()


def test_include_exclude(project, barcode_videos):
    gid, vids = sync_group(project, barcode_videos)
    gf = project.groups[gid]
    project.set_included(gid, False, video_id=vids[0])
    assert not gf.video_included(vids[0]) and gf.video_included(vids[1])
    project.set_included(gid, False)
    assert not any(gf.video_included(v) for v in vids)
    project.set_included(gid, True)
    assert not gf.video_included(vids[0]) and gf.video_included(vids[1])  # its own setting kept
    assert [p.included for p in Labeling(project).progress(gid)] == [False, True, True]


def test_progress(project, barcode_videos):
    gid, vids = sync_group(project, barcode_videos)
    lab = Labeling(project)
    for kp in ("kp_nose", "kp_left_eye", "kp_tail"):
        lab.place(gid, vids[0], 0, kp, 1.0, 100.0)
    lab.place(gid, vids[0], 1, "kp_nose", 1.0, 100.0)
    lab.set_status(gid, vids[1], 2, "skipped")
    p0, p1, _ = lab.progress(gid)
    assert (p0.labeled_frames, p0.complete_frames) == (2, 1)
    assert p0.observations_by_keypoint == {"kp_nose": 2, "kp_left_eye": 1, "kp_tail": 1}
    assert p0.observations_by_origin == {"human": 4}
    assert p1.skipped_frames == 1


def test_json_backups(project):
    project.create_group("g", "single")
    project.add_keypoint("whisker")
    project.add_keypoint("ear")
    backups = list(
        (project.root / "backups" / "json" / "skellyclicker_project.json").glob("*.json")
    )
    assert len(backups) == 2


# -- migrations --------------------------------------------------------------------


def test_migration_runner(tmp_path):
    root = tmp_path / "proj"
    Project.create(root, "t").close()
    calls = []
    applied = migrations.migrate(
        root, 1, migrations={2: lambda r: calls.append(2), 3: lambda r: calls.append(3)}, target=3
    )
    assert applied == calls == [2, 3]
    assert list((root / "backups").glob("v1-*/skellyclicker_project.json"))
    with pytest.raises(migrations.SchemaTooNewError):
        migrations.migrate(root, 5, target=1)


def test_migration_to_2_adds_video_media(tmp_path, barcode_videos):
    root = tmp_path / "proj"
    with Project.create(root, "t", author="a") as p:
        gid = p.create_group("g", "single").group_id
        p.add_videos(gid, [barcode_videos["h264_cfr"].path])
    # Make it a schema 1 project: no "media" on videos.
    group_file = root / "groups" / gid / "group.json"
    raw = json.loads(group_file.read_text())
    raw["schema_version"] = 1
    for v in raw["videos"].values():
        del v["media"]
    group_file.write_text(json.dumps(raw))
    project_file = root / "skellyclicker_project.json"
    project_file.write_text(
        json.dumps({**json.loads(project_file.read_text()), "schema_version": 1})
    )

    with Project.open(root, author="a") as p:
        assert p.file.schema_version == 2
        assert [v.media for v in p.groups[gid].videos.values()] == ["video"]
    assert json.loads(group_file.read_text())["schema_version"] == 2
    assert list((root / "backups").glob(f"v1-*/groups/{gid}/group.json"))
