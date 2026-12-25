/* Home — the one screen most work starts and ends on.
   Say what you want done, pick any AI and a folder, watch it work, say yes or
   no when it asks, see exactly which files changed, undo it if it is wrong.

   The work itself is the office's (workbench.py, POST /runs with a `driver`),
   so closing this page stops nothing: everything here is read back from the
   job's own log. */
import { k, useStored } from '../app/storage.jsx';
import { CafresoHQClient } from '../claude-client.jsx';
import { ConnectAI, settingsForAI } from '../ui/connect.jsx';
import { useAgentSignin } from '../ui/signin.jsx';
import { FirstRun, FirstRunDone, useSetup } from '../ui/first-run.jsx';
import { TurnOnSandbox } from '../ui/sandbox.jsx';
import { Modal } from '../modals/base.jsx';
import { HermesStep } from '../modals/hermes-import.jsx';
import { Board, NOW, UpNext, WhenForm, sayWhen, sendJob, tally } from './crew.jsx';
import { renderMarkdown } from './ide.jsx';

const { useState, useEffect, useRef, useMemo, useCallback } = React;

export async function api(path, body, method = 'POST') {
  let r;
  try {
    r = await fetch((window._API_BASE || '') + path, body === undefined
      ? { cache: 'no-store', credentials: 'include' }
      : { method, credentials: 'include', headers: { 'content-type': 'application/json' }, body: JSON.stringify(body) });
  } catch (_e) { throw new Error('Your office is not answering. Check it is running, then try again.'); }
  const doc = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(doc.error || 'The office could not do that. Try again.');
  return doc;
}

/* ── The AIs ─────────────────────────────────────────────────────────────────
   Every one is a row in the same list, with one word for how it stands. */
const AI = {
  'claude-code':   { name: 'Claude Code', how: 'Your Claude plan', order: 1, rules: 'Edits files in the folder. It cannot run commands here.' },
  codex:           { name: 'Codex', how: 'Your ChatGPT plan', order: 2, rules: 'Edits files and runs commands inside its own sandbox, without asking.' },
  gemini:          { name: 'Gemini command line', how: 'Your Google account', order: 3, rules: 'Edits files in the folder. It cannot run commands here.' },
  ollama:          { name: 'Ollama', how: 'On this computer, free', order: 4, local: 'Open Ollama and download a model, then look again.' },
  lmstudio:        { name: 'LM Studio', how: 'On this computer, free', order: 5, local: 'Open LM Studio, load a model and start its server, then look again.' },
  openrouter:      { name: 'OpenRouter', how: 'Hundreds of models, one key', order: 6, keyAt: 'https://openrouter.ai/keys' },
  'anthropic-api': { name: 'Claude', how: 'Anthropic API key', order: 7, keyAt: 'https://platform.claude.com/keys/api-keys' },
  openai:          { name: 'OpenAI', how: 'OpenAI API key', order: 8, keyAt: 'https://platform.openai.com/api-keys' },
  'gemini-api':    { name: 'Gemini', how: 'Google API key', order: 9, keyAt: 'https://aistudio.google.com/apikey' },
  groq:            { name: 'Groq', how: 'Groq API key', order: 10, keyAt: 'https://console.groq.com/keys' },
  custom:          { name: 'Another AI', how: 'Any OpenAI-compatible address', order: 11, address: true },
};
export function aiState(d) {
  const t = (d && d.detect) || {};
  if (d.kind === 'cli') {
    if (!t.installed) return { ok: false, word: 'Not installed' };
    if (t.probeError || t.refused) return { ok: false, word: 'Not working' };
    return t.authenticated ? { ok: true, word: 'Ready' } : { ok: false, word: 'Sign in' };
  }
  if (d.authMode === 'local-daemon') {
    if (t.version !== 'reachable') return { ok: false, word: 'Not running' };
    return Array.isArray(t.models) && !t.models.length ? { ok: false, word: 'No model yet' } : { ok: true, word: 'Ready' };
  }
  if (!t.authenticated) return { ok: false, word: d.authMode === 'custom' ? 'Add address' : 'Add key' };
  return t.version === 'reachable' ? { ok: true, word: 'Ready' } : { ok: false, word: 'Not answering', set: true };
}
export const aiLabel = (id) => (AI[id] || {}).name || id || 'AI';
export const shortModel = (m) => String(m || '').split('/').pop();

const ACCESS = [
  ['ask', 'Ask me first', 'You approve every file change and command.'],
  ['auto', 'Edit files', 'It changes files freely. You approve new commands.'],
  ['look', 'Look only', 'It reads and answers. Nothing changes.'],
];
const canUse = (driver, access) => access !== 'look' || driver !== 'gemini';

const IDEAS = [
  ['Research a question', 'Research this on the web. Read the best sources, compare them, and write what you find in report.md, with a link for every claim. The question: ', 'auto'],
  ['Build a page', 'Build a one-page website for ', 'auto'],
  ['Fix a bug', 'Find and fix this bug, then run the tests: ', 'ask'],
  ['Explain a project', 'Read this project and explain how it works, what matters most, and what you would fix first.', 'look'],
];

function useOutside(ref, on, close) {
  useEffect(() => {
    if (!on) return undefined;
    const down = (e) => { if (ref.current && !ref.current.contains(e.target)) close(); };
    const key = (e) => { if (e.key === 'Escape') { e.stopPropagation(); close(); } };
    document.addEventListener('mousedown', down);
    document.addEventListener('keydown', key, true);
    return () => { document.removeEventListener('mousedown', down); document.removeEventListener('keydown', key, true); };
  }, [on]);
}

