/** Label workspace (04): scrub a group's views frame-exactly, and place, move, clear and
 * mark keypoints on them. Views are WebGL images with an SVG overlay, zoom/pan and display
 * adjustments; every edit saves at once and can be undone per group. */
import {useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState, type ReactNode} from 'react';
import {useTranslation} from 'react-i18next';
import {ButtonSm, PipelineDialog} from '@freemocap/ui';
import {createPortal} from 'react-dom';
import {Navigate, useNavigate, useParams, useSearchParams} from 'react-router-dom';
import {shallowEqual} from 'react-redux';
import {
  api,
  useGetGroupQuery,
  useGetProjectQuery,
  useGetUserSettingsQuery,
  useGetUserStateQuery,
  useListFramesQuery,
  useListGroupsQuery,
  type Observation,
  type Video,
} from '../../api/api';
import {useAppDispatch, useAppSelector} from '../../app/store';
import {useLiveTopics} from '../../app/LiveContext';
import {useShortcuts} from '../keys/useShortcuts';
import {ShortcutHelp} from '../keys/ShortcutHelp';
import {KeypointRail} from './KeypointRail';
import {keypointColor, labelableKeypoints, stepKeypoint} from './keypoints';
import {useMomentLabels, type UndoConfirmation} from './labels';
import {fitGrid} from './layout';
import {ObservationLayer, type MarkerStyle} from './overlay/ObservationLayer';
import {labelingActions} from './state';
import {FrameView, type ViewCommands, type ViewEditing} from './views/FrameView';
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
  const group = useGetGroupQuery({groupId});
  const [params, setParams] = useSearchParams();
  const timeline = useMemo(() => (group.data ? timelineFor(group.data) : null), [group.data]);
  // No ?frame=: resume at the remembered frame if this is the remembered group.
  const project = useGetProjectQuery();
  const userState = useGetUserStateQuery();
  const position = project.data ? userState.data?.projects?.[project.data.project_id] : undefined;
  const resumeFrame = position?.last_group_id === groupId ? position.last_frame_index : null;
  const requested = Number(params.get('frame') ?? resumeFrame ?? 0);
  const frame = timeline ? clampFrame(timeline, Number.isFinite(requested) ? requested : 0) : 0;
  useRememberPosition(groupId, timeline ? frame : null);

  const go = useCallback(
    (next: number) => {
      if (!timeline) return;
      setParams((p) => {
        p.set('frame', String(clampFrame(timeline, next)));
        return p;
      }, {replace: true});
    },
    [timeline, setParams],
  );

  const videos = useMemo(() => group.data?.videos ?? [], [group.data]);
  const versions = useIndexVersions(videos.map((v) => v.video_id!));
  const requests: ViewRequest[] = useMemo(
    () =>
      timeline
        ? videos.map((v) => ({videoId: v.video_id!, frame: timeline.frameOf(v.video_id!, frame), version: versions[v.video_id!]}))
        : [],
    [videos, timeline, frame, versions],
  );
  const loaded = useGroupFrames(requests);

  // Once this moment is shown, warm the cache for the next steps (and one back).
  useEffect(() => {
    if (!loaded.confirmed || !timeline) return;
    for (const v of videos) {
      const version = versions[v.video_id!];
      if (!version) continue;
      const next = [1, 2, 3, -1, 10].map((d) => timeline.frameOf(v.video_id!, frame + d)).filter((f): f is number => f !== null);
      prefetchFrames(v.video_id!, next, version);
    }
  }, [loaded.confirmed, timeline, videos, versions, frame]);

  // Keyboard: frames for the group; zoom/pan for the active view; adjustments for all views.
  const dispatch = useAppDispatch();
  const activeVideoId = useAppSelector((s) => s.labeling.activeVideoId);
  const adjustments = useAppSelector((s) => s.labeling.adjustments);
  const active = videos.find((v) => v.video_id === activeVideoId)?.video_id ?? videos[0]?.video_id ?? null;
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
  const labeling = useAppSelector((s) => s.labeling);
  const activeKeypoint = keypoints.some((k) => k.keypoint_id === labeling.activeKeypointId)
    ? labeling.activeKeypointId
    : (keypoints[0]?.keypoint_id ?? null);
  const labels = useMomentLabels(groupId, timeline ? frame : null);
  const settings = useGetUserSettingsQuery();
  const authorMissing = !!project.data?.settings.require_author && !settings.data?.author;

  /** This view's labels, only if they belong to the image on screen (frame identity, README §4). */
  const shownLabels = (videoId: string) => {
    const view = labels.views[videoId];
    const image = loaded.frames[videoId];
    return view && image && image.frameIndex === view.frameIndex && image.frameIndex === timeline?.frameOf(videoId, frame) ? view : null;
  };
  const observationOf = (videoId: string, keypointId: string | null): Observation | undefined =>
    shownLabels(videoId)?.observations.find((o) => o.keypoint_id === keypointId);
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
        ? (view?.observations ?? []).flatMap((o) => (o.x !== null && o.y !== null ? [{keypointId: o.keypoint_id, x: o.x, y: o.y}] : []))
        : [],
      onPlace: (p) => place(videoId, p),
      onMove: (k, p) => move(videoId, k, p),
      onClear: () => clearActive(videoId),
    };
  };
  // Labeled frames (any status) as slider positions, for f/g.
  const labeledFrames = useListFramesQuery({groupId});
  const labeledPositions = useMemo(() => {
    if (!timeline || !labeledFrames.data) return [];
    const set = new Set<number>();
    for (const f of labeledFrames.data) {
      const i = timeline.sharedOf(f.video_id, f.frame_index);
      if (i !== null) set.add(i);
    }
    return [...set].sort((x, y) => x - y);
  }, [timeline, labeledFrames.data]);

  /** `b`: flag the moment's views, or unflag them if any is flagged. Unflagged frames go back
   * to complete if every keypoint is there, else in progress (01 §LabeledFrame). */
  const toggleFlag = () => {
    const shown = videos.flatMap((v) => {
      const view = shownLabels(v.video_id!);
      return view ? [{videoId: v.video_id!, view}] : [];
    });
    const flagged = shown.some(({view}) => view.status?.status === 'flagged');
    for (const {videoId, view} of shown) {
      if (flagged) {
        if (view.status?.status !== 'flagged') continue;
        const present = new Set(view.observations.map((o) => o.keypoint_id));
        const complete = keypoints.length > 0 && keypoints.every((k) => present.has(k.keypoint_id));
        void labels.setStatus(videoId, view.frameIndex, complete ? 'complete' : 'in_progress');
      } else {
        void labels.setStatus(videoId, view.frameIndex, 'flagged');
      }
    }
  };

  const stepView = (delta: number) => {
    if (videos.length === 0) return;
    const i = Math.max(0, videos.findIndex((v) => v.video_id === active));
    dispatch(labelingActions.setActiveVideo(videos[(i + delta + videos.length) % videos.length]!.video_id!));
  };
  const [helpOpen, setHelpOpen] = useState(false);
  const view = active ? commands.current.get(active) : undefined;
  // Holding a frame key steps only as fast as frames arrive (04 §Hold-to-repeat).
  const stepFrames = (delta: number) => ({repeat}: {repeat: boolean}) => {
    if (repeat && !loaded.confirmed) return;
    go(frame + delta);
  };

  useShortcuts({
    'frame.prev': stepFrames(-1),
    'frame.next': stepFrames(1),
    'frame.back10': stepFrames(-10),
    'frame.forward10': stepFrames(10),
    'frame.prevLabeled': () => {
      const prev = labeledPositions.filter((i) => i < frame).pop();
      if (prev !== undefined) go(prev);
    },
    'frame.nextLabeled': () => {
      const next = labeledPositions.find((i) => i > frame);
      if (next !== undefined) go(next);
    },
    'frame.first': () => timeline && go(timeline.start),
    'frame.last': () => timeline && go(timeline.stop - 1),
    'frame.flag': toggleFlag,
    'keypoint.prev': () => selectKeypoint(stepKeypoint(keypoints, activeKeypoint, -1)),
    'keypoint.next': () => selectKeypoint(stepKeypoint(keypoints, activeKeypoint, 1)),
    'point.clear': () => active && clearActive(active),
    'point.absent': () => active && markAbsent(active),
    'point.occluded': () => active && toggleOccluded(active),
    'toggle.autoAdvance': () => dispatch(labelingActions.toggleAutoAdvance()),
    'view.next': () => stepView(1),
    'view.prev': () => stepView(-1),
    'zoom.in': () => view?.zoom(true),
    'zoom.out': () => view?.zoom(false),
    'zoom.reset': () => view?.reset(),
    'pan.up': () => view?.pan(0, 0.1),
    'pan.down': () => view?.pan(0, -0.1),
    'pan.left': () => view?.pan(0.1, 0),
    'pan.right': () => view?.pan(-0.1, 0),
    'display.brightnessDown': () => dispatch(labelingActions.brightness(false)),
    'display.brightnessUp': () => dispatch(labelingActions.brightness(true)),
    'display.contrastDown': () => dispatch(labelingActions.contrast(false)),
    'display.contrastUp': () => dispatch(labelingActions.contrast(true)),
    'display.reset': () => dispatch(labelingActions.resetAdjustments()),
    'toggle.names': () => dispatch(labelingActions.toggleNames()),
    'toggle.markers': () => dispatch(labelingActions.toggleLabels()),
    'edit.undo': () => void labels.undo(),
    'edit.redo': () => void labels.redo(),
    'help.toggle': () => setHelpOpen((o) => !o),
    'app.escape': () => setHelpOpen(false),
  });

  if (group.isError && !group.data) {
    return (
      <section className="sc-page">
        <p className="sc-notice sc-notice-warning">{t('label.groupGone')}</p>
        <ButtonSm text={t('label.chooseAnother')} onClick={() => navigate('/label')} />
      </section>
    );
  }
  if (!group.data || !timeline) return null;
  const ready = videos.length > 0 && videos.every((v) => v.index_status === 'ready') && timeline.stop > timeline.start;

  return (
    <section className="sc-label">
      <div className="sc-frame-bar">
        <strong className="text-white">{group.data.group.name}</strong>
        <button type="button" className="sc-link" title={t('label.prev')} aria-label={t('label.prev')} onClick={() => go(frame - 1)}>◀</button>
        <label className="sc-frame-input">
          <span>{t('label.frame')}</span>
          <input
            type="number"
            className="tabular"
            value={frame}
            min={timeline.start}
            max={timeline.stop - 1}
            onChange={(e) => go(Number(e.target.value))}
          />
          <span className="sc-muted tabular">{t('label.of', {count: timeline.stop - timeline.start})}</span>
        </label>
        <button type="button" className="sc-link" title={t('label.next')} aria-label={t('label.next')} onClick={() => go(frame + 1)}>▶</button>
        <input
          className="sc-slider"
          type="range"
          aria-label={t('label.frame')}
          min={timeline.start}
          max={Math.max(timeline.start, timeline.stop - 1)}
          value={frame}
          onChange={(e) => go(Number(e.target.value))}
        />
        <button type="button" className="sc-link" onClick={() => setHelpOpen((o) => !o)} aria-expanded={helpOpen}>
          {t('label.shortcuts')}
        </button>
        <SaveStatus saving={labels.saving} error={labels.error} onDismiss={labels.dismissError} />
      </div>
      {authorMissing && (
        <p className="sc-notice sc-notice-warning">{t('label.authorRequired')}</p>
      )}
      {!ready ? (
        <p className="sc-muted">{t('label.notReady')}</p>
      ) : (
        <div className="sc-label-body">
        <ViewGrid videos={videos}>
          {(v) => (
            <FrameView
              key={v.video_id}
              video={v}
              frame={loaded.frames[v.video_id!] ?? null}
              requestedFrame={timeline.frameOf(v.video_id!, frame)}
              loading={!!loaded.loading[v.video_id!]}
              error={loaded.errors[v.video_id!]}
              active={v.video_id === active}
              adjustments={adjustments}
              onActivate={() => v.video_id !== activeVideoId && dispatch(labelingActions.setActiveVideo(v.video_id!))}
              registerCommands={registerFor(v.video_id!)}
              editing={editingFor(v.video_id!)}
              notes={<AbsentNotes observations={shownLabels(v.video_id!)?.observations ?? []} styles={styles} />}
              overlay={(geometry, transform, drag) =>
                labeling.showLabels && (
                  <ObservationLayer
                    observations={shownLabels(v.video_id!)?.observations ?? []}
                    styles={styles}
                    geometry={geometry}
                    scale={transform.s}
                    activeKeypointId={v.video_id === active ? activeKeypoint : null}
                    showNames={labeling.showNames}
                    override={drag}
                  />
                )
              }
            />
          )}
        </ViewGrid>
        <KeypointRail
          styles={styleList}
          activeKeypointId={activeKeypoint}
          observations={active ? (shownLabels(active)?.observations ?? []) : []}
          status={<FrameStatusChip status={active ? (shownLabels(active)?.status?.status ?? null) : null} />}
          viewName={videos.find((v) => v.video_id === active)?.camera_id ?? ''}
          autoAdvance={labeling.autoAdvance}
          showNames={labeling.showNames}
          showLabels={labeling.showLabels}
          onSelect={selectKeypoint}
          onToggleAutoAdvance={() => dispatch(labelingActions.toggleAutoAdvance())}
          onToggleNames={() => dispatch(labelingActions.toggleNames())}
          onToggleLabels={() => dispatch(labelingActions.toggleLabels())}
        />
        </div>
      )}
      {helpOpen && <ShortcutHelp onClose={() => setHelpOpen(false)} />}
      {labels.confirmUndo && <ConfirmUndo request={labels.confirmUndo} onCancel={labels.cancelUndo} />}
    </section>
  );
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

