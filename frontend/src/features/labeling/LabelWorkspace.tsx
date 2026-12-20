/** Label workspace, M0 scope: scrub a group's views frame-exactly (README M0 acceptance).
 * The labeling canvas (WebGL image + overlay, glyphs, zoom/pan) replaces FrameView in M1 (04). */
import {useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState, type ReactNode} from 'react';
import {useTranslation} from 'react-i18next';
import {ButtonSm} from '@freemocap/ui';
import {Navigate, useNavigate, useParams, useSearchParams} from 'react-router-dom';
import {
  useGetGroupQuery,
  useGetIndexQuery,
  useGetProjectQuery,
  useGetUserStateQuery,
  useListGroupsQuery,
  type Video,
} from '../../api/api';
import {backendOrigin} from '../../app/backend';
import {useLiveTopics} from '../../app/LiveContext';
import {fitGrid} from './layout';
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

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.target instanceof HTMLInputElement || e.target instanceof HTMLTextAreaElement) return;
      const step = e.shiftKey ? 10 : 1;
      const key = e.key.toLowerCase();
      if (key === 'd' || e.key === 'ArrowRight') go(frame + step);
      else if (key === 'a' || e.key === 'ArrowLeft') go(frame - step);
      else return;
      e.preventDefault();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [frame, go]);

  if (group.isError && !group.data) {
    return (
      <section className="sc-page">
        <p className="sc-notice sc-notice-warning">{t('label.groupGone')}</p>
        <ButtonSm text={t('label.chooseAnother')} onClick={() => navigate('/label')} />
      </section>
    );
  }
  if (!group.data || !timeline) return null;
  const videos = group.data.videos;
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
      </div>
      {!ready ? (
        <p className="sc-muted">{t('label.notReady')}</p>
      ) : (
        <ViewGrid videos={videos}>
          {(v) => <FrameView key={v.video_id} video={v} frame={timeline.frameOf(v.video_id!, frame)} />}
        </ViewGrid>
      )}
    </section>
  );
}

const CAPTION_HEIGHT = 18;
const GAP = 6;

/** Lays the views out to fill the available space without scrolling (fitGrid). Zoom and
 * user-chosen layouts come later (04). */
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

function FrameView({video, frame}: {video: Video; frame: number | null}) {
  const {t} = useTranslation();
  const index = useGetIndexQuery({videoId: video.video_id!});
  const version = index.data?.index_version;
  // `?v=` makes the response immutable in the browser cache (02 §Frame server).
  const src =
    frame === null || !version
      ? null
      : `${backendOrigin()}/api/videos/${video.video_id}/frames/${frame}?v=${encodeURIComponent(version)}`;
  return (
    <figure className="sc-view">
      <figcaption className="sc-view-caption">
        <span className="sc-mono">{video.camera_id ?? video.path.split(/[\\/]/).pop()}</span>
        <span className="sc-muted tabular">{frame ?? '–'}</span>
      </figcaption>
      <div className="sc-view-image">
        {src ? (
          <img src={src} alt={`${video.camera_id ?? video.video_id} frame ${frame}`} draggable={false} />
        ) : (
          <span className="sc-muted">{frame === null ? '' : t('label.loadingFrame')}</span>
        )}
      </div>
    </figure>
  );
}