function Menu({ label, value, title, warn, children, wide }) {
  const [open, setOpen] = useState(false);
  const ref = useRef(null), button = useRef(null), pop = useRef(null);
  useOutside(ref, open, () => setOpen(false));
  /* Opened with the keyboard or not, the keyboard goes in with it, and comes
     back to the button when it closes instead of falling to the page. */
  useEffect(() => {
    if (!open) return undefined;
    if (pop.current) {       // the last button's menu would run off the side of the window
      const over = pop.current.getBoundingClientRect().right - (document.documentElement.clientWidth - 12);
      if (over > 0) pop.current.style.marginLeft = `${-over}px`;
    }
    const first = pop.current && pop.current.querySelector('.on:not(:disabled), button:not(:disabled), select, input');
    if (first) first.focus({ preventScroll: true });
    return () => {
      const at = document.activeElement;
      if (button.current && (!at || at === document.body || !at.isConnected)) button.current.focus({ preventScroll: true });
    };
  }, [open]);
  /* Arrow keys walk the choices, as in any menu. In the When form they set the time. */
  const walk = (e) => {
    if ((e.key !== 'ArrowDown' && e.key !== 'ArrowUp') || e.target.closest('.hm-when')) return;
    const all = [...pop.current.querySelectorAll('button:not(:disabled), input')];
    const next = all[all.indexOf(document.activeElement) + (e.key === 'ArrowDown' ? 1 : -1)];
    if (next) { e.preventDefault(); next.focus(); }
  };
  return (
    <div className="hm-menu" ref={ref}>
      <button ref={button} type="button" className={'hm-pick' + (warn ? ' warn' : '')} aria-haspopup="dialog" aria-expanded={open}
        title={title} onClick={() => setOpen(o => !o)}>
        <span className="hm-pick-k">{label}</span><span className="hm-pick-v">{value}</span><span aria-hidden="true">▾</span>
      </button>
      {open && <div className={'hm-pop' + (wide ? ' wide' : '')} role="dialog" aria-label={label} ref={pop} onKeyDown={walk}>{children(() => setOpen(false))}</div>}
    </div>
  );
}

/* One AI's key or address. The key goes to the office and is never read back. */
function KeyForm({ id, onSaved, isSet }) {
  const meta = AI[id] || {};
  const [key, setKey] = useState(''), [url, setUrl] = useState('');
  const [busy, setBusy] = useState(false), [err, setErr] = useState('');
  const form = useRef(null);
  useEffect(() => { if (form.current) form.current.scrollIntoView({ block: 'nearest' }); }, []);
  const save = async (e) => {
    e.preventDefault();
    setBusy(true); setErr('');
    try {
      const r = await api('/agent/key', { driver: id, key: key.trim(), baseUrl: url.trim() });
      if (!r.reachable) setErr(meta.address ? 'Saved, but nothing answered at that address. Check it ends in /v1.'
        : 'Saved, but it was not accepted. Check the whole key was pasted.');
      setKey('');
      await onSaved(r.reachable);
    } catch (x) { setErr(x.message); }
    setBusy(false);
  };
  return (
    <form ref={form} className="hm-key" onSubmit={save}>
      {meta.address && <input aria-label="Address" placeholder="https://api.example.com/v1" value={url} onChange={e => setUrl(e.target.value)} required />}
      <input aria-label={meta.name + ' key'} type="password" autoComplete="off" spellCheck={false} required={!meta.address}
        placeholder={meta.address ? 'Key, if it needs one' : 'Paste the key'} value={key} onChange={e => setKey(e.target.value)} />
      <div className="hm-row">
        <button className="hm-btn primary" disabled={busy}>{busy ? 'Checking…' : isSet ? 'Replace' : 'Connect'}</button>
        {meta.keyAt && <a href={meta.keyAt} target="_blank" rel="noopener noreferrer">Get a key ↗</a>}
      </div>
      {err && <p className="hm-err" role="alert">{err}</p>}
    </form>
  );
}

function AIPicker({ ais, choice, setChoice, refresh, onSignIn, close }) {
  const [openId, setOpenId] = useState('');
  const [models, setModels] = useState(null);
  const [find, setFind] = useState('');
  useEffect(() => {
    let live = true;
    setModels(null); setFind('');
    if (!choice.driver || (AI[choice.driver] || {}).rules) { setModels([]); return undefined; }
    api('/agent/models?driver=' + encodeURIComponent(choice.driver))
      .then(r => { if (live) setModels(r.models || []); }).catch(() => { if (live) setModels([]); });
    return () => { live = false; };
  }, [choice.driver]);
  const ready = ais.filter(a => a.state.ok), rest = ais.filter(a => !a.state.ok);
  const shown = (models || []).filter(m => m.toLowerCase().includes(find.toLowerCase())).slice(0, 60);
  return (
    <>
      {ready.length > 0 && <div className="hm-sec">Ready</div>}
      {ready.map(a => (
        <button type="button" key={a.id} className={'hm-ai' + (a.id === choice.driver ? ' on' : '')} aria-pressed={a.id === choice.driver}
          onClick={() => setChoice({ driver: a.id, model: '' })}>
          <span className="hm-dot ok" aria-hidden="true" /><b>{aiLabel(a.id)}</b><span className="hm-dim">{(AI[a.id] || {}).how}</span>
        </button>
      ))}
      {ready.some(a => a.id === choice.driver) && !(AI[choice.driver] || {}).rules && (
        <div className="hm-models">
          <div className="hm-sec">Model</div>
          {models === null ? <p className="hm-dim">Looking…</p> : (<>
            <input aria-label="Find or type a model" placeholder={models.length ? 'Find a model' : 'Type the model’s name'} value={find}
              onChange={e => setFind(e.target.value)}
              onKeyDown={e => { if (e.key === 'Enter' && find.trim()) { e.preventDefault(); setChoice({ ...choice, model: shown[0] || find.trim() }); close(); } }} />
            <div className="hm-list">
              {shown.map(m => (
                <button type="button" key={m} className={m === choice.model ? 'on' : ''} onClick={() => { setChoice({ ...choice, model: m }); close(); }}>{m}</button>
              ))}
              {find.trim() && !shown.length && <button type="button" onClick={() => { setChoice({ ...choice, model: find.trim() }); close(); }}>Use “{find.trim()}”</button>}
            </div>
          </>)}
        </div>
      )}
      {rest.length > 0 && <div className="hm-sec">Add another</div>}
      {rest.map(a => {
        const meta = AI[a.id] || {};
        return (
          <div key={a.id}>
            <button type="button" className="hm-ai" aria-expanded={openId === a.id}
              onClick={() => { if (a.kind === 'cli') { close(); onSignIn(); } else setOpenId(openId === a.id ? '' : a.id); }}>
              <span className="hm-dot" aria-hidden="true" /><b>{aiLabel(a.id)}</b><span className="hm-dim">{meta.how}</span><span className="hm-word">{a.state.word}</span>
            </button>
            {openId === a.id && (meta.local
              ? <p className="hm-help">{meta.local} <button type="button" className="hm-link" onClick={refresh}>Look again</button></p>
              : <KeyForm id={a.id} isSet={a.state.set} onSaved={async (ok) => { await refresh(); if (ok) setChoice({ driver: a.id, model: '' }); }} />)}
          </div>
        );
      })}
    </>
  );
}

