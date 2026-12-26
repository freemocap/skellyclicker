/** Train a model (07 §Starting a run): choose the model (default: the one being viewed, a new
 * shuffle in it; a new model is for separate development), the snapshot (or take a new one of
 * the current labels, with a live preview of the split), and the backend's settings, built
 * from its JSON schema. Pre-flight errors block the run; warnings need "Start anyway". */
import {skipToken} from '@reduxjs/toolkit/query';
import {SettingRow, SettingSelectInput, ValueSelector} from '@freemocap/ui';
import {useEffect, useMemo, useState, type ReactNode} from 'react';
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
} from '../../api/api';
import {DEFAULT_SNAPSHOT, SnapshotForm, SplitPreview, useSnapshotPreview} from '../datasets/SnapshotForm';
import {SubmitButton} from '../../components/SubmitButton';
import {Dialog} from './Dialog';
import {Select} from '../../components/Select';
import {Button} from '../../components/Button';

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
  const [newSnapshotRequest, setNewSnapshotRequest] = useState<CreateSnapshotRequest>(DEFAULT_SNAPSHOT);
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
  const {preview: previewed, loading: previewing, error: previewError} = useSnapshotPreview(chosenSnapshot === NEW ? newSnapshotRequest : null);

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
    <ConfigField key={key} name={key} prop={properties[key]} value={config?.[key]} backend={env?.display_name ?? backend}
      onChange={(v) => { setConfig((c) => ({...c, [key]: v})); setWarnings(null); }} />
  );
  const row = (label: string, info: ReactNode, control: ReactNode) => (
    <SettingRow label={label} info={{title: label, text: info}} control={control} />
  );

  return (
    <Dialog title={t('models.trainDialog.title')} subtitle={projectName} onClose={onClose}>
      <form className="sc-dialog-body" onSubmit={(e) => { e.preventDefault(); void start(); }}>
        <div className="sc-settings">
          {/* Our Select, not SettingSelectInput: models with other keypoints are listed but can't be chosen. */}
          {row(t('models.trainDialog.model'), model ? t('models.trainDialog.sameModelHelp') : t('models.trainDialog.newModelHelp'), (
            <Select aria-label={t('models.trainDialog.model')} value={modelId} onChange={(e) => { setModelId(e.target.value); setWarnings(null); }}>
              {models.map((m) => (
                <option key={m.model_id} value={m.model_id} disabled={!compatible(m)}>
                  {compatible(m) ? m.name : t('models.trainDialog.otherKeypoints', {name: m.name})}
                </option>
              ))}
              <option value={NEW}>{t('models.trainDialog.newModel')}</option>
            </Select>
          ))}
          {!model && (
            <div className="settings-dependent-group">
              {row(t('models.name'), t('models.trainDialog.info.name'), (
                <input className="setting-text-input" aria-label={t('models.name')} value={newModelName} onChange={(e) => setNewModelName(e.target.value)} />
              ))}
              {envs.length > 1 && row(t('models.backend'), t('models.trainDialog.info.backend'), (
                <SettingSelectInput label={t('models.backend')} value={newBackend}
                  options={envs.map((b) => ({value: b.name, label: b.display_name}))} onChange={setNewBackend} />
              ))}
            </div>
          )}
          {env && env.state !== 'ready' && (
            <p className="sc-notice sc-notice-warning sc-row">
              <span>{t('models.trainDialog.envNotReady', {name: env.display_name})}</span>
              <Button onClick={() => onManageEnv(env.name)}>{t('models.env.manage')}</Button>
            </p>
          )}

          {row(t('models.trainDialog.snapshot'), t('models.trainDialog.info.snapshot'), (
            <SettingSelectInput label={t('models.trainDialog.snapshot')} value={chosenSnapshot ?? ''}
              options={[
                {value: NEW, label: t('models.trainDialog.newSnapshot')},
                ...snapshots.map((s) => ({value: s.snapshot_id, label: t('models.trainDialog.snapshotOption', {id: s.snapshot_id, name: s.name, items: s.stats.items})})),
              ]}
              onChange={(v) => { setSnapshotId(v); setWarnings(null); }} />
          ))}
          {chosenSnapshot === NEW ? (
            <div className="settings-dependent-group">
              <SnapshotForm value={newSnapshotRequest} onChange={(r) => { setNewSnapshotRequest(r); setWarnings(null); }} showSelection={false} />
              <SplitPreview summary={previewed} loading={previewing} error={previewError} />
            </div>
          ) : snapshot ? (
            <SplitPreview summary={snapshot} loading={false} />
          ) : null}

          {config && (
            <>
              {MAIN_FIELDS.filter((k) => k in properties).map(field)}
              <details className="settings-disclosure">
                <summary>{t('models.trainDialog.more')}</summary>
                {Object.keys(properties).filter((k) => !MAIN_FIELDS.includes(k)).map(field)}
                {row(t('models.trainDialog.runName'), t('models.trainDialog.info.runName'), (
                  <input className="setting-text-input" aria-label={t('models.trainDialog.runName')} value={runName}
                    placeholder={t('models.trainDialog.optional')} onChange={(e) => setRunName(e.target.value)} />
                ))}
              </details>
            </>
          )}
        </div>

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
        <div className="sc-dialog-footer">
          <Button onClick={onClose}>{t('common.cancel')}</Button>
          <SubmitButton text={warnings?.length ? t('models.trainDialog.startAnyway') : t('models.trainDialog.start')}
            disabledReason={disabledReason} busy={busy} />
        </div>
      </form>
    </Dialog>
  );
}

function ConfigField({name, prop, value, backend, onChange}: {
  name: string;
  prop: SchemaProperty | undefined;
  value: unknown;
  backend: string;
  onChange: (v: unknown) => void;
}) {
  const {t} = useTranslation();
  if (!prop) return null;
  const label = t(`models.config.${name}`, {defaultValue: prop.title ?? name});
  const nullable = prop.anyOf?.some((a) => a.type === 'null');
  const type = prop.type ?? prop.anyOf?.find((a) => a.type !== 'null')?.type;
  let control;
  if (prop.enum) {
    control = <SettingSelectInput label={label} value={String(value ?? '')} options={prop.enum.map((o) => ({value: o, label: o}))} onChange={onChange} />;
  } else if (type === 'integer' && !nullable) {
    control = (
      <ValueSelector label={label} value={typeof value === 'number' ? value : Number(prop.default ?? prop.minimum ?? 0)}
        min={prop.minimum ?? 0} max={prop.maximum ?? Number.MAX_SAFE_INTEGER} step={1} onChange={onChange} />
    );
  } else if (type === 'integer' || type === 'number') {
    // Fractions (ValueSelector rounds to its step) and "empty means the backend's default": a plain number box.
    control = (
      <input className="setting-text-input" type="number" aria-label={label} value={value == null ? '' : String(value)} min={prop.minimum} max={prop.maximum}
        step={type === 'integer' ? 1 : 'any'} placeholder={nullable ? t('models.trainDialog.default') : undefined}
        onChange={(e) => onChange(e.target.value === '' ? (nullable ? null : prop.default) : Number(e.target.value))} />
    );
  } else {
    control = <input className="setting-text-input" aria-label={label} value={String(value ?? '')} onChange={(e) => onChange(e.target.value)} />;
  }
  return <SettingRow label={label} info={{title: label, text: prop.description ?? t('models.trainDialog.info.config', {backend})}} control={control} />;
}