/** Lays the views out to fill the available space without scrolling (fitGrid). Zoom and
 * user-chosen layouts come later (04). */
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

function ViewGrid({videos, children}: {videos: Video[]; children: (video: Video) => ReactNode}) {
  const ref = useRef<HTMLDivElement>(null);
  const [size, setSize] = useState({width: 0, height: 0});
  useLayoutEffect(() => {
    const el = ref.current;
    if (!el) return;
    const observer = new ResizeObserver(([entry]) => {
      if (entry) setSize({width: entry.contentRect.width, height: entry.contentRect.height});
    });
    observer.observe(el);
    return () => observer.disconnect();
  }, []);
  // Views of one group usually share a shape; use the mean aspect ratio for the grid.
  const aspect = videos.reduce((sum, v) => sum + v.width / v.height, 0) / Math.max(1, videos.length);
  const fit = fitGrid(videos.length, size.width, size.height, aspect, CAPTION_HEIGHT, GAP);
  return (
    <div ref={ref} className="sc-views">
      <div
        className="sc-views-grid"
        style={{
          gridTemplateColumns: `repeat(${fit.cols}, ${fit.imageWidth}px)`,
          gridAutoRows: `${fit.imageHeight + CAPTION_HEIGHT}px`,
          gap: GAP,
        }}
      >
        {fit.imageWidth > 0 && videos.map(children)}
      </div>
    </div>
  );
}