export const baseName = (p) => String(p || '').split(/[\\/]/).filter(Boolean).pop() || '';

function FolderPicker({ cwd, setCwd, projects, close }) {
  const [at, setAt] = useState(null), [err, setErr] = useState('');
  const go = async (path) => {
    setErr('');
    try { setAt(await api('/fs/browse?path=' + encodeURIComponent(path || ''))); } catch (e) { setErr(e.message); }
  };
  const pick = (p) => { setCwd(p); close(); };
  if (at) {
    const dirs = (at.entries || []).filter(e => e.type === 'dir' && !e.name.startsWith('.'));
    return (
      <>
        <div className="hm-sec">{baseName(at.path)}</div>
        <div className="hm-list">
          {at.parent && at.parent !== at.path && <button type="button" onClick={() => go(at.parent)}>↑ Up</button>}
          {dirs.map(d => <button type="button" key={d.path} onClick={() => go(d.path)}>📁 {d.name}</button>)}
          {!dirs.length && <p className="hm-dim">No folders in here.</p>}
        </div>
        {err && <p className="hm-err" role="alert">{err}</p>}
        <div className="hm-row hm-pad"><button type="button" className="hm-btn primary" onClick={() => pick(at.path)}>Use this folder</button>
          <button type="button" className="hm-btn" onClick={() => setAt(null)}>Back</button></div>
      </>
    );
  }
  const own = (projects || []).filter(p => p && p.path);
  return (
    <>
      <button type="button" className={'hm-ai' + (!cwd ? ' on' : '')} onClick={() => pick('')}><b>New folder</b><span className="hm-dim">Made for this job</span></button>
      {own.length > 0 && <div className="hm-sec">Your projects</div>}
      {own.slice(0, 12).map(p => (
        <button type="button" key={p.id || p.path} className={'hm-ai' + (cwd === p.path ? ' on' : '')} title={p.path} onClick={() => pick(p.path)}><b>{p.name || baseName(p.path)}</b></button>
      ))}
      <button type="button" className="hm-ai" onClick={() => go('')}><b>Choose a folder…</b></button>
      {err && <p className="hm-err" role="alert">{err}</p>}
    </>
  );
}

/* ── The box ─────────────────────────────────────────────────────────────── */
/* What was typed but not sent, kept while you look at something else. */
const DRAFT = 'cafresohq-home-draft:';
const readDraft = (id) => { try { return sessionStorage.getItem(DRAFT + id) || ''; } catch (_e) { return ''; } };
const keepDraft = (id, text) => { try { if (text) sessionStorage.setItem(DRAFT + id, text); else sessionStorage.removeItem(DRAFT + id); } catch (_e) { /* private mode: only the draft is lost */ } };

/* An example gives a start to an empty box. It never wipes what is in it. */
export function withIdea(typed, idea) {
  const old = IDEAS.find(i => typed.startsWith(i[1]));
  const own = (old ? typed.slice(old[1].length) : typed).trim();
  if (!own) return idea;
  return /\s$/.test(idea) ? idea + own : idea + '\n\n' + own;
}

function Composer({ hasCrew, ais, looked, choice, setChoice, refresh, onSignIn, projects, agents, continuing, onStarted, onLined, seed, newAccess, setNewAccess }) {
  const slot = continuing ? continuing.id : 'new';
  const [text, setText] = useState(() => readDraft(slot));
  useEffect(() => { keepDraft(slot, text); }, [slot, text]);
  const [cwd, setCwd] = useState('');
  /* What you picked for new jobs is remembered. What an example or an older
     job came with holds for this one box only: looking at a job that edits
     freely must not make the next one do so. */
  const [once, setOnce] = useState('');
  const access = once || (continuing ? 'ask' : newAccess);
  const setAccess = (a) => { if (continuing) setOnce(a); else { setOnce(''); setNewAccess(a); } };
  const [agentId, setAgentId] = useStored(k('homeCoworker'), '');
  const coworker = (agents || []).find(a => a.id === agentId);
  const [busy, setBusy] = useState(false), [err, setErr] = useState('');
  const [when, setWhen] = useState(NOW);
  const going = !!continuing && continuing.going;      // then this waits for it to end
  const box = useRef(null);
  useEffect(() => { if (seed) { setText(t => withIdea(t, seed.text)); if (canUse(choice.driver, seed.access)) setOnce(seed.access); if (box.current) box.current.focus(); } }, [seed]);
  useEffect(() => { if (continuing && ['ask', 'auto', 'look'].includes(continuing.access)) setOnce(continuing.access); }, [continuing && continuing.id]);
  const real = canUse(choice.driver, access) ? access : 'auto';
  const picked = ais.find(a => a.id === choice.driver && a.state.ok);
  const needsModel = picked && !(AI[choice.driver] || {}).rules && !choice.model;

  const send = async () => {
    if (!text.trim() || busy) return;
    if (!picked) { setErr('Pick an AI first.'); return; }
    if (needsModel) { setErr('Pick a model first.'); return; }
    setBusy(true); setErr('');
    try {
      const r = await sendJob({ prompt: text.trim(), driver: choice.driver, model: choice.model, access: real,
        ...(continuing ? { continueFrom: continuing.id } : { cwd, ...(coworker ? { agentId, agentName: coworker.name } : {}) }) }, continuing ? NOW : when);
      setText(''); keepDraft(slot, ''); setOnce(o => (continuing ? o : '')); setWhen(NOW);
      if (r.id) onStarted(r.id); else onLined();
    } catch (e) { setErr(e.message); }
    setBusy(false);
  };
  return (
    <div className="hm-box">
      <textarea ref={box} rows={continuing ? 2 : 4} value={text} aria-label={continuing ? 'Follow up' : 'What do you want done?'}
        placeholder={going ? 'What comes next? It starts when this is done, with any AI you pick' : continuing ? 'Ask for a change, or what comes next' : 'Describe it in your own words'}
        onChange={e => setText(e.target.value)}
        onKeyDown={e => { if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) { e.preventDefault(); send(); } }} />
      <div className="hm-bar">
        <Menu wide label="AI" warn={looked && (!picked || needsModel)} title="Which AI does the work"
          value={!looked ? 'Looking…' : picked ? aiLabel(choice.driver) + (choice.model ? ' · ' + shortModel(choice.model) : needsModel ? ' · pick a model' : '') : 'Pick an AI'}>
          {close => <AIPicker {...{ ais, choice, setChoice, refresh, onSignIn, close }} />}
        </Menu>
        {!continuing && (
          <Menu label="Folder" value={cwd ? baseName(cwd) : 'New folder'} title={cwd || 'A new folder is made for this job'}>
            {close => <FolderPicker {...{ cwd, setCwd, projects, close }} />}
          </Menu>
        )}
        {!continuing && (agents || []).length > 0 && (
          <Menu label="As" value={coworker ? coworker.name : 'Anyone'} title="Whose memory, skills and connectors it uses">
            {close => [{ id: '', name: 'Anyone' }, ...agents].map(a => (
              <button type="button" key={a.id} aria-pressed={a.id === (coworker ? agentId : '')} className={'hm-ai' + (a.id === (coworker ? agentId : '') ? ' on' : '')}
                onClick={() => { setAgentId(a.id); close(); }}><b>{a.name}</b><span className="hm-dim">{a.id ? a.role : 'No coworker in particular'}</span></button>
            ))}
          </Menu>
        )}
        <Menu label="Access" value={(ACCESS.find(a => a[0] === real) || [])[1]} title="What it may do without asking">
          {close => (<>
            {ACCESS.map(([id, name, line]) => {
              const can = canUse(choice.driver, id);
              return (
                <button type="button" key={id} disabled={!can} className={'hm-ai tall' + (id === real ? ' on' : '')} onClick={() => { setAccess(id); close(); }}>
                  <b>{name}</b><span className="hm-dim">{!can ? `${aiLabel(choice.driver)} cannot be held to this.`
                    : id === 'auto' && (AI[choice.driver] || {}).rules || line}</span>
                </button>
              );
            })}
          </>)}
        </Menu>
        {/* An office too old for /crew would start a "later" job at once. */}
        {!continuing && hasCrew && (
          <Menu wide label="When" value={sayWhen(when) + (when.until ? `, until ${when.until}` : '')} title="Start now, later, or again and again">
            {() => <WhenForm {...{ when, setWhen, access: real, ownRules: real !== 'ask' && !!(AI[choice.driver] || {}).rules }} />}
          </Menu>
        )}
        <button type="button" className="hm-btn primary hm-go" disabled={!text.trim() || busy} onClick={send}>{busy ? 'Starting…' : going ? 'Line up' : continuing ? 'Send' : when.kind === 'now' ? 'Start' : 'Schedule'}</button>
      </div>
      {err && <p className="hm-err" role="alert">{err}</p>}
    </div>
  );
}

