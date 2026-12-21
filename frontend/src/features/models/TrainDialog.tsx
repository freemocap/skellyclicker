/** Train a model (07 §Starting a run): choose the model (default: the one being viewed, a new
 * shuffle in it; a new model is for separate development), the snapshot (or take a new one of
 * the current labels, with a live preview of the split), and the backend's settings, built
 * from its JSON schema. Pre-flight errors block the run; warnings need "Start anyway". */
import {skipToken} from '@reduxjs/toolkit/query';
import {useEffect, useMemo, useState} from 'react';
import {useTranslation} from 'react-i18next';
import {
  apiErrorMessage,
  useCreateDatasetMutation,
  useCreateModelMutation,
  useGetProjectQuery,
  useGetSkeletonQuery,
  useGetTrainingConfigQuery,
  useListDatasetsQuery,
  useStartRunMutation,
  type CreateSnapshotRequest,
  type EnvStatus,
  type HealthWarning,
  type ModelInfo,
  type SnapshotSummary,
  type SplitSpec,
} from '../../api/api';
import {Field} from '../../components/Field';
import {SubmitButton} from '../../components/SubmitButton';
import {Dialog} from './Dialog';

const NEW = '+new';

interface SchemaProperty {
  type?: string;
  enum?: string[];
  anyOf?: {type?: string}[];
  default?: unknown;
  description?: string;
  title?: string;
  minimum?: number;
  maximum?: number;
}

/** Fields shown up front; the rest sit under "More settings". */
const MAIN_FIELDS = ['net_type', 'epochs', 'batch_size', 'device'];

