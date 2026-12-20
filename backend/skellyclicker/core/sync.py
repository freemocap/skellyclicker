"""Synchronized-group checks (docs/rewrite/components/01 §VideoGroup, "Synchronized means checked").

Shared index ``i`` in a synchronized group is frame ``i + offsets[video_id]`` of each video.
The shared timeline is the intersection of what every video covers; frames are never padded.
"""

from __future__ import annotations

from dataclasses import dataclass

from skellyclicker.core.models import SyncInfo

FPS_TOLERANCE = 1e-3  # relative


@dataclass(frozen=True)
class SyncFacts:
    video_id: str
    label: str  # camera id or file name, for messages
    frame_count: int
    fps: float | None


def video_range(facts: SyncFacts, offset: int) -> tuple[int, int]:
    """Shared indices [start, stop) that this video covers."""
    return -offset, facts.frame_count - offset


def shared_range(videos: list[SyncFacts], sync: SyncInfo | None) -> tuple[int, int]:
    """The shared timeline [start, stop): indices every video covers. Empty if stop <= start."""
    offsets = sync.offsets if sync else {}
    ranges = [video_range(v, offsets.get(v.video_id, 0)) for v in videos]
    if not ranges:
        return 0, 0
    return max(r[0] for r in ranges), min(r[1] for r in ranges)


def check_sync(
    videos: list[SyncFacts], sync: SyncInfo | None, *, allow_length_mismatch: bool
) -> list[str]:
    """Problems that stop these videos from being one synchronized group. Empty means OK."""
    if len(videos) < 2:
        return []
    problems: list[str] = []
    offsets = sync.offsets if sync else {}
    unknown = set(offsets) - {v.video_id for v in videos}
    if unknown:
        problems.append(f"offsets name videos not in the group: {sorted(unknown)}")

    fps_values = [v.fps for v in videos if v.fps]
    if len(fps_values) != len(videos):
        missing = [v.label for v in videos if not v.fps]
        problems.append(f"frame rate unknown for {', '.join(missing)}")
    elif fps_values:
        reference = videos[0]
        for v in videos[1:]:
            if abs(v.fps - reference.fps) > FPS_TOLERANCE * reference.fps:  # type: ignore[operator]
                problems.append(
                    f"{v.label}: {v.fps:g} fps, {reference.label}: {reference.fps:g} fps"
                )

    ranges = {v.video_id: video_range(v, offsets.get(v.video_id, 0)) for v in videos}
    start, stop = shared_range(videos, sync)
    if stop <= start:
        problems.append("the videos share no frames after offsets")
    elif not allow_length_mismatch and len(set(ranges.values())) > 1:
        # Name the odd ones out against the most common range.
        common = max(set(ranges.values()), key=list(ranges.values()).count)
        for v in videos:
            r = ranges[v.video_id]
            if r != common:
                if offsets:
                    problems.append(
                        f"{v.label}: covers shared frames {r[0]}..{r[1] - 1}, others {common[0]}..{common[1] - 1}"
                    )
                else:
                    problems.append(
                        f"{v.label}: {v.frame_count:,} frames, others {common[1] - common[0]:,}"
                    )
    # Per-frame timestamp agreement (method="timestamps") is checked once timestamp files are
    # supported; see 01 §VideoGroup.
    return problems
