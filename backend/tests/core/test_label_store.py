import json
import shutil
from pathlib import Path

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from skellyclicker.core.ids import uuid7
from skellyclicker.core.labels import history as hist
from skellyclicker.core.labels.csv_io import render_csv
from skellyclicker.core.labels.store import (
    Change,
    LabelStore,
    SessionContext,
    UndoNeedsConfirmation,
)
from skellyclicker.core.labels.tables import LABELS, WriteContext
from skellyclicker.core.models import iso_ms, utc_now

KP_ORDER = {"kp_nose": 0, "kp_eye": 1, "kp_tail": 2}


def session(author="tester"):
    return SessionContext(uuid7(), author, iso_ms(utc_now()), "test")


class Env:
    def __init__(self, root: Path, videos=("v1", "v2")):
        self.root = root
        self.videos = {"g1": set(videos), "g2": set(videos)}

    def ctx(self, group_id):
        return WriteContext(
            camera_id=lambda v: f"cam_{v}",
            keypoint_name=lambda k: k.removeprefix("kp_"),
            keypoint_position=lambda k: KP_ORDER.get(k, 99),
        )

    def open(self, sess=None) -> LabelStore:
        return LabelStore(
            self.root,
            sess or session(),
            write_context=self.ctx,
            known_videos=lambda g: self.videos[g],
        )


def place(video, frame, kp, x, y):
    return Change(
        "labels",
        {"video_id": video, "frame_index": frame, "keypoint_id": kp},
        {"x": x, "y": y, "visibility": "visible", "origin": "human"},
    )


def clear(video, frame, kp):
    return Change("labels", {"video_id": video, "frame_index": frame, "keypoint_id": kp}, None)


def labels(store, group="g1"):
    return {
        k: {c: v for c, v in r.items() if c != "updated_at"}
        for k, r in store.rows(group, "labels").items()
    }


@pytest.fixture
def env(tmp_path):
    return Env(tmp_path)


def test_apply_get_and_noop(env):
    s = env.open()
    r = s.apply("g1", "place", [place("v1", 3, "kp_nose", 1.5, 2.25)])
    assert r.lines == 1
    row = s.get("g1", "labels", {"video_id": "v1", "frame_index": 3, "keypoint_id": "kp_nose"})
    assert row["x"] == 1.5 and row["updated_at"]
    assert s.apply("g1", "place", [place("v1", 3, "kp_nose", 1.5, 2.25)]) is None


def test_repeated_key_in_one_action_merges(env):
    s = env.open()
    r = s.apply(
        "g1", "place", [place("v1", 0, "kp_nose", 1.0, 1.0), place("v1", 0, "kp_nose", 2.0, 2.0)]
    )
    assert r.lines == 1
    (line,) = [ln for a in hist.iter_actions(env.root / "groups/g1") for ln in a.lines]
    assert line["before"] is None and line["after"]["x"] == 2.0


def test_flush_writes_sorted_csv_and_round_trips(env):
    s = env.open()
    s.apply(
        "g1",
        "place",
        [
            place("v2", 1, "kp_tail", 0.1, 1e-7),
            place("v1", 10, "kp_eye", 612.25, 388.5),
            place("v1", 10, "kp_nose", 3.0, 4.0),
            place("v1", 2, "kp_tail", -0.5, 5.0),
        ],
    )
    s.flush()
    text = (env.root / "groups/g1/labels.csv").read_text()
    lines = text.splitlines()
    assert lines[0] == ",".join(LABELS.columns)
    assert [ln.split(",")[0:5] for ln in lines[1:]] == [
        ["v1", "cam_v1", "2", "kp_tail", "tail"],
        ["v1", "cam_v1", "10", "kp_nose", "nose"],
        ["v1", "cam_v1", "10", "kp_eye", "eye"],
        ["v2", "cam_v2", "1", "kp_tail", "tail"],
    ]
    assert "1e-07" in text and "612.25" in text
    s2 = env.open()
    assert labels(s2) == labels(s)
    # load → write → byte-identical
    assert render_csv(LABELS, dict(s2.rows("g1", "labels")), env.ctx("g1")) == text
    assert json.loads((env.root / "groups/g1/flush_state.json").read_text())["last_seq"] == 4


