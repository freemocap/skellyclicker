/** Datasets workspace (09): the project's snapshots (frozen selections of labels with their
 * split), a new one with a live preview, and each snapshot's details: counts per split and
 * keypoint, checks, labels changed since, the models that trained on it, its DeepLabCut
 * export and a review of the exported images with the labels read back from the files.
 *
 * Routes: `/datasets`, `/datasets/:snapshotId`. */
import {skipToken} from '@reduxjs/toolkit/query';
import {ButtonSm} from '@freemocap/ui';
import {useEffect, useState} from 'react';
import {useTranslation} from 'react-i18next';
import {Link, Navigate, useNavigate, useParams} from 'react-router-dom';
import {
  apiErrorMessage,
  useCreateDatasetMutation,
  useExportDatasetMutation,
  useGetDatasetExportQuery,
  useGetDatasetQuery,
  useGetJobQuery,
  useGetSkeletonQuery,
  useListDatasetsQuery,
  useListModelsQuery,
  type CreateSnapshotRequest,
  type SnapshotDetail,
} from '../../api/api';
import {SubmitButton} from '../../components/SubmitButton';
import {Dialog} from '../models/Dialog';
import {ExportReview} from './ExportReview';
import {DEFAULT_SNAPSHOT, SnapshotForm, SplitPreview, useSnapshotPreview} from './SnapshotForm';
import {Button} from '../../components/Button';

const SPLITS = ['train', 'val', 'test'] as const;
const TERMINAL = new Set(['succeeded', 'failed', 'cancelled']);

export function DatasetsWorkspace() {
  const {t} = useTranslation();
  const {snapshotId} = useParams();
  const navigate = useNavigate();
  const datasets = useListDatasetsQuery();
  const [creating, setCreating] = useState(false);
  const list = [...(datasets.data ?? [])].sort((a, b) => b.created_at.localeCompare(a.created_at));
  if (!snapshotId && list[0]) return <Navigate to={`/datasets/${list[0].snapshot_id}`} replace />;
  if (snapshotId && datasets.data && !list.some((s) => s.snapshot_id === snapshotId)) return <Navigate to="/datasets" replace />;

  return (
    <div className="sc-models">
      <aside className="sc-models-list" aria-label={t('datasets.listLabel')}>
        <div className="sc-page-header">
          <h2 className="sc-title">{t('datasets.title')}</h2>
          <span className="sc-spacer" />
          <Button variant="secondary" onClick={() => setCreating(true)}>{t('datasets.new')}</Button>
        </div>
        {datasets.isError && <p className="sc-notice sc-notice-danger">{apiErrorMessage(datasets.error)}</p>}
        {datasets.data && !list.length && <p className="sc-help">{t('datasets.none')}</p>}
        <ul className="sc-model-items">
          {list.map((s) => (
            <li key={s.snapshot_id}>
              <Link to={`/datasets/${s.snapshot_id}`} className="sc-model-item" aria-current={s.snapshot_id === snapshotId ? 'page' : undefined}>
                <span className="sc-model-name sc-ellipsis">{s.name || s.snapshot_id}</span>
                <span className="sc-muted sc-mono sc-ellipsis">{s.snapshot_id}</span>
                <span className="sc-muted tabular">{t('datasets.itemSummary', {count: s.stats.items, date: new Date(s.created_at).toLocaleDateString()})}</span>
              </Link>
            </li>
          ))}
        </ul>
      </aside>
      <section className="sc-models-main">
        {snapshotId ? (
          <SnapshotView snapshotId={snapshotId} />
        ) : (
          datasets.data && (
            <div className="sc-page">
              <p className="sc-help">{t('datasets.intro')}</p>
              <div className="sc-row">
                <ButtonSm text={t('datasets.new')} className="primary accent" onClick={() => setCreating(true)} />
              </div>
            </div>
          )
        )}
      </section>
      {creating && (
        <NewSnapshotDialog onClose={() => setCreating(false)} onCreated={(id) => { setCreating(false); navigate(`/datasets/${id}`); }} />
      )}
    </div>
  );
}

