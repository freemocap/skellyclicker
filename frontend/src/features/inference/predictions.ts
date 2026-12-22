/** Live predictions for the frames on screen (08 §Session model).
 *
 * The chosen run (per project, remembered in this browser) is loaded as a resident session;
 * the frames each view shows are asked for at `visible` priority, then the next few at
 * `lookahead` priority so stepping finds them cached. Answers for a frame that is no longer
 * wanted are still kept (they are right for that frame); a superseded request just returns
 * what was cached. Predictions are only drawn for the exact frame they were made for. */
import {useCallback, useEffect, useMemo, useRef, useState} from 'react';
import {
  api,
  apiErrorMessage,
  useAcceptPredictionsMutation,
  useListInferenceSessionsQuery,
  useQueryPredictionsMutation,
  useStartInferenceSessionMutation,
  useStopInferenceSessionMutation,
  type AcceptItem,
  type AcceptResponse,
  type PredictedPoint,
  type SessionInfo,
} from '../../api/api';
import {useLiveTopics} from '../../app/LiveContext';
import {useAppDispatch} from '../../app/store';

/** The confidence strip is refetched at most this often for frames predicted while stepping. */
const STRIP_REFRESH_MS = 2000;

const LOOKAHEAD = 4;
const CLIENT = Math.random().toString(36).slice(2);

export interface PredictionPrefs {
  runId: string | null;
  show: boolean;
  minConfidence: number;
}

const DEFAULT_PREFS: PredictionPrefs = {runId: null, show: true, minConfidence: 0.6};

function prefsKey(projectId: string): string {
  return `skellyclicker.predictions.${projectId}`;
}

export function loadPrefs(projectId: string): PredictionPrefs {
  try {
    return {...DEFAULT_PREFS, ...(JSON.parse(localStorage.getItem(prefsKey(projectId)) ?? '{}') as Partial<PredictionPrefs>)};
  } catch {
    return DEFAULT_PREFS;
  }
}

/** Frame key: `${videoId}:${frameIndex}`. */
export const frameKey = (videoId: string, frameIndex: number) => `${videoId}:${frameIndex}`;

export interface LivePredictions {
  prefs: PredictionPrefs;
  setPrefs: (patch: Partial<PredictionPrefs>) => void;
  session: SessionInfo | null;
  /** Points for a view's frame, or null if none (yet). */
  pointsFor: (videoId: string, frameIndex: number | null) => PredictedPoint[] | null;
  pending: boolean;
  error: string | null;
  accept: (groupId: string, items: AcceptItem[], options?: {overwrite?: boolean}) => Promise<AcceptResponse | null>;
  /** Start the chosen run's session again (after it failed or closed). */
  retry: () => void;
}