export function TrainDialog({initialModelId, models, envs, onManageEnv, onClose, onStarted}: {
  initialModelId: string | null;
  models: ModelInfo[];
  envs: EnvStatus[];
  onManageEnv: (backend: string) => void;
  onClose: () => void;
  onStarted: (modelId: string, runId: string) => void;
}) {
  const {t} = useTranslation();
  const project = useGetProjectQuery();
  const skeleton = useGetSkeletonQuery();
  const datasets = useListDatasetsQuery();
  const [createDataset, creatingDataset] = useCreateDatasetMutation();
  const [preview, previewing] = useCreateDatasetMutation();
  const [createModel, creatingModel] = useCreateModelMutation();
  const [startRun, starting] = useStartRunMutation();

  const [modelId, setModelId] = useState(initialModelId ?? models[0]?.model_id ?? NEW);
  const [newModelName, setNewModelName] = useState('');
  const [newBackend, setNewBackend] = useState(envs.find((e) => !e.testing)?.name ?? envs[0]?.name ?? 'dlc');
  const snapshots = useMemo(
    () => [...(datasets.data ?? [])].sort((a, b) => b.created_at.localeCompare(a.created_at)),
    [datasets.data],
  );
  const [snapshotId, setSnapshotId] = useState<string | null>(null);
  const chosenSnapshot = snapshotId ?? (datasets.data ? snapshots[0]?.snapshot_id ?? NEW : null);
  const [snapshotName, setSnapshotName] = useState('');
  const [split, setSplit] = useState<SplitSpec>({strategy: 'random_frame', unit: 'moment', test_fraction: 0.2, seed: 42});
  const [runName, setRunName] = useState('');
  const [warnings, setWarnings] = useState<HealthWarning[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  const model = models.find((m) => m.model_id === modelId) ?? null;
  const backend = model?.backend ?? newBackend;
  const env = envs.find((e) => e.name === backend);
  const configInfo = useGetTrainingConfigQuery(backend ? {name: backend} : skipToken);
  const [config, setConfig] = useState<Record<string, unknown> | null>(null);
  useEffect(() => {
    // New defaults when the backend changes (its schema differs).
    if (configInfo.data) setConfig({...configInfo.data.defaults});
  }, [configInfo.data]);

  // Default name of a first model: what the backend would call it.
  const projectName = project.data?.name ?? '';
  useEffect(() => {
    if (!newModelName && projectName) setNewModelName(`${projectName} ${backend}`);
  }, [projectName, backend, newModelName]);

  // Keypoints of the chosen snapshot (names, export order), or of the current labels.
  const names = new Map((skeleton.data?.keypoints ?? []).map((k) => [k.keypoint_id!, k.name]));
  const active = [...(skeleton.data?.keypoints ?? [])].filter((k) => !k.archived).sort((a, b) => (a.order ?? 0) - (b.order ?? 0));
  const snapshot = snapshots.find((s) => s.snapshot_id === chosenSnapshot) ?? null;
  const keypointNames = snapshot
    ? snapshot.keypoint_ids.map((id) => names.get(id) ?? id)
    : active.map((k) => k.name);
  const compatible = (m: ModelInfo) => m.keypoints.join('\n') === keypointNames.join('\n');

  // Live preview of a new snapshot's split.
  const newSnapshotRequest: CreateSnapshotRequest = {name: snapshotName.trim(), split};
  const previewKey = JSON.stringify(newSnapshotRequest);
  const [previewed, setPreviewed] = useState<SnapshotSummary | null>(null);
  useEffect(() => {
    if (chosenSnapshot !== NEW) return;
    const timer = setTimeout(() => {
      void preview({createSnapshotRequest: {...JSON.parse(previewKey), dry_run: true}})
        .unwrap()
        .then(setPreviewed)
        .catch(() => setPreviewed(null));
    }, 250);
    return () => clearTimeout(timer);
  }, [chosenSnapshot, previewKey, preview]);

  const busy = creatingDataset.isLoading || creatingModel.isLoading || starting.isLoading;
  const blockingWarnings = warnings?.filter((w) => w.severity === 'error') ?? [];
  const disabledReason =
    !env ? t('models.trainDialog.noBackend')
    : env.state !== 'ready' ? t('models.trainDialog.envNotReady', {name: env.display_name})
    : chosenSnapshot === NEW && previewed && !previewed.stats.items ? t('models.trainDialog.noLabels')
    : model && !compatible(model) ? t('models.trainDialog.incompatible')
    : modelId === NEW && !newModelName.trim() ? t('models.needName')
    : !config ? t('models.trainDialog.loading')
    : blockingWarnings.length ? t('models.trainDialog.fixErrors')
    : null;

  const start = async () => {
    setError(null);
    try {
      let sid = chosenSnapshot!;
      if (sid === NEW) {
        sid = (await createDataset({createSnapshotRequest: newSnapshotRequest}).unwrap()).snapshot_id;
        setSnapshotId(sid); // a retry (after warnings) reuses it
      }
      let mid = modelId;
      if (mid === NEW) {
        const ids = snapshots.find((s) => s.snapshot_id === sid)?.keypoint_ids ?? active.map((k) => k.keypoint_id!);
        mid = (await createModel({createModelRequest: {name: newModelName.trim(), backend, keypoint_ids: ids}}).unwrap()).model_id;
        setModelId(mid);
      }
      const started = await startRun({
        startRunRequest: {
          snapshot_id: sid,
          backend,
          model_id: mid,
          name: runName.trim(),
          config: config ?? {},
          confirm_warnings: warnings !== null,
        },
      }).unwrap();
      onStarted(mid, started.run.run_id);
    } catch (e) {
      const details = (e as {data?: {error?: {code?: string; details?: {warnings?: HealthWarning[]}}}}).data?.error;
      if (details?.details?.warnings) {
        setWarnings(details.details.warnings);
        if (details.code !== 'preflight_warnings') setError(apiErrorMessage(e));
      } else {
        setError(apiErrorMessage(e) ?? String(e));
      }
    }
  };

  const properties = (configInfo.data?.json_schema?.properties ?? {}) as Record<string, SchemaProperty>;
  const field = (key: string) => (
    <ConfigField key={key} name={key} prop={properties[key]} value={config?.[key]}
      onChange={(v) => { setConfig((c) => ({...c, [key]: v})); setWarnings(null); }} />
  );

  return (
    <Dialog title={t('models.trainDialog.title')} subtitle={projectName} onClose={onClose}>
      <form className="sc-dialog-body sc-train-form" onSubmit={(e) => { e.preventDefault(); void start(); }}>
        <Field label={t('models.trainDialog.model')}>
<select value={modelId} onChange={(e) => { setModelId(e.target.value); setWarnings(null); }}>
            {models.map((m) => (
              <option key={m.model_id} value={m.model_id} disabled={!compatible(m)}>
                {compatible(m) ? m.name : t('models.trainDialog.otherKeypoints', {name: m.name})}
              </option>
            ))}
            <option value={NEW}>{t('models.trainDialog.newModel')}</option>
          </select>
</Field>
        {model ? (
          <p className="sc-help">{t('models.trainDialog.sameModelHelp')}</p>
        ) : (
          <>
            <p className="sc-help">{t('models.trainDialog.newModelHelp')}</p>
            <Field label={t('models.name')}>
<input value={newModelName} onChange={(e) => setNewModelName(e.target.value)} />
</Field>
            {envs.length > 1 && (
              <Field label={t('models.backend')}>
<select value={newBackend} onChange={(e) => setNewBackend(e.target.value)}>
                  {envs.map((b) => <option key={b.name} value={b.name}>{b.display_name}</option>)}
                </select>
</Field>
            )}
          </>
        )}
        {env && env.state !== 'ready' && (
          <p className="sc-notice sc-notice-warning sc-row">
            <span>{t('models.trainDialog.envNotReady', {name: env.display_name})}</span>
            <button type="button" className="sc-link" onClick={() => onManageEnv(env.name)}>{t('models.env.manage')}</button>
          </p>
        )}

        <Field label={t('models.trainDialog.snapshot')}>
<select value={chosenSnapshot ?? ''} onChange={(e) => { setSnapshotId(e.target.value); setWarnings(null); }}>
            <option value={NEW}>{t('models.trainDialog.newSnapshot')}</option>
            {snapshots.map((s) => (
              <option key={s.snapshot_id} value={s.snapshot_id}>
                {t('models.trainDialog.snapshotOption', {id: s.snapshot_id, name: s.name, items: s.stats.items})}
              </option>
            ))}
          </select>
</Field>
        {chosenSnapshot === NEW ? (
          <div className="sc-subform">
            <Field label={t('models.trainDialog.snapshotName')}>
<input value={snapshotName} placeholder={t('models.trainDialog.optional')} onChange={(e) => setSnapshotName(e.target.value)} />
</Field>
            <Field label={t('models.trainDialog.splitBy')}>
<select value={split.strategy} onChange={(e) => setSplit({...split, strategy: e.target.value as SplitSpec['strategy']})}>
                <option value="random_frame">{t('models.trainDialog.split.random_frame')}</option>
                <option value="by_video">{t('models.trainDialog.split.by_video')}</option>
                <option value="by_group">{t('models.trainDialog.split.by_group')}</option>
              </select>
</Field>
            <Field label={t('models.trainDialog.testFraction')}>
<input type="number" min={0} max={0.9} step={0.05} value={split.test_fraction}
                onChange={(e) => setSplit({...split, test_fraction: Number(e.target.value)})} />
</Field>
            <SplitPreview summary={previewed} loading={previewing.isLoading} />
          </div>
        ) : snapshot ? (
          <SplitPreview summary={snapshot} loading={false} />
        ) : null}

        {config && (
          <>
            {MAIN_FIELDS.filter((k) => k in properties).map(field)}
            <details className="sc-details">
              <summary>{t('models.trainDialog.more')}</summary>
              {Object.keys(properties).filter((k) => !MAIN_FIELDS.includes(k)).map(field)}
              <Field label={t('models.trainDialog.runName')}>
<input value={runName} placeholder={t('models.trainDialog.optional')} onChange={(e) => setRunName(e.target.value)} />
</Field>
            </details>
          </>
        )}

        {warnings && warnings.length > 0 && (
          <ul className="sc-warnings">
            {warnings.map((w) => (
              <li key={w.code + w.message} className={`sc-notice ${w.severity === 'error' ? 'sc-notice-danger' : 'sc-notice-warning'}`}>
                {w.message}{w.suggestion && <span className="sc-muted"> {w.suggestion}</span>}
              </li>
            ))}
          </ul>
        )}
        {error && <p className="sc-notice sc-notice-danger">{error}</p>}
        <div className="sc-row">
          <SubmitButton text={warnings?.length ? t('models.trainDialog.startAnyway') : t('models.trainDialog.start')}
            disabledReason={disabledReason} busy={busy} />
        </div>
      </form>
    </Dialog>
  );
}

function SplitPreview({summary, loading}: {summary: SnapshotSummary | null; loading: boolean}) {
  const {t} = useTranslation();
  if (!summary) return loading ? <p className="sc-help">{t('models.trainDialog.previewing')}</p> : null;
  const count = (split: string) => summary.stats.by_split[split]?.items ?? 0;
  return (
    <div className="sc-split-preview">
      <span className="tabular">
        {t('models.trainDialog.counts', {total: summary.stats.items, train: count('train'), test: count('test')})}
      </span>
      {summary.checks.filter((c) => c.level !== 'info').map((c) => (
        <span key={c.check + c.message} className={c.level === 'error' ? 'sc-notice sc-notice-danger' : 'sc-notice sc-notice-warning'}>{c.message}</span>
      ))}
    </div>
  );
}

function ConfigField({name, prop, value, onChange}: {name: string; prop: SchemaProperty | undefined; value: unknown; onChange: (v: unknown) => void}) {
  const {t} = useTranslation();
  if (!prop) return null;
  const label = t(`models.config.${name}`, {defaultValue: prop.title ?? name});
  const nullable = prop.anyOf?.some((a) => a.type === 'null');
  const type = prop.type ?? prop.anyOf?.find((a) => a.type !== 'null')?.type;
  let input;
  if (prop.enum) {
    input = (
      <select value={String(value ?? '')} onChange={(e) => onChange(e.target.value)}>
        {prop.enum.map((o) => <option key={o} value={o}>{o}</option>)}
      </select>
    );
  } else if (type === 'integer' || type === 'number') {
    input = (
      <input type="number" value={value == null ? '' : String(value)} min={prop.minimum} max={prop.maximum}
        step={type === 'integer' ? 1 : 'any'} placeholder={nullable ? t('models.trainDialog.default') : undefined}
        onChange={(e) => onChange(e.target.value === '' ? (nullable ? null : prop.default) : Number(e.target.value))} />
    );
  } else {
    input = <input value={String(value ?? '')} onChange={(e) => onChange(e.target.value)} />;
  }
  return <Field label={label} help={prop.description}>{input}</Field>;
}
