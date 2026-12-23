/** Whole-video prediction (08): off unless started here, gentle by default, stoppable at any
 * time. It uses the model already loaded for the Label tab, only when nothing on screen is
 * waiting for it, rests between requests at the chosen pace, and pauses while a model trains.
 * Starting again skips frames already predicted. */
import {useState} from 'react';
import {useTranslation} from 'react-i18next';
import {
  apiErrorMessage,
  useCancelJobMutation,
  useListJobsQuery,
  useStartBackgroundPredictionMutation,
  type Job,
  type Video,
} from '../../api/api';
import {Field} from '../../components/Field';
import {SubmitButton} from '../../components/SubmitButton';
import {Dialog} from '../models/Dialog';
import {Select} from '../../components/Select';
import {Button} from '../../components/Button';

type Pace = 'low' | 'medium' | 'full';
const PACES: Pace[] = ['low', 'medium', 'full'];
const STRIDES = [1, 2, 5, 10, 30];

/** The newest whole-video prediction job for this run. */
function useBackgroundJob(runId: string): Job | null {
  const jobs = useListJobsQuery({});
  const mine = (jobs.data ?? []).filter((j) => j.kind === 'predict_batch' && (j.params as {run_id?: string} | undefined)?.run_id === runId);
  return mine.sort((a, b) => b.created_at.localeCompare(a.created_at))[0] ?? null;
}

export function BackgroundControl({runId, videos, viewName}: {runId: string; videos: readonly Video[]; viewName: (v: Video) => string}) {
  const {t} = useTranslation();
  const job = useBackgroundJob(runId);
  const [cancel] = useCancelJobMutation();
  const [open, setOpen] = useState(false);
  const running = job && (job.state === 'queued' || job.state === 'running');
  return (
    <span className="sc-background" role="group" aria-label={t('predictions.background.title')}>
      {running ? (
        <>
          <span className="sc-muted tabular" role="status">
            {t('predictions.background.running', {percent: Math.round((job.progress ?? 0) * 100)})}
            {job.message ? ` · ${job.message}` : ''}
          </span>
          <Button onClick={() => void cancel({jobId: job.job_id})} title={t('predictions.background.stopHelp')}>
            {t('predictions.background.stop')}
          </Button>
        </>
      ) : (
        <>
          {job?.state === 'failed' && (
            <span className="sc-notice sc-notice-warning sc-ellipsis" title={job.error?.message}>{job.error?.message}</span>
          )}
          <Button variant="secondary" onClick={() => setOpen(true)} title={t('predictions.background.help')}>
            {job?.state === 'cancelled' || job?.state === 'failed' ? t('predictions.background.resume') : t('predictions.background.start')}
          </Button>
        </>
      )}
      {open && <BackgroundDialog runId={runId} videos={videos} viewName={viewName} onClose={() => setOpen(false)} />}
    </span>
  );
}

function BackgroundDialog({runId, videos, viewName, onClose}: {runId: string; videos: readonly Video[]; viewName: (v: Video) => string; onClose: () => void}) {
  const {t} = useTranslation();
  const [chosen, setChosen] = useState<Set<string>>(() => new Set(videos.map((v) => v.video_id!)));
  const [stride, setStride] = useState(1);
  const [pace, setPace] = useState<Pace>('medium');
  const [start, starting] = useStartBackgroundPredictionMutation();
  const frames = videos.filter((v) => chosen.has(v.video_id!)).reduce((n, v) => n + Math.ceil(v.frame_count / stride), 0);
  const submit = () =>
    void start({backgroundRequest: {run_id: runId, video_ids: [...chosen], stride, pace}})
      .unwrap()
      .then(onClose)
      .catch(() => undefined);
  return (
    <Dialog title={t('predictions.background.dialogTitle')} onClose={onClose}>
      <form className="sc-dialog-body" onSubmit={(e) => { e.preventDefault(); submit(); }}>
        <p className="sc-help">{t('predictions.background.intro')}</p>
        <fieldset className="sc-fieldset">
          <legend>{t('predictions.background.videos')}</legend>
          {videos.map((v) => (
            <label key={v.video_id} className="sc-check">
              <input
                type="checkbox"
                checked={chosen.has(v.video_id!)}
                onChange={(e) =>
                  setChosen((old) => {
                    const next = new Set(old);
                    if (e.target.checked) next.add(v.video_id!);
                    else next.delete(v.video_id!);
                    return next;
                  })
                }
              />
              {viewName(v)} <span className="sc-muted tabular">{t('predictions.background.frameCount', {count: v.frame_count})}</span>
            </label>
          ))}
        </fieldset>
        <Field label={t('predictions.background.stride')} help={t('predictions.background.strideHelp')}>
          <Select value={stride} onChange={(e) => setStride(Number(e.target.value))}>
            {STRIDES.map((n) => <option key={n} value={n}>{t('predictions.background.everyNth', {count: n})}</option>)}
          </Select>
        </Field>
        <Field label={t('predictions.background.pace')} help={t(`predictions.background.paceHelp.${pace}`)}>
          <Select value={pace} onChange={(e) => setPace(e.target.value as Pace)}>
            {PACES.map((p) => <option key={p} value={p}>{t(`predictions.background.paces.${p}`)}</option>)}
          </Select>
        </Field>
        <p className="sc-help">{t('predictions.background.summary', {count: frames})}</p>
        {starting.error && <p className="sc-notice sc-notice-danger">{apiErrorMessage(starting.error)}</p>}
        <div className="sc-row">
          <SubmitButton
            text={t('predictions.background.go')}
            busy={starting.isLoading}
            disabledReason={chosen.size ? null : t('predictions.background.noVideos')}
          />
        </div>
      </form>
    </Dialog>
  );
}
