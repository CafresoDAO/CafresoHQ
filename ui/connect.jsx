/* CafresoHQ — connect an AI (first run).
   A new office has coworkers to hire and nothing for them to think with.
   This is the one step between the two: pick what you already have, and the
   office asks it a question. Only an answer counts as connected — a program
   on PATH, an open port and a pasted key have each looked "ready" here while
   every message failed. */

import { CafresoHQClient } from '../claude-client.jsx';
import { AgentSignin } from './signin.jsx';
import { INSTALL_NAME, useAgentInstall } from './install.jsx';

/* React is the host page's global, as in every module here. */
const { useState, useEffect, useRef } = React;

const OPENROUTER_MODEL = 'openrouter:openrouter/free';
const HERMES_MODEL = 'hermes:hermes-agent';

/* The name a new boss knows it by, from the model id alone. */
export function aiName(model) {
  const id = String(model || '');
  if (/^(claudecode|cafresohq|anthropic):/.test(id)) return 'Claude';
  if (/^codex:/.test(id)) return 'Codex';
  if (/^(gemini|gemini-api|google):/.test(id)) return 'Gemini';
  if (/^ollama:/.test(id)) return 'Ollama';
  if (/^lmstudio:/.test(id)) return 'LM Studio';
  if (/^openrouter:/.test(id)) return 'OpenRouter';
  if (/^groq:/.test(id)) return 'Groq';
  if (/^hermes:/.test(id)) return 'Hermes';
  return 'your AI';
}

/* Why a trial question failed, in a sentence that says what to do next. */
export function trialFailure(raw, model) {
  const t = String(raw || '');
  const who = aiName(model);
  if (/\b40[13]\b|turned down the key|unauthor|invalid.{0,12}key|not signed in|log ?in|sign(ed)? ?in|authenticat/i.test(t)) {
    return /^(openrouter|hermes):/.test(model) ? 'That key was not accepted. Copy it again from OpenRouter and paste the whole thing.'
      : `${who} is here but not signed in. Sign in below, then try again.`;
  }
  if (/no LLM provider|no api key/i.test(t)) return `${who} has no AI model connected yet.`;
  if (/\b(402|429)\b|rate.?limit|allowance|too many requests|quota|credit/i.test(t)) return `${who} is busy or over its limit right now. Try again in a minute, or pick another option.`;
  if (/requires more system memory|out of memory/i.test(t)) return 'That model is too big for this computer. Download a smaller one and try again.';
  if (/^openrouter:/.test(model) && /no such model|no endpoints|data policy/i.test(t)) return 'OpenRouter has no free model open to this account. In its Settings, under Privacy, allow free models, then try again.';
  if (/no such model|model.{0,40}(not found|does not exist|not supported)|no models?\b/i.test(t)) return `${who} is running, but it has no model it can use. Download one in ${who}, then try again.`;
  return `${who} did not answer. Check it is open and signed in, then try again.`;
}

/* Text a backend sends INSTEAD of an answer, over a stream that ends well. */
const NOT_AN_ANSWER = /^\s*⚠|no LLM provider configured|API call failed|^\s*error\b/i;

/* Ask one tiny question down the same road a real message takes.
   → {ok, reason, badKey}. `waitMs` keeps asking while a service is still starting. */
export async function tryAI(model, { waitMs = 0, timeoutMs = 90000 } = {}) {
  const until = Date.now() + waitMs;
  for (;;) {
    let text = '', failed = '';
    const ctl = new AbortController();
    const timer = setTimeout(() => ctl.abort(), timeoutMs);
    try {
      await CafresoHQClient.stream({
        model, signal: ctl.signal, maxTokens: 1000,
        system: 'You are checking a connection. Answer with one word.',
        messages: [{ role: 'user', content: 'Reply with the word: ready' }],
        onToken: (tk) => { text += tk; },
      });
    } catch (e) { failed = (e && e.message) || 'no answer'; }
    clearTimeout(timer);
    if (!failed && text.trim() && !NOT_AN_ANSWER.test(text)) return { ok: true, reason: '' };
    if (Date.now() >= until) {
      return { ok: false, reason: trialFailure(failed || text, model), badKey: /turned down the key/i.test(failed) };
    }
    await new Promise(r => setTimeout(r, 2500));
  }
}

