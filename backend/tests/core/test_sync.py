from skellyclicker.core.models import SyncInfo
from skellyclicker.core.sync import SyncFacts, check_sync, shared_range


def facts(n, fps=30.0, vid=None):
    return SyncFacts(vid or f"v{n}", vid or f"cam{n}", n, fps)


def test_equal_videos_pass():
    assert (
        check_sync([facts(100, vid="a"), facts(100, vid="b")], None, allow_length_mismatch=False)
        == []
    )


def test_offsets_can_line_up_trimmed_videos():
    a, b = SyncFacts("a", "a", 100, 30), SyncFacts("b", "b", 110, 30)
    assert check_sync([a, b], None, allow_length_mismatch=False)
    # b has 10 extra frames at the start and none at the end: not fixable by offset alone
    sync = SyncInfo(method="offsets", offsets={"b": 10})
    assert check_sync([a, b], sync, allow_length_mismatch=False)  # ranges (0,100) vs (-10,100)
    assert check_sync([a, b], sync, allow_length_mismatch=True) == []
    assert shared_range([a, b], sync) == (0, 100)


def test_no_overlap():
    a, b = SyncFacts("a", "a", 10, 30), SyncFacts("b", "b", 10, 30)
    problems = check_sync(
        [a, b], SyncInfo(method="offsets", offsets={"b": 20}), allow_length_mismatch=True
    )
    assert any("share no frames" in p for p in problems)


def test_unknown_offsets_and_fps():
    a, b = SyncFacts("a", "a", 10, 30), SyncFacts("b", "b", 10, None)
    problems = check_sync([a, b], SyncInfo(offsets={"zzz": 1}), allow_length_mismatch=False)
    assert any("not in the group" in p for p in problems)
    assert any("frame rate unknown" in p for p in problems)
