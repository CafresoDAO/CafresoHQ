/* What every app gets as `os`, and the hooks apps share.

   os.open('rooms', 'room_12')      open an app, optionally at a place inside it
   os.close('rooms')
   os.notify({ title, text, app, tone })   a short note in the corner and the notification list
   os.events                        newest last, kept to 500
   os.doors                         cards waiting for the person's yes
   os.answer(door, true|false)
   os.about                         { version, pieces, problems }
   os.has('rooms')                  is that piece running in this office?
   os.demo                          true in the clickable preview
   os.phone                         true on a narrow screen
   os.theme, os.setTheme('light'|'dark'|'auto')
   Added by the shell (cos_ui/shell/): os.openBar(text?), os.openTray(), os.tile(ids?),
   os.give(prompt, { coworker, room, project }) hands a job to a coworker,
   os.people and os.work (who is working, from /cos/work), os.spent, os.alerts.
*/
import { createContext, useContext, useEffect, useRef, useState, useCallback } from 'react';
import * as api from './api.js';

export const OSContext = createContext(null);
export const useOS = () => useContext(OSContext);

/* Load something from the office and keep it fresh.
   const { data, error, loading, reload } = useLoad('/cos/rooms', { every: 5000, on: 'room.' })
   `on` reloads when an event whose kind starts with it arrives. */
export function useLoad(path, { every = 0, on = '' } = {}) {
  const os = useOS();
  const [state, setState] = useState({ data: null, error: '', loading: true });
  const alive = useRef(true);
  const reload = useCallback(() => {
    if (!path) return Promise.resolve();
    return api.get(path).then(
      data => { if (alive.current) setState({ data, error: '', loading: false }); },
      e => { if (alive.current) setState(s => ({ data: s.data, error: e.message, loading: false })); });
  }, [path]);
  useEffect(() => { alive.current = true; reload(); return () => { alive.current = false; }; }, [reload]);
  useEffect(() => {
    if (!every) return undefined;
    const t = setInterval(reload, every);
    return () => clearInterval(t);
  }, [every, reload]);
  const lastId = os && os.events.length ? os.events[os.events.length - 1].id : '';
  const lastKind = os && os.events.length ? os.events[os.events.length - 1].kind : '';
  useEffect(() => {
    if (on && lastKind && on.split(',').some(p => lastKind.startsWith(p))) reload();
  }, [lastId]);   // eslint-disable-line react-hooks/exhaustive-deps
  return { ...state, reload };
}

/* Do something the person pressed. Shows what went wrong in words.
   const [run, busy] = useAction(); run(() => api.post(...), 'Room thrown away') */
export function useAction() {
  const os = useOS();
  const [busy, setBusy] = useState(false);
  const run = useCallback(async (fn, done) => {
    setBusy(true);
    try {
      const out = await fn();
      if (done) os.notify({ title: done, tone: 'good', quiet: true });
      return out;
    } catch (e) {
      os.notify({ title: 'That did not work', text: e.message, tone: 'bad' });
      return undefined;
    } finally { setBusy(false); }
  }, [os]);
  return [run, busy];
}

export function useMedia(query) {
  const [hit, setHit] = useState(() => window.matchMedia(query).matches);
  useEffect(() => {
    const m = window.matchMedia(query);
    const fn = () => setHit(m.matches);
    m.addEventListener('change', fn);
    return () => m.removeEventListener('change', fn);
  }, [query]);
  return hit;
}

export { api };
