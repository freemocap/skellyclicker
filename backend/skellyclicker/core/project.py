"""A SkellyClicker project on disk (docs/rewrite/components/01).

``Project.open`` takes the project's write lock, runs migrations, loads the project and
group JSON files, and starts a labeling session. Labels are loaded per group, on demand,
through :attr:`Project.store`. Labeling rules are in :mod:`skellyclicker.core.labeling`.
"""

from __future__ import annotations

import json
import shutil
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal, Self

from skellyclicker_frames.images import image_size

import skellyclicker
from skellyclicker.core import migrations
from skellyclicker.core.atomic import atomic_write_json, atomic_write_text
from skellyclicker.core.ids import uuid7
from skellyclicker.core.labels.store import Change, LabelStore, SessionContext
from skellyclicker.core.labels.tables import TABLES, WriteContext
from skellyclicker.core.lock import ProjectLock
from skellyclicker.core.models import (
    GroupFile,
    GroupKind,
    Keypoint,
    ProjectFile,
    ProjectSettings,
    SessionRecord,
    Skeleton,
    SyncInfo,
    Video,
    VideoGroup,
    iso_ms,
    utc_now,
)
from skellyclicker.core.sync import SyncFacts, check_sync, shared_range
from skellyclicker.geometry.calibration import (
    Calibration,
    auto_assign,
    calibration_path,
    load_calibration,
)
from skellyclicker.video.indexer import IndexReport, index_image_set, index_video
from skellyclicker.video.probe import (
    IMAGE_SET_FORMAT,
    VideoProbe,
    image_set_fingerprint,
    probe_video,
)

PROJECT_FILE = "skellyclicker_project.json"
LOCK_FILE = ".skellyclicker.lock"
GROUP_FILE = "group.json"
SESSIONS_FILE = "sessions.jsonl"
JSON_BACKUPS_KEPT = 50

RemoveData = Literal["ignore", "delete"]
OnMatch = Literal["ask", "restore", "fresh"]


class SyncCheckError(ValueError):
    def __init__(self, problems: list[str]) -> None:
        super().__init__("; ".join(problems))
        self.problems = problems


class ReAddDecisionNeeded(Exception):
    """A video being added matches one whose data was ignored. Retry with on_match restore|fresh."""

    def __init__(self, matches: dict[str, str]) -> None:
        super().__init__(f"videos match previously removed videos: {matches}")
        self.matches = matches  # path → old video_id


@dataclass
class AddPlan:
    """Videos checked and ready to add to a group (see :meth:`Project.prepare_add_videos`)."""

    group_id: str
    on_match: OnMatch
    matches: dict[str, str]  # path → ignored video_id with the same fingerprint
    restored: list[Video] = field(default_factory=list)
    new: list[Video] = field(default_factory=list)
    image_files: dict[str, list[str]] = field(default_factory=dict)
    """video_id → the images of an image set made of some of its folder's images, in order."""

    @property
    def videos(self) -> list[Video]:
        return self.restored + self.new

    def discard(self, project: Project) -> None:
        for video in self.new:
            project.index_path(video.video_id).unlink(missing_ok=True)


