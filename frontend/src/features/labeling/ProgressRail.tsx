/** Left rail (04 §Labeling progress): per-view progress counts and the labeled-frame list,
 * a sortable, filterable table; clicking a row jumps there; the list exports as CSV. */
import {useMemo, useState} from 'react';
import {useTranslation} from 'react-i18next';
import {useGetProgressQuery, useListFramesQuery, type FrameSummary, type Keypoint, type Video} from '../../api/api';
import {filterFrames, framesToCsv, sortFrames, type FrameStatus, type SortKey} from './progress';
import {Select} from '../../components/Select';
import {Button} from '../../components/Button';

const STATUSES: readonly FrameStatus[] = ['in_progress', 'complete', 'flagged', 'skipped'];
const COLUMNS: readonly SortKey[] = ['view', 'frame', 'status', 'keypoints', 'origins', 'error', 'updated', 'note'];

export function ProgressRail({groupId, videos, frames, keypoints, threshold, viewName, isCurrent, canJump, onJump}: {
  groupId: string;
  videos: readonly Video[];
  /** Every labeled frame of the group (unfiltered). */
  frames: readonly FrameSummary[];
  keypoints: readonly Keypoint[];
  /** The project's reprojection-error threshold (px). */
  threshold: number;
  viewName: (videoId: string) => string;
  /** The row is on screen now. */
  isCurrent: (videoId: string, frameIndex: number) => boolean;
  /** The row can be shown (e.g. it is inside a synchronized group's shared range). */
  canJump: (videoId: string, frameIndex: number) => boolean;
  onJump: (videoId: string, frameIndex: number) => void;
}) {
  const {t} = useTranslation();
  const progress = useGetProgressQuery({groupId});
  const [status, setStatus] = useState<FrameStatus | 'all'>('all');
  const [missing, setMissing] = useState('');
  const [overOnly, setOverOnly] = useState(false);
  const [sort, setSort] = useState<{by: SortKey; descending: boolean}>({by: 'frame', descending: false});
  // "Missing keypoint K" is answered by the backend; everything else filters here.
  const missingRows = useListFramesQuery({groupId, keypointMissing: missing}, {skip: !missing});
  const source = missing ? (missingRows.data ?? []) : frames;
  // The error column and filter only once some frame has an error (calibrated groups).
  const hasErrors = frames.some((f) => f.reprojection_error_px != null);
  const errorOver = hasErrors && overOnly ? threshold : null;
  const columns = hasErrors ? COLUMNS : COLUMNS.filter((c) => c !== 'error');
  const rows = useMemo(
    () => sortFrames(filterFrames(source, {status, errorOver}), sort.by, sort.descending, viewName),
    [source, status, errorOver, sort, viewName],
  );
  const keypointName = new Map(keypoints.map((k) => [k.keypoint_id, k.name]));

  const exportCsv = () => {
    const blob = new Blob([framesToCsv(rows, viewName, keypoints.length)], {type: 'text/csv'});
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = 'labeled_frames.csv';
    a.click();
    URL.revokeObjectURL(url);
  };

  return (
    <aside className="sc-progress-rail" aria-label={t('progress.title')}>
      <section className="sc-progress-summary">
        <h3 className="sc-rail-title">{t('progress.title')}</h3>
        <table className="sc-mini-table tabular">
          <thead>
            <tr>
              <th scope="col">{t('progress.view')}</th>
              <th scope="col" title={t('progress.labeledHelp')}>{t('progress.labeled')}</th>
              <th scope="col">{t('label.frameStatus.complete')}</th>
              <th scope="col">{t('label.frameStatus.flagged')}</th>
              <th scope="col">{t('label.frameStatus.skipped')}</th>
              <th scope="col" title={t('progress.queuedHelp')}>{t('progress.queued')}</th>
            </tr>
          </thead>
          <tbody>
            {(progress.data ?? []).map((p) => (
              <tr key={p.video_id} data-video-id={p.video_id}>
                <th scope="row" className="sc-mono">{videos.some((v) => v.video_id === p.video_id) ? viewName(p.video_id) : p.camera_id}</th>
                <td data-count="labeled">{p.labeled_frames ?? 0}</td>
                <td data-count="complete" title={p.stale_complete_frames ? t('progress.stale', {count: p.stale_complete_frames}) : undefined}>
                  {p.complete_frames ?? 0}
                  {!!p.stale_complete_frames && '*'}
                </td>
                <td data-count="flagged">{p.flagged_frames ?? 0}</td>
                <td data-count="skipped">{p.skipped_frames ?? 0}</td>
                <td data-count="queued">{p.queued_frames ?? 0}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </section>

      <section className="sc-frame-list" aria-label={t('progress.listTitle')}>
        <div className="sc-rail-head">
          <h3 className="sc-rail-title">{t('progress.listTitle')}</h3>
          <span className="sc-muted tabular" data-testid="frame-list-count">{t('progress.rows', {count: rows.length})}</span>
        </div>
        <div className="sc-frame-list-filters">
          <Select compact aria-label={t('progress.filterStatus')} value={status} onChange={(e) => setStatus(e.target.value as FrameStatus | 'all')}>
            <option value="all">{t('progress.allStatuses')}</option>
            {STATUSES.map((s) => (
              <option key={s} value={s}>{t(`label.frameStatus.${s}`)}</option>
            ))}
          </Select>
          <Select compact aria-label={t('progress.filterMissing')} value={missing} onChange={(e) => setMissing(e.target.value)}>
            <option value="">{t('progress.anyKeypoint')}</option>
            {keypoints.map((k) => (
              <option key={k.keypoint_id} value={k.keypoint_id}>{t('progress.missing', {name: k.name})}</option>
            ))}
          </Select>
          {hasErrors && (
            <label className="sc-check" title={t('progress.errorHelp')}>
              <input type="checkbox" checked={overOnly} onChange={(e) => setOverOnly(e.target.checked)} />
              {t('progress.overThreshold', {value: threshold})}
            </label>
          )}
          <Button onClick={exportCsv} disabled={rows.length === 0}>
            {t('progress.exportCsv')}
          </Button>
        </div>
        <div className="sc-frame-list-scroll">
          <table className="sc-frame-table tabular">
            <thead>
              <tr>
                {columns.map((c) => (
                  <th key={c} scope="col" aria-sort={sort.by === c ? (sort.descending ? 'descending' : 'ascending') : 'none'}>
                    <button
                      type="button"
                      data-sort={c}
                      onClick={(e) => {
                        setSort((s) => ({by: c, descending: s.by === c ? !s.descending : false}));
                        e.currentTarget.blur();
                      }}
                    >
                      <span title={c === 'error' ? t('progress.errorHelp') : undefined}>{t(`progress.columns.${c}`)}</span>
                      {sort.by === c && <span aria-hidden="true">{sort.descending ? ' ▾' : ' ▴'}</span>}
                    </button>
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {rows.map((r) => {
                const jumpable = canJump(r.video_id, r.frame_index);
                return (
                  <tr
                    key={`${r.video_id}:${r.frame_index}`}
                    className={`${isCurrent(r.video_id, r.frame_index) ? 'is-current' : ''}${jumpable ? '' : ' is-disabled'}`}
                    data-video-id={r.video_id}
                    data-frame={r.frame_index}
                    data-status={r.status}
                    title={jumpable ? undefined : t('progress.outsideRange')}
                    onClick={() => jumpable && onJump(r.video_id, r.frame_index)}
                  >
                    <td className="sc-mono">{viewName(r.video_id)}</td>
                    <td>{r.frame_index}</td>
                    <td>
                      <span className={`sc-status-dot is-${r.status}`} aria-hidden="true" />
                      {r.stale ? t('progress.staleComplete') : t(`label.frameStatus.${r.status}`)}
                    </td>
                    <td>{r.labeled_keypoints}/{keypoints.length}</td>
                    <td>{r.origins.map((o) => t(`progress.origin.${o}`)).join(', ')}</td>
                    {hasErrors && (
                      <td
                        className={`sc-frame-error${(r.reprojection_error_px ?? 0) > threshold ? ' is-over' : ''}${r.reprojection_suspect ? ' is-suspect' : ''}`}
                        data-error={r.reprojection_error_px?.toFixed(2)}
                      >
                        {r.reprojection_error_px != null && (
                          <>
                            {r.reprojection_suspect && '⚠ '}
                            {r.reprojection_error_px < 10 ? r.reprojection_error_px.toFixed(1) : Math.round(r.reprojection_error_px)}
                          </>
                        )}
                      </td>
                    )}
                    <td title={r.updated_at ?? undefined}>{r.updated_at ? new Date(r.updated_at).toLocaleString() : ''}</td>
                    <td className="sc-frame-note" title={r.note || undefined}>{r.note}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
          {rows.length === 0 && (
            <p className="sc-muted sc-help">
              {missing
                ? t('progress.noneMissing', {name: keypointName.get(missing) ?? ''})
                : errorOver != null
                  ? t('progress.noneOverThreshold', {value: threshold})
                  : t('progress.none')}
            </p>
          )}
        </div>
      </section>
    </aside>
  );
}
