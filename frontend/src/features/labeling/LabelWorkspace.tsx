/** Label workspace (04): scrub a group's views frame-exactly, and place, move, clear and
 * mark keypoints on them. Views are WebGL images with an SVG overlay, zoom/pan and display
 * adjustments; every edit saves at once and can be undone per group. */
import {useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState} from 'react';
import {useTranslation} from 'react-i18next';
import {ButtonSm, PipelineDialog, ResizableHandle, ResizablePanel, ResizablePanelGroup, type ResizablePanelHandle} from '@freemocap/ui';
import {createPortal} from 'react-dom';
import {Navigate, useNavigate, useParams, useSearchParams} from 'react-router-dom';
import {shallowEqual} from 'react-redux';
import {
  api,
  useGetGroupQuery,
  useGetQueueQuery,
  useGetProjectQuery,
  useGetUserSettingsQuery,
  useGetUserStateQuery,
  useListFramesQuery,
  useListGroupsQuery,
  apiErrorMessage,
  useAcceptProjectionsMutation,
  type Observation,
  type Video,
} from '../../api/api';
import {useAppDispatch, useAppSelector} from '../../app/store';
import {useLiveTopics} from '../../app/LiveContext';
import {PREDICTION_PREFIX, PredictionLayer} from '../inference/PredictionLayer';
import {BackgroundControl} from '../inference/BackgroundPrediction';
import {ConfidenceStrip} from '../inference/ConfidenceStrip';
import {ExportPredictionsButton} from '../inference/ExportPredictions';
import {SuggestButton} from '../inference/Suggestions';
import {PredictionsBar, RunPicker} from '../inference/PredictionsBar';
import {useLivePredictions} from '../inference/predictions';
import {useShortcuts} from '../keys/useShortcuts';
import {ShortcutHelp} from '../keys/ShortcutHelp';
import {KeypointRail} from './KeypointRail';
import {laneStatuses, nextNeedingLabels, queuedPositions} from './progress';
import {ProgressRail} from './ProgressRail';
import {StatusLane} from './StatusLane';
import {keypointColor, labelableKeypoints, stepKeypoint} from './keypoints';
import {useMomentLabels, type UndoConfirmation, type WantedMoments} from './labels';
import {LAYOUT_MODES, layoutViews, type LayoutMode} from './layout';
import {loadGroupPrefs, saveGroupPrefs} from './prefs';
import {ObservationLayer, type MarkerStyle} from './overlay/ObservationLayer';
import {EpipolarLayer, type EpipolarSource} from '../geometry/EpipolarLayer';
import {useGroupGeometry, viewColor} from '../geometry/useGroupGeometry';
import {momentGeometry} from '../geometry/moment';
import {ProjectionLayer} from '../geometry/ProjectionLayer';
import type {Vec2} from '../geometry/camera-geometry';
import {labelingActions} from './state';
import {FrameView, viewLabel, type ViewCommands, type ViewEditing} from './views/FrameView';
import type {Point} from './views/coords';
import {prefetchFrames} from './views/frameCache';
import {useGroupFrames, type ViewRequest} from './views/useGroupFrames';
import {useRememberPosition} from './position';
import {clampFrame, timelineFor} from './timeline';

export function LabelWorkspace() {
  const {groupId} = useParams();
  return groupId ? <GroupViewer groupId={groupId} /> : <ResumeOrChoose />;
}

/** `/label` with no group: go back to the remembered group and frame if it still exists,
 * otherwise let the user pick a group here. */