/* ── One job ─────────────────────────────────────────────────────────────── */
const DID = {
  ask_helpers: 'Asked helpers', hand_off: 'Handed on', list_files: 'Looked in', read_file: 'Read', search_files: 'Searched for', write_file: 'Wrote', edit_file: 'Edited', run_command: 'Ran', put_online: 'Put online',
  recall: 'Looked back for', read_note: 'Read its note', remember: 'Will remember:', rewrite_memory: 'Tidied its memory', use_skill: 'Opened its skill', save_skill: 'Wrote the skill', find_tool: 'Looked for a tool to',
  Read: 'Read', Write: 'Wrote', Edit: 'Edited', MultiEdit: 'Edited', Glob: 'Looked for', Grep: 'Searched for', Bash: 'Ran', WebFetch: 'Opened', WebSearch: 'Searched the web for',
  web_search: 'Searched the web for', read_page: 'Opened',
};
/* No result yet is not done yet, and may be waiting on a yes. */
const DOING = { ask_helpers: 'Asking helpers', write_file: 'Write', edit_file: 'Edit', run_command: 'Run', put_online: 'Put online', Write: 'Write', Edit: 'Edit', MultiEdit: 'Edit', Bash: 'Run' };
export const verb = (s) => {
  const name = s.name.replace(/^mcp__cafreso-office__/, ''), [app, tool] = name.split('__');
  return (s.text === undefined && DOING[name]) || DID[name] || (tool ? `${app}: ${tool.replace(/_/g, ' ')}` : name);
};
const STATUS = { running: 'Working', done: 'Done', error: 'Stopped', cancelled: 'Stopped by you', out_of_turns: 'Out of steps', interrupted: 'Interrupted' };
export const statusOf = (r) => (r.waiting ? 'Needs you' : STATUS[r.status] || r.status);
export const toneOf = (r) => (r.waiting ? 'wait' : r.status === 'running' ? 'run' : r.status === 'done' ? 'ok' : r.status === 'cancelled' ? '' : 'bad');

function DiffText({ text }) {
  return (
    <pre className="hm-diff">{String(text || '').split('\n').map((l, i) => (
      <span key={i} className={l[0] === '+' ? 'add' : l[0] === '-' ? 'del' : l.startsWith('@@') ? 'at' : ''}>{l + '\n'}</span>
    ))}</pre>
  );
}

function Steps({ steps }) {
  const [open, setOpen] = useState(false);
  const last = steps[steps.length - 1];
  const failed = steps.filter(s => s.ok === false).length;
  return (
    <div className="hm-steps">
      <button type="button" aria-expanded={open} onClick={() => setOpen(o => !o)}>
        <span aria-hidden="true">{open ? '▾' : '▸'}</span>
        <span className="hm-one">{steps.length === 1 ? `${verb(last)} ${last.arg}` : `${steps.length} steps · ${verb(last)} ${last.arg}`}</span>
        {failed > 0 && <span className="hm-dim">{failed} did not work</span>}
      </button>
      {open && steps.map((s, i) => (
        <details key={i} className={s.ok === false ? 'bad' : ''}>
          <summary>{verb(s)} <code>{s.arg}</code></summary>
          {s.text != null && <pre>{s.text}</pre>}
        </details>
      ))}
    </div>
  );
}

