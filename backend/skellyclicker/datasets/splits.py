"""Train/val/test splits (09 §Splits).

Items are assigned in **blocks** that must not be split up: a moment (the views of one
instant of a synchronized group) at least, and for ``by_video`` / ``by_group`` / ``by_tag``
the whole video / group / tag. Blocks are shuffled with the seed and filled into test, then
val, until each reaches its fraction of the items; the rest is train. With ``stratify_by``,
this happens separately within each group (or tag), so every stratum is represented.

**Stable extension:** items already in the parent snapshot keep their split; a new item in a
block that already has a split (e.g. a new view of an old moment) joins it; only blocks with
no assigned item are newly assigned.
"""

from __future__ import annotations

import random
from collections import defaultdict

from skellyclicker.core.project import Project
from skellyclicker.datasets.models import Split, SplitSpec
from skellyclicker.datasets.selection import Candidate


def _tag_of(project: Project, group_id: str) -> str:
    tags = sorted(project.groups[group_id].group.tags)
    return tags[0] if tags else "(untagged)"


def block_of(project: Project, c: Candidate, spec: SplitSpec) -> str:
    match spec.strategy:
        case "by_video":
            # Views of one moment must stay together, so a synchronized group splits as a whole.
            if spec.unit == "moment" and project.groups[c.group_id].group.kind == "synchronized":
                return f"group:{c.group_id}"
            return f"video:{c.video_id}"
        case "by_group":
            return f"group:{c.group_id}"
        case "by_tag":
            return f"tag:{_tag_of(project, c.group_id)}"
        case _:
            return f"moment:{c.moment}"


def _stratum(project: Project, c: Candidate, spec: SplitSpec) -> str:
    if spec.stratify_by == "none" or spec.strategy in ("by_group", "by_tag"):
        return ""
    if spec.stratify_by == "tag":
        return _tag_of(project, c.group_id)
    return c.group_id


def assign_splits(
    project: Project,
    candidates: list[Candidate],
    spec: SplitSpec,
    parent: dict[str, Split] | None = None,
) -> dict[str, Split]:
    """item key → split."""
    if spec.test_fraction + spec.val_fraction >= 1:
        raise ValueError("test_fraction + val_fraction must leave items for training")
    parent = parent or {}
    if spec.strategy == "manual":
        missing = [c.key for c in candidates if c.key not in spec.manual and c.key not in parent]
        if missing:
            raise ValueError(
                f"manual split: no split given for {len(missing)} items, e.g. {missing[0]}"
            )
        return {c.key: parent.get(c.key) or spec.manual[c.key] for c in candidates}

    blocks: dict[str, list[Candidate]] = defaultdict(list)
    for c in candidates:
        blocks[block_of(project, c, spec)].append(c)
    out: dict[str, Split] = {}
    fresh: dict[str, dict[str, list[Candidate]]] = defaultdict(dict)  # stratum → block → items
    for name, items in blocks.items():
        inherited = [parent[c.key] for c in items if c.key in parent]
        if inherited:
            # The parent's split for the block (the most common one, if it was mixed).
            split = max(set(inherited), key=lambda s: (inherited.count(s), s))
            for c in items:
                out[c.key] = parent.get(c.key, split)
        else:
            fresh[_stratum(project, items[0], spec)][name] = items

    rng = random.Random(spec.seed)
    for stratum in sorted(fresh):
        names = sorted(fresh[stratum])
        rng.shuffle(names)
        total = sum(len(fresh[stratum][n]) for n in names)
        targets: list[tuple[Split, float]] = [
            ("test", spec.test_fraction * total),
            ("val", spec.val_fraction * total),
        ]
        filled = {"train": 0, "test": 0, "val": 0}
        for i, name in enumerate(names):
            items = fresh[stratum][name]
            split: Split = "train"
            # The last block goes to training if nothing has yet.
            if not (i == len(names) - 1 and filled["train"] == 0):
                for target, goal in targets:
                    if filled[target] < goal:
                        split = target
                        break
            filled[split] += len(items)
            for c in items:
                out[c.key] = split
    return out