class Project:
    def __init__(self, root: Path, lock: ProjectLock, file: ProjectFile) -> None:
        self.root = root
        self._lock = lock
        self.file = file
        self.groups: dict[str, GroupFile] = {}
        self.calibrations: dict[str, Calibration] = {}  # group_id → calibration (05)
        self.session: SessionRecord | None = None
        self.store: LabelStore | None = None
        self._closed = False

    # -- create / open / close ------------------------------------------------------

    @classmethod
    def create(
        cls,
        root: str | Path,
        name: str,
        *,
        skeleton: Skeleton | None = None,
        author: str | None = None,
        video_root_hints: Sequence[str] = (),
        settings: ProjectSettings | None = None,
        session_label: str = "",
    ) -> Project:
        root = Path(root)
        if root.exists() and any(root.iterdir()):
            raise FileExistsError(f"folder is not empty: {root}")
        root.mkdir(parents=True, exist_ok=True)
        file = ProjectFile(
            name=name,
            skeleton=skeleton or Skeleton(),
            video_root_hints=list(video_root_hints),
            settings=settings or ProjectSettings(),
        )
        atomic_write_json(root / PROJECT_FILE, file.model_dump(mode="json"))
        return cls.open(root, author=author, session_label=session_label)

    @classmethod
    def open(
        cls, root: str | Path, *, author: str | None = None, session_label: str = ""
    ) -> Project:
        root = Path(root)
        if not (root / PROJECT_FILE).exists():
            raise FileNotFoundError(f"not a SkellyClicker project (no {PROJECT_FILE}): {root}")
        lock = ProjectLock(root / LOCK_FILE)
        lock.acquire()
        try:
            raw = json.loads((root / PROJECT_FILE).read_text())
            if migrations.migrate(root, raw.get("schema_version", 1)):
                raw = json.loads((root / PROJECT_FILE).read_text())
            project = cls(root, lock, ProjectFile.model_validate(raw))
            for path in sorted((root / "groups").glob(f"*/{GROUP_FILE}")):
                gf = GroupFile.model_validate_json(path.read_text())
                project.groups[gf.group.group_id] = gf
                if (cal := load_calibration(path.parent)) is not None:
                    project.calibrations[gf.group.group_id] = cal
            project._start_session(author, session_label)
        except BaseException:
            lock.release()
            raise
        return project

    def close(self) -> None:
        if self._closed:
            return
        try:
            if self.store is not None:
                self.store.close()
            self._end_session()
        finally:
            self._lock.release()
            self._closed = True

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    # -- sessions -----------------------------------------------------------------

    @property
    def author(self) -> str | None:
        return self.session.author if self.session else None

    def _sessions(self) -> list[SessionRecord]:
        path = self.root / SESSIONS_FILE
        if not path.exists():
            return []
        return [
            SessionRecord.model_validate_json(line)
            for line in path.read_text().splitlines()
            if line
        ]

    def _write_sessions(self, records: list[SessionRecord]) -> None:
        text = "".join(r.model_dump_json() + "\n" for r in records)
        atomic_write_text(self.root / SESSIONS_FILE, text)

    def _start_session(self, author: str | None, label: str) -> None:
        author = (author or "").strip() or None
        record = SessionRecord(
            session_id=uuid7(),
            started_at=utc_now(),
            label=label,
            author=author,
            app_version=skellyclicker.__version__,
        )
        self._write_sessions([*self._sessions(), record])
        self.session = record
        context = SessionContext(
            record.session_id, author, iso_ms(record.started_at), record.app_version
        )
        if self.store is None:
            self.store = LabelStore(
                self.root,
                context,
                write_context=self._write_context,
                known_videos=self._known_videos,
            )
        else:
            self.store.set_session(context)

    def _end_session(self) -> None:
        if self.session is None:
            return
        records = self._sessions()
        for r in records:
            if r.session_id == self.session.session_id:
                r.ended_at = utc_now()
        self._write_sessions(records)
        self.session = None

    def set_author(self, author: str | None, *, label: str = "") -> None:
        """Changing the author ends the current session and starts a new one."""
        author = (author or "").strip() or None
        if author == self.author:
            return
        assert self.store is not None
        self.store.flush()
        self._end_session()
        self._start_session(author, label)

    def set_session_label(self, label: str) -> None:
        assert self.session is not None
        self.session.label = label
        records = self._sessions()
        for r in records:
            if r.session_id == self.session.session_id:
                r.label = label
        self._write_sessions(records)

    def sessions(self) -> list[SessionRecord]:
        return self._sessions()

    # -- JSON persistence ---------------------------------------------------------

    def _backup_json(self, path: Path) -> None:
        if not path.exists():
            return
        rel = path.relative_to(self.root).as_posix().replace("/", "__")
        folder = self.root / "backups" / "json" / rel
        folder.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, folder / f"{utc_now().strftime('%Y%m%dT%H%M%S%fZ')}.json")
        for old in sorted(folder.glob("*.json"))[:-JSON_BACKUPS_KEPT]:
            old.unlink()

    def save_project(self) -> None:
        path = self.root / PROJECT_FILE
        self._backup_json(path)
        atomic_write_json(path, self.file.model_dump(mode="json"))

    def group_dir(self, group_id: str) -> Path:
        return self.root / "groups" / group_id

    def save_group(self, group_id: str) -> None:
        gf = GroupFile.model_validate(self.groups[group_id].model_dump())  # re-validate invariants
        path = self.group_dir(group_id) / GROUP_FILE
        self._backup_json(path)
        atomic_write_json(path, gf.model_dump(mode="json"))

    # -- store callbacks ------------------------------------------------------------

    def _write_context(self, group_id: str) -> WriteContext:
        videos = self.groups[group_id].videos if group_id in self.groups else {}
        skeleton = self.file.skeleton
        positions = skeleton.sort_position()
        names = {k.keypoint_id: k.name for k in skeleton.keypoints}
        return WriteContext(
            camera_id=lambda v: videos[v].camera_id if v in videos else None,
            keypoint_name=names.get,
            keypoint_position=lambda k: positions.get(k, len(positions)),
        )

    def _known_videos(self, group_id: str) -> set[str]:
        gf = self.groups.get(group_id)
        return set(gf.videos) if gf else set()

    # -- skeleton -----------------------------------------------------------------

    @property
    def skeleton(self) -> Skeleton:
        return self.file.skeleton

    def update_skeleton(self, skeleton: Skeleton) -> None:
        """Replace the skeleton. Keypoints can be renamed, reordered, added or archived, never removed."""
        removed = {k.keypoint_id for k in self.file.skeleton.keypoints} - {
            k.keypoint_id for k in skeleton.keypoints
        }
        if removed:
            raise ValueError(f"keypoints can be archived but not removed: {sorted(removed)}")
        self.file.skeleton = skeleton
        self.save_project()

    def add_keypoint(self, name: str, *, color: str | None = None) -> Keypoint:
        sk = self.file.skeleton
        base = Skeleton.from_names([name]).keypoints[0].keypoint_id
        used = {k.keypoint_id for k in sk.keypoints}
        kp_id, n = base, 2
        while kp_id in used:
            kp_id, n = f"{base}_{n}", n + 1
        kp = Keypoint(
            keypoint_id=kp_id,
            name=name,
            color=color,
            order=1 + max((k.order for k in sk.keypoints), default=-1),
        )
        self.update_skeleton(sk.model_copy(update={"keypoints": [*sk.keypoints, kp]}))
        return kp

    def set_keypoint_archived(self, keypoint_id: str, archived: bool) -> None:
        sk = self.file.skeleton
        sk.by_id(keypoint_id)  # KeyError if unknown
        keypoints = [
            k.model_copy(update={"archived": archived}) if k.keypoint_id == keypoint_id else k
            for k in sk.keypoints
        ]
        self.update_skeleton(sk.model_copy(update={"keypoints": keypoints}))

    # -- groups -------------------------------------------------------------------

    def active_groups(self) -> list[GroupFile]:
        return [g for g in self.groups.values() if g.group.removed_at is None]

    def create_group(
        self,
        name: str,
        kind: GroupKind,
        *,
        tags: Sequence[str] = (),
        sync: SyncInfo | None = None,
        allow_length_mismatch: bool = False,
    ) -> VideoGroup:
        if kind != "synchronized" and (sync or allow_length_mismatch):
            raise ValueError("sync settings apply only to synchronized groups")
        group = VideoGroup(
            name=name,
            kind=kind,
            tags=list(tags),
            sync=sync or (SyncInfo() if kind == "synchronized" else None),
            allow_length_mismatch=allow_length_mismatch,
        )
        self.groups[group.group_id] = GroupFile(group=group)
        self.save_group(group.group_id)
        return group

    def _sync_facts(self, videos: list[Video]) -> list[SyncFacts]:
        return [
            SyncFacts(v.video_id, v.camera_id or Path(v.path).name, v.frame_count, v.fps_nominal)
            for v in videos
        ]

    def group_problems(self, group_id: str) -> list[str]:
        """Why the group can't be labeled right now (empty when fine)."""
        gf = self.groups[group_id]
        problems = [
            f"{v.camera_id or Path(v.path).name}: index {v.index_status}"
            for v in gf.active_videos()
            if v.index_status == "error"
        ]
        if gf.group.kind == "synchronized":
            problems += check_sync(
                self._sync_facts(gf.active_videos()),
                gf.group.sync,
                allow_length_mismatch=gf.group.allow_length_mismatch,
            )
        return problems

    def shared_frame_range(self, group_id: str) -> tuple[int, int]:
        gf = self.groups[group_id]
        return shared_range(self._sync_facts(gf.active_videos()), gf.group.sync)

    def _check_group(
        self, gf: GroupFile, videos: list[Video], group: VideoGroup | None = None
    ) -> None:
        group = group or gf.group
        if group.kind != "synchronized":
            return
        problems = check_sync(
            self._sync_facts(videos), group.sync, allow_length_mismatch=group.allow_length_mismatch
        )
        if problems:
            raise SyncCheckError(problems)

    def set_group_kind(self, group_id: str, kind: GroupKind) -> None:
        gf = self.groups[group_id]
        updated = gf.group.model_copy(
            update={
                "kind": kind,
                "sync": (gf.group.sync or SyncInfo()) if kind == "synchronized" else None,
                "allow_length_mismatch": gf.group.allow_length_mismatch
                if kind == "synchronized"
                else False,
            }
        )
        self._check_group(gf, gf.active_videos(), updated)
        gf.group = updated
        self.save_group(group_id)

    def set_sync(
        self, group_id: str, sync: SyncInfo, *, allow_length_mismatch: bool | None = None
    ) -> None:
        gf = self.groups[group_id]
        if gf.group.kind != "synchronized":
            raise ValueError("only synchronized groups have sync settings")
        update: dict = {"sync": sync}
        if allow_length_mismatch is not None:
            update["allow_length_mismatch"] = allow_length_mismatch
        updated = gf.group.model_copy(update=update)
        self._check_group(gf, gf.active_videos(), updated)
        gf.group = updated
        self.save_group(group_id)

    def set_included(self, group_id: str, included: bool, video_id: str | None = None) -> None:
        gf = self.groups[group_id]
        if video_id is None:
            gf.group.include_in_datasets = included
        else:
            gf.videos[video_id].include_in_datasets = included
        self.save_group(group_id)

    def remove_group(self, group_id: str, data: RemoveData = "ignore") -> None:
        gf = self.groups[group_id]
        assert self.store is not None
        if data == "ignore":
            gf.group.removed_at = utc_now()
            self.save_group(group_id)
            self.store.unload(group_id)
            return
        self.store.unload(group_id)
        # TODO(08): delete the group's prediction sets.
        shutil.rmtree(self.group_dir(group_id))
        for video_id in gf.videos:
            (self.root / "video_index" / f"{video_id}.parquet").unlink(missing_ok=True)
        del self.groups[group_id]
        self.calibrations.pop(group_id, None)

    # -- calibration (05) ------------------------------------------------------------

    def save_calibration(self, group_id: str) -> None:
        cal = Calibration.model_validate(self.calibrations[group_id].model_dump())
        path = calibration_path(self.group_dir(group_id))
        self._backup_json(path)
        atomic_write_json(path, cal.model_dump(mode="json"))

    def set_calibration(self, group_id: str, calibration: Calibration) -> None:
        """Store an imported calibration (replacing any earlier one) and link it to the group."""
        gf = self.groups[group_id]
        if gf.group.kind != "synchronized":
            raise ValueError("calibration needs a synchronized group")
        self.calibrations[group_id] = calibration
        self.save_calibration(group_id)
        gf.group.calibration_id = calibration.calibration_id
        self.save_group(group_id)

    def remove_calibration(self, group_id: str) -> None:
        gf = self.groups[group_id]
        if self.calibrations.pop(group_id, None) is None:
            raise KeyError(f"group {group_id} has no calibration")
        path = calibration_path(self.group_dir(group_id))
        self._backup_json(path)
        path.unlink(missing_ok=True)
        gf.group.calibration_id = None
        self.save_group(group_id)

    # -- videos -------------------------------------------------------------------

    def index_path(self, video_id: str) -> Path:
        return self.root / "video_index" / f"{video_id}.parquet"

    def _video_from_probe(self, group_id: str, probe: VideoProbe, camera_id: str | None) -> Video:
        return Video(
            group_id=group_id,
            camera_id=camera_id,
            path=probe.path,
            media="images" if probe.container_format == IMAGE_SET_FORMAT else "video",
            fingerprint=probe.fingerprint,
            width=probe.width,
            height=probe.height,
            frame_count=probe.container_frame_count or 0,
            fps_nominal=probe.fps_nominal,
            codec=probe.codec,
            rotation=probe.rotation,
            index_warnings=list(probe.warnings),
        )

    def add_videos(
        self,
        group_id: str,
        paths: Sequence[str | Path],
        *,
        camera_ids: Sequence[str | None] | None = None,
        on_match: OnMatch = "ask",
    ) -> list[Video]:
        """Probe, check, index and register videos in a group (all three steps below)."""
        plan = self.prepare_add_videos(group_id, paths, camera_ids=camera_ids, on_match=on_match)
        self.index_add_plan(plan)
        return self.commit_add_plan(plan)

    def prepare_add_videos(
        self,
        group_id: str,
        paths: Sequence[str | Path],
        *,
        camera_ids: Sequence[str | None] | None = None,
        on_match: OnMatch = "ask",
    ) -> AddPlan:
        """Step 1 (fast): probe, match against ignored videos, sync check on container metadata.

        A folder is added as an image set (02 §Image sets): all its images, in natural order.
        Raises :class:`ReAddDecisionNeeded` or :class:`SyncCheckError`; changes nothing.
        """
        gf = self.groups[group_id]
        paths = [Path(p) for p in paths]
        if camera_ids is not None and len(camera_ids) != len(paths):
            raise ValueError("camera_ids must match paths")
        if gf.group.kind == "synchronized" and any(p.is_dir() for p in paths):
            raise ValueError("image folders can't be in a synchronized group: their images are "
                             "not moments in time")  # fmt: skip
        probes = [probe_video(p) for p in paths]

        ignored = {v.fingerprint: v for v in gf.videos.values() if not v.is_active}
        matches = {
            str(p): ignored[pr.fingerprint].video_id
            for p, pr in zip(paths, probes, strict=True)
            if pr.fingerprint in ignored
        }
        if matches and on_match == "ask":
            raise ReAddDecisionNeeded(matches)

        existing_cams = {v.camera_id for v in gf.active_videos()}
        plan = AddPlan(group_id=group_id, on_match=on_match, matches=matches)
        for i, (path, probe) in enumerate(zip(paths, probes, strict=True)):
            old_id = matches.get(str(path))
            if old_id and on_match == "restore":
                plan.restored.append(
                    gf.videos[old_id].model_copy(update={"removed_at": None, "path": probe.path})
                )
                continue
            cam = camera_ids[i] if camera_ids else None
            if cam is None and gf.group.kind == "synchronized":
                n = len(existing_cams) + len(plan.new)
                while f"cam_{n}" in existing_cams:
                    n += 1
                cam = f"cam_{n}"
            plan.new.append(self._video_from_probe(group_id, probe, cam))
        # Container metadata for new videos; restored videos keep their indexed counts.
        self._check_group(gf, gf.active_videos() + plan.videos)
        return plan

    def plan_image_set(self, plan: AddPlan, folder: str | Path, files: list[str]) -> Video:
        """Add to ``plan`` an image set of some images of ``folder`` (in this order), e.g. the
        labeled images of a DeepLabCut folder that match no video."""
        gf = self.groups[plan.group_id]
        if gf.group.kind == "synchronized":
            raise ValueError("image sets can't be in a synchronized group")
        if not files:
            raise ValueError("an image set needs at least one image")
        folder = Path(folder)
        probe = probe_video(folder).model_copy(
            update={
                "fingerprint": image_set_fingerprint(folder, files),
                "container_frame_count": len(files),
                **dict(zip(("width", "height"), image_size(folder / files[0]), strict=True)),
            }
        )
        video = self._video_from_probe(plan.group_id, probe, None)
        plan.new.append(video)
        plan.image_files[video.video_id] = list(files)
        return video

    def index_add_plan(
        self, plan: AddPlan, progress: Callable[[int, int], None] | None = None
    ) -> None:
        """Step 2 (slow, no project state touched): build frame indexes for the new videos."""
        for i, video in enumerate(plan.new):
            files = plan.image_files.get(video.video_id)
            if files is not None:
                report = index_image_set(video.path, self.index_path(video.video_id), files)
            else:
                report = index_video(video.path, self.index_path(video.video_id))
            video.frame_count = report.frame_count
            video.is_vfr = report.is_vfr
            video.index_status = "ready"
            video.index_warnings = report.warnings
            if progress:
                progress(i + 1, len(plan.new))

    def commit_add_plan(self, plan: AddPlan) -> list[Video]:
        """Step 3: sync check on real frame counts, then register. A refusal removes the new index files."""
        gf = self.groups[plan.group_id]
        try:
            if any(v.index_status != "ready" for v in plan.new):
                raise ValueError("index the videos before committing")
            self._check_group(gf, gf.active_videos() + plan.videos)
        except (SyncCheckError, ValueError):
            plan.discard(self)
            raise
        if plan.on_match == "fresh":
            for old_id in plan.matches.values():
                if old_id in gf.videos:
                    self._delete_video_data(plan.group_id, old_id)
        for video in plan.videos:
            gf.videos[video.video_id] = video
            if video.video_id not in gf.group.video_ids:
                gf.group.video_ids.append(video.video_id)
        self.save_group(plan.group_id)
        if (cal := self.calibrations.get(plan.group_id)) is not None:
            assignment = auto_assign(cal, gf.active_videos(), keep=cal.assignment)
            if assignment != cal.assignment:
                cal.assignment = assignment
                self.save_calibration(plan.group_id)
        return plan.videos

    def apply_verification(self, video_id: str, report: IndexReport) -> None:
        """Record the result of the background verification pass for a video.

        If the index had to be rebuilt and the video already has labels, the labels may now
        point at different frames: the video's index status becomes ``error`` (which blocks
        labeling the group) until the user resolves it.
        """
        video = self.video(video_id)
        assert self.store is not None
        warnings = list(report.warnings)
        status = "ready"
        if report.rebuilt:
            labeled = any(
                v == video_id for v, _ in self.store.frames_with_rows(video.group_id, "labels")
            )
            if labeled:
                status = "error"
                warnings.insert(
                    0, "frame index changed after labeling; check labels before continuing"
                )
        video.frame_count = report.frame_count
        video.is_vfr = report.is_vfr
        video.index_status = status
        video.index_warnings = warnings
        self.save_group(video.group_id)

    def remove_video(self, group_id: str, video_id: str, data: RemoveData = "ignore") -> None:
        gf = self.groups[group_id]
        if video_id not in gf.videos:
            raise KeyError(video_id)
        if data == "ignore":
            gf.videos[video_id].removed_at = utc_now()
            self.save_group(group_id)
        else:
            self._delete_video_data(group_id, video_id)
        cal = self.calibrations.get(group_id)
        if cal is not None and video_id in cal.assignment:
            cal.assignment = {k: a for k, a in cal.assignment.items() if k != video_id}
            self.save_calibration(group_id)

    def _delete_video_data(self, group_id: str, video_id: str) -> None:
        """Remove the video's rows from every table (one non-undoable action) and its entry."""
        assert self.store is not None
        changes = []
        for name, spec in TABLES.items():
            for key in list(self.store.rows(group_id, name)):
                if key[0] == video_id:
                    changes.append(Change(name, spec.key_dict(key), None))
        if changes:
            self.store.apply(group_id, "remove_video_data", changes)
            self.store.flush(group_id)
        gf = self.groups[group_id]
        gf.group.video_ids.remove(video_id)
        del gf.videos[video_id]
        self.index_path(video_id).unlink(missing_ok=True)
        # TODO(08): delete the video's prediction sets.
        self.save_group(group_id)

    def missing_videos(self, group_id: str | None = None) -> list[Video]:
        """Active videos (of a group, or all) whose file or image folder isn't at its path."""
        groups = [self.groups[group_id]] if group_id else self.active_groups()
        return [v for gf in groups for v in gf.active_videos() if not Path(v.path).exists()]

    def relink_video(self, video_id: str, path: str | Path, fingerprint: str) -> Video:
        """Point a video at its new place, checked to hold the same frames (video/relink.py).
        Its frame index, labels and predictions stay as they are."""
        video = self.video(video_id)
        video.path = str(Path(path).expanduser().resolve())
        video.fingerprint = fingerprint
        self.save_group(video.group_id)
        return video

    def add_video_root_hint(self, root: str | Path) -> None:
        root = str(Path(root).expanduser().resolve())
        if root not in self.file.video_root_hints:
            self.file.video_root_hints.append(root)
            self.save_project()

    def video(self, video_id: str) -> Video:
        for gf in self.groups.values():
            if video_id in gf.videos:
                return gf.videos[video_id]
        raise KeyError(video_id)