def test_unflushed_edits_survive_a_crash(env):
    s = env.open()
    s.apply("g1", "place", [place("v1", 0, "kp_nose", 1.0, 2.0)])
    s.flush()
    s.apply("g1", "move", [place("v1", 0, "kp_nose", 5.0, 6.0)])
    s.apply("g1", "place", [place("v1", 1, "kp_eye", 7.0, 8.0)])
    expected = labels(s)
    del s  # no flush, no close: a crash
    s2 = env.open()
    assert labels(s2) == expected
    assert s2.is_dirty("g1")


def test_crash_between_csv_renames(env):
    """labels.csv rewritten, frames.csv and flush_state not: reopening is consistent."""
    s = env.open()
    s.apply(
        "g1",
        "place",
        [
            place("v1", 0, "kp_nose", 1.0, 2.0),
            Change("frames", {"video_id": "v1", "frame_index": 0}, {"status": "in_progress"}),
        ],
    )
    s.flush()
    s.apply(
        "g1",
        "move",
        [
            place("v1", 0, "kp_nose", 9.0, 9.0),
            Change("frames", {"video_id": "v1", "frame_index": 0}, {"status": "complete"}),
        ],
    )
    # Simulate the crash: only labels.csv got written.
    (env.root / "groups/g1/labels.csv").write_text(
        render_csv(LABELS, dict(s.rows("g1", "labels")), env.ctx("g1"))
    )
    expected_labels, expected_frames = labels(s), dict(s.rows("g1", "frames"))
    s2 = env.open()
    assert labels(s2) == expected_labels
    assert {k: v["status"] for k, v in s2.rows("g1", "frames").items()} == {
        k: v["status"] for k, v in expected_frames.items()
    }


def test_torn_and_incomplete_actions_are_dropped(env):
    s = env.open()
    s.apply("g1", "place", [place("v1", 0, "kp_nose", 1.0, 2.0)])
    path = next((env.root / "groups/g1/history").iterdir())
    good = labels(s)
    # An action whose second line never made it, then a torn line.
    partial = {
        "seq": 2,
        "action_id": "x",
        "action": "place",
        "ts": "t",
        "n": 2,
        "table": "labels",
        "key": {"video_id": "v1", "frame_index": 5, "keypoint_id": "kp_nose"},
        "before": None,
        "after": {
            "x": 1.0,
            "y": 1.0,
            "visibility": "visible",
            "origin": "human",
            "source_ref": None,
        },
    }
    with open(path, "a") as f:
        f.write(json.dumps(partial) + "\n" + '{"seq": 3, "action_id": "y", "act')
    s2 = env.open()
    assert labels(s2) == good
    # New edits continue after the used-up seqs.
    s2.apply("g1", "place", [place("v1", 1, "kp_nose", 1.0, 2.0)])
    seqs = [ln["seq"] for a in hist.iter_actions(env.root / "groups/g1") for ln in a.lines]
    assert seqs == [1, 3] or seqs == [1, 4]


def test_undo_redo_and_redo_cleared_by_edit(env):
    s = env.open()
    s.apply("g1", "place", [place("v1", 0, "kp_nose", 1.0, 1.0)])
    s.apply("g1", "move", [place("v1", 0, "kp_nose", 2.0, 2.0)])
    s.undo("g1")
    assert labels(s)[("v1", 0, "kp_nose")]["x"] == 1.0
    s.undo("g1")
    assert labels(s) == {}
    assert s.undo("g1") is None
    s.redo("g1")
    assert labels(s)[("v1", 0, "kp_nose")]["x"] == 1.0
    s.apply("g1", "place", [place("v1", 1, "kp_nose", 5.0, 5.0)])
    assert not s.can_redo("g1")


def test_undo_survives_restart_and_asks_once(env):
    s = env.open()
    s.apply("g1", "place", [place("v1", 0, "kp_nose", 1.0, 1.0)])
    s.apply("g1", "place", [place("v1", 1, "kp_nose", 1.0, 1.0)])
    del s  # crash
    s2 = env.open(session("someone_else"))
    with pytest.raises(UndoNeedsConfirmation) as e:
        s2.undo("g1")
    assert e.value.author == "tester"
    s2.undo("g1", confirm=True)
    s2.undo("g1")  # asked once per group
    assert labels(s2) == {}
    s2.close()
    s3 = env.open()
    assert labels(s3) == {}
    s3.redo("g1")  # redo never asks
    assert ("v1", 0, "kp_nose") in labels(s3)
    s3.undo("g1")  # redone in this session, so undoing it again doesn't ask either
    assert labels(s3) == {}