function NewSnapshotDialog({onClose, onCreated}: {onClose: () => void; onCreated: (snapshotId: string) => void}) {
  const {t} = useTranslation();
  const [request, setRequest] = useState<CreateSnapshotRequest>(DEFAULT_SNAPSHOT);
  const {preview, loading, error} = useSnapshotPreview(request);
  const [create, creating] = useCreateDatasetMutation();
  const submit = () =>
    void create({createSnapshotRequest: request}).unwrap().then((s) => onCreated(s.snapshot_id)).catch(() => undefined);
  const reason = !preview ? t('datasets.form.previewing') : !preview.stats.items ? t('datasets.form.empty') : null;
  return (
    <Dialog title={t('datasets.newTitle')} onClose={onClose}>
      <form className="sc-dialog-body" onSubmit={(e) => { e.preventDefault(); submit(); }}>
        <p className="sc-help">{t('datasets.newHelp')}</p>
        <SnapshotForm value={request} onChange={setRequest} />
        <SplitPreview summary={preview} loading={loading} error={error} />
        {creating.error && <p className="sc-notice sc-notice-danger">{apiErrorMessage(creating.error)}</p>}
        <div className="sc-dialog-footer">
          <Button onClick={onClose}>{t('common.cancel')}</Button>
          <SubmitButton text={t('datasets.create')} disabledReason={reason} busy={creating.isLoading} />
        </div>
      </form>
    </Dialog>
  );
}