function Ask({ ev, onAnswer }) {
  const [busy, setBusy] = useState(false), [why, setWhy] = useState(''), [err, setErr] = useState('');
  const [reach, setReach] = useState(ev.reach);
  const say = async (decision) => {
    setBusy(true); setErr('');
    try { await api('/approvals/external/decide', { id: ev.id, decision, reason: decision === 'deny' ? why.trim() : '' }); onAnswer(); }
    catch (e) { setErr(e.message); setBusy(false); }
  };
  const cmd = ev.name === 'run_command', join = ev.name === 'bring_in', online = ['put_online', 'read_page'].includes(ev.name);
  return (
    <div className="hm-ask" role="group" aria-label="Needs your yes">
      <b>{online ? `${ev.arg}?` : cmd ? 'Run this command?' : ev.title ? ev.title + '?' : join ? `Bring ${ev.arg} into this job?` : `${/^@@ -0,0 /.test(ev.detail) ? 'Create' : 'Change'} ${ev.arg}?`}</b>
      {cmd || online || ev.title ? <pre className="hm-cmd">{ev.detail}</pre> : join ? <p>{ev.detail}</p> : <DiffText text={ev.detail} />}
      {cmd && <p className="hm-dim">{reach} A yes also covers this exact command again in this job.</p>}
      {cmd && <TurnOnSandbox onChange={s => setReach(s.reach)} />}
      <div className="hm-row">
        <button type="button" className="hm-btn primary" disabled={busy} onClick={() => say('allow')}>Yes, do it</button>
        <button type="button" className="hm-btn" disabled={busy} onClick={() => say('deny')}>No</button>
        <input aria-label="Tell it what to do instead" placeholder="If no: what should it do instead?" value={why} onChange={e => setWhy(e.target.value)}
          onKeyDown={e => { if (e.key === 'Enter' && why.trim() && !busy) say('deny'); }} />
      </div>
      {err && <p className="hm-err" role="alert">{err}</p>}
    </div>
  );
}

/* A page the job made, to look at. It is a model's page, so it gets a frame of
   its own with no way into the office. */
function SeePage({ run, path }) {
  const [html, setHtml] = useState(null), [err, setErr] = useState('');
  useEffect(() => {
    let live = true;
    fetch((window._API_BASE || '') + '/fs/file?path=' + encodeURIComponent(run.cwd + '/' + path), { cache: 'no-store', credentials: 'include' })
      .then(r => (r.ok ? r.text() : Promise.reject(new Error('gone'))))
      .then(t => { if (live) setHtml(t); }).catch(() => { if (live) setErr('That page is not there any more.'); });
    return () => { live = false; };
  }, []);
  if (err) return <p className="hm-err" role="alert">{err}</p>;
  return html === null ? <p className="hm-dim">Opening…</p> : <iframe className="hm-page" title={'Page: ' + path} sandbox="allow-scripts" srcDoc={html} />;
}

function Changes({ run, live, onUndone }) {
  const [page, setPage] = useState('');
  const [open, setOpen] = useState(''), [doc, setDoc] = useState(null), [sure, setSure] = useState(false), [note, setNote] = useState('');
  useEffect(() => { let on = true; api(`/runs/${run.id}/changes`).then(d => { if (on) setDoc(d); }).catch(() => {}); return () => { on = false; }; }, [run.id]);
  const files = run.changes;
  if (!files.length) return null;
  const undone = doc && doc.undone;
  const pages = undone ? [] : files.filter(f => f.status !== 'deleted' && /\.html?$/i.test(f.path));
  const main = (pages.find(f => /^index\.html?$/i.test(f.path)) || pages[0] || {}).path;
  const undo = async () => {
    setSure(false);
    try {
      const r = await api(`/runs/${run.id}/undo`, {});
      setDoc(d => ({ ...(d || { files: [] }), undone: r.undone !== false }));
      setNote(r.kept.length ? `Put back, except ${r.kept.join(', ')}: changed again since, or too big to keep a copy of.` : '');
      onUndone();
    } catch (e) { setNote(e.message); }
  };
  return (
    <div className="hm-changes">
      <div className="hm-changes-top">
        <b>{files.length} {files.length === 1 ? 'file' : 'files'} changed</b>
        <span className="hm-grow" />
        {main && <button type="button" className="hm-btn primary" aria-expanded={page === main} onClick={() => setPage(page === main ? '' : main)}>{page === main ? 'Hide the page' : 'See the page'}</button>}
        {undone ? <span className="hm-dim">Undone</span>
          : !doc || !doc.files.some(f => f.undoable) ? null
          : sure ? <><span>Put every file back?</span><button type="button" className="hm-btn danger" onClick={undo}>Undo</button><button type="button" className="hm-btn" onClick={() => setSure(false)}>Keep</button></>
          : <button type="button" className="hm-btn" disabled={live} onClick={() => setSure(true)}>Undo all</button>}
      </div>
      {main && page === main && <SeePage key={main} run={run} path={main} />}
      {files.slice(0, 200).map(f => {
        const d = doc && doc.files.find(x => x.path === f.path);
        return (
          <div key={f.path}>
            <button type="button" className="hm-file" aria-expanded={open === f.path} onClick={() => setOpen(open === f.path ? '' : f.path)}>
              <span className={'hm-tag ' + f.status}>{{ added: 'New', edited: 'Edited', deleted: 'Deleted' }[f.status]}</span>
              <span className="hm-one">{f.path}</span><span className="add">+{f.adds}</span><span className="del">−{f.dels}</span>
            </button>
            {open === f.path && (d && d.diff != null ? <><DiffText text={d.diff} />{d.cut && <p className="hm-dim">The rest of this diff is not shown.</p>}</>
              : <p className="hm-dim">This file cannot be shown as text.</p>)}
          </div>
        );
      })}
      {run.partial && <p className="hm-dim">This folder is large, so the office may not have caught every change or kept every original.</p>}
      {note && <p className="hm-dim" role="status">{note}</p>}
    </div>
  );
}

/* The log as things to read: words, a run of steps, a question. */
function blocksOf(events) {
  const out = [];
  let steps = null, plan = null;
  const answered = new Set(events.filter(e => e.type === 'approval_done').map(e => e.id));
  for (const e of events) {
    if (e.type === 'reply') { if (e.text) { steps = null; out.push({ kind: 'text', text: e.text }); } }
    else if (e.type === 'plan') plan = e.steps;
    else if (e.type === 'note') { steps = null; out.push({ kind: 'note', text: e.text }); }
    else if (e.type === 'tool') { if (!steps) { steps = { kind: 'steps', steps: [] }; out.push(steps); } steps.steps.push({ name: e.name, arg: e.arg, at: e.at }); }
    else if (e.type === 'tool_result') { const s = steps && steps.steps.filter(x => x.text === undefined)[0]; if (s) { s.text = e.text; s.ok = e.ok; } }
    else if (e.type === 'approval' && !answered.has(e.id)) out.push({ kind: 'ask', ev: e });
  }
  const tail = steps && steps.steps[steps.steps.length - 1];
  return { blocks: out, plan, doing: tail && tail.text === undefined ? tail : null };
}

/* A command can take an hour. Say which one, and for how long, so it never
   looks like nothing is happening. */