function ResumeOrChoose() {
  const {t} = useTranslation();
  const navigate = useNavigate();
  const project = useGetProjectQuery();
  const userState = useGetUserStateQuery();
  const groups = useListGroupsQuery({});
  if (!project.data || !userState.data || !groups.data) return null;

  const position = userState.data.projects?.[project.data.project_id];
  const remembered = groups.data.find((g) => g.group.group_id === position?.last_group_id && g.videos.length > 0);
  if (remembered) {
    const frame = position?.last_frame_index;
    return <Navigate to={`/label/${remembered.group.group_id}${frame != null ? `?frame=${frame}` : ''}`} replace />;
  }
  const usable = groups.data.filter((g) => g.videos.length > 0);
  return (
    <section className="sc-page">
      <h2 className="sc-title">{t('label.chooseTitle')}</h2>
      {usable.length === 0 ? (
        <p className="sc-muted">{t('label.noGroups')}</p>
      ) : (
        <ul className="sc-group-list">
          {usable.map((g) => (
            <li key={g.group.group_id} className="sc-card sc-group-head">
              <strong className="text-white">{g.group.name}</strong>
              <span className="sc-muted">{t('groups.videos', {count: g.videos.length})}</span>
              <span className="sc-spacer" />
              <ButtonSm text={t('groups.open')} onClick={() => navigate(`/label/${g.group.group_id}`)} />
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

function GroupViewer({groupId}: {groupId: string}) {
  const {t} = useTranslation();
  useLiveTopics([`group:${groupId}`, `labels:${groupId}`]);
  const navigate = useNavigate();
  const dispatch = useAppDispatch();
  const group = useGetGroupQuery({groupId});
  const [params, setParams] = useSearchParams();
  const timeline = useMemo(() => (group.data ? timelineFor(group.data) : null), [group.data]);
  const videos = useMemo(() => group.data?.videos ?? [], [group.data]);
  const kind = group.data?.group.kind;
  const viewNameOf = useCallback(
    (videoId: string) => {
      const v = videos.find((x) => x.video_id === videoId);
      return v ? viewLabel(v) : videoId;
    },
    [videos],
  );
  // Unsynchronized: each video has its own frame; the slider is the active video's (04 §Layout).
  const independent = kind === 'unsynchronized' && videos.length > 1;

  // This group's remembered layout, toggles and adjustments (prefs.ts), loaded before first paint.
  const labeling = useAppSelector((s) => s.labeling);
  const hydrated = labeling.groupId === groupId;
  useLayoutEffect(() => {
    if (!kind || hydrated) return;
    dispatch(labelingActions.openGroup({groupId, prefs: loadGroupPrefs(groupId), defaultLayout: kind === 'unsynchronized' ? 'single' : 'grid'}));
  }, [dispatch, groupId, kind, hydrated]);

  // A synchronized group's link may name the view to make active (?video=, e.g. from the
  // reprojection check): applied once, after this group's prefs are loaded, then dropped.
  const linkedVideo = independent ? null : params.get('video');
  useLayoutEffect(() => {
    if (!hydrated || !linkedVideo) return;
    dispatch(labelingActions.setActiveVideo(linkedVideo));
    setParams((p) => {
      p.delete('video');
      return p;
    }, {replace: true});
  }, [dispatch, hydrated, linkedVideo, setParams]);

  const ids = videos.map((v) => v.video_id!);
  const chosen = independent ? (params.get('video') ?? labeling.activeVideoId) : labeling.activeVideoId;
  const active = chosen && ids.includes(chosen) ? chosen : (ids[0] ?? null);
  const activeVideo = videos.find((v) => v.video_id === active);
  /** The slider's range: the shared range, or the active video's frames when independent. */
  const range = independent ? {start: 0, stop: activeVideo?.frame_count ?? 0} : timeline;

  // No ?frame=: resume at the remembered frame (this video's, or the group's if it was the last one).
  const project = useGetProjectQuery();
  const userState = useGetUserStateQuery();
  const position = project.data ? userState.data?.projects?.[project.data.project_id] : undefined;
  const resumeFrame = position?.last_group_id === groupId ? position.last_frame_index : null;
  const remembered = independent && active ? labeling.frames[active] : undefined;
  const requested = Number(params.get('frame') ?? remembered ?? resumeFrame ?? 0);
  const frame = range ? clampFrame(range, Number.isFinite(requested) ? requested : 0) : 0;
  useRememberPosition(groupId, range && hydrated ? frame : null);

  // The frame last asked for (until the URL shows it), so quick steps add up.
  const pendingFrame = useRef<{video: string | null; frame: number} | null>(null);
  if (pendingFrame.current && pendingFrame.current.frame === frame && pendingFrame.current.video === active) pendingFrame.current = null;
  const base = () => (pendingFrame.current?.video === active ? pendingFrame.current.frame : frame);
  const go = (next: number) => {
    if (!range) return;
    const to = clampFrame(range, next);
    pendingFrame.current = {video: active, frame: to};
    setParams((p) => {
      p.set('frame', String(to));
      if (independent && active) p.set('video', active);
      return p;
    }, {replace: true});
  };

  /** Make `videoId` the active view. When independent that also moves the slider to its frame. */
  const activate = (videoId: string) => {
    if (videoId === active) return;
    dispatch(labelingActions.setActiveVideo(videoId));
    if (independent) {
      setParams((p) => {
        p.set('video', videoId);
        p.set('frame', String(labeling.frames[videoId] ?? 0));
        return p;
      }, {replace: true});
    }
  };
  /** Show `videoId`'s frame `frameIndex` and make that view active (labeled-frame list). */
  const jumpTo = (videoId: string, frameIndex: number) => {
    if (!timeline) return;
    const position = timeline.sharedOf(videoId, frameIndex);
    if (position === null) return;
    dispatch(labelingActions.setActiveVideo(videoId));
    pendingFrame.current = {video: videoId, frame: position};
    setParams((p) => {
      p.set('frame', String(position));
      if (independent) p.set('video', videoId);
      return p;
    }, {replace: true});
  };
  // Independent: remember where the active video is, for when the user comes back to it.
  useEffect(() => {
    if (independent && hydrated && active && labeling.frames[active] !== frame) {
      dispatch(labelingActions.setVideoFrame({videoId: active, frame}));
    }
  }, [dispatch, independent, hydrated, active, frame, labeling.frames]);

  // Where each view is. Hidden views (Single, or no room yet) load nothing.
  const layout: LayoutMode = videos.length > 1 ? labeling.layout : 'single';
  const [areaRef, area] = useElementSize();
  const rects = useMemo(
    () =>
      layoutViews(layout, {
        width: area.width,
        height: area.height,
        aspects: videos.map((v) => v.width / v.height),
        active: Math.max(0, videos.findIndex((v) => v.video_id === active)),
        captionHeight: CAPTION_HEIGHT,
        gap: GAP,
      }),
    [layout, area.width, area.height, videos, active],
  );
  const visible = useMemo(() => new Set(videos.filter((_, i) => rects[i]).map((v) => v.video_id!)), [videos, rects]);
  /** Slider position each view is at: the shared one, or (independent) its own frame. */
  const positionOf = useCallback(
    (videoId: string) => (!independent || videoId === active ? frame : (labeling.frames[videoId] ?? 0)),
    [independent, active, frame, labeling.frames],
  );
  const frameOf = (videoId: string) => timeline?.frameOf(videoId, positionOf(videoId)) ?? null;

  const versions = useIndexVersions(ids);
  const requests: ViewRequest[] = useMemo(
    () =>
      timeline && hydrated
        ? videos.map((v) => ({
            videoId: v.video_id!,
            frame: visible.has(v.video_id!) ? timeline.frameOf(v.video_id!, positionOf(v.video_id!)) : null,
            version: versions[v.video_id!],
          }))
        : [],
    [videos, timeline, hydrated, visible, positionOf, versions],
  );
  const loaded = useGroupFrames(requests);

  // Once this moment is shown, warm the cache for the next steps (and one back); hidden views
  // of a synchronized group get this frame too, so switching to one is quick.
  useEffect(() => {
    if (!loaded.confirmed || !timeline) return;
    for (const v of videos) {
      const version = versions[v.video_id!];
      const shown = visible.has(v.video_id!);
      if (!version || (!shown && independent)) continue;
      const at = positionOf(v.video_id!);
      const next = (shown ? [1, 2, 3, -1, 10] : [0, 1]).map((d) => timeline.frameOf(v.video_id!, at + d)).filter((f): f is number => f !== null);
      prefetchFrames(v.video_id!, next, version);
    }
  }, [loaded.confirmed, timeline, videos, versions, visible, independent, positionOf]);

  const adjustments = labeling.adjustments;
  const commands = useRef(new Map<string, ViewCommands>());
  const registerFor = useMemo(() => {
    const cache = new Map<string, (c: ViewCommands | null) => void>();
    return (id: string) => {
      let fn = cache.get(id);
      if (!fn) {
        fn = (c) => (c ? commands.current.set(id, c) : commands.current.delete(id));
        cache.set(id, fn);
      }
      return fn;
    };
  }, []);

  // Labels: one active keypoint shared by all views (04, decided).
  const keypoints = useMemo(() => labelableKeypoints(project.data?.skeleton), [project.data?.skeleton]);
  const styleList: MarkerStyle[] = useMemo(
    () => keypoints.map((k, i) => ({keypoint: k, number: i + 1, color: keypointColor(k, i)})),
    [keypoints],
  );
  const styles = useMemo(() => new Map(styleList.map((s) => [s.keypoint.keypoint_id, s])), [styleList]);
  const activeKeypoint = keypoints.some((k) => k.keypoint_id === labeling.activeKeypointId)
    ? labeling.activeKeypointId
    : (keypoints[0]?.keypoint_id ?? null);
  // Synchronized: one moment holds every view. Independent: each shown view's own frame.
  const wanted: WantedMoments = useMemo(
    () =>
      timeline && hydrated
        ? Object.fromEntries(videos.filter((v) => !independent || visible.has(v.video_id!)).map((v) => [v.video_id!, positionOf(v.video_id!)]))
        : {},
    [timeline, hydrated, videos, independent, visible, positionOf],
  );
  const labels = useMomentLabels(groupId, wanted);
  const settings = useGetUserSettingsQuery();

  // Model predictions for the frames on screen (08), when a trained run is chosen.
  const predictionWanted = useMemo(
    () =>
      timeline && hydrated
        ? Object.fromEntries(videos.filter((v) => visible.has(v.video_id!)).map((v) => [v.video_id!, timeline.frameOf(v.video_id!, positionOf(v.video_id!))]))
        : {},
    [timeline, hydrated, videos, visible, positionOf],
  );
  const frameCounts = useMemo(() => Object.fromEntries(videos.map((v) => [v.video_id!, v.frame_count])), [videos]);
  const predictions = useLivePredictions(project.data?.project_id, predictionWanted, frameCounts);
  const [acceptNote, setAcceptNote] = useState<string | null>(null);
  const [projectionNote, setProjectionNote] = useState<string | null>(null);
  useEffect(() => {
    if (!projectionNote) return;
    const timer = setTimeout(() => setProjectionNote(null), 4000);
    return () => clearTimeout(timer);
  }, [projectionNote]);
  const [acceptProjectionsMutation] = useAcceptProjectionsMutation();
  const stripPositionOf = useCallback(
    (frameIndex: number) => (timeline && active ? timeline.sharedOf(active, frameIndex) : null),
    [timeline, active],
  );
  const authorMissing = !!project.data?.settings.require_author && !settings.data?.author;

  // Calibrated views (05): epipolar guides for the active keypoint.
  const groupGeometry = useGroupGeometry(groupId, kind === 'synchronized');
  /** This view's labels for the frame it is at (no image needed, so this works for views hidden
   * by the layout too: they count for status and geometry). */
  const momentLabels = (videoId: string) => {
    const view = labels.views[videoId];
    return view && view.frameIndex === frameOf(videoId) ? view : null;
  };
  /** Curves to draw in `videoId`: the active keypoint as placed in every other calibrated view. */
  const epipolarSources = (videoId: string): EpipolarSource[] => {
    if (!groupGeometry || !labeling.showEpipolar || !activeKeypoint || !groupGeometry.cameras.has(videoId)) return [];
    return videos.flatMap((v, index) => {
      const id = v.video_id!;
      const camera = groupGeometry.cameras.get(id);
      const o = id === videoId || !camera ? undefined : momentLabels(id)?.observations.find((x) => x.keypoint_id === activeKeypoint);
      if (!camera || !o || o.x == null || o.y == null || o.visibility === 'absent') return [];
      return [{videoId: id, camera, pixel: [o.x, o.y] as const, color: viewColor(index), label: viewLabel(v)}];
    });
  };
  // Triangulation at this moment: projections into unlabeled views, errors of labeled ones.
  const threshold = project.data?.settings.reprojection_threshold_px ?? 5;
  const geometryViews = groupGeometry
    ? videos.flatMap((v) => {
        const id = v.video_id!;
        const camera = groupGeometry.cameras.get(id);
        const view = momentLabels(id);
        return camera && view ? [{videoId: id, camera, observations: view.observations}] : [];
      })
    : [];
  const geometryKey = JSON.stringify(geometryViews.map((g) => [g.videoId, g.observations]));
  const moment = useMemo(
    () => momentGeometry(geometryViews, keypoints.map((k) => k.keypoint_id), threshold),
    // geometryKey stands for geometryViews' contents.
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [geometryKey, keypoints, threshold, groupGeometry],
  );
  const projectionsIn = (videoId: string): Map<string, Vec2> => {
    const out = new Map<string, Vec2>();
    for (const [kp, m] of moment) {
      const p = m.views.get(videoId)?.projection;
      if (p) out.set(kp, p);
    }
    return out;
  };
  /** Accept the shown projections of these views (05): one undo step, server-computed. */
  const acceptProjections = (videoIds: string[]) => {
    if (!groupGeometry || independent) return;
    const wanted = videoIds.filter((id) => projectionsIn(id).size > 0);
    if (!wanted.length) {
      setProjectionNote(t('projections.nothingShown'));
      return;
    }
    void acceptProjectionsMutation({groupId, acceptProjectionsRequest: {frame, video_ids: wanted}})
      .unwrap()
      .then((r) => setProjectionNote(t('projections.accepted', {count: r.accepted})))
      .catch((e: unknown) => setProjectionNote(apiErrorMessage(e) ?? t('projections.failed')));
  };

  /** This view's labels, only if they belong to the image on screen (frame identity, README §4). */
  const shownLabels = (videoId: string) => {
    const view = labels.views[videoId];
    const image = loaded.frames[videoId];
    return view && image && image.frameIndex === view.frameIndex && image.frameIndex === frameOf(videoId) ? view : null;
  };
  const observationOf = (videoId: string, keypointId: string | null): Observation | undefined =>
    shownLabels(videoId)?.observations.find((o) => o.keypoint_id === keypointId);
  /** This view's predictions, only for the image on screen (frame identity, README §4). */
  const shownPredictions = (videoId: string) => {
    const image = loaded.frames[videoId];
    return image && image.frameIndex === frameOf(videoId) ? predictions.pointsFor(videoId, image.frameIndex) : null;
  };
  /** Accept the shown predictions of these views (08 §Accept): one undo step; labels win. */
  const acceptPredictions = (videoIds: string[], moved?: {keypointId: string; point: Point}) => {
    const items = videoIds.flatMap((videoId) => {
      const view = shownLabels(videoId);
      if (!view || !shownPredictions(videoId)) return [];
      return [moved
        ? {video_id: videoId, frame_index: view.frameIndex, keypoint_ids: [moved.keypointId], x: moved.point.x, y: moved.point.y}
        : {video_id: videoId, frame_index: view.frameIndex}];
    });
    if (!items.length) {
      setAcceptNote(t('predictions.nothingShown'));
      return;
    }
    void predictions.accept(groupId, items).then((r) => {
      if (!r) return;
      const parts = [t('predictions.accepted', {count: r.accepted ?? 0})];
      if (r.skipped_existing) parts.push(t('predictions.keptLabels', {count: r.skipped_existing}));
      if (r.below_threshold) parts.push(t('predictions.belowThreshold', {count: r.below_threshold}));
      if (r.outside_image) parts.push(t('predictions.outside', {count: r.outside_image}));
      setAcceptNote(parts.join(' · '));
    });
  };
  const selectKeypoint = (id: string | null) => dispatch(labelingActions.setActiveKeypoint(id));
  const advance = () => labeling.autoAdvance && selectKeypoint(stepKeypoint(keypoints, activeKeypoint, 1));

  const place = (videoId: string, point: Point) => {
    const view = shownLabels(videoId);
    if (!view || !activeKeypoint) return;
    const visibility = observationOf(videoId, activeKeypoint)?.visibility === 'occluded' ? 'occluded' : 'visible';
    void labels.put({video_id: videoId, frame_index: view.frameIndex, keypoint_id: activeKeypoint, x: point.x, y: point.y, visibility});
    advance();
  };
  const move = (videoId: string, keypointId: string, point: Point) => {
    const view = shownLabels(videoId);
    if (!view) return;
    const visibility = observationOf(videoId, keypointId)?.visibility === 'occluded' ? 'occluded' : 'visible';
    void labels.put({video_id: videoId, frame_index: view.frameIndex, keypoint_id: keypointId, x: point.x, y: point.y, visibility});
    selectKeypoint(keypointId); // dragging a marker makes it active (04)
  };
  const clearActive = (videoId: string) => {
    const view = shownLabels(videoId);
    if (view && activeKeypoint && observationOf(videoId, activeKeypoint)) void labels.clear(videoId, view.frameIndex, activeKeypoint);
  };
  const markAbsent = (videoId: string) => {
    const view = shownLabels(videoId);
    if (!view || !activeKeypoint) return;
    void labels.put({video_id: videoId, frame_index: view.frameIndex, keypoint_id: activeKeypoint, x: null, y: null, visibility: 'absent'});
    advance();
  };
  const toggleOccluded = (videoId: string) => {
    const o = observationOf(videoId, activeKeypoint);
    if (!o || o.visibility === 'absent') return;
    void labels.put({...o, visibility: o.visibility === 'occluded' ? 'visible' : 'occluded'});
  };
  const editingFor = (videoId: string): ViewEditing => {
    const view = shownLabels(videoId);
    return {
      enabled: !!view && !!activeKeypoint && !authorMissing,
      markers: labeling.showLabels
        ? [
            ...(view?.observations ?? []).flatMap((o) => (o.x !== null && o.y !== null ? [{keypointId: o.keypoint_id, x: o.x, y: o.y}] : [])),
            // Predictions of keypoints without a label here can be dragged to accept them.
            ...(shownPredictions(videoId) ?? [])
              .filter((p) => !view?.observations.some((o) => o.keypoint_id === p.keypoint_id))
              .map((p) => ({keypointId: PREDICTION_PREFIX + p.keypoint_id, x: p.x, y: p.y})),
          ]
        : [],
      onPlace: (p) => place(videoId, p),
      onMove: (k, p) =>
        k.startsWith(PREDICTION_PREFIX)
          ? acceptPredictions([videoId], {keypointId: k.slice(PREDICTION_PREFIX.length), point: p})
          : move(videoId, k, p),
      onClear: () => clearActive(videoId),
    };
  };
  // Progress (04 §Labeling progress). The views that count: all of a synchronized group, the
  // active one when independent.
  const labeledFrames = useListFramesQuery({groupId});
  const frameRows = useMemo(() => labeledFrames.data ?? [], [labeledFrames.data]);
  const queue = useGetQueueQuery({groupId});
  const queueRows = useMemo(() => queue.data ?? [], [queue.data]);
  const countedKey = independent ? (active ?? '') : ids.join('|');
  const counted = useMemo(() => (countedKey ? countedKey.split('|') : []), [countedKey]);
  const lane = useMemo(() => (timeline ? laneStatuses(timeline, counted, frameRows) : new Map()), [timeline, counted, frameRows]);
  const queuedLane = useMemo(() => (timeline ? queuedPositions(timeline, counted, queueRows) : new Set<number>()), [timeline, counted, queueRows]);
  // Labeled positions (any status), for f/g.
  const labeledPositions = useMemo(() => [...lane.keys()].sort((x, y) => x - y), [lane]);
  // Queued positions (sampled or suggested), for Shift+F / Shift+G.
  const queuedOrder = useMemo(() => [...queuedLane].sort((x, y) => x - y), [queuedLane]);
  const nextNeeded = () =>
    timeline && range
      ? nextNeedingLabels({timeline, start: range.start, stop: range.stop, current: base(), videoIds: counted, frames: frameRows, queue: queueRows})
      : null;

  /** `b` flags, `Shift+X` skips the moment's views (independent: the active view), as one undo
   * step; if any already has that status, it is taken off instead (back to what the
   * frame's points say: complete, in progress, or unlabeled; 01 §LabeledFrame). */
  const toggleStatus = (target: 'flagged' | 'skipped') => {
    const shown = videos.flatMap((v) => {
      const view = (!independent || v.video_id === active) && momentLabels(v.video_id!);
      return view ? [{videoId: v.video_id!, view}] : [];
    });
    const on = shown.some(({view}) => view.status?.status === target);
    void labels.setStatuses(
      shown.flatMap(({videoId, view}): {videoId: string; frameIndex: number; status: 'flagged' | 'skipped' | 'auto'}[] => {
        const has = view.status?.status === target;
        if (on) return has ? [{videoId, frameIndex: view.frameIndex, status: 'auto'}] : [];
        return has ? [] : [{videoId, frameIndex: view.frameIndex, status: target}];
      }),
    );
  };

  const stepView = (delta: number) => {
    if (videos.length === 0) return;
    const i = Math.max(0, videos.findIndex((v) => v.video_id === active));
    activate(videos[(i + delta + videos.length) % videos.length]!.video_id!);
  };
  const [helpOpen, setHelpOpen] = useState(false);
  const leftRail = useRef<ResizablePanelHandle>(null);
  const [leftOpen, setLeftOpen] = useState(true);
  // A remembered collapsed rail is restored without onCollapse: read it once the panes exist.
  const panesMounted = hydrated && !!timeline;
  useEffect(() => {
    if (panesMounted && leftRail.current) setLeftOpen(!leftRail.current.isCollapsed());
  }, [panesMounted, groupId]);
  // Looked up when a key is pressed: a view re-registers its commands when it resizes,
  // without this component rendering again.
  const view = () => (active ? commands.current.get(active) : undefined);
  // Holding a frame key steps only as fast as frames arrive (04 §Hold-to-repeat). Steps build
  // on the last frame asked for, so presses quicker than a render all count.
  const stepFrames = (delta: number) => ({repeat}: {repeat: boolean}) => {
    if (repeat && !loaded.confirmed) return;
    go(base() + delta);
  };

  useShortcuts({
    'frame.prev': stepFrames(-1),
    'frame.next': stepFrames(1),
    'frame.back10': stepFrames(-10),
    'frame.forward10': stepFrames(10),
    'frame.prevLabeled': () => {
      const prev = labeledPositions.filter((i) => i < base()).pop();
      if (prev !== undefined) go(prev);
    },
    'frame.prevQueued': () => {
      const prev = queuedOrder.filter((i) => i < base()).pop();
      if (prev !== undefined) go(prev);
    },
    'frame.nextQueued': () => {
      const next = queuedOrder.find((i) => i > base());
      if (next !== undefined) go(next);
    },
    'frame.nextLabeled': () => {
      const next = labeledPositions.find((i) => i > base());
      if (next !== undefined) go(next);
    },
    'frame.first': () => range && go(range.start),
    'frame.last': () => range && go(range.stop - 1),
    'frame.flag': () => toggleStatus('flagged'),
    'frame.skip': () => toggleStatus('skipped'),
    'frame.nextNeeded': () => {
      const next = nextNeeded();
      if (next !== null) go(next);
    },
    'keypoint.prev': () => selectKeypoint(stepKeypoint(keypoints, activeKeypoint, -1)),
    'keypoint.next': () => selectKeypoint(stepKeypoint(keypoints, activeKeypoint, 1)),
    'point.clear': () => active && clearActive(active),
    'point.absent': () => active && markAbsent(active),
    'point.occluded': () => active && toggleOccluded(active),
    'toggle.autoAdvance': () => dispatch(labelingActions.toggleAutoAdvance()),
    'view.next': () => stepView(1),
    'view.prev': () => stepView(-1),
    'layout.cycle': () => videos.length > 1 && dispatch(labelingActions.cycleLayout()),
    'zoom.in': () => view()?.zoom(true),
    'zoom.out': () => view()?.zoom(false),
    'zoom.reset': () => view()?.reset(),
    'pan.up': () => view()?.pan(0, 0.1),
    'pan.down': () => view()?.pan(0, -0.1),
    'pan.left': () => view()?.pan(0.1, 0),
    'pan.right': () => view()?.pan(-0.1, 0),
    'display.brightnessDown': () => dispatch(labelingActions.brightness(false)),
    'display.brightnessUp': () => dispatch(labelingActions.brightness(true)),
    'display.contrastDown': () => dispatch(labelingActions.contrast(false)),
    'display.contrastUp': () => dispatch(labelingActions.contrast(true)),
    'display.reset': () => dispatch(labelingActions.resetAdjustments()),
    'toggle.names': () => dispatch(labelingActions.toggleNames()),
    'toggle.markers': () => dispatch(labelingActions.toggleLabels()),
    'toggle.epipolar': () => groupGeometry && dispatch(labelingActions.toggleEpipolar()),
    'edit.undo': () => void labels.undo(),
    'edit.redo': () => void labels.redo(),
    'predictions.accept': () => active && acceptPredictions([active]),
    'predictions.acceptAll': () => acceptPredictions(independent ? (active ? [active] : []) : ids),
    'projections.accept': () => active && acceptProjections([active]),
    'projections.acceptAll': () => acceptProjections(ids),
    'predictions.toggle': () => predictions.prefs.runId && predictions.setPrefs({show: !predictions.prefs.show}),
    'help.toggle': () => setHelpOpen((o) => !o),
    'app.escape': () => setHelpOpen(false),
  });

  // Save this group's view settings whenever they change.
  useEffect(() => {
    if (!hydrated) return;
    saveGroupPrefs(groupId, {
      layout: labeling.layout,
      showNames: labeling.showNames,
      showLabels: labeling.showLabels,
      showEpipolar: labeling.showEpipolar,
      adjustments: labeling.adjustments,
      activeVideoId: active,
      ...(independent ? {frames: labeling.frames} : {}),
    });
  }, [hydrated, groupId, labeling.layout, labeling.showNames, labeling.showLabels, labeling.showEpipolar, labeling.adjustments, labeling.frames, active, independent]);

  if (group.isError && !group.data) {
    return (
      <section className="sc-page">
        <p className="sc-notice sc-notice-warning">{t('label.groupGone')}</p>
        <ButtonSm text={t('label.chooseAnother')} onClick={() => navigate('/label')} />
      </section>
    );
  }
  if (!group.data || !timeline || !range || !hydrated) return null;
  const ready = videos.length > 0 && videos.every((v) => v.index_status === 'ready') && range.stop > range.start;
  const showTabs = videos.length > 1 && (layout === 'single' || independent);

  return (
    <section className="sc-label" data-layout={layout}>
      <div className="sc-frame-bar">
        <strong className="text-white">{group.data.group.name}</strong>
        <button type="button" className="sc-link" title={t('label.prev')} aria-label={t('label.prev')} onClick={() => go(frame - 1)}>◀</button>
        <label className="sc-frame-input">
          <span>{t('label.frame')}</span>
          <input
            type="number"
            className="tabular"
            value={frame}
            min={range.start}
            max={range.stop - 1}
            onChange={(e) => go(Number(e.target.value))}
          />
          <span className="sc-muted tabular">{t('label.of', {count: range.stop - range.start})}</span>
        </label>
        <button type="button" className="sc-link" title={t('label.next')} aria-label={t('label.next')} onClick={() => go(frame + 1)}>▶</button>
        <div className="sc-scrubber">
          <input
            className="sc-slider"
            type="range"
            aria-label={t('label.frame')}
            min={range.start}
            max={Math.max(range.start, range.stop - 1)}
            value={frame}
            onChange={(e) => go(Number(e.target.value))}
          />
          <StatusLane start={range.start} stop={range.stop} current={frame} statuses={lane} queued={queuedLane} onSeek={go} />
          {predictions.prefs.runId && predictions.prefs.show && active && (
            <ConfidenceStrip
              runId={predictions.prefs.runId}
              videoId={active}
              minConfidence={predictions.prefs.minConfidence}
              start={range.start}
              stop={range.stop}
              positionOf={stripPositionOf}
              onSeek={go}
            />
          )}
        </div>
        <button
          type="button"
          className="sc-link"
          aria-expanded={leftOpen}
          onClick={(e) => {
            if (leftRail.current?.isCollapsed()) leftRail.current.expand();
            else leftRail.current?.collapse();
            e.currentTarget.blur();
          }}
        >
          {t('progress.toggle')}
        </button>
        {videos.length > 1 && <LayoutSwitch layout={layout} onChange={(m) => dispatch(labelingActions.setLayout(m))} />}
        <RunPicker live={predictions} />
        <button type="button" className="sc-link" onClick={() => setHelpOpen((o) => !o)} aria-expanded={helpOpen}>
          {t('label.shortcuts')}
        </button>
        <SaveStatus saving={labels.saving} error={labels.error} onDismiss={labels.dismissError} />
      </div>
      {predictions.prefs.runId && (
        <PredictionsBar
          live={predictions}
          note={acceptNote}
          onAccept={() => active && acceptPredictions([active])}
          onAcceptAll={() => acceptPredictions(ids)}
          canAcceptAll={!independent && videos.length > 1}
          background={<BackgroundControl runId={predictions.prefs.runId} videos={videos} viewName={viewLabel} />}
          tools={
            <>
              <SuggestButton
                runId={predictions.prefs.runId}
                groupId={groupId}
                minConfidence={predictions.prefs.minConfidence}
                keypointName={(id) => styles.get(id)?.keypoint.name ?? id}
                viewName={viewNameOf}
                onJump={jumpTo}
              />
              <ExportPredictionsButton runId={predictions.prefs.runId} groupId={groupId} />
            </>
          }
        />
      )}
      {authorMissing && (
        <p className="sc-notice sc-notice-warning">{t('label.authorRequired')}</p>
      )}
      {!ready ? (
        <p className="sc-muted">{t('label.notReady')}</p>
      ) : (
        <ResizablePanelGroup direction="horizontal" autoSaveId={`skellyclicker.labeling.panes.${groupId}`} className="sc-label-body">
          <ResizablePanel
            id="progress"
            order={0}
            ref={leftRail}
            defaultSize={22}
            minSize={14}
            maxSize={45}
            collapsible
            collapsedSize={0}
            onCollapse={() => setLeftOpen(false)}
            onExpand={() => setLeftOpen(true)}
          >
            {leftOpen && <ProgressRail
              groupId={groupId}
              videos={videos}
              frames={frameRows}
              threshold={threshold}
            keypoints={keypoints}
              viewName={viewNameOf}
              isCurrent={(videoId, frameIndex) => frameOf(videoId) === frameIndex && (!independent || videoId === active)}
              canJump={(videoId, frameIndex) => timeline.sharedOf(videoId, frameIndex) !== null}
              onJump={jumpTo}
            />}
          </ResizablePanel>
          <ResizableHandle />
          <ResizablePanel id="views" order={1} minSize={30}>
            <div className="sc-views-column">
              {showTabs && (
                <ViewTabs
                  videos={videos}
                  active={active}
                  positions={independent ? Object.fromEntries(ids.map((id) => [id, frameOf(id)])) : null}
                  onSelect={activate}
                />
              )}
              {projectionNote && <p className="sc-projection-note" role="status">{projectionNote}</p>}
              {groupGeometry && groupGeometry.off.length > 0 && (
                <p className="sc-notice sc-notice-warning sc-geometry-off" role="status">
                  {t('label.geometryOff', {
                    views: groupGeometry.off
                      .map((o) => {
                        const v = videos.find((x) => x.video_id === o.video_id);
                        return `${v ? viewLabel(v) : o.video_id} (${t(`label.geometryState.${o.state}`)})`;
                      })
                      .join(', '),
                  })}
                </p>
              )}
              <div ref={areaRef} className="sc-views">
                {videos.map((v, i) => {
                  const rect = rects[i];
                  const id = v.video_id!;
                  const isActive = id === active;
                  const thumbnail = layout === 'focus' && !isActive;
                  return (
                    <div
                      key={id}
                      className={`sc-view-slot${thumbnail ? ' is-thumbnail' : ''}`}
                      hidden={!rect}
                      style={rect ? {left: rect.x, top: rect.y, width: rect.width, height: rect.height} : undefined}
                    >
                      <FrameView
                        video={v}
                        frame={loaded.frames[id] ?? null}
                        requestedFrame={frameOf(id)}
                        loading={!!loaded.loading[id]}
                        error={loaded.errors[id]}
                        active={isActive}
                        adjustments={adjustments}
                        onActivate={() => activate(id)}
                        activateOnHover={layout === 'grid' && !independent}
                        registerCommands={registerFor(id)}
                        editing={thumbnail ? undefined : editingFor(id)}
                        notes={<AbsentNotes observations={shownLabels(id)?.observations ?? []} styles={styles} />}
                        overlay={(geometry, transform, drag) =>
                          labeling.showLabels && (
                            <>
                            {!thumbnail && groupGeometry?.cameras.has(id) && (
                              <EpipolarLayer
                                target={groupGeometry.cameras.get(id)!}
                                sources={epipolarSources(id)}
                                near={groupGeometry.near}
                                far={groupGeometry.far}
                                geometry={geometry}
                                scale={transform.s}
                              />
                            )}
                            {shownPredictions(id) && (
                              <PredictionLayer
                                points={shownPredictions(id)!}
                                styles={styles}
                                geometry={geometry}
                                scale={transform.s}
                                minConfidence={predictions.prefs.minConfidence}
                                labeled={new Set((shownLabels(id)?.observations ?? []).map((o) => o.keypoint_id))}
                                showNames={labeling.showNames && !thumbnail}
                                override={drag}
                              />
                            )}
                            {groupGeometry?.cameras.has(id) && (
                              <ProjectionLayer
                                projections={projectionsIn(id)}
                                styles={styles}
                                geometry={geometry}
                                scale={transform.s}
                                showNames={labeling.showNames && !thumbnail}
                                activeKeypointId={isActive ? activeKeypoint : null}
                              />
                            )}
                            <ObservationLayer
                              observations={shownLabels(id)?.observations ?? []}
                              styles={styles}
                              geometry={geometry}
                              scale={transform.s}
                              activeKeypointId={isActive ? activeKeypoint : null}
                              showNames={labeling.showNames && !thumbnail}
                              override={drag}
                            />
                            </>
                          )
                        }
                      />
                    </div>
                  );
                })}
              </div>
            </div>
          </ResizablePanel>
          <ResizableHandle />
          <ResizablePanel id="rail" order={2} defaultSize={16} minSize={10} maxSize={35}>
            <KeypointRail
              styles={styleList}
              activeKeypointId={activeKeypoint}
              observations={active ? (shownLabels(active)?.observations ?? []) : []}
              geometry={active && groupGeometry?.cameras.has(active) ? {moment, videoId: active, threshold} : undefined}
              status={<FrameStatusChip status={active ? (shownLabels(active)?.status?.status ?? null) : null} />}
              viewName={activeVideo ? viewLabel(activeVideo) : ''}
              autoAdvance={labeling.autoAdvance}
              showNames={labeling.showNames}
              showLabels={labeling.showLabels}
              epipolar={groupGeometry && groupGeometry.cameras.size > 1 ? {on: labeling.showEpipolar, onToggle: () => dispatch(labelingActions.toggleEpipolar())} : undefined}
              onSelect={selectKeypoint}
              onToggleAutoAdvance={() => dispatch(labelingActions.toggleAutoAdvance())}
              onToggleNames={() => dispatch(labelingActions.toggleNames())}
              onToggleLabels={() => dispatch(labelingActions.toggleLabels())}
            />
          </ResizablePanel>
        </ResizablePanelGroup>
      )}
      {helpOpen && <ShortcutHelp onClose={() => setHelpOpen(false)} />}
      {labels.confirmUndo && <ConfirmUndo request={labels.confirmUndo} onCancel={labels.cancelUndo} />}
    </section>
  );
}

/** Grid / Focus / Single (04 §Layout). Buttons give focus back, so keys keep working. */
function LayoutSwitch({layout, onChange}: {layout: LayoutMode; onChange: (mode: LayoutMode) => void}) {
  const {t} = useTranslation();
  return (
    <div className="sc-segmented" role="radiogroup" aria-label={t('label.layout.label')}>
      {LAYOUT_MODES.map((mode) => (
        <button
          key={mode}
          type="button"
          role="radio"
          aria-checked={layout === mode}
          data-layout={mode}
          className={layout === mode ? 'is-selected' : ''}
          title={t(`label.layout.${mode}Help`)}
          onClick={(e) => {
            onChange(mode);
            e.currentTarget.blur();
          }}
        >
          {t(`label.layout.${mode}`)}
        </button>
      ))}
    </div>
  );
}

/** The view picker (Single layout, and unsynchronized groups, where the slider follows the
 * picked video). `positions`: each video's own frame, when they differ. */
function ViewTabs({videos, active, positions, onSelect}: {
  videos: Video[];
  active: string | null;
  positions: Record<string, number | null> | null;
  onSelect: (videoId: string) => void;
}) {
  const {t} = useTranslation();
  return (
    <div className="sc-view-tabs" role="tablist" aria-label={t('label.views')}>
      {videos.map((v) => (
        <button
          key={v.video_id}
          type="button"
          role="tab"
          aria-selected={v.video_id === active}
          data-video-id={v.video_id}
          onClick={(e) => {
            onSelect(v.video_id!);
            e.currentTarget.blur();
          }}
        >
          <span className="sc-mono">{viewLabel(v)}</span>
          {positions && <span className="sc-muted tabular">{positions[v.video_id!] ?? '–'}</span>}
        </button>
      ))}
    </div>
  );
}

/** Size of an element, kept current (a callback ref, so it works for elements that mount later). */
function useElementSize(): [(el: HTMLElement | null) => void, {width: number; height: number}] {
  const [size, setSize] = useState({width: 0, height: 0});
  const observer = useRef<ResizeObserver | null>(null);
  const ref = useCallback((el: HTMLElement | null) => {
    observer.current?.disconnect();
    observer.current = null;
    if (!el) return;
    observer.current = new ResizeObserver(([entry]) => {
      if (entry) setSize({width: entry.contentRect.width, height: entry.contentRect.height});
    });
    observer.current.observe(el);
  }, []);
  return [ref, size];
}

/** The active view's frame status (01 §LabeledFrame); complete is set automatically. */
function FrameStatusChip({status}: {status: string | null}) {
  const {t} = useTranslation();
  if (!status) return null;
  return (
    <span className={`sc-status-chip is-${status}`} data-status={status}>
      {t(`label.frameStatus.${status}`)}
    </span>
  );
}

/** "Saving…" / "Saved" / the last error, beside the timeline (04 §Autosave). */
function SaveStatus({saving, error, onDismiss}: {saving: boolean; error: string | null; onDismiss: () => void}) {
  const {t} = useTranslation();
  if (error) {
    return (
      <span className="sc-save-status is-error" role="alert" title={t('label.saveFailed', {message: error})}>
        <span className="sc-save-status-text">{t('label.saveFailed', {message: error})}</span>
        <button type="button" className="sc-link" onClick={onDismiss} aria-label={t('label.dismiss')}>×</button>
      </span>
    );
  }
  return <span className="sc-save-status sc-muted" aria-live="polite">{saving ? t('label.saving') : t('label.saved')}</span>;
}

/** ✕ badges for keypoints marked absent in a view (04 §Observation glyphs). */
function AbsentNotes({observations, styles}: {observations: readonly Observation[]; styles: ReadonlyMap<string, MarkerStyle>}) {
  const absent = observations.filter((o) => o.visibility === 'absent' && styles.has(o.keypoint_id));
  if (absent.length === 0) return null;
  return (
    <>
      {absent.map((o) => {
        const s = styles.get(o.keypoint_id)!;
        return (
          <span key={o.keypoint_id} className="sc-absent" data-keypoint={o.keypoint_id} style={{borderColor: s.color}}>
            ✕ {s.keypoint.name}
          </span>
        );
      })}
    </>
  );
}

function ConfirmUndo({request, onCancel}: {request: UndoConfirmation; onCancel: () => void}) {
  const {t} = useTranslation();
  const when = request.startedAt ? new Date(request.startedAt).toLocaleString() : '';
  return createPortal(
    <PipelineDialog title={t('label.undoEarlierTitle')} onClose={onCancel}>
      <p>{t('label.undoEarlier', {author: request.author ?? t('label.unknownAuthor'), when})}</p>
      <div className="sc-row">
        <span className="sc-spacer" />
        <button type="button" className="sc-link" onClick={onCancel}>{t('label.cancel')}</button>
        <ButtonSm text={t('label.undoAnyway')} buttonType="accent-outline" onClick={request.proceed} />
      </div>
    </PipelineDialog>,
    document.body,
  );
}

const CAPTION_HEIGHT = 18;
const GAP = 6;

/** Index versions (cache keys for frames, 02) of these videos, kept live: an index rebuilt
 * after verification changes its version. */
function useIndexVersions(videoIds: string[]): Record<string, string | undefined> {
  const dispatch = useAppDispatch();
  const key = videoIds.join('|');
  useEffect(() => {
    const subscriptions = videoIds.map((videoId) => dispatch(api.endpoints.getIndex.initiate({videoId})));
    return () => subscriptions.forEach((s) => s.unsubscribe());
    // `key` stands for videoIds.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [dispatch, key]);
  return useAppSelector(
    (state) => Object.fromEntries(videoIds.map((videoId) => [videoId, api.endpoints.getIndex.select({videoId})(state).data?.index_version])),
    shallowEqual,
  );
}
