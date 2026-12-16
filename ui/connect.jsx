/* CafresoHQ — connect an AI (first run).
   A new office has coworkers to hire and nothing for them to think with.
   This is the one step between the two: pick what you already have, and the
   office asks it a question. Only an answer counts as connected — a program
   on PATH, an open port and a pasted key have each looked "ready" here while
   every message failed. */

import { CafresoHQClient } from '../claude-client.jsx';
import { AgentSignin } from './signin.jsx';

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
  if (/no such model|model.{0,40}(not found|does not exist|not supported)|no models?\b/i.test(t)) return `${who} is running, but it has no model it can use. Download one in ${who}, then try again.`;
  return `${who} did not answer. Check it is open and signed in, then try again.`;
}

/* Text a backend sends INSTEAD of an answer, over a stream that ends well. */
const NOT_AN_ANSWER = /^\s*⚠|no LLM provider configured|API call failed|^\s*error\b/i;

/* Ask one tiny question down the same road a real message takes.
   → {ok, reason}. `waitMs` keeps asking while a service is still starting. */
export async function tryAI(model, { waitMs = 0, timeoutMs = 90000 } = {}) {
  const until = Date.now() + waitMs;
  for (;;) {
    let text = '', failed = '';
    const ctl = new AbortController();
    const timer = setTimeout(() => ctl.abort(), timeoutMs);
    try {
      await CafresoHQClient.stream({
        model, signal: ctl.signal, maxTokens: 300,
        system: 'You are checking a connection. Answer with one word.',
        messages: [{ role: 'user', content: 'Reply with the word: ready' }],
        onToken: (tk) => { text += tk; },
      });
    } catch (e) { failed = (e && e.message) || 'no answer'; }
    clearTimeout(timer);
    if (!failed && text.trim() && !NOT_AN_ANSWER.test(text)) return { ok: true, reason: '' };
    if (Date.now() >= until) return { ok: false, reason: trialFailure(failed || text, model) };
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
  return { provider: 'hermes', ceoModel: model };
}

function Step({ n, children }) {
  return <li><span className="connect-n" aria-hidden="true">{n}</span><span>{children}</span></li>;
}
const Ext = ({ href, children }) => (
  <a href={href} target="_blank" rel="noopener noreferrer">{children} ↗</a>
);

export function ConnectAI({ drivers, signinCtl, onLookAgain, onConnected, notice = '' }) {
  const det = (id) => ((drivers || []).find(d => d.id === id) || {}).detect || {};
  const claude = det('claude-code'), codex = det('codex');
  const ollama = det('ollama'), lmstudio = det('lmstudio');
  const models = (d) => (d.version === 'reachable' && Array.isArray(d.models)) ? d.models : [];

  const [pick, setPick] = useState(claude.installed || codex.installed ? 'plan'
    : (ollama.version === 'reachable' || lmstudio.version === 'reachable') ? 'local' : '');
  const [key, setKey] = useState('');
  const [busy, setBusy] = useState('');      // the model being tried
  const [error, setError] = useState(notice);
  const alive = useRef(true);
  useEffect(() => { alive.current = true; return () => { alive.current = false; }; }, []);
  useEffect(() => { if (notice) setError(notice); }, [notice]);

  /* The boss is off installing something or signing in. Look again by
     ourselves so coming back is enough; no "check again" to find. */
  useEffect(() => {
    if (!pick || pick === 'key' || busy) return undefined;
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
    /* Ask OpenRouter itself first: it answers in seconds and settles whether
       the key is good. Hermes is restarting on the new key meanwhile, and is
       the better home for it — it brings tools — if it comes back. */
    const direct = await tryAI(OPENROUTER_MODEL);
    if (!alive.current) return;
    if (!direct.ok) {
      /* A key that does not work is not left behind looking like one. */
      await CafresoHQClient.hermesSetProvider('openrouter', '', '');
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

  const cli = (id, label, plan, d, model, href) => (
    <div className="connect-row" key={id}>
      <div className="connect-row-main"><strong>{label}</strong> <span>{plan}</span></div>
      {!d.installed
        ? <Ext href={href}>Get {label}</Ext>
        : <button type="button" className="px-btn primary" disabled={!!busy} onClick={() => attempt(model)}>
            {busy === model ? 'Checking…' : `Use ${label}`}
          </button>}
      {d.installed && !d.authenticated && (
        <AgentSignin id={id} expired={d.auth === 'expired'} ctl={signinCtl} onLookAgain={onLookAgain} where="connect" />
      )}
    </div>
  );

  const local = (id, label, d, href) => {
    const list = models(d);
    return (
      <div className="connect-row" key={id}>
        <div className="connect-row-main"><strong>{label}</strong>{' '}
          <span>{list.length ? `found, with ${list[0]}` : d.version === 'reachable' ? 'found, but it has no model yet' : 'not running here'}</span>
        </div>
        {list.length
          ? <button type="button" className="px-btn primary" disabled={!!busy} onClick={() => attempt(`${id}:${list[0]}`)}>
              {busy === `${id}:${list[0]}` ? 'Checking…' : `Use ${label}`}
            </button>
          : <Ext href={href}>{d.version === 'reachable' ? 'Pick a model' : `Get ${label}`}</Ext>}
      </div>
    );
  };

  return (
    <div className="connect-ai">
      <p className="welcome-crew-lede">Your coworkers need an AI to think with. Pick the one that suits you. You can change it later in Settings.</p>
      {option('plan', 'I pay for Claude or ChatGPT', 'Use the plan you already have. Nothing extra to pay.', '', <>
        {cli('claude-code', 'Claude Code', 'for Claude plans', claude, 'claudecode:sonnet', 'https://claude.com/product/claude-code')}
        {cli('codex', 'Codex', 'for ChatGPT plans', codex, 'codex:gpt-4.1', 'https://openai.com/codex/')}
        {!(claude.installed && codex.installed) && <p className="connect-hint">Install it, sign in, and come back. This page notices by itself.</p>}
      </>)}
      {option('key', 'I want to start free', 'A free OpenRouter key. Your messages go to the free models it picks.', '', <form onSubmit={connectKey}>
        <ol className="connect-steps">
          <Step n="1"><Ext href="https://openrouter.ai/settings/keys">Open OpenRouter</Ext> and sign up.</Step>
          <Step n="2">Press <strong>Create key</strong> and copy it.</Step>
          <Step n="3">Paste it here. It is saved on this computer.</Step>
        </ol>
        <div className="connect-key">
          <input type="password" autoComplete="off" spellCheck="false" value={key} disabled={!!busy}
                 aria-label="OpenRouter key" placeholder="sk-or-…" onChange={e => { setKey(e.target.value); setError(''); }} />
          <button type="submit" className="px-btn primary" disabled={!key.trim() || !!busy}>{busy ? 'Checking…' : 'Connect'}</button>
        </div>
        <p className="connect-hint">Free use has a daily limit. Good for trying things out.</p>
      </form>)}
      {option('local', 'Keep everything on this computer', 'Free and private. Needs a fairly strong computer and a large download.', '', <>
        {local('ollama', 'Ollama', ollama, ollama.version === 'reachable' ? 'https://ollama.com/search' : 'https://ollama.com/download')}
        {local('lmstudio', 'LM Studio', lmstudio, 'https://lmstudio.ai')}
        <p className="connect-hint">Open the app, download a model in it, and come back. This page notices by itself.</p>
      </>)}
      <div className="connect-status" role="status" aria-live="polite">
        {busy ? `Asking ${aiName(busy)} a quick question…` : error ? <span className="connect-error">{error}</span> : null}
      </div>
    </div>
  );
}
