/** The backend event stream on the SDK WebSocket (03 §Jobs and events).
 *
 * One `TransportService` per app. SkellyClicker events arrive as the registered
 * `skellyclicker_event` kind; backend logs as the SDK's `log` kind and go to the SDK
 * `LogStore`. Events only invalidate or patch RTK Query caches: missed events after a
 * reconnect are recovered by refetching, never by replaying the socket.
 */
import {TransportService, type ApplicationKind} from '@freemocap/client';
import {LogStore} from '@freemocap/ui';
import {z} from 'zod';
import {api, addTagTypes, forgetProject, type Job, type MetricPoint, type RunRecord} from '../api/api';
import {websocketUrl} from './backend';
import {connectionChanged, type AppDispatch, type ConnectionStateName} from './store';

export const EventSchema = z.object({
  type: z.string(),
  ts: z.string(),
  topics: z.array(z.string()),
  job_id: z.string().nullish(),
  data: z.record(z.string(), z.unknown()).default({}),
});
export type BackendEvent = z.infer<typeof EventSchema>;

const skellyclickerEvent: ApplicationKind<BackendEvent> = {
  version: 1,
  parse: (message) => EventSchema.parse(message),
};

const kinds = {skellyclicker_event: skellyclickerEvent};

/** Topics every page needs; feature views add their own (e.g. `labels:<group_id>`). */
const BASE_TOPICS = ['jobs', 'project', 'videos'];

export class Live {
  readonly transport: TransportService<typeof kinds>;
  readonly logs = new LogStore({storageKey: 'skellyclicker.logs'});
  private topics = new Set(BASE_TOPICS);
  private started = false;

  constructor(private readonly dispatch: AppDispatch) {
    this.transport = new TransportService({url: websocketUrl(), kinds});
    this.transport.on('state-change', (state: ConnectionStateName) => {
      this.dispatch(connectionChanged(state));
      if (state === 'CONNECTED') {
        this.sendTopics();
        // Anything could have changed while we were away.
        this.dispatch(api.util.invalidateTags([...addTagTypes]));
      }
    });
    this.transport.subscribeToKind('skellyclicker_event', (event) => this.handle(event));
    this.transport.subscribeToLog((record) => this.logs.add(record));
    this.transport.subscribeToProtocolErrors((error) => console.error('[live] protocol error', error));
  }

  /** `logSession` is the backend's `LogHub` identity from `/api/health`. */
  async start(logSession: string): Promise<void> {
    if (this.started) return;
    this.started = true;
    await this.logs.beginSession(logSession);
    this.logs.start();
    this.transport.connect();
  }

  subscribe(topics: string[]): () => void {
    const added = topics.filter((t) => !this.topics.has(t));
    added.forEach((t) => this.topics.add(t));
    this.sendTopics();
    return () => {
      added.forEach((t) => this.topics.delete(t));
      this.transport.send({op: 'unsubscribe', topics: added});
    };
  }

  private sendTopics(): void {
    if (this.transport.getState() === 'CONNECTED') {
      this.transport.send({op: 'subscribe', topics: [...this.topics]});
    }
  }

  private handle(event: BackendEvent): void {
    const {dispatch} = this;
    switch (event.type) {
      case 'job.progress': {
        const {progress, message} = event.data as {progress: number | null; message: string};
        dispatch(
          api.util.updateQueryData('listJobs', {}, (jobs: Job[]) => {
            const job = jobs.find((j) => j.job_id === event.job_id);
            if (job) Object.assign(job, {progress, message});
          }),
        );
        break;
      }
      case 'job.state':
        dispatch(api.util.invalidateTags(['jobs']));
        break;
      case 'video.indexed':
      case 'video.relinked':
        dispatch(api.util.invalidateTags(['groups', 'videos']));
        break;
      case 'calibration.changed':
        dispatch(api.util.invalidateTags(['calibration', 'groups']));
        break;
      case 'labels.changed':
        dispatch(api.util.invalidateTags(['labels', 'groups']));
        break;
      case 'project.changed': // e.g. an import added keypoints
        dispatch(api.util.invalidateTags(['projects', 'labels', 'groups']));
        break;
      case 'run.metric': {
        // Append to the open run's metrics (fetched whole on mount and reconnect).
        const point = event.data as unknown as MetricPoint & {run_id: string};
        const {run_id: runId, ...metric} = point;
        dispatch(
          api.util.updateQueryData('getRunMetrics', {runId}, (points: MetricPoint[]) => {
            if ((points.at(-1)?.seq ?? 0) < metric.seq) points.push(metric);
          }),
        );
        break;
      }
      case 'run.progress': {
        const {run_id: runId, progress, message} = event.data as {run_id: string; progress: number | null; message: string};
        dispatch(
          api.util.updateQueryData('getRun', {runId}, (run: RunRecord) => {
            Object.assign(run, {progress, message});
          }),
        );
        break;
      }
      case 'run.created':
      case 'run.state':
      case 'run.warning':
        dispatch(api.util.invalidateTags(['runs', 'models']));
        break;
      case 'inference.session':
        dispatch(api.util.invalidateTags(['inference']));
        break;
      case 'predictions.saved':
        dispatch(api.util.invalidateTags(['predictionSummary']));
        break;
      case 'models.changed':
        dispatch(api.util.invalidateTags(['models']));
        break;
      case 'backends.changed':
        dispatch(api.util.invalidateTags(['backends']));
        break;
      case 'dataset.created':
      case 'dataset.exported':
        dispatch(api.util.invalidateTags(['datasets']));
        break;
      case 'project.closed':
        forgetProject(dispatch);
        break;
      case 'project.opened':
      case 'resync':
        dispatch(api.util.invalidateTags([...addTagTypes]));
        break;
      default:
        break;
    }
  }
}