function SnapshotView({snapshotId}: {snapshotId: string}) {
  const {t} = useTranslation();
  const detail = useGetDatasetQuery({snapshotId});
  const skeleton = useGetSkeletonQuery();
  const models = useListModelsQuery();
  const s = detail.data;
  if (detail.isError) return <div className="sc-page"><p className="sc-notice sc-notice-danger">{apiErrorMessage(detail.error)}</p></div>;
  if (!s) return null;
  const names = new Map((skeleton.data?.keypoints ?? []).map((k) => [k.keypoint_id!, k.name]));
  const splits = SPLITS.filter((sp) => sp !== 'val' || (s.stats.by_split[sp]?.items ?? 0) > 0);
  const trainedIn = (models.data ?? []).flatMap((m) =>
    m.iterations.filter((i) => i.snapshot_id === s.snapshot_id).map((i) => ({model: m, iteration: i.iteration as number})),
  );

  return (
    <div className="sc-page">
      <div className="sc-page-header">
        <h2 className="sc-title">{s.name || s.snapshot_id}</h2>
        <span className="sc-muted sc-mono">{s.snapshot_id}</span>
      </div>
      <dl className="sc-facts">
        <dt>{t('datasets.created')}</dt>
        <dd>{new Date(s.created_at).toLocaleString()}</dd>
        <dt>{t('datasets.selection')}</dt>
        <dd>{selectionSummary(s, t)}</dd>
        <dt>{t('datasets.split')}</dt>
        <dd>{t('datasets.splitSummary', {strategy: t(`datasets.form.split.${s.split.strategy ?? 'random_frame'}`), fraction: s.split.test_fraction ?? 0.2, seed: s.split.seed ?? 0})}</dd>
        <dt>{t('datasets.keypoints')}</dt>
        <dd>{s.keypoint_ids.map((id) => names.get(id) ?? id).join(', ')}</dd>
        {s.parent_snapshot_id && (<><dt>{t('datasets.extends')}</dt><dd><Link to={`/datasets/${s.parent_snapshot_id}`}>{s.parent_snapshot_id}</Link></dd></>)}
        {trainedIn.length > 0 && (
          <>
            <dt>{t('datasets.trainedIn')}</dt>
            <dd>
              {trainedIn.map(({model, iteration}, i) => (
                <span key={model.model_id}>
                  {i > 0 && ', '}
                  <Link to={`/models/${model.model_id}`}>{t('datasets.modelIteration', {name: model.name, iteration})}</Link>
                </span>
              ))}
            </dd>
          </>
        )}
      </dl>
      {s.stale_items > 0 && <p className="sc-notice sc-notice-warning">{t('datasets.stale', {count: s.stale_items})}</p>}
      {s.checks.filter((c) => c.level !== 'info').map((c) => (
        <p key={c.check + c.message} className={`sc-notice ${c.level === 'error' ? 'sc-notice-danger' : 'sc-notice-warning'}`}>{c.message}</p>
      ))}

      <div className="sc-card">
        <table className="sc-table">
          <thead>
            <tr>
              <th scope="col" />
              {splits.map((sp) => <th key={sp} scope="col" className="sc-num">{t(`models.split.${sp}`)}</th>)}
            </tr>
          </thead>
          <tbody>
            <tr>
              <th scope="row">{t('datasets.images')}</th>
              {splits.map((sp) => <td key={sp} className="sc-num tabular">{s.stats.by_split[sp]?.items ?? 0}</td>)}
            </tr>
            <tr>
              <th scope="row">{t('datasets.moments')}</th>
              {splits.map((sp) => <td key={sp} className="sc-num tabular">{s.stats.by_split[sp]?.moments ?? 0}</td>)}
            </tr>
            {s.keypoint_ids.map((id) => (
              <tr key={id}>
                <th scope="row">{t('datasets.visible', {name: names.get(id) ?? id})}</th>
                {splits.map((sp) => <td key={sp} className="sc-num tabular">{s.stats.by_split[sp]?.visible_by_keypoint?.[id] ?? 0}</td>)}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <ExportPanel snapshot={s} />
    </div>
  );
}

function selectionSummary(s: SnapshotDetail, t: (key: string, o?: Record<string, unknown>) => string): string {
  const parts = [
    (s.selection.frame_status ?? ['complete']).map((f) => t(`datasets.form.status.${f}`)).join(t('datasets.and')),
    s.selection.group_ids ? t('datasets.someGroups', {count: s.selection.group_ids.length}) : t('datasets.allGroups'),
  ];
  if (s.selection.max_frames_per_video) parts.push(t('datasets.maxPerVideo', {n: s.selection.max_frames_per_video}));
  return parts.join(' · ');
}

/** The snapshot's DeepLabCut export: make it, see where it is and its checks, review it. */
function ExportPanel({snapshot}: {snapshot: SnapshotDetail}) {
  const {t} = useTranslation();
  const backend = 'dlc';
  const exported = (snapshot.exports ?? []).includes(backend);
  const info = useGetDatasetExportQuery(exported ? {snapshotId: snapshot.snapshot_id, backend} : skipToken);
  const [start, starting] = useExportDatasetMutation();
  const [jobId, setJobId] = useState<string | null>(null);
  const job = useGetJobQuery(jobId ? {jobId} : skipToken, {pollingInterval: 500, skipPollingIfUnfocused: false});
  const jobState = job.data?.job_id === jobId ? job.data?.state : undefined;
  const running = starting.isLoading || (jobId !== null && (!jobState || !TERMINAL.has(jobState)));
  const detail = useGetDatasetQuery({snapshotId: snapshot.snapshot_id});
  const refetch = detail.refetch;
  useEffect(() => {
    if (jobState === 'succeeded') void refetch();
  }, [jobState, refetch]);
  const exportIt = () =>
    void start({snapshotId: snapshot.snapshot_id, startExportRequest: {backend}}).unwrap().then((r) => setJobId(r.job.job_id)).catch(() => undefined);

  return (
    <div className="sc-card">
      <div className="sc-row">
        <strong className="sc-strong">{t('datasets.export.title')}</strong>
        <span className="sc-spacer" />
        {!exported && <SubmitButton text={t('datasets.export.make')} disabledReason={null} busy={running} onClick={exportIt} />}
      </div>
      {running && <p className="sc-notice sc-notice-info" role="status">{job.data?.message || t('datasets.export.running')}</p>}
      {(apiErrorMessage(starting.error) ?? (jobState === 'failed' ? job.data?.error?.message : null)) && (
        <p className="sc-notice sc-notice-danger">{apiErrorMessage(starting.error) ?? job.data?.error?.message}</p>
      )}
      {!exported && !running && <p className="sc-help">{t('datasets.export.help')}</p>}
      {info.data && (
        <>
          <dl className="sc-facts">
            <dt>{t('datasets.export.folder')}</dt>
            <dd className="sc-mono sc-ellipsis" title={info.data.path}>{info.data.path}</dd>
            <dt>{t('datasets.export.target')}</dt>
            <dd>{info.data.manifest.framework_target}</dd>
          </dl>
          {info.data.checks.map((c) => (
            <p key={c.check + c.message} className={`sc-notice ${c.level === 'error' ? 'sc-notice-danger' : c.level === 'warn' ? 'sc-notice-warning' : 'sc-notice-info'}`}>
              {c.message}
            </p>
          ))}
          <ExportReview snapshotId={snapshot.snapshot_id} backend={backend} keypoints={info.data.manifest.keypoints.map((k) => k.name)} />
        </>
      )}
    </div>
  );
}