function working(step) {
  if (!step) return 'Working…';
  const min = Math.floor((Date.now() - step.at) / 60000);
  return `${{ run_command: 'Running', Bash: 'Running' }[step.name] || 'Working on'} ${step.arg}${min > 0 ? ` · ${min} min` : ''}`;
}

/* A model's words are not a page. A picture address in them would be fetched
   the moment it was drawn, which hands whatever is in the address to that
   server, so pictures become links; links open beside the app, never over it. */
const Words = React.memo(({ text }) => (
  <div className="hm-text"
    onClick={e => {
      const a = e.target.closest && e.target.closest('a');
      if (!a) return;
      e.preventDefault();
      const to = a.getAttribute('href') || '';
      if (/^https?:\/\//i.test(to)) window.open(to, '_blank', 'noopener,noreferrer');
    }}
    dangerouslySetInnerHTML={{ __html: renderMarkdown(String(text).replace(/!\[/g, '[')) }} />
));

/* The same AI, in the same folder, told what it had got through. */
function CarryOn({ run, onStarted }) {
  const [busy, setBusy] = useState(false), [err, setErr] = useState('');
  const go = async () => {
    setBusy(true); setErr('');
    try { onStarted((await api('/runs', { continueFrom: run.id, prompt: 'Carry on from where you stopped, and finish the job.' })).id); }
    catch (e) { setErr(e.message); setBusy(false); }
  };
  return (
    <div className="hm-row">
      <button type="button" className="hm-btn primary" disabled={busy} onClick={go}>{busy ? 'Starting…' : 'Carry on'}</button>
      {err && <p className="hm-err" role="alert">{err}</p>}
    </div>
  );
}

function Turn({ data, onAnswer, live, onUndone, onCarryOn }) {
  const { run, events, partial } = data;
  const full = (events[0] && events[0].prompt) || run.prompt;
  const { blocks, plan, doing } = useMemo(() => blocksOf(events), [events]);
  const going = run.status === 'running';
  return (
    <>
      {run.via && run.via.round > 1 ? <div className="hm-by">Night shift, round {run.via.round}</div>
        : <div className="hm-you">{run.via && run.via.kind === 'agent' && <b>{run.via.name} handed this on: </b>}{full}</div>}
      <div className="hm-by">{aiLabel(run.driver)}{run.model ? ' · ' + shortModel(run.model) : ''}</div>
      {plan && <ul className="hm-plan" aria-label="Plan">{plan.map((s, i) => <li key={i} className={s.done ? 'done' : ''}><span aria-hidden="true">{s.done ? '✓' : '○'}</span>{s.text}</li>)}</ul>}
      {blocks.map((b, i) => b.kind === 'text' ? <Words key={i} text={b.text} />
        : b.kind === 'steps' ? <Steps key={i} steps={b.steps} />
        : b.kind === 'note' ? <p key={i} className="hm-dim">{b.text}</p>
        : going ? <Ask key={b.ev.id} ev={b.ev} onAnswer={onAnswer} /> : null)}
      {going && partial && <div className="hm-text"><p>{partial.replace(/```(tool|json)?[\s\S]*$/, '')}</p></div>}
      {going && !run.waiting && <p className="hm-working" role="status"><span className="hm-dot run" aria-hidden="true" /><span className="hm-one">{working(doing)}</span></p>}
      {run.error && <p className="hm-err">{run.error}</p>}
      {run.warning && <p className="hm-dim">{run.warning}</p>}
      {onCarryOn && ['interrupted', 'out_of_turns'].includes(run.status) && <CarryOn run={run} onStarted={onCarryOn} />}
      {run.status === 'cancelled' && <p className="hm-dim">You stopped this.</p>}
      {!going && <Changes run={run} live={live} onUndone={onUndone} />}
      {!going && tally(run) && <p className="hm-dim">{tally(run)}</p>}
    </>
  );
}

function JobPage({ id, composer, crew, next, onOpen, onBack, onChanged, onStarted }) {
  const [turns, setTurns] = useState([]);
  const [err, setErr] = useState('');
  const [nonce, setNonce] = useState(0);
  const stick = useRef(true), scroller = useRef(null);

  /* The job and the ones it continued. Finished ones never change again. */
  useEffect(() => {
    let live = true, timer = 0;
    const seen = new Map();
    const tick = async () => {
      try {
        const chain = [];
        let at = id;
        while (at && chain.length < 40) {
          let have = seen.get(at);
          if (!have || have.run.status === 'running') {
            const from = have ? have.events.length - 1 : -1;
            const r = await api(`/runs/${at}?after=${from}`);
            have = { run: r.run, partial: r.partial, events: have ? (r.events.length ? have.events.concat(r.events) : have.events) : r.events };
            seen.set(at, have);
          }
          chain.unshift(have);
          at = have.run.continues;
        }
        if (!live) return;
        setTurns(chain); setErr('');
        const going = chain[chain.length - 1].run.status === 'running';
        if (going) timer = setTimeout(tick, document.hidden ? 4000 : 800);
      } catch (e) { if (live) { setErr(e.message); timer = setTimeout(tick, 4000); } }
    };
    tick();
    return () => { live = false; clearTimeout(timer); };
  }, [id, nonce]);

  useEffect(() => { if (stick.current && scroller.current) scroller.current.scrollTop = scroller.current.scrollHeight; }, [turns]);
  const mark = turns.length ? turns[turns.length - 1].run.status + turns[turns.length - 1].run.waiting : '';
  useEffect(() => { if (mark) onChanged(); }, [mark]);   // the list says "Needs you" the moment the page does
  const last = turns.length ? turns[turns.length - 1].run : null;
  const first = turns.length ? turns[0].run : null;
  const going = last && last.status === 'running';
  return (
    <section className="hm-job" aria-label="Job">
      <header className="hm-head">
        <button type="button" className="hm-btn hm-back" onClick={onBack} aria-label="Back to all jobs">←</button>
        <div className="hm-title"><h1>{first ? first.prompt.split('\n')[0] : 'Opening…'}</h1>
          {last && <span className="hm-dim" title={last.cwd}>📁 {baseName(last.cwd)}</span>}</div>
        {last && <span role="status" className={'hm-pill ' + toneOf(last)}>{statusOf(last)}</span>}
        {going && <button type="button" className="hm-btn danger" onClick={() => api(`/runs/${last.id}/cancel`, {}).then(() => setNonce(n => n + 1)).catch(e => setErr(e.message))}>Stop</button>}
      </header>
      <div className="hm-log" ref={scroller} onScroll={e => { const t = e.currentTarget; stick.current = t.scrollHeight - t.scrollTop - t.clientHeight < 80; }}>
        {turns.map(t => <Turn key={t.run.id} data={t} live={going} onCarryOn={t.run === last && !next ? onStarted : null} onAnswer={() => setNonce(n => n + 1)} onUndone={onChanged} />)}
        {err && <p className="hm-err" role="alert">{err}</p>}
        {next && <button type="button" className="hm-btn hm-on" onClick={() => onOpen(next.id)}>{aiLabel(next.driver)} carried on with this →</button>}
        <UpNext crew={crew} id={id} reload={onChanged} />
      </div>
      {last && composer({ ...last, going })}
    </section>
  );
}

/* ── The screen ──────────────────────────────────────────────────────────── */
const ago = (t) => {
  const s = Math.max(0, (Date.now() - t) / 1000);
  return s < 60 ? 'now' : s < 3600 ? Math.floor(s / 60) + 'm' : s < 86400 ? Math.floor(s / 3600) + 'h' : Math.floor(s / 86400) + 'd';
};

/* Sign in, install or paste a key: the same step first run uses. It ends when
   the AI has answered a question, not when a key was typed. */
const CONNECTED = { claudecode: 'claude-code', codex: 'codex', gemini: 'gemini', ollama: 'ollama', lmstudio: 'lmstudio', hermes: 'openrouter', openrouter: 'openrouter' };
function Connect({ refresh, onDone, prefer = '' }) {
  const [drivers, setDrivers] = useState(null);
  const look = async () => { const r = await CafresoHQClient.agentDrivers(true); setDrivers(r.drivers || []); };
  const signinCtl = useAgentSignin({ onSignedIn: look });
  useEffect(() => { look(); }, []);
  if (!drivers) return <p className="hm-dim">Looking for AIs on this computer…</p>;
  return (
    <ConnectAI drivers={drivers} signinCtl={signinCtl} onLookAgain={look} prefer={prefer}
      onConnected={async (model) => {
        /* The chief of staff thinks with it too, if it had nothing. */
        if (!CafresoHQClient.hasUsableKey()) CafresoHQClient.setSettings(settingsForAI(model));
        await refresh();
        const [provider, ...rest] = model.split(':');
        const driver = CONNECTED[provider] || '';
        onDone(driver, /^(ollama|lmstudio|openrouter)$/.test(provider) ? rest.join(':') : '');
      }} />
  );
}

/* The desktop app's menu, tray and notifications ask Home for something, often
   while another room is on screen. The ask waits here until Home is there. */
let asked = null;
export function askHome(what) {
  asked = what;
  window.dispatchEvent(new Event('cafresohq:home'));
}

export function HomeView({ projects, agents }) {
  const [ais, setAis] = useState([]), [looked, setLooked] = useState(false);
  const [choice, setChoice] = useStored(k('homeAI'), { driver: '', model: '' });
  const [newAccess, setNewAccess] = useStored(k('homeAccess'), 'ask');
  const [picking, setPicking] = useState(false);     // a model is being looked up
  const [jobs, setJobs] = useState(null);
  const [crew, setCrew] = useState(null);           // who is working, waiting and repeating (crew.py)
  const [open, setOpen] = useState('');
  const [seed, setSeed] = useState(null);
  const [signingIn, setSigningIn] = useState(false);
  /* The AI picked in Cafreso Linux's setup, before the office was on screen. It
     goes first until the person picks here, and is asked for if it isn't ready. */
  const [first, setFirst] = useState('');

  const refresh = useCallback(async () => {
    const r = await CafresoHQClient.agentDrivers(true);
    const list = (r.drivers || []).filter(d => AI[d.id]).map(d => ({ ...d, state: aiState(d) }))
      .sort((a, b) => AI[a.id].order - AI[b.id].order);
    if (list.length) setAis(list);
    setLooked(true);
    return list;
  }, []);
  useEffect(() => {
    fetch((window._API_BASE || '') + '/hq/state/first-brain').then(r => (r.ok ? r.json() : null))
      .then(d => { if (d && AI[d.driver]) setFirst(d.driver); }).catch(() => {}).then(refresh);
    const back = () => { if (!document.hidden) refresh(); };   // back from a sign-in page
    document.addEventListener('visibilitychange', back);
    return () => document.removeEventListener('visibilitychange', back);
  }, []);

  useEffect(() => {
    const take = () => {
      if (!asked) return;
      const { job = '' } = asked;
      asked = null;
      setOpen(job);
      if (!job) setTimeout(() => { const box = document.querySelector('.hm-start textarea'); if (box) box.focus(); }, 60);
    };
    take();
    window.addEventListener('cafresohq:home', take);
    return () => window.removeEventListener('cafresohq:home', take);
  }, []);

  const waiting = !!first && !choice.driver && !ais.some(a => a.id === first && a.state.ok);

  /* Nothing picked yet, or what was picked is gone: take the first that works,
     with a model filled in, so the box is ready to use. */
  useEffect(() => {
    if (!looked) return;
    const now = ais.find(a => a.id === choice.driver && a.state.ok);
    if (waiting) return;
    const a = now || ais.find(x => x.id === first && x.state.ok) || ais.find(x => x.state.ok);
    if (!a) return;
    if (!now && a.id !== choice.driver) { setChoice({ driver: a.id, model: '' }); return; }
    if (choice.model || AI[a.id].rules) return;
    const take = (m) => setChoice(c => (c.driver === a.id && !c.model ? { ...c, model: m } : c));
    /* An AI on this computer already said what it has, best first. */
    const has = (a.detect && a.detect.models) || [];
    if (a.authMode === 'local-daemon' && has.length) { take(has[0]); return; }
    let live = true, timer = 0;
    const ask = (left) => api('/agent/models?driver=' + a.id).then(r => {
      if (!live) return;
      const m = r.models.includes(r.default) || !r.models.length ? r.default : (a.authMode === 'local-daemon' ? r.models[0] : '');
      setPicking(false);
      if (m) take(m);
    }).catch(() => {
      if (!live) return;
      if (left) timer = setTimeout(() => ask(left - 1), 2000); else setPicking(false);
    });
    setPicking(true);
    ask(3);
    return () => { live = false; clearTimeout(timer); setPicking(false); };
  }, [ais, looked, waiting, choice.driver, choice.model]);

  const load = useCallback(async () => {
    try { setJobs((await api('/runs?limit=100')).runs.filter(r => r.kind === 'work' && !r.helperOf)); } catch (_e) { setJobs(j => j || []); }
    try { setCrew(await api('/crew')); } catch (_e) { /* the last look stays */ }
  }, []);
  const busy = !!crew && (crew.now.length > 0 || crew.queue.length > 0);
  useEffect(() => {
    load();
    const t = setInterval(() => { if (!document.hidden) load(); }, busy ? 2000 : 10000);
    return () => clearInterval(t);
  }, [busy]);

  /* One row per conversation: the newest job in it, under its first words. */
  const rows = useMemo(() => {
    const all = jobs || [], by = new Map(all.map(j => [j.id, j])), later = new Set(all.map(j => j.continues).filter(Boolean));
    return all.filter(j => !later.has(j.id)).map(j => {
      let f = j;
      while (f.continues && by.has(f.continues)) f = by.get(f.continues);
      return { ...j, name: f.prompt.split('\n')[0] };
    }).sort((a, b) => (b.waiting - a.waiting) || ((b.status === 'running') - (a.status === 'running')) || (b.startedAt - a.startedAt));
  }, [jobs]);
  const onSignIn = () => setSigningIn(true);
  const connected = (driver, model) => { setSigningIn(false); if (driver) setChoice({ driver, model }); };
  const shared = { hasCrew: !!crew, ais, looked, choice, setChoice, refresh, onSignIn, projects, agents, newAccess, setNewAccess };
  const started = (id) => { setOpen(id); load(); };
  const [setup, lookSetup] = useSetup(api, jobs ? jobs.filter(j => j.status !== 'running').length : -1);
  const lined = () => { load(); if (!open) setOpen('board'); };
  const needs = crew ? crew.queue.filter(q => q.needsYou).length + crew.now.filter(r => r.waiting).length : 0;
  const none = looked && (waiting || !ais.some(a => a.state.ok));
  /* Until a first job exists, or while there is no AI to do one. */
  const starting = looked && jobs && (none || (!rows.length && !!choice.driver));
  /* The first job keeps to the access shown in the box above it. */
  const access = canUse(choice.driver, newAccess) ? newAccess : 'auto';
  const newJob = () => {
    setOpen('');
    setTimeout(() => { const box = document.querySelector('.hm-start .hm-box textarea'); if (box) box.focus(); }, 0);
  };

  return (
    <div className={'hm' + (open ? ' has-job' : '')}>
      <aside className="hm-side" aria-label="Jobs">
        <button type="button" className={'hm-btn primary hm-new' + (!open ? ' on' : '')} disabled={none && !open} onClick={newJob}>+ New job</button>
        {none && !open && <p className="hm-dim hm-none">Connect an AI first.</p>}
        {crew && <button type="button" className={'hm-jobrow hm-every' + (open === 'board' ? ' on' : '')} aria-current={open === 'board' ? 'true' : undefined} onClick={() => setOpen('board')}>
          <span className="hm-one"><b>Everyone</b></span>
          <span className="hm-dim">{needs ? `${needs} need${needs === 1 ? 's' : ''} you` : `${crew.now.filter(r => !r.helperOf).length} working${crew.queue.length ? `, ${crew.queue.length} waiting` : ''}`}</span>
        </button>}
        <div className="hm-jobs">
          {rows.map(j => (
            <button type="button" key={j.id} className={'hm-jobrow' + (j.id === open ? ' on' : '')} aria-current={j.id === open ? 'true' : undefined} onClick={() => setOpen(j.id)}>
              <span className={'hm-dot ' + toneOf(j)} aria-hidden="true" />
              <span className="hm-one">{j.name}</span>
              <span className="hm-dim">{j.waiting ? 'Needs you' : j.status === 'running' ? 'Working' : ago(j.finishedAt || j.startedAt)}</span>
            </button>
          ))}
          {jobs && !rows.length && !none && <p className="hm-dim hm-none">Your jobs will be listed here.</p>}
        </div>
      </aside>
      {open === 'board' ? <Board crew={crew} reload={load} onOpen={setOpen} onNew={newJob} onBack={() => setOpen('')} />
      : open ? (
        <JobPage key={open} id={open} crew={crew} next={(jobs || []).find(j => j.continues === open)} onOpen={setOpen} onBack={() => setOpen('')} onChanged={load} onStarted={started}
          composer={(last) => <Composer {...shared} continuing={last} onStarted={started} onLined={lined} />} />
      ) : (
        <section className="hm-start">
          {none ? (<>
            <h1>{rows.length ? 'Connect an AI to carry on' : 'Get your first job done'}</h1>
            <p className="hm-sub">{rows.length ? 'The one this office used is not answering.' : 'Connect an AI, then watch it make something.'}</p>
          </>) : (<>
            <h1>What do you want done?</h1>
            <p className="hm-sub">Any AI, working in a folder on your terms. It keeps going if you close this page, and picks up again if the office restarts.</p>
            <Composer {...shared} seed={seed} onStarted={started} onLined={lined} />
          </>)}
          <FirstRunDone setup={setup} jobs={rows.length} />
          {starting && (
            <FirstRun api={api} setup={setup} onLook={lookSetup} jobs={rows.length}
              ai={none ? '' : aiLabel(choice.driver)} aiTitle={waiting ? `Connect ${aiLabel(first)}` : 'Connect an AI'}
              connect={<Connect refresh={refresh} onDone={connected} prefer={waiting ? first : ''} />}
              extra={<HermesStep agents={agents} />}
              hasModel={!!choice.model || !!(AI[choice.driver] || {}).rules} picking={picking} access={access}
              onStarted={async (prompt) => started((await api('/runs', { prompt, driver: choice.driver, model: choice.model, access, cwd: '' })).id)} />
          )}
          {!none && !starting && (
            <div className="hm-ideas">{IDEAS.map(([name, text, access]) => (
              <button type="button" key={name} onClick={() => setSeed({ text, access, at: Date.now() })}><b>{name}</b><span>{text.replace(/[:\s]+$/, '')}{/[:\s]$/.test(text) ? '…' : ''}</span></button>
            ))}</div>
          )}
        </section>
      )}
      {signingIn && (
        <Modal open onClose={() => { setSigningIn(false); refresh(); }} title="Connect an AI" size="md">
          <Connect refresh={refresh} onDone={connected} prefer={waiting ? first : ''} />
        </Modal>
      )}
    </div>
  );
}