/** `wanted`: each shown view's video frame index (null: nothing shown). */
export function useLivePredictions(projectId: string | undefined, wanted: Readonly<Record<string, number | null>>, frameCounts: Readonly<Record<string, number>>): LivePredictions {
  useLiveTopics(['inference']);
  const dispatch = useAppDispatch();
  // New predictions while stepping: refresh the timeline strip soon (not on every frame).
  const stripTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const refreshStrip = useCallback(() => {
    if (stripTimer.current) return;
    stripTimer.current = setTimeout(() => {
      stripTimer.current = null;
      dispatch(api.util.invalidateTags(['predictionSummary']));
    }, STRIP_REFRESH_MS);
  }, [dispatch]);
  useEffect(() => () => {
    if (stripTimer.current) clearTimeout(stripTimer.current);
  }, []);
  const [prefs, setPrefsState] = useState<PredictionPrefs>(() => (projectId ? loadPrefs(projectId) : DEFAULT_PREFS));
  useEffect(() => {
    if (projectId) setPrefsState(loadPrefs(projectId));
  }, [projectId]);
  const setPrefs = useCallback(
    (patch: Partial<PredictionPrefs>) =>
      setPrefsState((p) => {
        const next = {...p, ...patch};
        if (projectId) localStorage.setItem(prefsKey(projectId), JSON.stringify(next));
        return next;
      }),
    [projectId],
  );

  const sessions = useListInferenceSessionsQuery();
  const [startSession] = useStartInferenceSessionMutation();
  const [stopSession] = useStopInferenceSessionMutation();
  const session = (sessions.data ?? []).find((s) => s.run_id === prefs.runId) ?? null;
  // Start the chosen run's session when it isn't running (or after it closed).
  const startedFor = useRef<string | null>(null);
  useEffect(() => {
    const runId = prefs.runId;
    if (!runId || !sessions.data) return;
    const running = session && (session.state === 'starting' || session.state === 'ready');
    if (!running && startedFor.current !== runId && session?.state !== 'failed') {
      startedFor.current = runId;
      void startSession({startSessionRequest: {run_id: runId}});
    }
  }, [prefs.runId, sessions.data, session, startSession]);
  // Choosing "off" (or another run) frees the old one's memory.
  const previousRun = useRef<string | null>(prefs.runId);
  useEffect(() => {
    const old = previousRun.current;
    previousRun.current = prefs.runId;
    if (old && old !== prefs.runId) {
      startedFor.current = null;
      void stopSession({runId: old});
    }
  }, [prefs.runId, stopSession]);

  const [points, setPoints] = useState<Map<string, PredictedPoint[]>>(new Map());
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [query] = useQueryPredictionsMutation();
  // A new run: forget the last one's points.
  useEffect(() => setPoints(new Map()), [prefs.runId]);

  const wantedKey = Object.entries(wanted)
    .filter(([, f]) => f !== null)
    .map(([v, f]) => frameKey(v, f!))
    .sort()
    .join('|');
  const ready = session?.state === 'ready';
  const have = useRef(points);
  have.current = points;
  useEffect(() => {
    const runId = prefs.runId;
    if (!runId || !prefs.show || !wantedKey) return;
    const shown = wantedKey.split('|').map((k) => {
      const i = k.lastIndexOf(':');
      return {video_id: k.slice(0, i), frame_index: Number(k.slice(i + 1))};
    });
    let live = true;
    const store = (items: {video_id: string; frame_index: number; points: PredictedPoint[]}[]) => {
      if (!items.length) return;
      refreshStrip();
      setPoints((old) => {
        const next = new Map(old);
        for (const it of items) next.set(frameKey(it.video_id, it.frame_index), it.points);
        return next;
      });
    };
    void (async () => {
      const missing = shown.filter((s) => !have.current.has(frameKey(s.video_id, s.frame_index)));
      if (missing.length) {
        setPending(ready);
        try {
          const r = await query({predictionsQuery: {run_id: runId, items: missing, predict: ready, priority: 'visible', client: CLIENT}}).unwrap();
          store(r.items);
          if (live) setError(r.error ?? null);
        } catch (e) {
          if (live) setError(apiErrorMessage(e));
        } finally {
          if (live) setPending(false);
        }
      }
      if (!live || !ready) return;
      const ahead = shown.flatMap((s) =>
        Array.from({length: LOOKAHEAD}, (_, d) => ({video_id: s.video_id, frame_index: s.frame_index + d + 1})).filter(
          (a) => a.frame_index < (frameCounts[a.video_id] ?? 0) && !have.current.has(frameKey(a.video_id, a.frame_index)),
        ),
      );
      if (ahead.length) {
        const r = await query({predictionsQuery: {run_id: runId, items: ahead, priority: 'lookahead', client: CLIENT}}).unwrap().catch(() => null);
        if (r) store(r.items);
      }
    })();
    return () => {
      live = false;
    };
    // frameCounts is only read for bounds.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [prefs.runId, prefs.show, wantedKey, ready, query, refreshStrip]);

  const pointsFor = useCallback(
    (videoId: string, frameIndex: number | null) =>
      frameIndex === null || !prefs.runId || !prefs.show ? null : (points.get(frameKey(videoId, frameIndex)) ?? null),
    [points, prefs.runId, prefs.show],
  );

  const [acceptMutation] = useAcceptPredictionsMutation();
  const accept = useCallback(
    async (groupId: string, items: AcceptItem[], options?: {overwrite?: boolean}) => {
      if (!prefs.runId || !items.length) return null;
      try {
        return await acceptMutation({
          acceptRequest: {run_id: prefs.runId, group_id: groupId, items, min_confidence: prefs.minConfidence, overwrite: options?.overwrite ?? false},
        }).unwrap();
      } catch (e) {
        setError(apiErrorMessage(e));
        return null;
      }
    },
    [acceptMutation, prefs.runId, prefs.minConfidence],
  );

  const retry = useCallback(() => {
    if (!prefs.runId) return;
    startedFor.current = prefs.runId;
    setError(null);
    void startSession({startSessionRequest: {run_id: prefs.runId}});
  }, [prefs.runId, startSession]);

  return useMemo(
    () => ({prefs, setPrefs, session, pointsFor, pending, error: error ?? (session?.state === 'failed' ? (session.error ?? 'failed') : null), accept, retry}),
    [prefs, setPrefs, session, pointsFor, pending, error, accept, retry],
  );
}