def test_undo_isolated_per_group(env):
    s = env.open()
    s.apply("g1", "place", [place("v1", 0, "kp_nose", 1.0, 1.0)])
    s.apply("g2", "place", [place("v1", 0, "kp_nose", 2.0, 2.0)])
    s.undo("g1")
    assert labels(s, "g1") == {}
    assert labels(s, "g2")[("v1", 0, "kp_nose")]["x"] == 2.0


def test_remove_video_data_is_not_undoable_and_undo_skips_deleted_videos(env):
    s = env.open()
    s.apply("g1", "place", [place("v1", 0, "kp_nose", 1.0, 1.0)])
    s.apply("g1", "place", [place("v2", 0, "kp_nose", 2.0, 2.0)])
    s.apply("g1", "remove_video_data", [clear("v2", 0, "kp_nose")])
    env.videos["g1"].discard("v2")
    s.undo("g1")  # skips remove_video_data and the v2 placement, undoes the v1 placement
    assert labels(s) == {}
    assert not s.can_undo("g1")


def test_history_is_append_only(env):
    s = env.open()
    s.apply("g1", "place", [place("v1", 0, "kp_nose", 1.0, 1.0)])
    path = next((env.root / "groups/g1/history").iterdir())
    before = path.read_bytes()
    s.apply("g1", "move", [place("v1", 0, "kp_nose", 2.0, 2.0)])
    s.undo("g1")
    s.redo("g1")
    s.flush()
    s.revert_session("g1", s.session.session_id, dry_run=False)
    assert path.read_bytes().startswith(before)


def test_revert_session_clean_conflict_and_undo(env):
    a = env.open(session("A"))
    a.apply(
        "g1",
        "place",
        [
            place("v1", 0, "kp_nose", 1.0, 1.0),
            place("v1", 0, "kp_eye", 1.0, 1.0),
            place("v1", 0, "kp_tail", 1.0, 1.0),
        ],
    )
    a.close()
    b_sess = session("B")
    b = env.open(b_sess)
    b.apply("g1", "move", [place("v1", 0, "kp_nose", 2.0, 2.0), place("v1", 0, "kp_eye", 2.0, 2.0)])
    b.apply("g1", "place", [place("v1", 1, "kp_nose", 2.0, 2.0)])
    b.apply("g1", "move", [place("v1", 0, "kp_tail", 2.0, 2.0)])
    b.apply("g1", "move", [place("v1", 0, "kp_tail", 1.0, 1.0)])  # B put tail back: unchanged
    b.close()
    c = env.open(session("C"))
    c.apply("g1", "move", [place("v1", 0, "kp_eye", 3.0, 3.0)])
    before_revert = labels(c)

    report = c.revert_session("g1", b_sess.session_id)
    assert {i.key["keypoint_id"] + str(i.key["frame_index"]) for i in report.clean} == {
        "kp_nose0",
        "kp_nose1",
    }
    assert [(i.key["keypoint_id"], i.changed_later_by) for i in report.conflicts] == [
        ("kp_eye", [c.session.session_id])
    ]
    assert report.unchanged == 1
    assert labels(c) == before_revert  # dry run

    report = c.revert_session("g1", b_sess.session_id, dry_run=False)
    after = labels(c)
    assert after[("v1", 0, "kp_nose")]["x"] == 1.0
    assert ("v1", 1, "kp_nose") not in after
    assert after[("v1", 0, "kp_eye")]["x"] == 3.0  # conflict skipped

    c.undo("g1")
    assert labels(c) == before_revert

    report = c.revert_session("g1", b_sess.session_id, dry_run=False, overwrite=True)
    assert labels(c)[("v1", 0, "kp_eye")]["x"] == 1.0

    summaries = c.sessions("g1")
    assert [s.author for s in summaries] == ["A", "B", "C"]


# ---------------------------------------------------------------------------
# Property test
# ---------------------------------------------------------------------------

