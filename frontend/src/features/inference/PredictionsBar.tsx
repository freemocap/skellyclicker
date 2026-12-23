/** Predictions controls in the Label tab (08): which trained run predicts (or off), its
 * session state, the confidence threshold for accepting, and the accept buttons. */
import type {ReactNode} from 'react';
import {useTranslation} from 'react-i18next';
import {useListRunsQuery} from '../../api/api';
import type {LivePredictions} from './predictions';
import {Select} from '../../components/Select';
import {Button} from '../../components/Button';

export function RunPicker({live}: {live: LivePredictions}) {
  const {t} = useTranslation();
  const runs = useListRunsQuery();
  const usable = (runs.data ?? []).filter((r) => r.state === 'succeeded' && (r.checkpoints ?? []).length > 0);
  const chosen = live.prefs.runId;
  return (
    <label className="sc-frame-input" title={t('predictions.pickerHelp')}>
      <span>{t('predictions.model')}</span>
      <Select
        compact
        value={chosen ?? ''}
        aria-label={t('predictions.model')}
        onChange={(e) => {
          live.setPrefs({runId: e.target.value || null, show: true});
          e.currentTarget.blur();
        }}
      >
        <option value="">{t('predictions.off')}</option>
        {chosen && !usable.some((r) => r.run_id === chosen) && <option value={chosen}>{chosen}</option>}
        {usable.map((r) => (
          <option key={r.run_id} value={r.run_id}>
            {r.model_id ? t('predictions.runOption', {run: r.name, model: r.model_id}) : r.name}
          </option>
        ))}
      </Select>
    </label>
  );
}

export function PredictionsBar({live, note, onAccept, onAcceptAll, canAcceptAll, background, tools}: {
  live: LivePredictions;
  /** The whole-video control (needs the model loaded). */
  background?: ReactNode;
  /** Suggest and export (work from saved predictions). */
  tools?: ReactNode;
  note: string | null;
  onAccept: () => void;
  onAcceptAll: () => void;
  canAcceptAll: boolean;
}) {
  const {t} = useTranslation();
  const s = live.session;
  const state = s?.state ?? 'starting';
  return (
    <div className="sc-predict-bar" role="region" aria-label={t('predictions.title')}>
      <span className={`sc-session sc-session-${state}`} role="status">
        {state === 'ready'
          ? s?.device ? t('predictions.readyOn', {device: s.device}) : t('predictions.ready')
          : state === 'failed'
            ? t('predictions.failed')
            : t('predictions.loading', {message: s?.message ?? ''})}
        {live.pending && <span className="sc-muted"> · {t('predictions.predicting')}</span>}
      </span>
      {(state === 'failed' || state === 'closed') && (
        <Button variant="secondary" onClick={live.retry}>{t('predictions.retry')}</Button>
      )}
      {note && <span className="sc-muted" role="status">{note}</span>}
      {live.error && <span className="sc-notice sc-notice-danger sc-ellipsis" title={live.error}>{live.error}</span>}
      <span className="sc-spacer" />
      {state === 'ready' && background}
      {tools}
      <label className="sc-check" title={t('predictions.showHelp')}>
        <input type="checkbox" checked={live.prefs.show} onChange={(e) => live.setPrefs({show: e.target.checked})} />
        {t('predictions.show')}
      </label>
      <label className="sc-frame-input" title={t('predictions.thresholdHelp')}>
        <span>{t('predictions.threshold')}</span>
        <input
          className="setting-text-input sc-control-compact"
          type="number"
          min={0}
          max={1}
          step={0.05}
          value={live.prefs.minConfidence}
          onChange={(e) => live.setPrefs({minConfidence: Math.min(1, Math.max(0, Number(e.target.value)))})}
        />
      </label>
      <Button variant="secondary" onClick={onAccept} title={t('predictions.acceptHelp')}>
        {t('predictions.accept')}
      </Button>
      {canAcceptAll && (
        <Button variant="secondary" onClick={onAcceptAll} title={t('predictions.acceptAllHelp')}>
          {t('predictions.acceptAll')}
        </Button>
      )}
    </div>
  );
}
