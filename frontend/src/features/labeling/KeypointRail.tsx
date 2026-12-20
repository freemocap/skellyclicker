/** Right rail: the keypoints with their state in the active view, the shared active keypoint,
 * and the labeling toggles (04 §Interaction model). */
import type {ReactNode} from 'react';
import {useTranslation} from 'react-i18next';
import type {Observation} from '../../api/api';
import type {MarkerStyle} from './overlay/ObservationLayer';

export function KeypointRail({styles, activeKeypointId, observations, status, viewName, autoAdvance, showNames, showLabels, onSelect, onToggleAutoAdvance, onToggleNames, onToggleLabels}: {
  styles: readonly MarkerStyle[];
  activeKeypointId: string | null;
  /** Observations of the active view at this moment. */
  observations: readonly Observation[];
  /** The active view's frame status chip, if the frame has one. */
  status?: ReactNode;
  viewName: string;
  autoAdvance: boolean;
  showNames: boolean;
  showLabels: boolean;
  onSelect: (keypointId: string) => void;
  onToggleAutoAdvance: () => void;
  onToggleNames: () => void;
  onToggleLabels: () => void;
}) {
  const {t} = useTranslation();
  const byKeypoint = new Map(observations.map((o) => [o.keypoint_id, o]));
  const placed = styles.filter((s) => byKeypoint.has(s.keypoint.keypoint_id)).length;
  return (
    <aside className="sc-rail" aria-label={t('label.keypoints')}>
      <div className="sc-rail-head">
        <span className="text-white">{t('label.keypoints')}</span>
        <span className="sc-rail-count">
          {status}
          <span className="sc-muted tabular" title={t('label.inView', {view: viewName})}>
            {placed}/{styles.length}
          </span>
        </span>
      </div>
      {styles.length === 0 ? (
        <p className="sc-muted sc-help">{t('label.noKeypoints')}</p>
      ) : (
        <ul className="sc-keypoints" role="listbox" aria-label={t('label.activeKeypoint')}>
          {styles.map((s) => {
            const id = s.keypoint.keypoint_id;
            const o = byKeypoint.get(id);
            const state = !o ? 'empty' : o.visibility;
            return (
              <li
                key={id}
                role="option"
                aria-selected={id === activeKeypointId}
                className={`sc-keypoint${id === activeKeypointId ? ' is-active' : ''}`}
                data-keypoint={id}
                data-state={state}
                onClick={() => onSelect(id)}
              >
                <span className="sc-keypoint-swatch" style={{background: s.color}}>
                  {s.number}
                </span>
                <span className="sc-keypoint-name">{s.keypoint.name}</span>
                <span className="sc-keypoint-state" title={t(`label.state.${state}`)}>
                  {state === 'visible' ? '●' : state === 'occluded' ? '◐' : state === 'absent' ? '✕' : ''}
                </span>
              </li>
            );
          })}
        </ul>
      )}
      <div className="sc-rail-toggles">
        <label className="sc-check">
          <input type="checkbox" checked={autoAdvance} onChange={onToggleAutoAdvance} />
          <span>{t('label.autoAdvance')}</span>
          <kbd>c</kbd>
        </label>
        <label className="sc-check">
          <input type="checkbox" checked={showNames} onChange={onToggleNames} />
          <span>{t('label.showNames')}</span>
          <kbd>n</kbd>
        </label>
        <label className="sc-check">
          <input type="checkbox" checked={showLabels} onChange={onToggleLabels} />
          <span>{t('label.showLabels')}</span>
          <kbd>,</kbd>
        </label>
      </div>
      <p className="sc-help sc-muted">{t('label.railHelp')}</p>
    </aside>
  );
}
