/** Reprojection-error distribution per keypoint (05 §QA uses): one histogram row per keypoint
 * on a shared px axis from 0 to twice the threshold, with an overflow bin for larger errors.
 * Bins past the threshold take the warning color and every row says how many labels are over
 * it, so the color never carries that alone. One count scale for all rows (comparable bars). */
import {useState} from 'react';
import {useTranslation} from 'react-i18next';
import type {KeypointErrorStats} from '../../api/api';

const ROW = 32; // px per keypoint row
const NAME_W = 96;
const PLOT_W = 400;
const GAP = 24; // between the last bin and the overflow bin
const OVER_W = 14;
const COUNT_W = 74;
const AXIS_H = 18;
const BAR = '#338ced'; // sequential blue 400, validated on the dark surface

interface Hover {
  keypoint: string;
  /** Bin index, or -1 for the overflow bin. */
  bin: number;
  x: number;
  y: number;
}

export function ErrorDistribution({stats, names, threshold, maxPx}: {
  stats: readonly KeypointErrorStats[];
  names: ReadonlyMap<string, string>;
  threshold: number;
  maxPx: number;
}) {
  const {t} = useTranslation();
  const [hover, setHover] = useState<Hover | null>(null);
  const bins = stats[0]?.bins.length ?? 20;
  const width = maxPx / bins;
  const peak = Math.max(1, ...stats.flatMap((k) => [...k.bins, k.overflow]));
  const binW = PLOT_W / bins;
  const plotX = NAME_W;
  const overX = plotX + PLOT_W + GAP;
  const totalW = overX + OVER_W + COUNT_W;
  const height = stats.length * ROW + AXIS_H;
  const thresholdX = plotX + (threshold / maxPx) * PLOT_W;
  const barHeight = (n: number) => (n === 0 ? 0 : Math.max(3, (n / peak) * (ROW - 8)));
  const fmt = (v: number) => (Number.isInteger(v) ? String(v) : v.toFixed(1));
  const ticks = [0, threshold, maxPx];

  const hovered = hover ? stats.find((k) => k.keypoint_id === hover.keypoint) : undefined;
  const tip = hover && hovered
    ? t('calibration.qa.dist.tip', {
        keypoint: names.get(hovered.keypoint_id) ?? hovered.keypoint_id,
        range: hover.bin < 0 ? `≥ ${fmt(maxPx)}` : `${fmt(hover.bin * width)}–${fmt((hover.bin + 1) * width)}`,
        count: hover.bin < 0 ? hovered.overflow : hovered.bins[hover.bin]!,
      })
    : null;

  return (
    <figure className="sc-error-dist" aria-label={t('calibration.qa.dist.title')}>
      <figcaption className="sc-muted">{t('calibration.qa.dist.caption', {max: fmt(maxPx)})}</figcaption>
      <div className="sc-error-dist-plot">
        <svg width={totalW} height={height} role="img" aria-label={t('calibration.qa.dist.title')} onMouseLeave={() => setHover(null)}>
          {stats.map((k, row) => {
            const top = row * ROW;
            const base = top + ROW - 3;
            return (
              <g key={k.keypoint_id} data-keypoint={k.keypoint_id}>
                <text x={NAME_W - 8} y={top + ROW / 2 + 4} textAnchor="end" className="sc-error-dist-name">
                  {names.get(k.keypoint_id) ?? k.keypoint_id}
                </text>
                <line x1={plotX} x2={overX + OVER_W} y1={base + 0.5} y2={base + 0.5} className="sc-error-dist-base" />
                {k.bins.map((n, i) => {
                  const h = barHeight(n);
                  const over = i * width >= threshold;
                  const x = plotX + i * binW;
                  return (
                    <g key={i}>
                      {h > 0 && <rect x={x + 1} y={base - h} width={binW - 2} height={h} rx={1.5} fill={over ? 'var(--color-warning)' : BAR} />}
                      <rect
                        x={x}
                        y={top}
                        width={binW}
                        height={ROW}
                        fill="transparent"
                        onMouseEnter={() => setHover({keypoint: k.keypoint_id, bin: i, x: x + binW / 2, y: top})}
                      />
                    </g>
                  );
                })}
                {k.overflow > 0 && (
                  <rect x={overX} y={base - barHeight(k.overflow)} width={OVER_W} height={barHeight(k.overflow)} rx={1.5} fill="var(--color-warning)" data-overflow={k.overflow} />
                )}
                <rect
                  x={overX - GAP / 2}
                  y={top}
                  width={OVER_W + GAP}
                  height={ROW}
                  fill="transparent"
                  onMouseEnter={() => setHover({keypoint: k.keypoint_id, bin: -1, x: overX + OVER_W / 2, y: top})}
                />
                <text x={overX + OVER_W + 8} y={top + ROW / 2 + 4} className={k.over_threshold ? 'sc-error-dist-over' : 'sc-error-dist-count'} data-over={k.over_threshold}>
                  {k.over_threshold ? t('calibration.qa.dist.over', {count: k.over_threshold}) : t('calibration.qa.dist.n', {count: k.count})}
                </text>
              </g>
            );
          })}
          <line x1={thresholdX} x2={thresholdX} y1={0} y2={height - AXIS_H} className="sc-error-dist-threshold" />
          {ticks.map((v) => (
            <text key={v} x={plotX + (v / maxPx) * PLOT_W} y={height - 4} textAnchor="middle" className="sc-error-dist-tick">
              {v === threshold ? t('calibration.qa.dist.thresholdTick', {value: fmt(v)}) : fmt(v)}
            </text>
          ))}
          <text x={overX + OVER_W / 2} y={height - 4} textAnchor="middle" className="sc-error-dist-tick">{t('calibration.qa.dist.more')}</text>
        </svg>
        {tip && hover && (
          <div className="sc-error-dist-tip" role="status" style={{left: hover.x, top: hover.y}}>
            {tip}
          </div>
        )}
      </div>
    </figure>
  );
}
