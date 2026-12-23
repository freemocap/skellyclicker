/** Frame suggestions (08): which frames to label next, from the chosen run's predictions. A
 * preview first; "Add to queue" puts them in the group's to-label queue (one undo step), where
 * Enter and Shift+F / Shift+G step through them and the timeline marks them. */
import {ButtonSm} from '@freemocap/ui';
import {useEffect, useMemo, useState} from 'react';
import {useTranslation} from 'react-i18next';
import {
  apiErrorMessage,
  useGetQueueQuery,
  useListRunsQuery,
  useSuggestFramesMutation,
  useUpdateQueueMutation,
  type FrameSuggestion,
  type SuggestReason,
  type SuggestRequest,
} from '../../api/api';
import {Field} from '../../components/Field';
import {Dialog} from '../models/Dialog';
import {Select} from '../../components/Select';
import {Button} from '../../components/Button';

type Signal = SuggestReason['signal'];
const SIGNALS: Signal[] = ['low_confidence', 'jump', 'disagreement'];
const PREFS_KEY = 'skellyclicker.suggestions';

interface Options {
  signals: Signal[];
  jumpFactor: number;
  compareRunId: string | null;
  maxCount: number;
  spacing: number;
}
const DEFAULTS: Options = {signals: ['low_confidence', 'jump'], jumpFactor: 5, compareRunId: null, maxCount: 50, spacing: 10};

function loadOptions(): Options {
  try {
    return {...DEFAULTS, ...(JSON.parse(localStorage.getItem(PREFS_KEY) ?? '{}') as Partial<Options>)};
  } catch {
    return DEFAULTS;
  }
}

export function SuggestButton(props: Omit<SuggestDialogProps, 'onClose'>) {
  const {t} = useTranslation();
  const [open, setOpen] = useState(false);
  return (
    <>
      <Button variant="secondary" onClick={() => setOpen(true)} title={t('predictions.suggest.help')}>
        {t('predictions.suggest.open')}
      </Button>
      {open && <SuggestDialog {...props} onClose={() => setOpen(false)} />}
    </>
  );
}

interface SuggestDialogProps {
  runId: string;
  groupId: string;
  minConfidence: number;
  keypointName: (keypointId: string) => string;
  viewName: (videoId: string) => string;
  /** Show this frame (the dialog closes). */
  onJump: (videoId: string, frameIndex: number) => void;
  onClose: () => void;
}

