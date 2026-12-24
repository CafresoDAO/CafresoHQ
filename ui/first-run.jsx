/* Getting started, on Home, until the first job is done.
   Three steps: the office runs, an AI answers, a job gets finished. The office
   checks the first by itself (first_run.py) and says so only as a tick, unless
   something is in the way, and then there is one button that fixes it. */
import { k, useStored } from '../app/storage.jsx';
const { useState, useEffect } = React;

/* Small enough for a free model, finished in one file, and something to look at. */
export const FIRST_JOB = 'Make me a one-page personal website in a single file called index.html. '
  + 'Put the styles inside the file and load nothing from the internet. Use friendly example text I can change later.';

/* What the access picked in the box means for this job. */
const FIRST_ACCESS = {
  ask: 'It asks for your yes before it writes anything.',
  auto: 'It writes the file without asking. You can undo it.',
  look: 'Access is set to Look only, so it cannot make one. Change that in the box above.',
};

const HOSTED = 'https://ai.cafreso.com/hq?enter=1';

const howLong = (s) => (s < 60 ? `${s} seconds` : `${Math.floor(s / 60)} min${s % 60 ? ` ${s % 60} s` : ''}`);

export function useSetup(api, mark) {
  const [setup, setSetup] = useState(null);
  const look = () => api('/agents/setup').then(setSetup).catch(() => {});   // an older office has no such page
  useEffect(() => { look(); }, [mark]);
  return [setup, look];
}

export function Step({ done, warn, title, children }) {
  return (
    <li aria-label={title + (done ? ', done' : '')} className={'fr-step' + (done ? ' is-done' : warn ? ' is-warn' : '')}>
      <span className="fr-mark" aria-hidden="true">{done ? '✓' : warn ? '!' : ''}</span>
      <div className="fr-body"><b>{title}</b>{children}</div>
    </li>
  );
}

export function FirstRun({ api, setup, onLook, ai, aiTitle, connect, extra = null, hasModel, picking, access, jobs, onStarted }) {
  const [busy, setBusy] = useState('');
  const [err, setErr] = useState('');
  const run = async (what, go) => {
    setBusy(what); setErr('');
    try { await go(); } catch (e) { setErr(e.message); }
    setBusy('');
  };
  const folder = (setup && setup.folder) || { ok: true };
  const running = jobs > 0;
  return (
    <section className="fr" aria-label="Getting started">
      <ol className="fr-steps">
        {setup && setup.local && (
          <Step done title="Your office runs on this computer">
            {setup.moved && <p className="hm-dim">Port 8787 was taken, so it moved to {setup.port} by itself.</p>}
            {!setup.desktop && !ai && <p className="hm-dim">Rather have it hosted? <a href={HOSTED} target="_blank" rel="noopener noreferrer">Open a hosted office ↗</a></p>}
          </Step>
        )}
        {!folder.ok && (
          <Step warn title="Jobs have nowhere to save their work">
            <p className="hm-dim">This computer did not let CafresoHQ use {folder.name || 'its folder'}.</p>
            {folder.canMove && (
              <button type="button" className="hm-btn primary" disabled={!!busy}
                onClick={() => run('folder', async () => { await api('/agents/setup/folder', {}); await onLook(); })}>
                {busy === 'folder' ? 'Moving…' : 'Use a CafresoHQ folder in my home folder'}</button>
            )}
          </Step>
        )}
        <Step done={!!ai && hasModel} title={!ai ? aiTitle : hasModel ? `${ai} is ready` : `Pick a model for ${ai}`}>
          {!ai ? connect : !hasModel && <p className="hm-dim">{picking ? 'Looking at which models it has…' : 'Open AI in the box above and pick one from the list.'}</p>}
        </Step>
        {ai && hasModel && extra}
        {!(jobs > 0 && !ai) && <Step title="Get a first job done">
          {ai && (running ? <p className="hm-dim">Working on it. Open it from the list of jobs.</p> : (
            <>
              <p className="hm-dim">A one-page website, made in a new folder. {FIRST_ACCESS[access]}</p>
              <button type="button" className="hm-btn primary" disabled={!!busy || !hasModel || access === 'look' || !folder.ok}
                onClick={() => run('job', () => onStarted(FIRST_JOB))}>{busy === 'job' ? 'Starting…' : 'Make my page'}</button>
            </>
          ))}
        </Step>}
      </ol>
      {err && <p className="hm-err" role="alert">{err}</p>}
    </section>
  );
}

/* Said once, under the box, after the first job. */
export function FirstRunDone({ setup, jobs }) {
  const [seen, setSeen] = useStored(k('firstRunDoneSeen'), false);
  if (seen || jobs !== 1 || !setup || setup.tookS == null) return null;
  return (
    <p className="fr-done" role="status">
      <span aria-hidden="true">✓</span>
      <span>You are set up.{setup.tookS < 3600 ? ` Your first job was done ${howLong(setup.tookS)} after you opened the office.` : ''}</span>
      <button type="button" className="hm-btn" onClick={() => setSeen(true)}>OK</button>
    </p>
  );
}