/* Make a connected AI the office's own, so the chief of staff answers on it
   too and not only the two new hires. */
export function settingsForAI(model) {
  const [provider, ...rest] = String(model || '').split(':');
  const name = rest.join(':');
  const base = { ceoModel: 'inherit' };
  if (provider === 'ollama') return { ...base, provider, ollamaModel: name };
  if (provider === 'lmstudio') return { ...base, provider, lmstudioModel: name };
  if (provider === 'claudecode' || provider === 'codex' || provider === 'gemini') return { ...base, provider };
  if (provider === 'hermes') return { ...base, provider, hermesVerified: true };
  return { provider: 'hermes', ceoModel: model, hermesVerified: true };
}

function Step({ n, children }) {
  return <li><span className="connect-n" aria-hidden="true">{n}</span><span>{children}</span></li>;
}
const CLI_HOME = { 'claude-code': 'https://claude.com/product/claude-code', codex: 'https://openai.com/codex/' };
const Ext = ({ href, children }) => (
  <a href={href} target="_blank" rel="noopener noreferrer">{children} ↗</a>
);

export function ConnectAI({ drivers, signinCtl, onLookAgain, onConnected, notice = '' }) {
  const det = (id) => ((drivers || []).find(d => d.id === id) || {}).detect || {};
  const claude = det('claude-code'), codex = det('codex');
  const ollama = det('ollama'), lmstudio = det('lmstudio');
  const models = (d) => (d.version === 'reachable' && Array.isArray(d.models)) ? d.models : [];

  const [pick, setPick] = useState(claude.installed || codex.installed ? 'plan'
    : (ollama.version === 'reachable' || lmstudio.version === 'reachable') ? 'local' : 'free');
  const [key, setKey] = useState('');
  const [busy, setBusy] = useState('');      // the model being tried
  const [error, setError] = useState(notice);
  const [router, setRouter] = useState({ here: false, waiting: false, url: '' });
  const [paste, setPaste] = useState(false);
  const [local, setLocal] = useState(null);  // GET /agents/connect/model
  const [setup, setSetup] = useState('');    // the CLI being set up start to finish
  const alive = useRef(true);
  useEffect(() => { alive.current = true; return () => { alive.current = false; }; }, []);
  useEffect(() => { if (notice) setError(notice); }, [notice]);

  /* The boss is off installing something or signing in. Look again by
     ourselves so coming back is enough; no "check again" to find. */
  useEffect(() => {
    if (!pick || pick === 'free' || busy) return undefined;
    const t = setInterval(() => { if (!document.hidden && onLookAgain) onLookAgain(); }, 5000);
    return () => clearInterval(t);
  }, [pick, busy]);

  const attempt = async (model, opts) => {
    setBusy(model); setError('');
    const r = await tryAI(model, opts);
    if (!alive.current) return false;
    setBusy('');
    if (r.ok) onConnected(model); else setError(r.reason);
    return r.ok;
  };

  /* A key is in place: does it answer, and does Hermes on it? */
  const settleKey = async () => {
    setBusy(OPENROUTER_MODEL); setError('');
    /* Ask OpenRouter itself first: it answers in seconds and settles whether
       the key is good. Hermes is restarting on the new key meanwhile, and is
       the better home for it — it brings tools — if it comes back. */
    const direct = await tryAI(OPENROUTER_MODEL);
    if (!alive.current) return;
    if (!direct.ok) {
      /* A refused key is not left behind looking like a good one. A good key
         that hit a limit stays. */
      if (direct.badKey) await CafresoHQClient.hermesSetProvider('openrouter', '', '');
      if (!alive.current) return;
      setBusy(''); setError(direct.reason);
      return;
    }
    setKey('');
    const hermes = det('hermes').installed && (await tryAI(HERMES_MODEL, { waitMs: 25000, timeoutMs: 45000 })).ok;
    if (!alive.current) return;
    setBusy('');
    onConnected(hermes ? HERMES_MODEL : OPENROUTER_MODEL);
  };

  /* OpenRouter's own sign-in page. It only comes back to the computer the
     office runs on, so from a phone or a hosted office the key is pasted. */
  useEffect(() => {
    if (pick !== 'free') return;
    CafresoHQClient.connectStatus('openrouter')
      .then(st => { if (alive.current) setRouter(v => ({ ...v, here: !!st.here })); })
      .catch(() => {});
  }, [pick]);
  const openRouter = async () => {
    setError('');
    try {
      const { url } = await CafresoHQClient.connectStart('openrouter');
      if (!alive.current) return;
      setRouter(v => ({ ...v, waiting: true, url }));
      window.open(url, '_blank', 'noopener');
    } catch (_e) { setError('The office could not start that sign-in. Paste a key instead.'); setPaste(true); }
  };
  const stopRouter = () => { setRouter(v => ({ ...v, waiting: false, url: '' })); CafresoHQClient.connectStart('openrouter/cancel').catch(() => {}); };
  useEffect(() => {
    if (!router.waiting) return undefined;
    const t = setInterval(async () => {
      let st;
      try { st = await CafresoHQClient.connectStatus('openrouter'); } catch (_e) { return; }
      if (!alive.current || st.status === 'waiting' || st.status === 'saving') return;
      clearInterval(t);
      setRouter(v => ({ ...v, waiting: false, url: '' }));
      if (st.status === 'done') { CafresoHQClient.setSettings({ hermesBackend: 'openrouter' }); settleKey(); }
      else setError(st.error || 'That sign-in did not finish. Try again.');
    }, 1200);
    return () => clearInterval(t);
  }, [router.waiting]);

  /* Claude Code and Codex: one press installs, opens the sign-in, and tries
     it. Each step starts the next; the boss only signs in. */
  const installCtl = useAgentInstall({ onInstalled: (id) => { onLookAgain(); signinCtl.start(id); } });
  const CLI_MODEL = { 'claude-code': 'claudecode:sonnet', codex: 'codex:gpt-4.1' };
  const signedIn = setup && det(setup).installed && det(setup).authenticated;
  useEffect(() => {
    if (!signedIn || busy) return;
    const id = setup;
    setSetup('');
    attempt(CLI_MODEL[id]);
  }, [signedIn]);

  /* The local model: what suits this computer, and how its download is going. */
  const pulling = !!(local && local.job && local.job.status === 'running');
  useEffect(() => {
    if (pick !== 'local') return undefined;
    let last = '';
    const look = async () => {
      let st;
      try { st = await CafresoHQClient.connectStatus('model'); } catch (_e) { return; }
      if (!alive.current) return;
      setLocal(st);
      const now = st.job ? st.job.status : '';
      if (last === 'running' && now === 'done') attempt(`ollama:${st.job.model}`);
      if (last === 'running' && now === 'error') setError(st.job.error);
      last = now;
    };
    look();
    const t = setInterval(look, 1500);
    return () => clearInterval(t);
  }, [pick]);
  const download = async () => {
    setError('');
    try {
      await CafresoHQClient.connectStart('model', { model: local.pick.model });
      if (alive.current) setLocal(v => ({ ...v, job: { status: 'running', percent: 0, model: v.pick.model } }));
    } catch (_e) { setError('The office could not start that download. Check Ollama is open.'); }
  };

  const connectKey = async (e) => {
    e.preventDefault();
    const k = key.trim();
    if (!k || busy) return;
    if (!/^sk-or-[A-Za-z0-9_-]{8,}$/.test(k)) {
      setError('That does not look like an OpenRouter key. It starts with sk-or-.');
      return;
    }
    setBusy(OPENROUTER_MODEL); setError('');
    const saved = await CafresoHQClient.hermesSetProvider('openrouter', k, '');
    if (!alive.current) return;
    if (!saved.serverStored) { setBusy(''); setError('The office could not save that key. Try again in a moment.'); return; }
    settleKey();
  };

  const option = (id, title, sub, tag, body) => (
    <div className={'connect-opt' + (pick === id ? ' is-open' : '')}>
      <button type="button" className="connect-head" aria-expanded={pick === id} aria-controls={'connect-' + id}
              disabled={!!busy} onClick={() => { setPick(pick === id ? '' : id); setError(''); }}>
        <span className="connect-title">{title}</span>
        {tag && <span className="connect-tag">{tag}</span>}
        <span className="connect-sub">{sub}</span>
      </button>
      {pick === id && <div className="connect-body" id={'connect-' + id}>{body}</div>}
    </div>
  );

  const installing = Object.values(installCtl.install).some(i => i.status === 'running');
  const cli = (id, plan, d) => {
    const label = INSTALL_NAME[id];
    const inst = installCtl.install[id] || {};
    const mine = setup === id;
    return (
      <div className="connect-row" key={id}>
        <div className="connect-row-main"><strong>{label}</strong> <span>{plan}</span></div>
        {inst.status === 'running'
          ? <span className="connect-hint">Installing. About a minute…</span>
          : !d.installed
            ? <button type="button" className="px-btn primary" disabled={!!busy || installing}
                      onClick={() => { setError(''); setSetup(id); installCtl.start(id); }}>Set up {label}</button>
            : (d.authenticated || !mine) && <button type="button" className={'px-btn ' + (d.authenticated ? 'primary' : 'ghost')} disabled={!!busy}
                      onClick={() => attempt(CLI_MODEL[id])}>{busy === CLI_MODEL[id] ? 'Checking…' : `Use ${label}`}</button>}
        {d.installed && !d.authenticated && (
          <div className="connect-signin" onClickCapture={() => setSetup(id)}>
            <AgentSignin id={id} expired={d.auth === 'expired'} ctl={signinCtl} onLookAgain={onLookAgain} where="connect" />
          </div>
        )}
        {inst.status === 'error' && (
          <p className="connect-hint connect-wide">That install did not finish: {inst.error}. Press again, or <Ext href={CLI_HOME[id]}>get it from its maker</Ext>.</p>
        )}
      </div>
    );
  };

  const gb = (n) => (n / 1e9).toFixed(1) + ' GB';
  const daemon = (id, d, href) => {
    const label = aiName(id + ':');
    const list = models(d);
    const up = d.version === 'reachable';
    const canPull = id === 'ollama' && up && !list.length && local;
    return (
      <div className="connect-row" key={id}>
        <div className="connect-row-main"><strong>{label}</strong>{' '}
          <span>{list.length ? `found, with ${list[0]}` : up ? 'found. It needs a model.' : 'not running here'}</span>
        </div>
        {list.length
          ? <button type="button" className="px-btn primary" disabled={!!busy} onClick={() => attempt(`${id}:${list[0]}`)}>
              {busy === `${id}:${list[0]}` ? 'Checking…' : `Use ${label}`}
            </button>
          : canPull
            ? (pulling
                ? <button type="button" className="px-btn ghost" onClick={() => CafresoHQClient.connectStart('model/cancel').catch(() => {})}>Stop</button>
                : <button type="button" className="px-btn primary" disabled={!!busy || !local.enoughDisk} onClick={download}>
                    Download {local.pick.label} ({gb(local.pick.bytes)})</button>)
            : <Ext href={href}>{up ? 'Pick a model' : `Get ${label}`}</Ext>}
        {canPull && pulling && (
          <div className="connect-wide">
            <div className="connect-bar" role="progressbar" aria-label={`Downloading ${local.pick.label}`}
                 aria-valuemin="0" aria-valuemax="100" aria-valuenow={local.job.percent}><span style={{ transform: `scaleX(${local.job.percent / 100})` }} /></div>
            <p className="connect-hint">{local.job.percent}% downloaded. You can skip this step and come back; it keeps going.</p>
          </div>
        )}
        {canPull && !pulling && (
          <p className="connect-hint connect-wide">{!local.enoughDisk
            ? `It needs ${gb(local.pick.bytes)} and this computer does not have the space free.`
            : local.memGB ? `Picked for this computer's ${local.memGB} GB of memory.` : 'A good all-round model.'}</p>
        )}
      </div>
    );
  };

  return (
    <div className="connect-ai">
      <p className="welcome-crew-lede">Your coworkers need an AI to think with. Pick the one that suits you. You can change it later in Settings.</p>
      {option('free', 'Start free', 'A free OpenRouter account. Nothing to install.', 'Quickest', <>
        {router.here && !paste && (router.waiting ? (
          <div className="connect-wait">
            <p>Finish signing in on the page that just opened. This window carries on by itself.</p>
            <p><Ext href={router.url}>If nothing opened, use this link</Ext></p>
            <button type="button" className="px-btn ghost" onClick={stopRouter}>Cancel</button>
          </div>
        ) : (
          <button type="button" className="px-btn primary connect-go" disabled={!!busy} onClick={openRouter}>
            {busy ? 'Checking…' : 'Connect with OpenRouter'}
          </button>
        ))}
        {(!router.here || paste) && (
          <form onSubmit={connectKey}>
            <ol className="connect-steps">
              <Step n="1"><Ext href="https://openrouter.ai/settings/keys">Open OpenRouter</Ext> and sign up.</Step>
              <Step n="2">Press <strong>Create key</strong> and copy it.</Step>
              <Step n="3">Paste it here. Your office keeps it.</Step>
            </ol>
            <div className="connect-key">
              <input type="password" autoComplete="off" spellCheck="false" value={key} disabled={!!busy}
                     aria-label="OpenRouter key" placeholder="sk-or-…" onChange={e => { setKey(e.target.value); setError(''); }} />
              <button type="submit" className="px-btn primary" disabled={!key.trim() || !!busy}>{busy ? 'Checking…' : 'Connect'}</button>
            </div>
          </form>
        )}
        <p className="connect-hint">Free use has a daily limit. Free models may keep what you send them, so leave private things out.{' '}
          {router.here && !router.waiting && !busy && (
            <button type="button" className="connect-change" onClick={() => setPaste(!paste)}>{paste ? 'Sign in instead' : 'I already have a key'}</button>
          )}</p>
      </>)}
      {option('plan', 'I pay for Claude or ChatGPT', 'Use the plan you already have. Nothing extra to pay.', '', <>
        {cli('claude-code', 'for Claude plans', claude)}
        {cli('codex', 'for ChatGPT plans', codex)}
        {!(claude.installed && codex.installed) && <p className="connect-hint">Set up installs the maker's own app, then opens its sign-in page. Your password stays with them.</p>}
      </>)}
      {option('local', 'Keep everything on this computer', 'Free and private. Needs a fairly strong computer and a large download.', '', <>
        {daemon('ollama', ollama, 'https://ollama.com/download')}
        {daemon('lmstudio', lmstudio, 'https://lmstudio.ai')}
        {!ollama.version && !lmstudio.version && <p className="connect-hint">Install Ollama and open it. This page notices, then offers a model that suits your computer.</p>}
      </>)}
      <div className="connect-status" role="status" aria-live="polite">
        {busy ? `Asking ${aiName(busy)} a quick question…` : error ? <span className="connect-error">{error}</span> : null}
      </div>
    </div>
  );
}
