/** Relinking moved videos and image sets (01 §Project; backend video/relink.py).
 *
 * A new place is accepted only if it holds the same frames: the same fingerprint, or the
 * same pictures as the verified index. "Find moved videos…" searches a folder (and the
 * project's video folders) for every missing video and relinks the ones chosen; "Relink…" on a
 * video row points that one video at a file or folder the user picks. */
import {skipToken} from '@reduxjs/toolkit/query';
import {PipelineDialog} from '@freemocap/ui';
import {useState} from 'react';
import {createPortal} from 'react-dom';
import {useTranslation} from 'react-i18next';
import {
  apiErrorMessage,
  useGetJobQuery,
  useRelinkReportQuery,
  useRelinkVideosMutation,
  type RelinkItem,
  type RelinkReport,
  type RelinkRequest,
  type Video,
} from '../../api/api';
import {PathField} from '../../components/PathField';
import {PathPicker} from '../../components/PathPicker';
import {SubmitButton} from '../../components/SubmitButton';
import {Button} from '../../components/Button';

const TERMINAL = new Set(['succeeded', 'failed', 'cancelled']);
const VIDEO_EXTENSIONS = ['.mp4', '.mov', '.avi', '.mkv', '.m4v', '.webm', '.mpg', '.mpeg', '.mts', '.m2ts', '.wmv'];

function useRelinkJob() {
  const [start, starting] = useRelinkVideosMutation();
  const [jobId, setJobId] = useState<string | null>(null);
  const job = useGetJobQuery(jobId ? {jobId} : skipToken, {pollingInterval: 400, skipPollingIfUnfocused: false});
  const state = job.data?.job_id === jobId ? job.data?.state : undefined;
  const running = starting.isLoading || (jobId !== null && (!state || !TERMINAL.has(state)));
  const report = useRelinkReportQuery(jobId && state === 'succeeded' ? {jobId} : skipToken);
  const run = async (request: RelinkRequest) => {
    setJobId(null);
    const started = await start({relinkRequest: request}).unwrap();
    setJobId(started.job.job_id);
  };
  const error = apiErrorMessage(starting.error) ?? (state === 'failed' ? job.data?.error?.message ?? 'failed' : null);
  return {run, running, progress: running ? job.data?.message || null : null, report: report.currentData ?? null, error};
}

/** A missing video's status and "Relink…": pick its new file (or folder, for an image set),
 * checked, applied. */
export function RelinkVideo({video}: {video: Video}) {
  const {t} = useTranslation();
  const [picking, setPicking] = useState(false);
  const job = useRelinkJob();
  const item = job.report?.items.find((i) => i.video_id === video.video_id);
  const images = video.media === 'images';
  // Two cells of the video row: the status (with the link), and any problem on a row of its own.
  return (
    <>
      <span className="sc-row sc-video-missing">
        <span className="sc-status sc-status-error" data-missing>{t('groups.status.missing')}</span>
        <Button variant="secondary" disabled={job.running} onClick={() => setPicking(true)}>
          {job.running ? t('relink.checking') : t('relink.one')}
        </Button>
      </span>
      {item?.problem && !item.applied && <p className="sc-notice sc-notice-danger sc-video-note" role="alert">{item.problem}</p>}
      {job.error && <p className="sc-notice sc-notice-danger sc-video-note" role="alert">{t('errors.generic', {message: job.error})}</p>}
      {picking && (
        <PathPicker
          title={images ? t('relink.chooseFolder', {name: video.path}) : t('relink.chooseFile', {name: video.path})}
          mode={images ? 'folder' : 'file'}
          extensions={images ? undefined : VIDEO_EXTENSIONS}
          remember="recordings"
          onChoose={(paths) => {
            setPicking(false);
            if (paths[0]) void job.run({paths: {[video.video_id!]: paths[0]}, dry_run: false}).catch(() => undefined);
          }}
          onClose={() => setPicking(false)}
        />
      )}
    </>
  );
}

