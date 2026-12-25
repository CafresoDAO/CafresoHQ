import { CafresoHQClient } from '../claude-client.jsx';
/* The page's own React; see the note at the top of views/canisters.jsx. */
const { useState, useEffect, useRef } = React;
import { Btn } from '../ui/primitives.jsx';
import { FilePreview, previewKind } from './ide.jsx';

/* COMPUTER: what coworkers are looking at and doing on this machine, as it
   happens. Every use of a computer tool leaves a record in the office
   (os_views.py). The list follows the newest one until the person picks one,
   and #computer/<record> opens one directly: the "See it" button beside a
   coworker's message goes there. */
const ICONS = { file: '📄', folder: '📁', command: '⌨️', page: '🌐', chain: '⛓', other: '🖥' };
const KIND_WORDS = { file: 'File', folder: 'Folder', command: 'Command', page: 'Web page', chain: 'Blockchain', other: 'Computer' };
const VERBS = {
  read_file: 'read', write_file: 'wrote', edit_file: 'changed', list_folder: 'opened', search_files: 'searched',
  run_command: 'ran', run_as_root: 'ran as root', show_person: 'wants to show you', open_on_desktop: 'opened on the desktop', blockchain_lookup: 'looked up',
};
const pickedFromHash = () => ((/^#computer\/([0-9a-f]{16})$/.exec(window.location.hash) || [])[1] || '');
const clock = (at) => new Date(at * 1000).toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' });

function Picture({ id, label }) {
  const [src, setSrc] = useState('');
  useEffect(() => {
    let url = '', gone = false;
    CafresoHQClient.computerPicture(id).then(blob => {
      if (gone || !blob) return;
      url = URL.createObjectURL(blob);
      setSrc(url);
    }).catch(() => {});
    return () => { gone = true; if (url) URL.revokeObjectURL(url); };
  }, [id]);
  return src ? <img className="cmp-picture" src={src} alt={label} /> : <p className="can-note">Opening the picture…</p>;
}

/* A web page a coworker built, working. Only after a click, because a page's own
   scripts run and may load things from the internet. The frame is closed off from
   the office, and files beside the page load too. */
function BuiltPage({ view }) {
  const [shown, setShown] = useState(0);          // 0 is closed; each load is a new number
  if (!shown) {
    return (
      <div className="cmp-page">
        <Btn variant="primary" onClick={() => setShown(1)}>Show the page</Btn>
        <p className="can-note">This runs the page {view.agent} built, closed off from your office.</p>
      </div>
    );
  }
  return (
    <div className="cmp-page">
      <div className="cmp-live"><FilePreview key={shown} nonce={shown} file={{ path: view.path, content: view.now, partial: view.partial }} /></div>
      <div className="cmp-live-acts">
        <Btn size="sm" onClick={() => setShown(shown + 1)}>Load again</Btn>
        <Btn size="sm" onClick={() => setShown(0)}>Close the page</Btn>
      </div>
    </div>
  );
}

function Detail({ view }) {
  const v = view;
  const local = v.url && /^https?:\/\/(localhost|127\.0\.0\.1)([:/]|$)/i.test(v.url);
  return (
    <article className="cmp-detail" aria-label={v.title}>
      <header className="cmp-detail-head">
        <span className="cmp-kind">{KIND_WORDS[v.kind] || KIND_WORDS.other}</span>
        <h3>{v.title}</h3>
        <p>{v.agent}, {clock(v.at)}{v.running ? ', still working' : v.alive ? ', still running' : v.failed ? ', did not work' : ''}</p>
        {v.where && v.where !== v.title ? <code className="cmp-where">{v.where}</code> : null}
      </header>
      {v.url ? (
        <div className="cmp-page">
          <a className="px-btn primary" href={v.url} target="_blank" rel="noopener noreferrer">Open {v.url} ↗</a>
          {local ? <p className="can-note">This is running on the Cafreso Linux desktop, so open it in the browser there.</p> : null}
        </div>
      ) : null}
      {v.command && v.command !== v.title ? <pre className="cmp-text">{v.command}</pre> : null}
      {v.gone ? <p className="can-note">The file can’t be shown now: {v.gone}.</p> : null}
      {v.picture ? <Picture id={v.id} label={v.title} /> : null}
      {v.now && v.path && previewKind(v.path) === 'html' ? <BuiltPage key={v.id} view={v} /> : null}
      {typeof v.now === 'string' ? <pre className="cmp-text" tabIndex={0} aria-label="The file as it is now">{v.now || '(empty file)'}</pre>
        : v.url || v.picture ? null
        : <pre className="cmp-text" tabIndex={0} aria-label="What came back">{v.text || (v.running ? 'Working…' : '(nothing came back)')}</pre>}
    </article>
  );
}

function ComputerView() {
  const [desk, setDesk] = useState(null);
  const [error, setError] = useState('');
  const [picked, setPicked] = useState(pickedFromHash);     // '' follows the newest
  const [view, setView] = useState(null);
  const [busy, setBusy] = useState('');
  const alive = useRef(true);

  const load = async () => {
    try {
      const d = await CafresoHQClient.computerDesk();
      if (alive.current) { setDesk(d); setError(''); }
    } catch (e) { if (alive.current) setError(e.message); }
  };
  useEffect(() => {
    alive.current = true;
    load();
    const t = setInterval(() => { if (!document.hidden) load(); }, 3000);
    const onHash = () => { const id = pickedFromHash(); if (id) setPicked(id); };
    window.addEventListener('hashchange', onHash);
    return () => { alive.current = false; clearInterval(t); window.removeEventListener('hashchange', onHash); };
  }, []);

  const views = (desk && desk.views) || [];
  const shown = picked || (views[0] && views[0].id) || '';
  useEffect(() => {
    if (!shown) { setView(null); return undefined; }
    let gone = false;
    const read = () => CafresoHQClient.computerView(shown)
      .then(v => { if (!gone) setView(v); })
      .catch(e => { if (!gone) setView({ id: shown, missing: e.message }); });
    read();
    const t = setInterval(() => { if (!document.hidden) read(); }, 4000);
    return () => { gone = true; clearInterval(t); };
  }, [shown]);

  const pick = (id) => {
    setPicked(id);
    try { window.history.replaceState(null, '', id ? '#computer/' + id : '#computer'); } catch (_e) { /* a sandboxed frame */ }
  };
  const act = async (key, fn) => {
    setBusy(key);
    try { await fn(); } catch (e) { setError(e.message); }
    setBusy('');
    load();
  };

  if (!desk) {
    return <div className="view-computer scroll-y"><p className={'can-note' + (error ? ' is-error' : '')} role="status">{error || 'Looking at the computer…'}</p></div>;
  }
  const trusted = Object.keys(desk.trusted || {});
  return (
    <div className="view-computer scroll-y">
      {error ? <p className="can-note is-error" role="alert">{error}</p> : null}
      {trusted.length || desk.kept.length ? (
        <section className="cmp-bar" aria-label="Full control">
          {trusted.map(name => (
            <div className="cmp-bar-row" key={name}>
              <span><strong>{name}</strong> has full control of this desktop</span>
              <Btn size="sm" loading={busy === 't' + name} onClick={() => act('t' + name, () => CafresoHQClient.computerTakeBack(name))}>Take it back</Btn>
            </div>
          ))}
          {desk.kept.map(k => (
            <div className="cmp-bar-row" key={k.id}>
              <span><strong>{k.name}</strong> is running, started by {k.agent}</span>
              <Btn size="sm" loading={busy === k.id} onClick={() => act(k.id, () => CafresoHQClient.computerStop(k.id))}>Stop</Btn>
            </div>
          ))}
        </section>
      ) : null}
      {views.length === 0 && !picked ? (
        <div className="empty-state">
          <div className="empty-title">Nothing on the computer yet</div>
          <div className="empty-sub">When a coworker opens a file, runs something or builds something here, you can watch it on this page.</div>
        </div>
      ) : (
        <div className="cmp-split">
          <div className="cmp-side">
            <label className="cmp-follow">
              <input type="checkbox" checked={!picked} onChange={e => pick(e.target.checked ? '' : shown)} /> Follow the latest
            </label>
            <ul className="cmp-list">
              {views.map(v => (
                <li key={v.id}>
                  <button type="button" className={'cmp-item' + (v.id === shown ? ' on' : '') + (v.failed ? ' failed' : '')}
                          aria-current={v.id === shown ? 'true' : undefined} onClick={() => pick(v.id)}>
                    <span aria-hidden="true">{ICONS[v.kind] || ICONS.other}</span>
                    <span className="cmp-item-words">
                      <span className="cmp-item-title">{v.title}</span>
                      <span className="cmp-item-who">{v.agent} {VERBS[v.tool] || 'used the computer'}, {clock(v.at)}{v.running ? ', working…' : v.failed ? ', did not work' : ''}</span>
                    </span>
                  </button>
                </li>
              ))}
            </ul>
          </div>
          {view && view.missing ? <p className="can-note cmp-detail">That is no longer here: {view.missing}.</p>
            : view ? <Detail view={view} /> : <p className="can-note cmp-detail">Opening…</p>}
        </div>
      )}
    </div>
  );
}

export { ComputerView };
