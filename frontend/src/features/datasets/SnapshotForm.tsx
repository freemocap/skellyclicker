/** A new snapshot's choices (09 §Snapshots, §Splits) with a live dry-run preview: what goes in
 * (groups, frame status, a per-video cap) and how test images are chosen. Used on the Datasets
 * page and in the Train dialog ("New snapshot of the current labels"). */
import {SettingRow, SettingSelectInput, ValueSelector} from '@freemocap/ui';
import {useEffect, useState, type ReactNode} from 'react';
import {useTranslation} from 'react-i18next';
import {
  apiErrorMessage,
  useCreateDatasetMutation,
  useListGroupsQuery,
  type CreateSnapshotRequest,
  type SnapshotSelection,
  type SnapshotSummary,
  type SplitSpec,
} from '../../api/api';
import {Checkbox} from '../../components/Checkbox';

const STRATEGIES = ['random_frame', 'by_video', 'by_group'] as const;

export const DEFAULT_SNAPSHOT: CreateSnapshotRequest = {
  name: '',
  selection: {frame_status: ['complete']},
  split: {strategy: 'random_frame', unit: 'moment', test_fraction: 0.2, seed: 42},
};

/** The form; `onChange` gets the request and the latest preview (null while none). */
export function SnapshotForm({value, onChange, showSelection = true}: {
  value: CreateSnapshotRequest;
  onChange: (request: CreateSnapshotRequest) => void;
  showSelection?: boolean;
}) {
  const {t} = useTranslation();
  const groups = useListGroupsQuery({});
  const selection: SnapshotSelection = value.selection ?? {};
  const split: SplitSpec = value.split ?? {};
  const setSelection = (patch: Partial<SnapshotSelection>) => onChange({...value, selection: {...selection, ...patch}});
  const setSplit = (patch: Partial<SplitSpec>) => onChange({...value, split: {...split, ...patch}});
  const allGroups = groups.data ?? [];
  const chosen = selection.group_ids ?? null;
  const toggleGroup = (id: string) => {
    const current = chosen ?? allGroups.map((g) => g.group.group_id!);
    const next = current.includes(id) ? current.filter((g) => g !== id) : [...current, id];
    setSelection({group_ids: next.length === allGroups.length ? null : next});
  };
  const statuses = selection.frame_status ?? ['complete'];

  const row = (key: string, control: ReactNode) => (
    <SettingRow label={t(`datasets.form.${key}`)} info={{title: t(`datasets.form.${key}`), text: t(`datasets.form.info.${key}`)}} control={control} />
  );

  return (
    <div className="sc-settings">
      {row('name', (
        <input className="setting-text-input" aria-label={t('datasets.form.name')} value={value.name ?? ''} placeholder={t('datasets.form.optional')}
          onChange={(e) => onChange({...value, name: e.target.value})} />
      ))}
      {showSelection && (
        <>
          {allGroups.length > 1 && row('groups', (
            <span className="sc-checks" role="group" aria-label={t('datasets.form.groups')}>
              {allGroups.map((g) => (
                <Checkbox key={g.group.group_id} label={g.group.name || g.group.group_id!}
                  checked={!chosen || chosen.includes(g.group.group_id!)} onChange={() => toggleGroup(g.group.group_id!)} />
              ))}
            </span>
          ))}
          {row('frames', (
            <span className="sc-checks" role="group" aria-label={t('datasets.form.frames')}>
              {(['complete', 'in_progress'] as const).map((s) => (
                <Checkbox key={s} label={t(`datasets.form.status.${s}`)} checked={statuses.includes(s)}
                  onChange={() => setSelection({frame_status: statuses.includes(s) ? statuses.filter((x) => x !== s) : [...statuses, s]})} />
              ))}
            </span>
          ))}
          {/* Empty means no limit, which ValueSelector can't express: a plain number box. */}
          {row('maxPerVideo', (
            <input className="setting-text-input" type="number" min={1} aria-label={t('datasets.form.maxPerVideo')} placeholder={t('datasets.form.noLimit')}
              value={selection.max_frames_per_video ?? ''}
              onChange={(e) => setSelection({max_frames_per_video: e.target.value ? Number(e.target.value) : null})} />
          ))}
        </>
      )}
      {row('splitBy', (
        <SettingSelectInput label={t('datasets.form.splitBy')} value={split.strategy ?? 'random_frame'}
          options={STRATEGIES.map((s) => ({value: s, label: t(`datasets.form.split.${s}`)}))}
          onChange={(strategy) => setSplit({strategy})} />
      ))}
      {row('testFraction', (
        <ValueSelector label={t('datasets.form.testFraction')} value={split.test_fraction ?? 0.2} min={0} max={0.9} step={0.05}
          onChange={(test_fraction) => setSplit({test_fraction})} />
      ))}
      {showSelection && row('seed', (
        <ValueSelector label={t('datasets.form.seed')} value={split.seed ?? 42} min={0} max={2 ** 31 - 1} step={1} onChange={(seed) => setSplit({seed})} />
      ))}
    </div>
  );
}

/** The dry run of `request`, refreshed 250 ms after it stops changing. */
export function useSnapshotPreview(request: CreateSnapshotRequest | null): {preview: SnapshotSummary | null; loading: boolean; error: string | null} {
  const [run, state] = useCreateDatasetMutation();
  const [preview, setPreview] = useState<SnapshotSummary | null>(null);
  const [error, setError] = useState<string | null>(null);
  const key = request ? JSON.stringify(request) : null;
  useEffect(() => {
    if (!key) return;
    const timer = setTimeout(() => {
      void run({createSnapshotRequest: {...(JSON.parse(key) as CreateSnapshotRequest), dry_run: true}})
        .unwrap()
        .then((p) => { setPreview(p); setError(null); })
        .catch((e: unknown) => { setPreview(null); setError(apiErrorMessage(e)); });
    }, 250);
    return () => clearTimeout(timer);
  }, [key, run]);
  return {preview, loading: state.isLoading, error};
}

/** "36 images: 27 train, 9 test", and the snapshot's warnings and errors. */
export function SplitPreview({summary, loading, error}: {summary: SnapshotSummary | null; loading?: boolean; error?: string | null}) {
  const {t} = useTranslation();
  if (error) return <p className="sc-notice sc-notice-danger">{error}</p>;
  if (!summary) return loading ? <p className="sc-help">{t('datasets.form.previewing')}</p> : null;
  const count = (split: string) => summary.stats.by_split[split]?.items ?? 0;
  return (
    <div className="sc-split-preview">
      <span className="tabular">
        {t('datasets.counts', {total: summary.stats.items, train: count('train'), test: count('test')})}
      </span>
      {summary.checks.filter((c) => c.level !== 'info').map((c) => (
        <span key={c.check + c.message} className={c.level === 'error' ? 'sc-notice sc-notice-danger' : 'sc-notice sc-notice-warning'}>{c.message}</span>
      ))}
    </div>
  );
}