/** Search for every missing video and relink the ones found. */
export function FindMovedDialog({onClose}: {onClose: () => void}) {
  const {t} = useTranslation();
  const [root, setRoot] = useState('');
  const search = useRelinkJob();
  const apply = useRelinkJob();
  const [skipped, setSkipped] = useState<Set<string>>(new Set());
  const report = search.report;
  const found = (report?.items ?? []).filter((i) => i.new_path && !i.problem);
  const chosen = found.filter((i) => !skipped.has(i.video_id));
  const roots = root.trim() ? [root.trim()] : [];
  const busy = search.running || apply.running;

  const done: RelinkReport | null = apply.report?.applied ? apply.report : null;
  return createPortal(
    <PipelineDialog title={t('relink.title')} onClose={onClose}>
      <div className="sc-import">
        {done ? (
          <>
            <p className="sc-import-summary" role="status">
              {t('relink.done', {count: done.items.filter((i) => i.applied).length})}
            </p>
            <div className="sc-dialog-footer sc-import-footer">
              <Button onClick={onClose}>{t('import.close')}</Button>
            </div>
          </>
        ) : (
          <>
            <p className="sc-help">{t('relink.intro')}</p>
            <div className="sc-settings">
              <PathField label={t('relink.searchIn')} info={t('relink.info.searchIn')} value={root} onChange={setRoot} mode="folder" remember="recordings"
                placeholder={t('relink.searchHint')} />
            </div>
            <div className="sc-row">
              <SubmitButton secondary text={report ? t('relink.searchAgain') : t('relink.search')} disabledReason={null} busy={busy}
                onClick={() => {
                  setSkipped(new Set());
                  void search.run({roots, dry_run: true}).catch(() => undefined);
                }} />
              {busy && <span className="sc-muted" role="status">{(search.running ? search.progress : apply.progress) ?? t('import.working')}</span>}
            </div>
            {search.error && <p className="sc-notice sc-notice-danger" role="alert">{t('errors.generic', {message: search.error})}</p>}
            {report && (
              <div className="sc-stack sc-import-review" aria-busy={busy}>
                {report.items.length === 0 ? (
                  <p className="sc-muted">{t('relink.noneMissing')}</p>
                ) : (
                  <p className="sc-import-summary" data-found={found.length}>
                    {t('relink.summary', {found: found.length, count: report.items.length})}
                  </p>
                )}
                <table className="sc-mini-table sc-import-table sc-relink-table">
                  <tbody>
                    {report.items.map((i) => (
                      <FoundRow key={i.video_id} item={i} chosen={!skipped.has(i.video_id)} disabled={busy}
                        onToggle={(on) => setSkipped((s) => {
                          const next = new Set(s);
                          if (on) next.delete(i.video_id);
                          else next.add(i.video_id);
                          return next;
                        })} />
                    ))}
                  </tbody>
                </table>
                {report.truncated && <p className="sc-notice sc-notice-warning">{t('relink.truncated')}</p>}
              </div>
            )}
            {apply.error && <p className="sc-notice sc-notice-danger" role="alert">{t('errors.generic', {message: apply.error})}</p>}
            {(apply.report?.items ?? []).filter((i) => i.problem).map((i) => (
              <p key={i.video_id} className="sc-notice sc-notice-danger">{i.name}: {i.problem}</p>
            ))}
            <div className="sc-dialog-footer sc-import-footer">
              <Button onClick={onClose}>{t('import.cancel')}</Button>
              <SubmitButton
                text={t('relink.apply', {count: chosen.length})}
                disabledReason={!report ? t('relink.searchFirst') : chosen.length === 0 ? t('relink.nothing') : null}
                busy={busy}
                onClick={() => void apply.run({
                  paths: Object.fromEntries(chosen.map((i) => [i.video_id, i.new_path!])),
                  roots,
                  dry_run: false,
                }).catch(() => undefined)}
              />
            </div>
          </>
        )}
      </div>
    </PipelineDialog>,
    document.body,
  );
}

function FoundRow({item, chosen, disabled, onToggle}: {item: RelinkItem; chosen: boolean; disabled: boolean; onToggle: (on: boolean) => void}) {
  const {t} = useTranslation();
  const ok = !!item.new_path && !item.problem;
  return (
    <tr data-relink-video={item.name} data-found={ok}>
      <td>
        <label className="checkbox sc-row">
          <input type="checkbox" className="button" checked={ok && chosen} disabled={!ok || disabled} onChange={(e) => onToggle(e.target.checked)}
            aria-label={t('relink.choose', {name: item.name})} />
          <span className="sc-mono" title={item.old_path}>{item.name}</span>
        </label>
        <span className="sc-muted">{item.group_name}</span>
      </td>
      <td>
        {ok ? (
          <>
            <div className="sc-mono sc-relink-path">{item.new_path}</div>
            <div className="sc-muted">{t(`relink.how.${item.how ?? 'fingerprint'}`)}</div>
          </>
        ) : (
          <>
            <span className="sc-muted">{item.problem === 'not found' ? t('relink.notFound') : item.problem}</span>
            {(item.tried ?? []).length > 0 && (
              <details>
                <summary>{t('relink.tried', {count: item.tried!.length})}</summary>
                <ul>{item.tried!.map((x) => <li key={x} className="sc-mono">{x}</li>)}</ul>
              </details>
            )}
          </>
        )}
      </td>
    </tr>
  );
}
