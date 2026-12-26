/** Export a run's predictions for analysis (08): choose videos and a format; the export is a
 * permanent folder with keypoint and camera names and a manifest (inference/export.py). */
import {SettingSelectInput, SettingsGroupHeading} from '@freemocap/ui';
import {skipToken} from '@reduxjs/toolkit/query';
import {useEffect, useMemo, useState} from 'react';
import {useTranslation} from 'react-i18next';
import {
  apiErrorMessage,
  useExportRunPredictionsMutation,
  useGetJobQuery,
  useListGroupsQuery,
  usePredictionCoverageQuery,
  type ExportPredictionsRequest,
} from '../../api/api';
import {Field} from '../../components/Field';
import {SubmitButton} from '../../components/SubmitButton';
import {Dialog} from '../models/Dialog';
import {Button, type ButtonVariant} from '../../components/Button';
import {Checkbox} from '../../components/Checkbox';

type Format = NonNullable<ExportPredictionsRequest['format']>;
const FORMATS: Format[] = ['csv_long', 'csv_wide', 'dlc_h5', 'dlc_csv', 'parquet'];
const FORMAT_KEY = 'skellyclicker.predictions.exportFormat';
const TERMINAL = new Set(['succeeded', 'failed', 'cancelled']);

export function ExportPredictionsButton({runId, groupId, variant = 'quaternary'}: {runId: string; groupId?: string; variant?: ButtonVariant}) {
  const {t} = useTranslation();
  const [open, setOpen] = useState(false);
  return (
    <>
      <Button variant={variant} onClick={() => setOpen(true)} title={t('predictions.export.help')}>
        {t('predictions.export.open')}
      </Button>
      {open && <ExportPredictionsDialog runId={runId} groupId={groupId} onClose={() => setOpen(false)} />}
    </>
  );
}

export function ExportPredictionsDialog({runId, groupId, onClose}: {runId: string; groupId?: string; onClose: () => void}) {
  const {t} = useTranslation();
  const coverage = usePredictionCoverageQuery({runId}, {refetchOnMountOrArgChange: true});
  const groups = useListGroupsQuery({});
  const groupName = useMemo(
    () => new Map((groups.data ?? []).map((g) => [g.group.group_id, g.group.name])),
    [groups.data],
  );
  const rows = useMemo(() => coverage.data ?? [], [coverage.data]);
  // Default: every video with predictions (of this group, when opened from the Label tab).
  const [chosen, setChosen] = useState<Set<string> | null>(null);
  useEffect(() => {
    if (chosen === null && coverage.data) {
      setChosen(new Set(rows.filter((r) => r.predicted > 0 && (!groupId || r.group_id === groupId)).map((r) => r.video_id)));
    }
  }, [chosen, coverage.data, rows, groupId]);
  const [format, setFormat] = useState<Format>(() => {
    const saved = localStorage.getItem(FORMAT_KEY) as Format | null;
    return saved && FORMATS.includes(saved) ? saved : 'csv_long';
  });
  const [start, starting] = useExportRunPredictionsMutation();
  const [started, setStarted] = useState<{jobId: string; path: string} | null>(null);
  const job = useGetJobQuery(started ? {jobId: started.jobId} : skipToken, {pollingInterval: 500, skipPollingIfUnfocused: false});
  const state = job.data?.job_id === started?.jobId ? job.data?.state : undefined;
  const running = starting.isLoading || (started !== null && (!state || !TERMINAL.has(state)));
  const [copied, setCopied] = useState(false);

  const byGroup = useMemo(() => {
    const out = new Map<string, typeof rows>();
    for (const r of rows) out.set(r.group_id, [...(out.get(r.group_id) ?? []), r]);
    return out;
  }, [rows]);
  const selected = chosen ?? new Set<string>();
  const partial = rows.filter((r) => selected.has(r.video_id) && r.predicted < r.frame_count);

  const submit = () => {
    localStorage.setItem(FORMAT_KEY, format);
    setCopied(false);
    void start({exportPredictionsRequest: {run_id: runId, video_ids: [...selected], format}})
      .unwrap()
      .then((r) => setStarted({jobId: r.job.job_id, path: r.path}))
      .catch(() => undefined);
  };

  return (
    <Dialog title={t('predictions.export.title')} subtitle={runId} onClose={onClose}>
      <form className="sc-dialog-body" onSubmit={(e) => { e.preventDefault(); submit(); }}>
        <p className="sc-help">{t('predictions.export.intro')}</p>
        {coverage.isError && <p className="sc-notice sc-notice-danger">{apiErrorMessage(coverage.error)}</p>}
        {coverage.data && !rows.some((r) => r.predicted > 0) && <p className="sc-notice sc-notice-warning">{t('predictions.export.nothing')}</p>}
        <div className="sc-settings">
          {[...byGroup].map(([gid, videos]) => (
            <div key={gid}>
              <SettingsGroupHeading text={groupName.get(gid) ?? gid} info={{title: groupName.get(gid) ?? gid, text: t('predictions.export.groupInfo')}} />
              <div className="sc-check-list">
                {videos.map((v) => (
                  <Checkbox
                    key={v.video_id}
                    label={v.camera}
                    detail={t('predictions.export.coverage', {predicted: v.predicted, count: v.frame_count})}
                    disabled={v.predicted === 0}
                    checked={selected.has(v.video_id)}
                    onChange={(on) =>
                      setChosen(() => {
                        const next = new Set(selected);
                        if (on) next.add(v.video_id);
                        else next.delete(v.video_id);
                        return next;
                      })
                    }
                  />
                ))}
              </div>
            </div>
          ))}
          <Field label={t('predictions.export.format')} info={t(`predictions.export.formatHelp.${format}`)}>
            <SettingSelectInput label={t('predictions.export.format')} value={format}
              options={FORMATS.map((f) => ({value: f, label: t(`predictions.export.formats.${f}`)}))} onChange={setFormat} />
          </Field>
        </div>
        {partial.length > 0 && <p className="sc-help">{t('predictions.export.partial', {count: partial.length})}</p>}
        {running && <p className="sc-notice sc-notice-info" role="status">{job.data?.message || t('predictions.export.running')}</p>}
        {state === 'succeeded' && started && (
          <div className="sc-notice sc-notice-success" role="status">
            <span>{t('predictions.export.done', {count: (job.data?.result as {frames?: number} | undefined)?.frames ?? 0})}</span>
            <div className="sc-row">
              <code className="sc-mono sc-ellipsis" title={started.path}>{started.path}</code>
              <Button
                onClick={() => void navigator.clipboard.writeText(started.path).then(() => setCopied(true), () => undefined)}
              >
                {copied ? t('predictions.export.copied') : t('predictions.export.copy')}
              </Button>
            </div>
          </div>
        )}
        {(apiErrorMessage(starting.error) ?? (state === 'failed' ? job.data?.error?.message : null)) && (
          <p className="sc-notice sc-notice-danger">{apiErrorMessage(starting.error) ?? job.data?.error?.message}</p>
        )}
        <div className="sc-dialog-footer">
          <Button onClick={onClose}>{state === 'succeeded' ? t('common.close') : t('common.cancel')}</Button>
          <SubmitButton
            text={state === 'succeeded' ? t('predictions.export.again') : t('predictions.export.go')}
            busy={running}
            disabledReason={selected.size ? null : t('predictions.export.noVideos')}
          />
        </div>
      </form>
    </Dialog>
  );
}
