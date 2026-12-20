import {createContext, useContext, useEffect, useState, type ReactNode} from 'react';
import {useHealthQuery} from '../api/api';
import {Live} from './live';
import {store} from './store';

const LiveContext = createContext<Live | null>(null);

/** Owns the one event-stream connection; it starts once the backend's log session is known. */
export function LiveProvider({children}: {children: ReactNode}) {
  const [live] = useState(() => new Live(store.dispatch));
  const health = useHealthQuery();
  const session = health.data?.log_session;
  useEffect(() => {
    if (session) void live.start(session);
  }, [live, session]);
  return <LiveContext.Provider value={live}>{children}</LiveContext.Provider>;
}

export function useLive(): Live {
  const live = useContext(LiveContext);
  if (!live) throw new Error('useLive outside LiveProvider');
  return live;
}

/** Subscribe to event topics while a component is mounted. */
export function useLiveTopics(topics: string[]): void {
  const live = useLive();
  const key = topics.join('|');
  useEffect(() => live.subscribe(key ? key.split('|') : []), [live, key]);
}