KEYS = [("v1", f, kp) for f in (0, 1) for kp in ("kp_nose", "kp_eye")]
op = st.one_of(
    st.tuples(
        st.just("set"),
        st.lists(
            st.tuples(
                st.sampled_from(KEYS),
                st.one_of(st.none(), st.floats(-5, 5, allow_nan=False).map(lambda v: round(v, 3))),
            ),
            min_size=1,
            max_size=3,
        ),
    ),
    st.tuples(st.just("undo")),
    st.tuples(st.just("redo")),
    st.tuples(st.just("flush")),
    st.tuples(st.just("crash")),
    st.tuples(st.just("close")),
)


class Reference:
    """Independent undo/redo model over plain dicts."""

    def __init__(self):
        self.state, self.undo, self.redo = {}, [], []

    def set(self, changes):
        diff = {}
        for key, value in changes:
            if key not in diff:
                diff[key] = [self.state.get(key), None]
            diff[key][1] = value
        diff = {k: v for k, v in diff.items() if v[0] != v[1]}
        if not diff:
            return
        for k, (_, after) in diff.items():
            self._put(k, after)
        self.undo.append(diff)
        self.redo.clear()

    def _put(self, k, v):
        if v is None:
            self.state.pop(k, None)
        else:
            self.state[k] = v

    def do_undo(self):
        if self.undo:
            d = self.undo.pop()
            for k, (before, _) in d.items():
                self._put(k, before)
            self.redo.append(d)

    def do_redo(self):
        if self.redo:
            d = self.redo.pop()
            for k, (_, after) in d.items():
                self._put(k, after)
            self.undo.append(d)


def _xs(store):
    return {k: r["x"] for k, r in store.rows("g1", "labels").items()}


@settings(
    max_examples=150, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture]
)
@given(ops=st.lists(op, max_size=25))
def test_random_operations_match_reference_and_replay(tmp_path, ops):
    root = tmp_path / uuid7()
    env = Env(root)
    store = env.open()
    ref = Reference()
    for o in ops:
        if o[0] == "set":
            changes = [place(*k, v, 0.0) if v is not None else clear(*k) for k, v in o[1]]
            store.apply("g1", "place", changes)
            ref.set(o[1])
        elif o[0] == "undo":
            store.undo("g1", confirm=True)
            ref.do_undo()
        elif o[0] == "redo":
            store.redo("g1")
            ref.do_redo()
        elif o[0] == "flush":
            store.flush()
        elif o[0] == "crash":
            store = env.open()
        elif o[0] == "close":
            store.close()
            store = env.open()
        assert _xs(store) == ref.state
    # Replaying the whole history from nothing gives the same state.
    replay_root = tmp_path / (uuid7() + "-replay")
    if (root / "groups/g1/history").exists():
        shutil.copytree(root / "groups/g1/history", replay_root / "groups/g1/history")
    assert _xs(Env(replay_root).open()) == ref.state


def test_frame_index_tracks_rows(env):
    s = env.open()
    s.apply(
        "g1",
        "place",
        [
            place("v1", 0, "kp_nose", 1.0, 1.0),
            place("v1", 0, "kp_eye", 1.0, 1.0),
            place("v2", 4, "kp_nose", 1.0, 1.0),
        ],
    )
    assert set(s.frame_rows("g1", "labels", "v1", 0)) == {("v1", 0, "kp_nose"), ("v1", 0, "kp_eye")}
    s.apply("g1", "clear", [clear("v1", 0, "kp_nose"), clear("v1", 0, "kp_eye")])
    assert s.frames_with_rows("g1", "labels") == {("v2", 4)}
    s.flush()
    assert env.open().frames_with_rows("g1", "labels") == {("v2", 4)}


def test_concurrent_writes_lose_nothing(env):
    import threading

    s = env.open()

    def worker(t):
        for i in range(50):
            s.apply("g1", "place", [place("v1", i, f"kp_{t}", float(t), float(i))])

    threads = [threading.Thread(target=worker, args=(t,)) for t in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(s.rows("g1", "labels")) == 200
    seqs = [ln["seq"] for a in hist.iter_actions(env.root / "groups/g1") for ln in a.lines]
    assert seqs == list(range(1, 201))
    assert len(env.open().rows("g1", "labels")) == 200  # all replayed from history
