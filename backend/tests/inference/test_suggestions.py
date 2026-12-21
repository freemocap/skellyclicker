"""Frame suggestion signals and choosing (08 §Frame suggestions)."""

from skellyclicker.inference.predictions import Point
from skellyclicker.inference.suggestions import choose, disagreement, jumps, low_confidence


def walk(n, *, glitch_at=None, confidence=0.9):
    """Two keypoints moving 2 px/frame to the right; `nose` jumps 80 px on one frame."""
    frames = {}
    for f in range(n):
        dx = 80 if f == glitch_at else 0
        frames[f] = [
            Point("nose", 10 + 2 * f + dx, 50, confidence),
            Point("tail", 10 + 2 * f, 90, confidence),
        ]
    return frames


def test_low_confidence_ranks_by_the_share_of_unsure_keypoints():
    frames = {
        0: [Point("a", 0, 0, 0.9), Point("b", 0, 0, 0.9)],
        1: [Point("a", 0, 0, 0.5), Point("b", 0, 0, 0.9)],
        2: [Point("a", 0, 0, 0.1), Point("b", 0, 0, 0.3)],
    }
    found = low_confidence(frames, 0.6)
    assert set(found) == {1, 2}
    assert found[2].score > found[1].score
    assert (found[2].count, found[2].total, found[2].keypoint_id, found[2].value) == (
        2,
        2,
        "a",
        0.1,
    )


def test_a_jump_is_found_and_steady_motion_is_not():
    assert jumps(walk(30), 0.6, factor=5, min_px=15) == {}
    found = jumps(walk(30, glitch_at=12), 0.6, factor=5, min_px=15)
    # Into the glitch (frame 12) and back out of it (frame 13): both pairs jump.
    assert set(found) == {12, 13}
    assert found[12].keypoint_id == "nose" and found[12].value == 82.0
    assert found[12].ratio == 41.0 and found[12].gap == 1
    # Unsure points don't count: that's low confidence's job.
    assert jumps(walk(30, glitch_at=12, confidence=0.3), 0.6, factor=5, min_px=15) == {}
    # Neighbours further apart than a stride of 10 aren't compared.
    sparse = {f: p for f, p in walk(300, glitch_at=120).items() if f % 20 == 0}
    assert jumps(sparse, 0.6, factor=5, min_px=15) == {}


def test_disagreement_between_two_runs():
    a = walk(5)
    b = walk(5, glitch_at=3)
    found = disagreement(a, b, 0.6, px=10)
    assert set(found) == {3} and found[3].value == 80.0 and found[3].keypoint_id == "nose"
    unsure = {f: [Point(p.keypoint_id, p.x, p.y, 0.2) for p in pts] for f, pts in b.items()}
    lows = {f: [Point(p.keypoint_id, p.x, p.y, 0.2) for p in pts] for f, pts in a.items()}
    assert disagreement(lows, unsure, 0.6, px=10) == {}


def test_choose_takes_signals_in_turn_with_spacing_and_skips_labeled_and_queued():
    from skellyclicker.inference.suggestions import Reason

    def reasons(signal, frames):
        return {("v", f): Reason(signal, score=100 - i) for i, f in enumerate(frames)}

    candidates = {
        "low_confidence": reasons("low_confidence", [10, 11, 12, 40, 70, 100]),
        "jump": reasons("jump", [12, 55, 85]),
    }
    chosen = choose(candidates, exclude={("v", 70)}, queued=[("v", 100)], max_count=5, spacing=5)
    frames = [c.frame_index for c in chosen]
    # 10 (low), 55 (jump: 12 is too close to 10), 40 (low: 11, 12 too close), 85 (jump), and
    # low's 70 is labeled, 100 is queued: nothing else left.
    assert frames == [10, 55, 40, 85]
    assert [c.priority for c in chosen] == [1.0, 0.75, 0.5, 0.25]
    # A frame flagged by both signals carries both reasons.
    both = choose(candidates, exclude=set(), queued=[], max_count=1, spacing=0)
    assert both[0].frame_index == 10
    again = choose({"low_confidence": candidates["low_confidence"], "jump": reasons("jump", [10])},
                   exclude=set(), queued=[], max_count=1, spacing=0)  # fmt: skip
    assert [r.signal for r in again[0].reasons] == ["low_confidence", "jump"]
