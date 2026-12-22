/** Review an export (09 §Review viewer): the exported images as the framework will read them,
 * with the labels read back from the exported files (not from the project) drawn on top.
 * Paged, filterable by split; click an image to see it large with keypoint names. */
import {useState} from 'react';
import {useTranslation} from 'react-i18next';
import {useReviewDatasetExportQuery, type ReviewItem} from '../../api/api';
import {apiBaseUrl} from '../../app/backend';
import {Dialog} from '../models/Dialog';

const PAGE = 48;
type Split = 'train' | 'val' | 'test';

/** One color per keypoint index, evenly around the hue circle. */
export function keypointColor(index: number, count: number): string {
  return `hsl(${Math.round((360 * index) / Math.max(1, count))} 85% 60%)`;
}

export function ExportReview({snapshotId, backend, keypoints}: {snapshotId: string; backend: string; keypoints: string[]}) {
  const {t} = useTranslation();
  const [split, setSplit] = useState<Split | null>(null);
  const [page, setPage] = useState(0);
  const [open, setOpen] = useState<ReviewItem | null>(null);
  const review = useReviewDatasetExportQuery({snapshotId, backend, offset: page * PAGE, limit: PAGE, split: split ?? undefined});
  const total = review.data?.total ?? 0;
  const pages = Math.max(1, Math.ceil(total / PAGE));
  const url = (item: ReviewItem) =>
    `${apiBaseUrl()}/api/datasets/${encodeURIComponent(snapshotId)}/exports/${backend}/files/${item.image_path.split('/').map(encodeURIComponent).join('/')}`;

  return (
    <div className="sc-review">
      <div className="sc-row">
        <strong className="sc-strong">{t('datasets.review.title')}</strong>
        <span className="sc-help">{t('datasets.review.help')}</span>
        <span className="sc-spacer" />
        <span className="sc-segmented" role="group" aria-label={t('datasets.review.filter')}>
          {([null, 'train', 'test'] as const).map((s) => (
            <button key={s ?? 'all'} type="button" aria-pressed={split === s} onClick={() => { setSplit(s); setPage(0); }}>
              {s ? t(`models.split.${s}`) : t('datasets.review.all')}
            </button>
          ))}
        </span>
      </div>
      <ul className="sc-legend" aria-label={t('datasets.review.legend')}>
        {keypoints.map((name, i) => (
          <li key={name}><span className="sc-swatch" style={{background: keypointColor(i, keypoints.length)}} />{name}</li>
        ))}
      </ul>
      <ul className="sc-review-grid">
        {(review.data?.items ?? []).map((item) => (
          <li key={item.image_path}>
            <button type="button" className="sc-review-item" onClick={() => setOpen(item)} title={item.image_path}>
              <LabeledImage src={url(item)} item={item} keypoints={keypoints} radius={6} />
              <span className="sc-review-caption">
                <span className="sc-ellipsis sc-mono">{item.image_path.split('/').slice(-2).join('/')}</span>
                {item.split && <span className={`sc-split-tag sc-split-${item.split}`}>{t(`models.split.${item.split}`)}</span>}
              </span>
            </button>
          </li>
        ))}
      </ul>
      {pages > 1 && (
        <div className="sc-row">
          <button type="button" className="sc-link" disabled={page === 0} onClick={() => setPage(page - 1)}>{t('datasets.review.previous')}</button>
          <span className="tabular">{t('datasets.review.page', {page: page + 1, pages, total})}</span>
          <button type="button" className="sc-link" disabled={page + 1 >= pages} onClick={() => setPage(page + 1)}>{t('datasets.review.next')}</button>
        </div>
      )}
      {open && (
        <Dialog title={open.image_path} subtitle={open.split ? t(`models.split.${open.split}`) : undefined} onClose={() => setOpen(null)}>
          <div className="sc-review-large">
            <LabeledImage src={url(open)} item={open} keypoints={keypoints} radius={4} names />
            <ul className="sc-plain-list sc-mono">
              {open.points.map((p) => (
                <li key={p.name}>
                  <span className="sc-swatch" style={{background: keypointColor(keypoints.indexOf(p.name), keypoints.length)}} />
                  {p.name}: {p.x == null || p.y == null ? t('datasets.review.missing') : `${p.x.toFixed(1)}, ${p.y.toFixed(1)}`}
                  {!p.visible && p.x != null && ` (${t('datasets.review.hidden')})`}
                </li>
              ))}
            </ul>
          </div>
        </Dialog>
      )}
    </div>
  );
}

/** The image with its points; the SVG takes the image's own pixel coordinates. */
function LabeledImage({src, item, keypoints, radius, names}: {src: string; item: ReviewItem; keypoints: string[]; radius: number; names?: boolean}) {
  const [size, setSize] = useState<{w: number; h: number} | null>(null);
  return (
    <span className="sc-labeled-image">
      <img src={src} alt="" loading="lazy" onLoad={(e) => setSize({w: e.currentTarget.naturalWidth, h: e.currentTarget.naturalHeight})} />
      {size && (
        <svg viewBox={`0 0 ${size.w} ${size.h}`} aria-hidden="true">
          {item.points.map((p) => {
            if (p.x == null || p.y == null) return null;
            const color = keypointColor(keypoints.indexOf(p.name), keypoints.length);
            // Labels put pixel centers at integers (README §4); in the SVG, pixel i spans
            // [i, i + 1), so its center is at i + 0.5.
            const cx = p.x + 0.5;
            const cy = p.y + 0.5;
            const r = (radius * size.w) / 400;
            return (
              <g key={p.name}>
                <circle cx={cx} cy={cy} r={r} fill="none" stroke={color} strokeWidth={r / 2.5} strokeDasharray={p.visible ? undefined : `${r / 2} ${r / 2}`} />
                <circle cx={cx} cy={cy} r={r / 5} fill={color} />
                {names && <text x={cx + r * 1.3} y={cy - r * 1.3} fill={color} fontSize={r * 2.2}>{p.name}</text>}
              </g>
            );
          })}
        </svg>
      )}
    </span>
  );
}