export function SuggestDialog({runId, groupId, minConfidence, keypointName, viewName, onJump, onClose}: SuggestDialogProps) {
  const {t} = useTranslation();
  const [options, setOptionsState] = useState<Options>(loadOptions);
  const setOptions = (patch: Partial<Options>) =>
    setOptionsState((o) => {
      const next = {...o, ...patch};
      localStorage.setItem(PREFS_KEY, JSON.stringify(next));
      return next;
    });
  const runs = useListRunsQuery();
  const others = (runs.data ?? []).filter((r) => r.run_id !== runId && r.state === 'succeeded' && (r.checkpoints ?? []).length > 0);
  const compareRunId = options.compareRunId && others.some((r) => r.run_id === options.compareRunId) ? options.compareRunId : null;
  const signals = options.signals.filter((s) => s !== 'disagreement' || compareRunId);

  const request: SuggestRequest = useMemo(
    () => ({
      run_id: runId,
      group_id: groupId,
      signals,
      min_confidence: minConfidence,
      jump_factor: options.jumpFactor,
      compare_run_id: compareRunId,
      max_count: options.maxCount,
      spacing: options.spacing,
    }),
    // signals is derived from options and compareRunId.
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [runId, groupId, signals.join(','), minConfidence, options.jumpFactor, compareRunId, options.maxCount, options.spacing],
  );
  const [suggest, preview] = useSuggestFramesMutation();
  const queue = useGetQueueQuery({groupId});
  const [updateQueue, updating] = useUpdateQueueMutation();
  const [added, setAdded] = useState<number | null>(null);
  // Preview again when the options change (debounced) or the queue changes (after adding).
  useEffect(() => {
    if (!signals.length) return;
    const timer = setTimeout(() => void suggest({suggestRequest: request}), 250);
    return () => clearTimeout(timer);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [request, queue.data, suggest]);

  const data = signals.length ? preview.data : undefined;
  const items = data?.suggestions ?? [];
  const predicted = Object.values(data?.predicted ?? {}).reduce((a, b) => a + b, 0);
  const total = Object.values(data?.frame_counts ?? {}).reduce((a, b) => a + b, 0);
  const suggestedInQueue = (queue.data ?? []).filter((q) => (SIGNALS as string[]).includes(q.source));

  const add = () =>
    void updateQueue({
      groupId,
      queueUpdate: {
        add: items.map((s) => ({video_id: s.video_id, frame_index: s.frame_index, source: s.reasons[0]?.signal ?? 'low_confidence', priority: s.priority})),
      },
    })
      .unwrap()
      .then(() => setAdded(items.length))
      .catch(() => undefined);
  const clear = () =>
    void updateQueue({groupId, queueUpdate: {remove: suggestedInQueue.map((q) => [q.video_id, q.frame_index] as [string, number])}})
      .unwrap()
      .then(() => setAdded(null))
      .catch(() => undefined);

  const toggle = (s: Signal, on: boolean) => setOptions({signals: on ? [...new Set([...options.signals, s])] : options.signals.filter((x) => x !== s)});

  const describe = (r: SuggestReason): string => {
    const keypoint = r.keypoint_id ? keypointName(r.keypoint_id) : '';
    switch (r.signal) {
      case 'low_confidence':
        return t('predictions.suggest.reason.low_confidence', {count: r.count ?? 0, total: r.total ?? 0, keypoint, percent: Math.round((r.value ?? 0) * 100)});
      case 'jump':
        return t('predictions.suggest.reason.jump', {keypoint, px: Math.round(r.value ?? 0), count: r.gap ?? 1, ratio: r.ratio ?? 0});
      case 'disagreement':
        return t('predictions.suggest.reason.disagreement', {keypoint, px: Math.round(r.value ?? 0), run: compareRunId ?? ''});
    }
  };

  return (
    <Dialog title={t('predictions.suggest.title')} subtitle={runId} onClose={onClose}>
      <div className="sc-dialog-body">
        <p className="sc-help">{t('predictions.suggest.intro')}</p>
        <fieldset className="sc-fieldset">
          <legend>{t('predictions.suggest.signals')}</legend>
          <label className="sc-check">
            <input type="checkbox" checked={options.signals.includes('low_confidence')} onChange={(e) => toggle('low_confidence', e.target.checked)} />
            {t('predictions.suggest.signal.low_confidence', {threshold: minConfidence})}
          </label>
          <label className="sc-check">
            <input type="checkbox" checked={options.signals.includes('jump')} onChange={(e) => toggle('jump', e.target.checked)} />
            {t('predictions.suggest.signal.jump')}
            <input
              type="number"
              className="setting-text-input sc-control-compact sc-num-input"
              aria-label={t('predictions.suggest.jumpFactor')}
              min={1.5}
              step={0.5}
              value={options.jumpFactor}
              onChange={(e) => setOptions({jumpFactor: Math.max(1.5, Number(e.target.value) || 5)})}
            />
            {t('predictions.suggest.signal.jumpUnit')}
          </label>
          <label className="sc-check">
            <input
              type="checkbox"
              disabled={!others.length}
              checked={options.signals.includes('disagreement') && !!compareRunId}
              onChange={(e) => {
                toggle('disagreement', e.target.checked);
                if (e.target.checked && !compareRunId && others[0]) setOptions({signals: [...new Set([...options.signals, 'disagreement' as Signal])], compareRunId: others[0].run_id});
              }}
            />
            {t('predictions.suggest.signal.disagreement')}
            <Select
              compact
              aria-label={t('predictions.suggest.compareWith')}
              disabled={!others.length}
              value={compareRunId ?? ''}
              onChange={(e) => setOptions({compareRunId: e.target.value || null})}
            >
              {!others.length && <option value="">{t('predictions.suggest.noOtherRuns')}</option>}
              {others.map((r) => <option key={r.run_id} value={r.run_id}>{r.name}</option>)}
            </Select>
          </label>
        </fieldset>
        <div className="sc-row">
          <Field label={t('predictions.suggest.maxCount')}>
            <input type="number" className="setting-text-input sc-control-compact sc-num-input" min={1} max={1000} value={options.maxCount}
              onChange={(e) => setOptions({maxCount: Math.min(1000, Math.max(1, Number(e.target.value) || 1))})} />
          </Field>
          <Field label={t('predictions.suggest.spacing')}>
            <input type="number" className="setting-text-input sc-control-compact sc-num-input" min={0} value={options.spacing}
              onChange={(e) => setOptions({spacing: Math.max(0, Number(e.target.value) || 0)})} />
          </Field>
        </div>
        {!signals.length && <p className="sc-notice sc-notice-warning">{t('predictions.suggest.noSignals')}</p>}
        {preview.isError && <p className="sc-notice sc-notice-danger">{apiErrorMessage(preview.error)}</p>}
        {data && (
          <p className={predicted < total ? 'sc-notice sc-notice-warning' : 'sc-help'} role="status">
            {t('predictions.suggest.basis', {count: predicted, total})}
            {predicted < total && ` ${t('predictions.suggest.predictMore')}`}
          </p>
        )}
        {data && (
          <ol className="sc-suggestions" aria-label={t('predictions.suggest.list')}>
            {items.map((s: FrameSuggestion) => (
              <li key={`${s.video_id}:${s.frame_index}`}>
                <button
                  type="button"
                  className="sc-suggestion"
                  data-video={s.video_id}
                  data-frame={s.frame_index}
                  onClick={() => {
                    onJump(s.video_id, s.frame_index);
                    onClose();
                  }}
                >
                  <span className="sc-mono">{viewName(s.video_id)}</span>
                  <span className="tabular">{t('predictions.suggest.frame', {frame: s.frame_index})}</span>
                  <span className="sc-muted">{s.reasons.map(describe).join(' · ')}</span>
                </button>
              </li>
            ))}
            {!items.length && <li className="sc-muted">{t('predictions.suggest.none')}</li>}
          </ol>
        )}
        {added !== null && <p className="sc-notice sc-notice-info" role="status">{t('predictions.suggest.added', {count: added})}</p>}
        {updating.error && <p className="sc-notice sc-notice-danger">{apiErrorMessage(updating.error)}</p>}
        <div className="sc-row">
          <ButtonSm text={t('predictions.suggest.add', {count: items.length})} className="primary accent" disabled={!items.length || updating.isLoading} onClick={add} />
          {suggestedInQueue.length > 0 && (
            <Button disabled={updating.isLoading} onClick={clear}>
              {t('predictions.suggest.clear', {count: suggestedInQueue.length})}
            </Button>
          )}
        </div>
      </div>
    </Dialog>
  );
}
