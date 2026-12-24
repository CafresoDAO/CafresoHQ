import { headTimeoutMs, SLOW_HEAD_MS } from './app/patience.jsx';
/* ==========================================================================
   CafresoHQ — real backend client
   Dispatches streaming chat to:
     - Hermes Agent (OpenAI-compatible via /hermes/v1 proxy, SSE)
     - Anthropic Messages API (browser-direct, stream SSE)
     - LM Studio / Ollama (OpenAI-compatible /v1/chat/completions, SSE)
     - Claude Code / CafresoHQ / Codex CLIs, Google Gemini
   Settings persisted in localStorage. CafresoHQClient is the surface.
   ========================================================================== */

// ── API base resolution ─────────────────────────────────────────────────────
// Precedence:
//   1. ?api=<base>  — injected by the shell when the UI is served cross-origin
//      from an ICP canister (e.g. ?api=https://hq.cafreso.com/u/<slug>). This is
//      the frontend/backend-split path: UI on the canister, API in the container.
//   2. A pre-set window._API_BASE (shell may inject it inline before this loads).
//   3. Derive from the page path (same-origin):
//      · https://hq.cafreso.com/u/<slug>/hq.html → '/u/<slug>' (Caddy strips it)
//      · http://localhost:8787/hq.html           → '' (direct, same-origin)
// When no override is present, behavior is identical to before (zero regression).
(function () {
  var injected = null;
  try {
    var qp = new URLSearchParams(window.location.search).get('api');
    if (qp) injected = qp;
  } catch (_e) {}
  if (injected == null && typeof window._API_BASE === 'string' && window._API_BASE_OVERRIDE) {
    injected = window._API_BASE;
  }
  // Validate an absolute injected base before adopting it. The credentialed
  // fetch wrapper sends the hq_session cookie to this origin, so a crafted
  // ?api=https://evil.example link must NOT be able to redirect API traffic.
  // Allowed: our gateway, *.cafreso.com over https, and loopback for dev.
  if (injected != null && /^https?:\/\//i.test(String(injected))) {
    var okOrigin = false;
    try {
      var u = new URL(String(injected));
      var host = u.hostname.toLowerCase();
      okOrigin =
        (u.protocol === 'https:' &&
          (host === 'cafreso.com' || host.endsWith('.cafreso.com'))) ||
        host === 'localhost' || host === '127.0.0.1' ||
        u.origin === window.location.origin;
    } catch (_e) { okOrigin = false; }
    if (!okOrigin) {
      try { console.warn('[hq] ignoring untrusted ?api= origin:', injected); } catch (_e) {}
      injected = null;
    }
  }
  window._API_BASE = (injected != null)
    ? String(injected).replace(/\/$/, '')
    : window.location.pathname.replace(/\/[^/]*$/, '');
})();
const _API_BASE = window._API_BASE;   // exposed for views.jsx / app.jsx
/* A same-origin proxy path ('/lmstudio/v1', '/ollama/v1') only resolves when
   the page IS serve.py. Hosted (hq.cafreso.com, the UI canister) the page's
   origin is not the API's, so a bare '/lmstudio/v1' 404s at the canister.
   Prefix the API base onto relative paths only; a full URL the boss typed
   (http://10.0.0.100:1234/v1) is left exactly as written. */
function _proxied(url) {
  const u = String(url || '');
  return (u.startsWith('/') && !u.startsWith('//')) ? (_API_BASE || '') + u : u;
}

// ── Shell origin (postMessage target for VaultBridge / CafresoHQChain) ───────
// The HQ app runs iframed inside the SvelteKit shell, which holds the Internet
// Identity delegation and the vetKeys master key. Vault plaintext and wallet
// operations cross that boundary, so the bridges must name the shell's exact
// origin instead of posting to '*' and must verify e.origin on the way back —
// otherwise any page that can frame this app reads decrypted vault content and
// can spoof chain/wallet replies. (CSP frame-ancestors limits *who* can frame
// us; it does nothing about where an outbound '*' message is delivered.)
//
// Resolution order, each validated against the same allowlist as ?api= above:
//   1. ?shell=<origin>, when the shell injects it explicitly.
//   2. location.ancestorOrigins[0] — purpose-built for this, Chromium/WebKit.
//   3. document.referrer — the framing page, unless Referrer-Policy strips it.
// If none resolves we return null and the bridges refuse to send. Failing
// closed is correct here: the fallback is the local API path, whereas a
// wildcard post leaks the vault.
window.__hqShellOrigin = (function () {
  function trusted(origin) {
    try {
      var u = new URL(origin);
      var host = u.hostname.toLowerCase();
      return (u.protocol === 'https:' &&
                (host === 'cafreso.com' || host.endsWith('.cafreso.com'))) ||
             host === 'localhost' || host === '127.0.0.1' ||
             u.origin === window.location.origin;
    } catch (_e) { return false; }
  }
  var candidates = [];
  try {
    var qp = new URLSearchParams(window.location.search).get('shell');
    if (qp) candidates.push(new URL(qp).origin);
  } catch (_e) {}
  try {
    var anc = window.location.ancestorOrigins;
    if (anc && anc.length) candidates.push(anc[0]);
  } catch (_e) {}
  try {
    if (document.referrer) candidates.push(new URL(document.referrer).origin);
  } catch (_e) {}
  for (var i = 0; i < candidates.length; i++) {
    if (candidates[i] && trusted(candidates[i])) return candidates[i];
  }
  if (candidates.length) {
    try { console.warn('[hq] untrusted framing origin, bridges disabled:', candidates[0]); } catch (_e) {}
  }
  return null;
})();
const _SHELL_ORIGIN = window.__hqShellOrigin;

// Assigned inside their setup IIFEs below (they close over _pending etc.);
// declared here so they can be module exports instead of window globals.
let VaultBridge, CafresoHQChain;

// ── Credentialed fetch for cross-origin (canister UI → container API) ─────────
// When the UI is on a different origin than the API, the browser won't send the
// hq_session cookie unless the request opts in with credentials:'include'. We
// install a scoped wrapper that adds it ONLY for requests whose resolved origin
// matches the API origin — third-party requests (unpkg/fonts/CDNs) and the React
// runtime are untouched, and same-origin requests are unaffected (cookies
// already flow there, so adding the flag is a harmless no-op). This centralizes
// the cross-origin credential behavior without editing every call site.
(function () {
  if (window.__cafresoApiFetchInstalled) return;
  window.__cafresoApiFetchInstalled = true;
  var _origFetch = window.fetch.bind(window);
  function apiOrigin() {
    var b = window._API_BASE || '';
    try { return /^https?:\/\//.test(b) ? new URL(b).origin : window.location.origin; }
    catch (_e) { return window.location.origin; }
  }
  function withCreds(init) {
    init = init || {};
    if (init.credentials == null) init = Object.assign({}, init, { credentials: 'include' });
    return init;
  }
  // Default timeout for API-origin requests that don't bring their own
  // AbortSignal: fail in 45s instead of spinning forever when the container
  // hangs. Streaming / long-running endpoints are exempt — aborting a fetch
  // also kills an in-progress body read, so those manage their own lifecycle.
  var NO_TIMEOUT = /(chat\/completions|\/stream|\/messages\b|\/pty|\/install\b|\/export|\/clone|generate)/;
  function withTimeout(url, init) {
    if ((init && init.signal) || NO_TIMEOUT.test(url)) return init;
    if (typeof AbortController === 'undefined') return init;
    var ctrl = new AbortController();
    setTimeout(function () {
      try { ctrl.abort(new DOMException('request timed out (45s)', 'TimeoutError')); }
      catch (_e) { try { ctrl.abort(); } catch (_e2) {} }
    }, 45000);
    return Object.assign({}, init || {}, { signal: ctrl.signal });
  }
  // Explicit helper for code that wants to be unambiguous.
  window.apiFetch = function (input, init) {
    var url = (typeof input === 'string') ? input : (input && input.url) || '';
    return _origFetch(input, withTimeout(url, withCreds(init)));
  };
  // Session-expiry detection: a 401 from the API origin means the hq_session
  // cookie died mid-use. Without this, every feature just silently hangs or
  // errors — the app looked frozen. Fire one event; the shell shows recovery
  // UI, and an embedding parent (ai.cafreso.com /hq/app) can re-mint + reload.
  var _expiredFired = false;
  function noteAuthFailure(resp) {
    if (_expiredFired || !resp || resp.status !== 401) return resp;
    _expiredFired = true;
    try { window.dispatchEvent(new CustomEvent('hq:session-expired')); } catch (_e) {}
    try {
      if (window.parent && window.parent !== window && window.__hqShellOrigin) {
        window.parent.postMessage({ type: 'hq:session-expired' }, window.__hqShellOrigin);
      }
    } catch (_e) {}
    return resp;
  }
  window.fetch = function (input, init) {
    var isApi = false;
    try {
      var url = (typeof input === 'string') ? input : (input && input.url) || '';
      if (new URL(url, window.location.href).origin === apiOrigin()) {
        isApi = true;
        init = withTimeout(url, withCreds(init));
      }
    } catch (_e) {}
    var p = _origFetch(input, init);
    return isApi ? p.then(noteAuthFailure) : p;
  };
})();

const LS_KEY = 'cafresohq_client_v1';

const ANTHROPIC_MODELS = [
  'claude-opus-5-5',
  'claude-sonnet-5-5',
  'claude-haiku-5-5',
  'claude-fable-5-2',
  'claude-opus-4-7',
  'claude-sonnet-4-6',
  'claude-haiku-4-5-20251001',
];

const GEMINI_MODELS = [
  'gemini-3.1-pro-preview',
  'gemini-2.5-pro',
  'gemini-1.5-pro',
  'gemini-1.5-flash',
  'gemini-2.5-flash',
];

/* Claude Code (Pro/Max subscription) — invoked via subprocess on the proxy.
   Models match what the `claude` CLI accepts via --model. */
const CLAUDECODE_MODELS = [
  'claude-opus-5-5',
  'claude-sonnet-5-5',
  'claude-haiku-5-5',
  'claude-sonnet-4-5',
  'claude-opus-4-5',
  'claude-haiku-4-5',
  'sonnet',  // CLI shorthand
  'opus',
  'haiku',
];

/* CafresoHQ (elevated) — same Claude Code CLI but with file/shell tools
   enabled. Server-side allowlist governs paths and tool names; the
   client just picks a model. Same accepted IDs as CLAUDECODE_MODELS. */
const CAFRESOHQ_MODELS = CLAUDECODE_MODELS;

/* Gemini CLI elevated agent (drivers/gemini_cli.py) — one-shot
   `gemini --prompt` runs under the user's own Google sign-in.
   Models are what the CLI accepts via --model. */
const GEMINI_CLI_MODELS = [
  'gemini-2.5-pro',
  'gemini-2.5-flash',
];

/* Codex CLI elevated agent — talks directly to OpenAI (model_provider=openai)
   via OPENAI_API_KEY (BYOK / operator env). Models are real OpenAI ids. */
const CODEX_MODELS = [
  'gpt-4.1',
  'gpt-4.1-mini',
  'gpt-4o',
  'gpt-4o-mini',
  'o3',
  'o4-mini',
];

/* Hermes Agent (Nous Research) — one driver among peers (north-star §3.1;
   the park list's first row retires "Hermes-as-default"). It is still the
   zero-key FALLBACK that §3.3 requires, which is a safety net, not a
   ranking. serve.py proxies
   /hermes/v1 → the per-container `hermes gateway` OpenAI-compatible API
   server (127.0.0.1:8642), injecting the Bearer API_SERVER_KEY server-side
   so the key never reaches the browser. The single advertised model id is
   'hermes-agent' — the gateway routes to whatever LLM backend is configured
   in ~/.hermes/config.yaml, and runs the full agent toolset server-side. */
const HERMES_MODELS = [
  'hermes-agent',
];

const DEFAULTS = {
  provider: 'hermes',
  /* Hermes Agent (default). Same-origin proxy at /hermes/v1 → serve.py →
     the container's `hermes gateway` API server. No browser-side key:
     serve.py injects API_SERVER_KEY. Override hermesUrl only when bypassing
     the proxy (direct dev access to a local gateway on :8642). */
  hermesUrl: '/hermes/v1',
  hermesModel: 'hermes-agent',
  /* User's personal OpenRouter key (free at https://openrouter.ai/keys).
     Stored here so the onboarding/Settings UI can re-display + re-submit it.
     The authoritative copy lives server-side in the container's
     ~/.hermes/.env (OPENROUTER_API_KEY), set via hermesSetOpenRouterKey() →
     serve.py /hermes/openrouter-key. The browser copy is convenience only. */
  openrouterKey: '',
  anthropicKey: '',
  anthropicModel: 'claude-haiku-4-5-20251001',
  lmstudioUrl: '/lmstudio/v1',
  lmstudioModel: '',
  ollamaUrl: '/ollama/v1',
  ollamaModel: '',
  claudecodeModel: 'sonnet',
  codexModel: 'gpt-4.1',
  googleModel: 'gemini-3.1-pro-preview',
  googleKey: '',
  maxTokens: 1024,
  braveKey: '',
  braveEnabled: false,
  /* Sub-agent model selection (Phase 3+):
     - 'inherit' (default): transient sub-agents use the same model as the
       agent that spawned them (cheapest cognitive load — no model-mixing).
     - any provider-prefixed id (e.g. 'anthropic:claude-haiku-4-5-20251001'):
       all sub-agents use that pinned model regardless of spawner.
     A spawning agent can override per-spawn with [SPAWN_SUBAGENT: role | model:<id>]
     syntax — that always wins over this setting. */
  subagentModel: 'inherit',
  /* Who runs the front desk (the chief of staff, `ceoStream`).
     - 'inherit' (default): the office's default brain, as before.
     - any provider-prefixed id ('anthropic:claude-opus-5-5',
       'claudecode:opus'): the chief of staff runs on that brain, whatever
       the default is. This is how Claude runs the office. */
  ceoModel: 'inherit',
  /* Who answers when a brain does not: 'auto', 'off' or a model id. What
     'auto' may pick is decided in drivers/brains.py. */
  backupBrain: 'auto',
};

function loadSettings() {
  try {
    const raw = localStorage.getItem(LS_KEY);
    return raw ? { ...DEFAULTS, ...JSON.parse(raw) } : { ...DEFAULTS };
  } catch (_e) { return { ...DEFAULTS }; }
}
function saveSettings(s) {
  try { localStorage.setItem(LS_KEY, JSON.stringify(s)); }
  catch (err) {
    console.warn('[cafresohq] saveSettings failed:', err);
    try { window.dispatchEvent(new CustomEvent('cafresohq:storage-error', { detail: { key: LS_KEY, error: err } })); } catch (_e) {}
  }
}

let _settings = loadSettings();
if (typeof window !== 'undefined' && window.addEventListener) {
  window.addEventListener('beforeunload', () => {
    window.__hqLeaving = true;
    setTimeout(() => { window.__hqLeaving = false; }, 3000);   // they chose to stay
  });
}
const _listeners = new Set();
function getSettings() { return { ..._settings }; }
function setSettings(patch) {
  _settings = { ..._settings, ...patch };
  saveSettings(_settings);
  _listeners.forEach(f => { try { f(_settings); } catch (_e) {} });
}
function onSettingsChange(fn) { _listeners.add(fn); return () => _listeners.delete(fn); }

/* ── Money module master gate ─────────────────────────────────────────────
   ONE question, answered in ONE place: "has the user opted into money?"
   Every money surface (wallet cards, payroll, P&L board, tip watcher, agent
   WALLET_* tools) checks this. CafresoHQ is money-OPTIONAL by design — the
   OS works identically with the module off; nothing on-chain is deleted by
   turning it off, the UI just stops surfacing (and agents stop touching) it.

   moneyEnabled: true  → on
                 false → off
                 unset → migration: follow the old icpServices.wallet install
                         flag so pre-module users keep their wallets visible;
                         brand-new users default OFF. */
function moneyEnabled() {
  try {
    const s = _settings;
    if (s.moneyEnabled === true) return true;
    if (s.moneyEnabled === false) return false;
    return !!(s.icpServices && s.icpServices.wallet);
  } catch (_e) { return false; }
}
if (typeof window !== 'undefined') window.hqMoneyOn = moneyEnabled;

/* Is the active provider actually usable (does the user have what it needs)?
   Drives the onboarding "no API key" nudge. Provider-aware so local/CLI backends
   (which need no browser key) don't trigger a false warning. */

/* Managed-brain flag: fleet containers ship with Cafreso's own Gemma 4
   (LM Studio behind the OCI gateway) wired into hermes server-side — no
   browser key needed at all. /health advertises it via the `brain` field;
   probeManagedBrain() caches the answer so hasUsableKey stays sync. */
let _managedBrain = null;   // null unknown | {model, provider} | false
async function probeManagedBrain() {
  try {
    const r = await fetch(_API_BASE + '/health', { cache: 'no-store', credentials: 'include' });
    if (!r.ok) { _managedBrain = false; return _managedBrain; }
    const j = await r.json().catch(() => ({}));
    _managedBrain = (j && j.brain && j.brain.model) ? j.brain : false;
    if (!_managedBrain) {
      // Older container images don't emit `brain` on /health yet — fall back to
      // the trial-status endpoint, which reports the shared managed brain
      // directly ({active, provider}). Keeps zero-config detection working
      // across image-rollout skew.
      try {
        const r2 = await fetch(_API_BASE + '/hermes/trial-status', { cache: 'no-store', credentials: 'include' });
        if (r2.ok) {
          const t = await r2.json().catch(() => ({}));
          if (t && t.active) _managedBrain = { model: t.provider || 'shared', provider: 'cafreso' };
        }
      } catch (_e2) {}
    }
  } catch (_e) { _managedBrain = false; }
  try { window.dispatchEvent(new CustomEvent('cafresohq:managedBrain', { detail: _managedBrain || null })); } catch (_e) {}
  return _managedBrain;
}
function managedBrain() { return _managedBrain; }
/* True when the shared brain is reached without Hermes — see stream(). */
function sharedBrainDirect() {
  return !!(_managedBrain && _managedBrain.model && _managedBrain.via === 'direct');
}

function hasUsableKey(s) {
  s = s || _settings;
  switch (s.provider || 'hermes') {
    case 'anthropic':  return !!s.anthropicKey;
    case 'google':     return !!s.googleKey;
    case 'lmstudio':   return !!s.lmstudioModel;   // local — "ready" = a model picked
    case 'ollama':     return !!s.ollamaModel;
    case 'claudecode':                              // CLI-backed, no key entered in the UI
    case 'codex':
    case 'gemini':      // Gemini CLI, Groq, Gemini-API and a per-agent-pinned OpenRouter
    case 'groq':        // coworker (modals/hire.jsx's FRONT_DESK cloud cards) are only ever
    case 'gemini-api':  // offered once the server reports det.authenticated — nothing left
    case 'openai':
    case 'anthropic-api':
    case 'custom':
    case 'openrouter': return true;  // to check client-side. 'openrouter' HERE is always the
                        // per-agent model prefix, never the global Brain selector (it has no
                        // "openrouter" option), so this can't shadow the s.openrouterKey
                        // Hermes-backend gate below, which only fires from the default case.
    case 'hermes':                                  // default — Cafreso's managed Gemma 4
                                                    // makes hermes usable with zero keys;
                                                    // an OpenRouter key stays an upgrade.
    // hermesVerified: it answered a real question when the boss connected it.
    default:           return !!s.openrouterKey || !!s.hermesVerified || !!_managedBrain;
  }
}

/* Anthropic requires alternating user/assistant and must start with user. */
function normalizeMessages(msgs) {
  const out = [];
  for (const m of msgs) {
    if (!m.content || !String(m.content).trim()) continue;
    if (out.length && out[out.length - 1].role === m.role) {
      out[out.length - 1].content += '\n\n' + m.content;
    } else {
      out.push({ role: m.role, content: m.content });
    }
  }
  while (out.length && out[0].role !== 'user') out.shift();
  return out;
}

/* Takes the whole Response (not just the body) so it can refuse non-stream
   answers instead of treating them as a successful empty stream. A 2xx HTML
   page (SPA fallback, gateway login page) used to produce zero onLine calls
   and no error — the chat bubble just stayed empty with no explanation. */
async function parseSSE(res, onLine) {
  const stream = res && res.body ? res.body : res;   // tolerate a raw stream for old callers
  const ctype = (res && res.headers && res.headers.get) ? (res.headers.get('content-type') || '') : '';
  if (/text\/html/i.test(ctype)) {
    throw new Error('backend answered with a web page instead of a stream — wrong server, or your session expired');
  }
  const reader = stream.getReader();
  const dec = new TextDecoder();
  let buf = '';
  let event = 'message';
  let sawData = false;
  while (true) {
    let part;
    try { part = await reader.read(); }
    catch (err) {
      /* Reloading or closing the page cuts every reply off, and the browser
         words that as a network failure. Reporting it replaced the words
         already written with "couldn't reach that brain". Hold it back while
         the page goes; if it stays after all, the failure was real. */
      if (typeof window !== 'undefined' && window.__hqLeaving) await new Promise(r => setTimeout(r, 4000));
      throw err;
    }
    const { done, value } = part;
    if (done) break;
    buf += dec.decode(value, { stream: true });
    let idx;
    while ((idx = buf.indexOf('\n')) >= 0) {
      const line = buf.slice(0, idx).replace(/\r$/, '');
      buf = buf.slice(idx + 1);
      if (line === '') { event = 'message'; continue; }
      if (line.startsWith('event:')) { event = line.slice(6).trim(); }
      else if (line.startsWith('data:')) { sawData = true; onLine(event, line.slice(5).trim()); }
    }
  }
  if (!sawData) {
    throw new Error('backend closed the stream without sending anything'
      + (ctype && !/event-stream/i.test(ctype) ? ` (got content-type: ${ctype.split(';')[0]})` : ''));
  }
  try { if (window.setTelemetry) window.setTelemetry("idle"); } catch (_e) {}

}

/* Bounded wait for a stream's RESPONSE HEADERS only. The global 45s wrapper
   deliberately exempts streaming endpoints (aborting kills the body read),
   which meant a gateway that accepted the socket but never answered left the
   chat spinner up forever. This aborts if headers don't arrive in `headMs`,
   then hands the (still user-abortable) body back unbounded. */
/* Transient-failure policy for every LLM stream (all providers funnel through
   fetchStreamHead). Without this a single 429 — routine on the free tiers this
   ships with — kills a mission iteration, and three in a row auto-pause the
   whole mission. Retrying is safe here specifically because this helper returns
   the response BEFORE any of the body is read, so no tokens have reached the
   caller and nothing is delivered twice. */
const _STREAM_RETRY_MAX = 3;          // total attempts, not extra ones
const _STREAM_RETRY_BASE_MS = 700;
const _STREAM_RETRY_CAP_MS = 8000;

function _retryableStatus(status) {
  // 429 = rate limited; 5xx = upstream trouble. Everything else (401 bad key,
  // 400 bad request) will fail identically on retry, so fail fast instead.
  /* 501 is the exception inside 5xx, and the RFC is why: every other 5xx is a
     passing mood, while Not Implemented is a stable property of the server —
     it is the one 5xx cacheable by default. serve.py answers it when this
     machine has no brain wired at all (#399), and asking again three times,
     with a backoff between each, only makes the same settled answer arrive a
     minute later. Anything the backend states as permanent belongs here. */
  if (status === 501) return false;
  return status === 429 || (status >= 500 && status <= 599);
}

function _retryDelayMs(attempt, res) {
  // Honour Retry-After when the server sends one — it knows better than we do.
  if (res) {
    const ra = res.headers && res.headers.get && res.headers.get('retry-after');
    if (ra) {
      const secs = Number(ra);
      if (Number.isFinite(secs) && secs >= 0) return Math.min(secs * 1000, 30000);
      const when = Date.parse(ra);
      if (!Number.isNaN(when)) return Math.max(0, Math.min(when - Date.now(), 30000));
    }
  }
  const exp = Math.min(_STREAM_RETRY_BASE_MS * Math.pow(2, attempt), _STREAM_RETRY_CAP_MS);
  return exp / 2 + Math.random() * (exp / 2);   // full-ish jitter, avoids lockstep retries
}

async function fetchStreamHead(url, init = {}, headMs = 20000) {
  if (typeof AbortController === 'undefined') return fetch(url, init);
  const outer = init.signal;

  const attemptOnce = async () => {
    const ctl = new AbortController();
    const propagate = () => { try { ctl.abort(outer.reason); } catch (_e) { try { ctl.abort(); } catch (_e2) {} } };
    if (outer) {
      if (outer.aborted) propagate();
      else outer.addEventListener('abort', propagate, { once: true });
    }
    const t = setTimeout(() => {
      try { ctl.abort(new DOMException(`backend did not start responding within ${Math.round(headMs / 1000)}s`, 'TimeoutError')); }
      catch (_e) { try { ctl.abort(); } catch (_e2) {} }
    }, headMs);
    /* Say something before the budget runs out. A streaming bubble shows
       three animated dots and nothing else while we wait for the first
       byte — fine for a second or two, but a cold local brain can be
       loading gigabytes off disk, and silence that long reads as broken.
       Raising the local budget without this would only make the blank
       stare longer. Fires once; the UI decides what to do with it. */
    const slow = setTimeout(() => {
      if (typeof window === 'undefined' || !window.dispatchEvent) return;
      try {
        window.dispatchEvent(new CustomEvent('cafresohq:brainSlow', {
          detail: { waitedMs: SLOW_HEAD_MS, budgetMs: headMs },
        }));
      } catch (_e) {}
    }, SLOW_HEAD_MS);
    try {
      /* The link from the caller's Stop to this request must outlive the
         headers. It used to be cut here, so once the first word arrived ■ Stop
         did nothing: the button stayed, the AI kept writing, and the person
         could not send anything until it was done. */
      return await fetch(url, Object.assign({}, init, { signal: ctl.signal }));
    } catch (err) {
      if (outer) { try { outer.removeEventListener('abort', propagate); } catch (_e) {} }
      throw err;
    } finally {
      clearTimeout(t);
      clearTimeout(slow);
    }
  };

  let lastErr = null;
  for (let attempt = 0; attempt < _STREAM_RETRY_MAX; attempt++) {
    if (outer && outer.aborted) break;          // user cancelled — stop trying
    let res = null;
    try {
      res = await attemptOnce();
    } catch (err) {
      // A user/timeout abort is deliberate; only genuine network faults retry.
      if (err && (err.name === 'AbortError' || err.name === 'TimeoutError')) throw err;
      lastErr = err;
    }
    if (res && !_retryableStatus(res.status)) return res;      // success or hard failure
    const last = attempt === _STREAM_RETRY_MAX - 1;
    if (res && last) return res;                               // let the caller report it
    const wait = _retryDelayMs(attempt, res);
    if (res) { try { await res.text(); } catch (_e) {} }        // drain so the socket is reusable
    if (last) break;
    try { console.warn(`[hq] ${res ? 'HTTP ' + res.status : 'network error'} — retrying in ${Math.round(wait)}ms (${attempt + 2}/${_STREAM_RETRY_MAX})`); } catch (_e) {}
    /* Sleep, but wake immediately if the user cancels. Sitting out a full
       backoff after "stop" is how a stop command ends up taking seconds to
       visibly land. */
    await new Promise(r => {
      let timer = null;
      const finish = () => {
        if (timer !== null) clearTimeout(timer);
        if (outer) { try { outer.removeEventListener('abort', finish); } catch (_e) {} }
        r();
      };
      timer = setTimeout(finish, wait);
      if (outer) { try { outer.addEventListener('abort', finish, { once: true }); } catch (_e) {} }
    });
  }
  /* A user cancellation must surface AS a cancellation. Aborting during the
     backoff used to fall out of the loop and throw the last network error
     (or the generic line below), so callers saw a FAILURE: the floor put
     "hit a snag" on a coworker the boss had simply stopped, and §5's ledger
     rule ("a run the USER stopped is not the coworker's failure") could not
     be honoured because the information was already lost here. */
  if (outer && outer.aborted) {
    const stopped = new Error('stopped by the operator');
    stopped.name = 'AbortError';
    throw stopped;
  }
  throw lastErr || new Error('request failed after retries');
}

/* A stream can fail AFTER the 200. Anthropic sends `event: error` with
   {"type":"error","error":{"type":"overloaded_error","message":"Overloaded"}};
   OpenAI-compatible backends (OpenAI, vLLM, llama.cpp, LM Studio, and the
   Hermes gateway relaying any of them) put {"error":{"message":…}} — or, for
   Ollama, a bare {"error":"…"} — into a data frame and then hang up. Neither
   reader looked at those frames: JSON.parse succeeded, no branch matched, the
   frame was dropped, and the stream simply ended. parseSSE saw data, so it
   raised nothing either — an upstream failure arrived as a SUCCESSFUL turn
   with a short answer, or with no answer at all. Same shape readCliDelta and
   streamAgentContract were already written against: a failure that reads as
   work is worse than a failure.

   The three-line read below is INLINE in both readers rather than factored
   into a shared helper, for the reason #258 records: several tests lift
   these functions out of this file by name and run them in a bare scope, so
   a module-level callee would be a ReferenceError there — and one swallowed
   by the very `catch (_e) {}` this fix exists to see past. */

async function streamAnthropic({ system, messages, model, temperature, maxTokens, onToken, onUsage, signal }) {
  const s = _settings;
  if (!s.anthropicKey) throw new Error('No Anthropic API key — open Settings → Connections');
  const body = {
    model: model || s.anthropicModel,
    max_tokens: maxTokens || s.maxTokens || 1024,
    messages: normalizeMessages(messages),
    stream: true,
  };
  if (system) body.system = system;
  if (typeof temperature === 'number') body.temperature = temperature;
  const res = await fetchStreamHead('https://api.anthropic.com/v1/messages', {
    method: 'POST', signal,
    headers: {
      'content-type': 'application/json',
      'x-api-key': s.anthropicKey,
      'anthropic-version': '2023-06-01',
      'anthropic-dangerous-direct-browser-access': 'true',
    },
    body: JSON.stringify(body),
  });
  if (!res.ok) {
    const t = await res.text();
    throw new Error(`Anthropic ${res.status}: ${t.slice(0, 400)}`);
  }
  let inputTokens = 0;
  let outputTokens = 0;
  let sawText = false;
  let streamError = '';
  let truncated = false;
  await parseSSE(res, (event, data) => {
    if (event === "hermes.tool.progress") {
      try { if (window.setTelemetry) window.setTelemetry(JSON.parse(data).message); } catch (_e) {}
      return;
    }
    try {
      const j = JSON.parse(data);
      if (!streamError) {                                   // first error names the cause
        const e = (j && j.error !== undefined) ? j.error : (j && j.type === 'error' ? j : null);
        if (e) streamError = String(typeof e === 'string' ? e : (e.message || e.type || '')).trim();
      }
      /* Read OUTSIDE the else-if chain below: a `message_delta` carries the
         stop reason and the usage in the same frame, and the chain's arm is
         keyed on `j.usage`. #406 */
      if (j && j.delta && j.delta.stop_reason === 'max_tokens') truncated = true;
      if (event === 'content_block_delta' && j.delta && j.delta.type === 'text_delta' && j.delta.text) {
        sawText = true;
        onToken(j.delta.text);
      } else if (event === 'message_start' && j.message && j.message.usage) {
        inputTokens = j.message.usage.input_tokens || 0;
      } else if (event === 'message_delta' && j.usage) {
        outputTokens = j.usage.output_tokens || outputTokens;
      }
      /* No onUsage at message_stop: the single report below fires after the
         stream ends. Emitting here AND below delivered the same totals twice,
         and the ceoTokens meter ADDS every report (app.jsx onCeoUsage), so
         each Anthropic turn was billed to the boss at exactly double. Every
         other provider reports usage once per stream; this one now matches. */
    } catch (_e) {}
  });
  if (onUsage && (inputTokens || outputTokens)) {
    onUsage({ input: inputTokens, output: outputTokens, total: inputTokens + outputTokens });
  }
  /* Nothing arrived: this turn failed, and the caller has to hear it as a
     failure. Text already arrived: the boss keeps what was said AND is told
     it stops there, rather than reading a sentence that ends mid-thought. */
  if (streamError) {
    if (sawText) onToken(`\n⚠ Anthropic: ${streamError}`);
    else throw new Error(`Anthropic: ${streamError}`);
  }
  /* The model did not FINISH — it hit the output ceiling and was cut off
     mid-sentence. Nothing about that is an error on the wire: `stop_reason`
     is "max_tokens" instead of "end_turn" and the stream closes cleanly, so
     a truncated answer arrived byte-identical to a complete one and the boss
     had no way to tell a short answer from a severed one. The default
     ceiling is 1024 output tokens (DEFAULTS.maxTokens) and agent_runner
     pins exactly that, so this is routine, not exotic. Say it, and say what
     to do about it. Ranked below streamError on purpose: a backend that
     failed has a real cause, and the ceiling would be a guess. #406

     Written INLINE here and again in the other two readers rather than
     factored into a helper, for #258's reason: several tests lift these
     functions out of this file by name into a bare scope, where a
     module-level callee is a ReferenceError — swallowed by the very
     `catch (_e) {}` above. */
  if (truncated && !streamError) {
    if (sawText) onToken('\n⚠ cut off at the length limit — this answer is incomplete. Ask them to carry on, or raise Answer length in Settings → Brain.');
    else throw new Error('Anthropic hit the length limit before saying anything — raise Answer length in Settings → Brain');
  }
}

/* Shared OpenAI-compatible streaming. Used by both LM Studio and Ollama.
   noStreamOptions: suppress `stream_options` for backends that
   reject that field with InvalidParameter. */
async function streamOpenAICompat({ base, label, system, messages, model, temperature, maxTokens, onToken, onReasoning, onUsage, signal, defaultModel, apiKey, requireKey, extraHeaders, noStreamOptions, local }) {
  const root = (base || '').replace(/\/+$/, '');
  if (!root) throw new Error(`No ${label} URL set — open Settings → Connections`);
  if (requireKey && !apiKey) throw new Error(`No ${label} API key set — open Settings → Connections`);
  const msgs = [];
  if (system) msgs.push({ role: 'system', content: system });
  for (const m of messages) if (m.content && String(m.content).trim()) msgs.push(m);
  const body = {
    model: model || defaultModel || 'local-model',
    messages: msgs,
    stream: true,
    max_tokens: maxTokens || _settings.maxTokens || 1024,
  };
  if (!noStreamOptions) body.stream_options = { include_usage: true };
  if (typeof temperature === 'number') body.temperature = temperature;
  /* Build headers: content-type always, Bearer auth when a key is given,
     plus any provider-specific extras (e.g. organization headers later). */
  const headers = { 'content-type': 'application/json' };
  if (apiKey) headers['Authorization'] = 'Bearer ' + apiKey;
  if (extraHeaders) Object.assign(headers, extraHeaders);
  /* A cold local model loads its weights before the first token; a hosted
     API that hasn't answered in 20s is simply not coming. Same code path,
     two honest budgets — `local` is what the driver KNOWS (ollama/lmstudio
     proxy to this machine), `root` catches a custom endpoint the user
     pointed at their own box. */
  const res = await fetchStreamHead(root + '/chat/completions', {
    method: 'POST', signal,
    headers,
    body: JSON.stringify(body),
  }, headTimeoutMs({ local, url: root }));
  if (!res.ok) {
    const t = await res.text();
    /* A backend that answered with a written sentence has already said the
       useful thing; `Hermes 501: {"error":"no_brain","message":…}` buries it
       in braces and puts a status code where §7 wants one honest line. So when
       the body carries prose — `message`, then `hint` — that prose IS the
       error. Deliberately NOT `error`: that field is the machine's word for
       the fault ('no_brain', 'trial_limit', 'hermes: [Errno 61] Connection
       refused') and is no more readable than the JSON around it. Falls through
       unchanged for every backend that answers plain text or a bare code. #399 */
    let said = '';
    try {
      const j = JSON.parse(t);
      said = [j && j.message, j && j.hint]
        .filter(x => typeof x === 'string' && x.trim()).join(' ').trim();
    } catch (_e) {}
    if (said) throw new Error(said);
    throw new Error(`${label} ${res.status}: ${t.slice(0, 400)}`);
  }
  /* Reasoning models (nemotron, deepseek-r1, gemma-4, etc.) emit thinking
     into `delta.reasoning_content` and the answer into `delta.content`.

     Both used to go down onToken with a 💭 in front, which meant the
     monologue was not merely SHOWN while thinking -- it was concatenated
     into the reply and kept. Watched live on LM Studio's gemma-4: the
     filed message opened "💭 Thinking Process: 1. **Analyze the Request:**
     The user is asking me to...". For the capable non-guru this is the
     "this isn't for me" signal in its purest form, and it is the same
     thing cleanHarmony() already refuses to show for harmony models --
     analysis is not for the boss. One concept, two wire formats, and only
     one of them was handled.

     So reasoning gets its own channel. A caller that wants to show the
     thinking live opts in with onReasoning; nobody gets it folded into the
     answer. Dropping it when unclaimed is deliberate: silence is correct
     here, and an answer with someone's private reasoning stapled to the
     front is not. */
  let inReasoning = false;
  let sawContent = false, sawReasoning = false;
  let streamError = '';
  let truncated = false;
  /* A finished reply says so, with a finish_reason, [DONE] or both. A local
     server that crashes or is closed mid-sentence says neither, and the
     office's relay ends the stream just as politely as after a full answer. */
  let ended = false;
  await parseSSE(res, (event, data) => {
    if (event === "hermes.tool.progress") {
      try { if (window.setTelemetry) window.setTelemetry(JSON.parse(data).message); } catch (_e) {}
      return;
    }
    if (data === '[DONE]') ended = true;
    if (!data || data === '[DONE]') return;
    try {
      const j = JSON.parse(data);
      if (!streamError) {                                   // first error names the cause
        const e = (j && j.error !== undefined) ? j.error : (j && j.type === 'error' ? j : null);
        if (e) streamError = String(typeof e === 'string' ? e : (e.message || e.type || '')).trim();
      }
      /* `finish_reason` sits on the CHOICE, not the delta, and backends
         differ on whether it rides the last content frame or a trailing
         empty one — so read it every frame. "length" means cut off. #406 */
      if (j.choices && j.choices[0] && j.choices[0].finish_reason) ended = true;
      if (j.choices && j.choices[0] && j.choices[0].finish_reason === 'length') truncated = true;
      const delta = j.choices && j.choices[0] && j.choices[0].delta;
      if (delta) {
        /* Ollama and OpenRouter call the same field `reasoning`. */
        const thinking = delta.reasoning_content || delta.reasoning;
        if (thinking) sawReasoning = true;
        if (thinking && onReasoning) {
          inReasoning = true;
          try { onReasoning(thinking); } catch (_e) {}
        }
        if (delta.content) {
          // The thinking is over the moment real content starts; tell the
          // caller so it can clear whatever it was showing.
          if (inReasoning) { inReasoning = false; try { onReasoning(null); } catch (_e) {} }
          sawContent = true;
          onToken(delta.content);
        }
      }
      if (j.usage && onUsage) {
        onUsage({
          input: j.usage.prompt_tokens || 0,
          output: j.usage.completion_tokens || 0,
          total: j.usage.total_tokens || 0,
        });
      }
    } catch (_e) {}
  });
  /* All monologue, no answer. Now that reasoning no longer falls through to
     onToken, a model that spends its whole budget thinking would leave an
     EMPTY bubble -- swapping a bad reply for no reply, which is the worse
     of the two and the exact silent-drop visibleReply() was written against.
     Say what happened instead. */
  /* Checked before the monologue case below: a backend that died mid-think
     has a real cause to report, and "ran out of room" would be a guess. */
  if (streamError) {
    if (sawContent) onToken(`\n⚠ ${label}: ${streamError}`);
    else throw new Error(`${label}: ${streamError}`);
  }
  if (!ended && !streamError) {
    if (sawContent) onToken('\n⚠ the reply stopped part-way — this answer is incomplete. Ask again.');
    else if (sawReasoning) throw new Error('the reply stopped part-way — ask again');
  }
  if (!sawContent && sawReasoning) {
    onToken('(thought it through but ran out of room before answering — ask again, or give them a shorter question)');
  }
  /* Cut off at the ceiling, not broken. `finish_reason: "length"` closes the
     stream as cleanly as `"stop"` does, so a severed answer reached the boss
     byte-identical to a finished one — the shape #406 was sent to find, and
     the worst instance of it in the product, because every browser sender
     funnels through here (LM Studio, Ollama, Hermes, and anything
     OpenAI-shaped behind them). Below streamError for the same reason as in
     streamAnthropic; and skipped when the monologue line above already
     explained an empty answer. Inline for #258's lift rule. */
  if (truncated && !streamError) {
    if (sawContent) onToken('\n⚠ cut off at the length limit — this answer is incomplete. Ask them to carry on, or raise Answer length in Settings → Brain.');
    else if (!sawReasoning) throw new Error(`${label} hit the length limit before saying anything — raise Answer length in Settings → Brain`);
  }
}

function streamLMStudio(opts) {
  return streamOpenAICompat({
    ...opts,
    base: _proxied(_settings.lmstudioUrl),
    label: 'LM Studio',
    defaultModel: _settings.lmstudioModel,
    local: true,          // weights load off this machine's disk
  });
}

function streamOllama(opts) {
  return streamOpenAICompat({
    ...opts,
    base: _proxied(_settings.ollamaUrl),
    label: 'Ollama',
    defaultModel: _settings.ollamaModel,
    /* The default `ollamaUrl` is '/ollama/v1' — serve.py's same-origin
       proxy — so the URL alone cannot reveal that the daemon is local.
       The driver knows, so the driver says so. */
    local: true,
  });
}

/* Hermes Agent — OpenAI-compatible chat completions through the
   same-origin /hermes/v1 proxy. serve.py injects the Bearer API_SERVER_KEY
   server-side and meters the `usage` object, so no key is needed here.
   noStreamOptions: the gateway runs a full agent and may reject the
   `stream_options` field; per-request token usage is captured server-side
   at the proxy boundary (see serve.py _hermes_proxy), so the browser
   doesn't depend on include_usage. Tool-progress (`hermes.tool.progress`)
   SSE events are ignored by parseSSE's data-only path and surfaced
   separately by the console embed (Phase 3). */
function streamHermes(opts) {
  return streamOpenAICompat({
    ...opts,
    base: _API_BASE + (_settings.hermesUrl || '/hermes/v1'),
    requireKey: false,      // Auth handled server-side via API_SERVER_KEY env var
    noStreamOptions: true,  // gateway may reject stream_options; metering is server-side
    label: 'Hermes',
    defaultModel: _settings.hermesModel || 'hermes-agent',
  });
}

/* Why a Hermes reply came back with no text. Hermes ends its stream as
   "stop" even when the model call failed, so the stream itself carries no
   reason; serve.py reads Hermes's error log and the model server's state.
   `model` is the one the reply was asked of, so a coworker pinned to another
   brain is never told about Hermes. '' means nothing is known and the caller
   keeps its own line. */
async function hermesWhySilent(model, withinSeconds) {
  const { provider: pinned } = parseModelId(model || '');
  if ((pinned || _settings.provider) !== 'hermes' || sharedBrainDirect()) return '';
  try {
    const within = Math.max(5, Math.ceil(Number(withinSeconds) || 0) + 5);
    const r = await fetch(_API_BASE + '/hermes/why-silent?within=' + within,
      { cache: 'no-store', credentials: 'include' });
    if (!r.ok) return '';
    const j = await r.json().catch(() => ({}));
    return (j && typeof j.reason === 'string') ? j.reason.trim() : '';
  } catch (_e) { return ''; }
}

/* Liveness/model probe for the Hermes gateway via the proxy. Mirrors the
   shape returned by claudecodeStatus()/codexStatus() so the UI can gate on
   `.configured`. */
async function hermesStatus() {
  try {
    const base = _API_BASE + (_settings.hermesUrl || '/hermes/v1');
    const r = await fetch(base.replace(/\/+$/, '') + '/models');
    if (!r.ok) return { configured: false, models: [] };
    const data = await r.json().catch(() => ({}));
    const models = Array.isArray(data && data.data) ? data.data.map(m => m.id) : [];
    return { configured: true, models };
  } catch (_e) { return { configured: false, models: [] }; }
}

/* Hermes capability mode: 'lite' (trimmed system prompt — fits free tiers like
   Groq free) vs 'full' (rich toolset prompt — best with BYOK / paid keys for
   heavier workloads). Backed by serve.py /hermes/capability. */
async function hermesGetCapability() {
  try {
    const r = await fetch(_API_BASE + '/hermes/capability');
    if (!r.ok) return 'lite';
    const d = await r.json().catch(() => ({}));
    return d.mode === 'full' ? 'full' : 'lite';
  } catch (_e) { return 'lite'; }
}

async function hermesSetCapability(mode) {
  const want = mode === 'full' ? 'full' : 'lite';
  const r = await fetch(_API_BASE + '/hermes/capability', {
    method: 'POST',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify({ mode: want }),
  });
  if (!r.ok) {
    const t = await r.text().catch(() => '');
    throw new Error(`capability ${r.status}: ${t.slice(0, 160)}`);
  }
  return r.json();
}

/* Hermes model quick-switch: read the current model + curated presets, or set a
   new one (rewrites config.yaml model.default + restarts the gateway). Presets
   are OpenRouter free open-weights ids verified to accept Hermes' large prompt. */
async function hermesGetModel() {
  try {
    const r = await fetch(_API_BASE + '/hermes/model');
    if (!r.ok) return { model: '', presets: [] };
    return await r.json();
  } catch (_e) { return { model: '', presets: [] }; }
}

async function hermesSetModel(model) {
  const r = await fetch(_API_BASE + '/hermes/model', {
    method: 'POST',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify({ model }),
  });
  if (!r.ok) {
    const t = await r.text().catch(() => '');
    throw new Error(`model ${r.status}: ${t.slice(0, 160)}`);
  }
  return r.json();
}

/* Persist the user's personal free OpenRouter key.
   The production path writes it into the container's ~/.hermes/.env
   (OPENROUTER_API_KEY) and restarts the gateway, via a serve.py endpoint
   POST /hermes/openrouter-key {key}. Until that endpoint ships, this still
   stores the key in browser settings so the onboarding flow is complete and
   the value survives reloads; { serverStored:false } signals the caller that
   only the local copy was saved. Always saves locally first. */
/* Which browser-settings field holds the key for each Hermes backend. Stored
   per-provider so switching back and forth doesn't lose a key, and so the key
   can be RE-PUSHED to a freshly-recreated container (which loses ~/.hermes). */
const HERMES_PROVIDER_KEY_FIELD = {
  openrouter: 'openrouterKey',
  gemini: 'geminiKey',
  groq: 'groqKey',
};
/* Local backends are identified by a URL rather than a key — this is what
   hermesEnsureProvider re-pushes after a container recreate wipes ~/.hermes. */
const HERMES_PROVIDER_URL_FIELD = {
  lmstudio: 'hermesLmUrl',
  ollama: 'hermesOlUrl',
};

/* Set the Hermes backend provider + its free key. Persists locally (per-provider
   field + active backend) AND pushes to the container, which rewrites config.yaml
   to that provider and restarts the gateway. Reliability path from the research:
   the user can move off OpenRouter :free (20 RPM / 50 RPD) to Gemini direct
   (≈15 RPM / 1500 RPD) or Groq with their own free key. */
/* Local backends are the operator's own hardware: keyless, addressed by a URL.
   Mirrors serve.py _HERMES_PROVIDERS' `local` flag. */
const HERMES_LOCAL_PROVIDERS = ['lmstudio', 'ollama'];

async function hermesSetProvider(provider, key, model, baseUrl) {
  const prov = (provider || 'openrouter').toLowerCase();
  const local = HERMES_LOCAL_PROVIDERS.includes(prov);
  const field = HERMES_PROVIDER_KEY_FIELD[prov] || 'openrouterKey';
  const trimmed = String(key || '').trim();
  /* An empty key for a CLOUD backend is a removal — and a removal is the one
     thing here whose whole point is that it happens somewhere other than this
     browser. This used to return right here with detail:'cleared' after
     wiping only the local copy, so the office kept the key in ~/.hermes/.env,
     the gateway went on authenticating with it, GET /hermes/provider went on
     answering configured:true — and Settings → Connections printed a green
     "key cleared". A boss removing a LEAKED key was told it was gone.
     A local backend never has a key at all, so an empty one there is not a
     removal; that guard still must not swallow it. */
  const clearing = !trimmed && !local;
  /* Persist locally so it survives reload AND container recreate (re-push) —
     but on a removal, only AFTER the office confirms. Dropping it first is
     throwing away the exact value hermesEnsureProvider would need to repair
     an office that just refused, or never heard, the removal. */
  setSettings((local || clearing) ? { hermesBackend: prov }
                                  : { hermesBackend: prov, [field]: trimmed });
  try {
    const r = await fetch(_API_BASE + '/hermes/provider', {
      method: 'POST',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify({ provider: prov, key: trimmed, model: model || '',
                             base_url: baseUrl || '' }),
    });
    if (r.ok) {
      const d = await r.json().catch(() => ({}));
      if (clearing) setSettings({ [field]: '' });
      return { ok: true, serverStored: true, cleared: clearing, ...d };
    }
    // Old container without /hermes/provider (pre-overhaul image): fall back to
    // the legacy OpenRouter-only endpoint so existing OpenRouter users don't
    // regress before the new image rolls out. (Gemini/Groq need the new image.)
    if (r.status === 404 && prov === 'openrouter') {
      try {
        const r2 = await fetch(_API_BASE + '/hermes/openrouter-key', {
          method: 'POST', headers: { 'content-type': 'application/json' },
          body: JSON.stringify({ key: trimmed }),
        });
        if (r2.ok) {
          const d = await r2.json().catch(() => ({}));
          if (clearing) setSettings({ [field]: '' });
          return { ok: true, serverStored: true, cleared: clearing, ...d };
        }
      } catch (_e) {}
    }
    const t = await r.text().catch(() => '');
    return { ok: true, serverStored: false, detail: `server ${r.status}: ${t.slice(0, 120)}`, cleared: false };
  } catch (e) {
    return { ok: true, serverStored: false, cleared: false,
             detail: clearing ? 'offline — your office still has that key'
                              : 'offline — saved locally' };
  }
}

/* Which models a LOCAL backend has, and which are LOADED. Proxied through
   serve.py because the browser can't reach an arbitrary picked URL (and because
   serve.py validates it against the same allowlist as the write path).
   Always resolves — an unreachable box must not block configuring it. */
async function hermesLocalModels(baseUrl) {
  try {
    const r = await fetch(_API_BASE + '/hermes/local-models?base_url='
                          + encodeURIComponent(baseUrl || ''));
    if (!r.ok) return { models: [], detail: 'server ' + r.status };
    return await r.json();
  } catch (e) {
    return { models: [], detail: 'offline' };
  }
}

/* Read the container's CURRENT backend + whether it has a key. Used on load to
   decide whether to re-push the saved key after a recreate. */
async function hermesGetProvider() {
  try {
    const r = await fetch(_API_BASE + '/hermes/provider');
    if (!r.ok) return { provider: 'openrouter', model: '', configured: false };
    return await r.json();
  } catch (_e) { return { provider: 'openrouter', model: '', configured: false }; }
}

/* The 'keys vanish on recreate' fix: if the freshly-provisioned container has no
   provider key, silently re-apply the one saved in this browser. Best-effort —
   never throws, never blocks startup. */
async function hermesEnsureProvider() {
  try {
    const cur = await hermesGetProvider();
    if (cur && cur.configured) return { restored: false, configured: true };
    const s = getSettings();
    const prov = (s.hermesBackend || 'openrouter').toLowerCase();
    if (HERMES_LOCAL_PROVIDERS.includes(prov)) {
      // Local backends have no key to restore — their config IS the URL, and a
      // recreate wipes ~/.hermes, so re-push it or the container silently
      // reverts to whatever bootstrap picks.
      const url = (s[HERMES_PROVIDER_URL_FIELD[prov]] || '').trim();
      if (!url) return { restored: false, configured: false };
      await hermesSetProvider(prov, '', '', url);
      return { restored: true, provider: prov };
    }
    const field = HERMES_PROVIDER_KEY_FIELD[prov] || 'openrouterKey';
    const key = (s[field] || '').trim();
    if (!key) return { restored: false, configured: false };
    await hermesSetProvider(prov, key, '');
    return { restored: true, provider: prov };
  } catch (_e) { return { restored: false, error: true }; }
}

/* Back-compat wrapper — the old OpenRouter-only entry point. */
async function hermesSetOpenRouterKey(key) {
  return hermesSetProvider('openrouter', key, '');
}

/* Hermes agent-config portability: download the container's config (no keys)
   as a JSON envelope, or apply one — also accepts a raw ~/.hermes/config.yaml
   so existing Hermes users can bring their setup to HQ in one step. */
async function hermesExportConfig() {
  const r = await fetch(_API_BASE + '/hermes/config/export');
  const j = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(j.error || `HTTP ${r.status}`);
  return j;
}
async function hermesImportConfig(text) {
  let payload;
  try {
    const parsed = JSON.parse(text);
    // our export envelope
    payload = { config_yaml: parsed.config_yaml || '', capability: parsed.capability || '' };
  } catch (_e) {
    // raw config.yaml
    payload = { config_yaml: String(text || '') };
  }
  const r = await fetch(_API_BASE + '/hermes/config/import', {
    method: 'POST', headers: { 'content-type': 'application/json' },
    body: JSON.stringify(payload),
  });
  const j = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(j.error || `HTTP ${r.status}`);
  return j;
}

/* Agent fleet status + on-demand install. The HQ ships with Hermes (default,
   always installed); Claude Code and Codex can be added on demand via `npm i -g`,
   which the backend runs synchronously — so agentsInstall() can take 30-60 s. */
async function agentsStatus() {
  try {
    const r = await fetch(_API_BASE + '/agents');
    if (!r.ok) return { agents: [] };
    return await r.json();
  } catch (_e) { return { agents: [] }; }
}

/* Sign in with the subscription you already pay for (#434): serve.py runs
   the CLI's own sign-in and reports the link (and a code, headless); the
   front desk polls until the credential lands. Nothing here sees a key. */
async function agentLogin(agent) {
  const r = await fetch(_API_BASE + '/agents/login', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ agent }) });
  const j = await r.json().catch(() => ({}));
  return { httpStatus: r.status, ...j };
}
async function agentLoginStatus(agent) {
  const r = await fetch(_API_BASE + '/agents/login/status?agent=' + encodeURIComponent(agent), { cache: 'no-store' });
  return await r.json().catch(() => ({ status: 'none' }));
}
async function agentLoginInput(agent, text) {
  const r = await fetch(_API_BASE + '/agents/login/input', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ agent, text }) });
  return r.ok;
}
async function agentLoginCancel(agent) {
  const r = await fetch(_API_BASE + '/agents/login/cancel', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ agent }) });
  return r.ok;
}
async function agentLogout(agent) {
  const r = await fetch(_API_BASE + '/agents/logout', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ agent }) });
  return await r.json().catch(() => ({ ok: false }));
}

/* Connect an AI in one click (connect_routes.py). `kind` is 'openrouter' or
   'model'. No key ever comes back through here. */
async function connectStatus(kind) {
  const r = await fetch(_API_BASE + '/agents/connect/' + kind, { cache: 'no-store' });
  if (!r.ok) throw new Error('connect ' + r.status);
  return await r.json();
}
async function connectStart(kind, body) {
  const r = await fetch(_API_BASE + '/agents/connect/' + kind, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body || {}) });
  const j = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(j.error || ('connect ' + r.status));
  return j;
}

async function agentsInstall(agent) {
  const r = await fetch(_API_BASE + '/agents/install', {
    method: 'POST',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify({ agent }),
  });
  const d = await r.json().catch(() => ({}));
  if (!r.ok && r.status !== 202) {
    throw new Error(d.error || `install ${r.status}`);
  }
  if (d.error) throw new Error(d.error);
  // New backend: 202 + background job → poll status until it settles. The
  // promise still resolves with the final result, so callers are unchanged.
  // Old backend: a 200 with the final result lands in the return below.
  if (r.status === 202) {
    const deadline = Date.now() + 10 * 60 * 1000;
    while (Date.now() < deadline) {
      await new Promise(res => setTimeout(res, 3000));
      let s;
      try {
        const sr = await fetch(_API_BASE + '/agents/install/status?agent=' + encodeURIComponent(agent));
        s = await sr.json().catch(() => ({}));
      } catch (_e) { continue; }   // transient — keep polling
      if (s.status === 'done') return s;
      if (s.status === 'error') throw new Error(s.error || 'install failed');
    }
    /* CODE AGENTS was renamed; `agentcli` is now only a deep-link alias for
       CONNECTIONS, whose on-this-machine panel is where an install shows up. */
    throw new Error('install still running after 10 minutes — check Settings → Connections later');
  }
  return d;
}

/* Driver contract surface (docs/DRIVER_CONTRACT.md): every backend the host
   knows, with manifest + live detection. probe=true runs the deep check
   (CLI --version, local-daemon liveness) — a few seconds, so reserve it for
   deliberate moments like opening the candidates deck. Only
   detect.version === 'reachable' proves a local daemon is actually up;
   `installed` alone is a hint for http drivers. */
async function agentDrivers(probe) {
  try {
    const r = await fetch(_API_BASE + '/agent/drivers' + (probe ? '?probe=1' : ''));
    if (!r.ok) return { drivers: [] };
    return await r.json();
  } catch (_e) { return { drivers: [] }; }
}

/* The three CLI stream clients (/claudecode, /cafresohq, /codex) all speak the
   same OpenAI-shaped delta frames, and all three read `delta.content` while
   dropping `delta.type`. pty_server.py marks a driver failure as
   `type: 'error'` on the delta — so "⚠ Codex exited 127: env: node: No such
   file or directory" arrived here as ordinary output text. Downstream every
   "did this run produce anything?" check then saw substance: the card went to
   DONE and the board rendered "✓ Codex finished this" directly above the error,
   certifying a job that never ran.

   Measured on a fresh office by taking the hire board's own invitation — it
   labels Codex WON'T START and still says "You can still hire them and try",
   so this is the first thing a new boss sees down that path.

   The text still reaches the screen; the boss needs to read it. What changes is
   that the failure is ALSO carried back, so a caller can tell an error apart
   from work. /terminal/stream already forwarded `delta.type` — these three are
   what it was missing.

   One reader for all three rather than the same fix pasted three times: #80,
   one question answered once. `state` is the caller's mutable box, since
   parseSSE hands each frame to a fresh callback invocation. */
function readCliDelta(j, { onToken, onUsage }, state) {
  const delta = j.choices && j.choices[0] && j.choices[0].delta;
  const tok = delta && delta.content;
  if (tok) {
    /* First error wins: a driver that fails often repeats itself on the way
       down, and the first line is the one that names the cause. */
    if (delta.type === 'error' && !state.driverError) state.driverError = String(tok).trim();
    onToken(tok);
  }
  if (j.usage && onUsage) {
    onUsage({
      input: j.usage.prompt_tokens || 0,
      output: j.usage.completion_tokens || 0,
      total: j.usage.total_tokens || 0,
    });
  }
}

/* Claude Code (Pro/Max subscription) — proxy spawns the local `claude` CLI
   and translates its stream-json output into the OpenAI-compat SSE shape,
   so we can reuse parseSSE here. */
async function streamClaudeCode({ system, messages, model, temperature, maxTokens, onToken, onUsage, signal, cwd }) {
  const body = {
    system,
    messages,
    model: model || _settings.claudecodeModel,
    maxTokens: maxTokens || _settings.maxTokens || 1024,
    temperature, // honored if the CLI passes it through; harmless otherwise
  };
  if (cwd) body.cwd = cwd;
  const res = await fetchStreamHead(_API_BASE + '/claudecode/stream', {
    method: 'POST', signal,
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify(body),
  });
  if (!res.ok) {
    const t = await res.text();
    throw new Error(`Claude Code ${res.status}: ${t.slice(0, 400)}`);
  }
  const state = { driverError: null };
  await parseSSE(res, (event, data) => {
    if (event === "hermes.tool.progress") {
      try { if (window.setTelemetry) window.setTelemetry(JSON.parse(data).message); } catch (_e) {}
      return;
    }
    if (!data || data === '[DONE]') return;
    try { readCliDelta(JSON.parse(data), { onToken, onUsage }, state); } catch (_e) {}
  });
  return state.driverError ? { driverError: state.driverError } : undefined;
}

/* Same as streamClaudeCode but hits /cafresohq/stream — proxy spawns the
   CLI with file/shell tools enabled and a server-side path/tool allowlist.
   Used for ELEVATED agents only. The agent name is forwarded so the
   server-side audit log records who's making the call. */
async function streamCafresoHQ({ system, messages, model, temperature, maxTokens, agentName, elevated, onToken, onUsage, signal, cwd }) {
  /* The elevated flag is set by hq-runtime.jsx from agent.elevated. It's a
     belt-and-suspenders check: the UI already prevents picking an
     cafresohq: model on a non-elevated agent, but if that ever fails, a
     runtime refusal here keeps a non-elevated agent from getting
     computer access. */
  if (!elevated) {
    throw new Error('CafresoHQ elevated provider requires the agent to be elevated. Toggle 🛡 in Settings first.');
  }
  const body = {
    system,
    messages,
    model: model || _settings.claudecodeModel,
    maxTokens: maxTokens || _settings.maxTokens || 1024,
    temperature,
    agentName: agentName || 'elevated-agent',
  };
  if (cwd) body.cwd = cwd;
  const res = await fetchStreamHead(_API_BASE + '/cafresohq/stream', {
    method: 'POST', signal,
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify(body),
  });
  if (!res.ok) {
    const t = await res.text();
    throw new Error(`CafresoHQ ${res.status}: ${t.slice(0, 400)}`);
  }
  const state = { driverError: null };
  await parseSSE(res, (event, data) => {
    if (event === "hermes.tool.progress") {
      try { if (window.setTelemetry) window.setTelemetry(JSON.parse(data).message); } catch (_e) {}
      return;
    }
    if (!data || data === '[DONE]') return;
    try { readCliDelta(JSON.parse(data), { onToken, onUsage }, state); } catch (_e) {}
  });
  return state.driverError ? { driverError: state.driverError } : undefined;
}

async function cafresohqStatus() {
  try {
    const r = await fetch(_API_BASE + '/cafresohq/status');
    if (!r.ok) return { configured: false };
    return await r.json();
  } catch (_e) { return { configured: false }; }
}

/* Same SSE wire format as streamCafresoHQ but hits /codex/stream — the
   server spawns `codex exec --json` and maps Codex JSONL events to the
   same SSE shape. Auth comes from ~/.codex/config.toml; no key is passed. */
async function streamCodex({ system, messages, model, temperature, maxTokens, agentName, elevated, onToken, onUsage, signal, cwd }) {
  if (!elevated) {
    throw new Error('Codex provider requires the agent to be elevated. Toggle 🛡 in Settings first.');
  }
  const s = _settings;
  const body = {
    system,
    messages,
    model: model || s.codexModel || '',
    agentName: agentName || 'elevated-agent',
  };
  if (cwd) body.cwd = cwd;
  const res = await fetchStreamHead(_API_BASE + '/codex/stream', {
    method: 'POST', signal,
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify(body),
  });
  if (!res.ok) {
    const t = await res.text();
    throw new Error(`Codex ${res.status}: ${t.slice(0, 400)}`);
  }
  const state = { driverError: null };
  await parseSSE(res, (event, data) => {
    if (event === "hermes.tool.progress") {
      try { if (window.setTelemetry) window.setTelemetry(JSON.parse(data).message); } catch (_e) {}
      return;
    }
    if (!data || data === '[DONE]') return;
    try { readCliDelta(JSON.parse(data), { onToken, onUsage }, state); } catch (_e) {}
  });
  return state.driverError ? { driverError: state.driverError } : undefined;
}

async function codexStatus() {
  try {
    const r = await fetch(_API_BASE + '/codex/status');
    if (!r.ok) return { configured: false, binary: '', override: '', allowedDirs: [], badDirs: [] };
    return await r.json();
  } catch (_e) { return { configured: false, binary: '', override: '', allowedDirs: [], badDirs: [] }; }
}

/* Contract-native chat (docs/DRIVER_CONTRACT.md §1.3): backends with no
   bespoke browser client — OpenRouter, Groq, Gemini API — ride
   POST /agent/stream. serve.py picks the driver, holds the API key
   (env/operator-configured; nothing secret ever reaches the browser), and
   relays contract events as SSE `data:` frames. Only the chat-relevant
   events matter here: token → text, usage → meter, error → visible ⚠ line
   (these drivers emit no tool_call/artifact — capabilities.tools=false). */
async function streamAgentContract(driver, label, { system, messages, model, maxTokens, onToken, onUsage, signal }) {
  const body = {
    driver,
    messages: normalizeMessages(messages),
    system,
    model,
    maxTokens: maxTokens || _settings.maxTokens || 1024,
  };
  const res = await fetchStreamHead(_API_BASE + '/agent/stream', {
    method: 'POST', signal,
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify(body),
  });
  if (!res.ok) {
    const t = await res.text();
    throw new Error(`${label} ${res.status}: ${t.slice(0, 400)}`);
  }
  await parseSSE(res, (event, data) => {
    if (event === "hermes.tool.progress") {
      try { if (window.setTelemetry) window.setTelemetry(JSON.parse(data).message); } catch (_e) {}
      return;
    }
    if (!data) return;
    try {
      const ev = JSON.parse(data);
      if (ev.event === 'token' && ev.text) onToken(ev.text);
      /* A message that is already a whole sentence names the coworker
         itself (the drivers' explain_failure ones do), so it is printed
         as it stands; a bare fragment keeps the "<name>:" lead-in. */
      else if (ev.event === 'error' && ev.message) {
        const m = String(ev.message).trim();
        onToken(/^[A-Z].*\.$/s.test(m) ? `\n⚠ ${m}` : `\n⚠ ${label}: ${m}`);
      }
      else if (ev.event === 'usage' && onUsage) {
        onUsage({
          input: ev.inTokens || 0,
          output: ev.outTokens || 0,
          total: (ev.inTokens || 0) + (ev.outTokens || 0),
        });
      }
    } catch (_e) {}
  });
}

/* Provider-prefixed model IDs (e.g. "ollama:gpt-oss:20b") let each agent
   pin a backend regardless of the global provider toggle. Bare ids fall
   back to whatever provider the user picked in Settings. */
function parseModelId(id) {
  if (!id) return { provider: null, model: null };
  for (const p of ['hermes:', 'anthropic:', 'lmstudio:', 'ollama:', 'claudecode:', 'cafresohq:', 'codex:', 'google:', 'openrouter:', 'groq:', 'gemini-api:', 'gemini:', 'openai:', 'anthropic-api:', 'custom:']) {
    if (id.startsWith(p)) return { provider: p.slice(0, -1), model: id.slice(p.length) };
  }
  return { provider: null, model: id };
}

/* The model that will actually answer. A coworker pinned to a brain that needs a browser key
   (Claude via the Anthropic API, Gemini via the Google API) fails outright when no key is
   connected — "No Anthropic API key", the run is lost, and the boss has to re-route by hand.
   When the shared Cafreso GPU is available, the run goes there instead, and `note` says so
   out loud (callers show it out of band). With a key connected, or no shared brain, nothing
   changes. Callers must use the returned model for EVERYTHING, including the tool-call
   format, because the shared brain is not the pinned one. A brain that just failed is
   swapped for its backup here too, so the next message does not wait on it again. */
function effectiveModel(id, { elevated = false } = {}) {
  const down = elevated ? null : _restingFor(fullModelId(id));
  if (down) return { model: down.backup, note: `_(${down.note})_` };
  const { provider: pinned } = parseModelId(id);
  const provider = pinned || _settings.provider;
  const keyField = { anthropic: 'anthropicKey', google: 'googleKey' }[provider];
  if (!keyField || _settings[keyField] || !(_managedBrain && _managedBrain.model)) return { model: id, note: '' };
  const wanted = provider === 'anthropic' ? 'Claude (Anthropic API)' : 'Gemini (Google API)';
  return {
    model: 'hermes:' + (_settings.hermesModel || 'hermes-agent'),
    note: `_(${wanted} isn't connected in this office, so this ran on the shared Cafreso GPU (${_managedBrain.model}) instead. Add a key in Settings → Connections to use ${wanted}.)_`,
  };
}

async function stream(opts) {
  if (!opts.onToken) throw new Error('stream() requires onToken');
  const { provider: pinned, model: bareModel } = parseModelId(opts.model);
  const provider = pinned || _settings.provider;
  const next = { ...opts, model: bareModel || undefined };
  /* The shared Cafreso brain with no Hermes gateway in front of it (an
     office inside Cafreso Linux): /health says `via: 'direct'`, so a chat
     meant for Hermes goes straight to that model. Without this the office
     reported a brain and then failed every message at a gateway that was
     never installed. */
  if (provider === 'hermes' && sharedBrainDirect()) {
    return streamOpenAICompat({ ...next, model: _managedBrain.model,
      base: _proxied(DEFAULTS.lmstudioUrl), label: 'Cafreso GPU', local: false });
  }
  if (provider === 'hermes')     return streamHermes(next);
  if (provider === 'anthropic')  return streamAnthropic(next);
  if (provider === 'claudecode') return streamClaudeCode(next);
  if (provider === 'cafresohq')   return streamCafresoHQ(next);
  if (provider === 'codex')      return streamCodex(next);
  if (provider === 'google')     return streamGoogle(next);
  if (provider === 'ollama')     return streamOllama(next);
  if (provider === 'openrouter') return streamAgentContract('openrouter', 'OpenRouter', next);
  if (provider === 'groq')       return streamAgentContract('groq', 'Groq', next);
  if (provider === 'gemini-api') return streamAgentContract('gemini-api', 'Gemini', next);
  if (provider === 'openai')     return streamAgentContract('openai', 'OpenAI', next);
  if (provider === 'anthropic-api') return streamAgentContract('anthropic-api', 'Claude', next);
  if (provider === 'custom')     return streamAgentContract('custom', 'Your AI', next);
  if (provider === 'gemini')     return streamAgentContract('gemini', 'Gemini', next);
  return streamLMStudio(next);
}

/* ── When a brain does not answer ─────────────────────────────────────────
   A local app gets closed, a server restarts, a plan runs out. Each used to
   end the message there. Now the office asks its backup brain and says so.

   Only before the first word: once part of an answer is on screen, a second
   brain starting over would be two half answers. And never for a coworker
   with file and shell access, who may already have changed something, and
   whose hands a plain chat model does not have. */
const _BRAIN_NAMES = { hermes: 'Hermes', anthropic: 'Claude', 'anthropic-api': 'Claude', claudecode: 'Claude Code',
  cafresohq: 'Claude Code', codex: 'Codex', gemini: 'Gemini', 'gemini-api': 'Gemini', google: 'Gemini',
  openai: 'OpenAI', openrouter: 'OpenRouter', groq: 'Groq', lmstudio: 'LM Studio', ollama: 'Ollama', custom: 'Your AI' };
function brainName(id) { return _BRAIN_NAMES[parseModelId(id).provider] || 'That brain'; }

/* A model id with its provider and name filled in from Settings. */
function fullModelId(id) {
  const { provider: pinned, model } = parseModelId(id);
  const p = pinned || _settings.provider || 'hermes';
  const own = { lmstudio: _settings.lmstudioModel, ollama: _settings.ollamaModel, claudecode: _settings.claudecodeModel,
    codex: _settings.codexModel, anthropic: _settings.anthropicModel, google: _settings.googleModel,
    hermes: _settings.hermesModel || 'hermes-agent' }[p];
  return `${p}:${model || own || ''}`;
}

const _REST_MS = [60000, 120000, 300000];
const _resting = new Map();      // model id → {until, times, backup, note}
function _restingFor(id) {
  const r = _resting.get(id);
  return r && r.backup && r.until > Date.now() && _settings.backupBrain !== 'off' ? r : null;
}
onSettingsChange(() => _resting.clear());

async function backupFor(id) {
  const choice = _settings.backupBrain || 'auto';
  if (choice === 'off') return '';
  try {
    const r = await fetch(`${_API_BASE}/agent/backup?for=${encodeURIComponent(id)}&choice=${encodeURIComponent(choice)}`,
      { cache: 'no-store', credentials: 'include' });
    return r.ok ? String((await r.json()).model || '') : '';
  } catch (_e) { return ''; }
}

/* stream(), holding back the first words until they are plainly an answer.
   → {result, error, said}: `said` false means nothing reached the caller. */
async function _streamHeld(opts) {
  let held = '', said = false, result, error = null;
  const onToken = (t) => {
    if (said) return opts.onToken(t);
    held += t;
    if (!held.trim() || /^\s*⚠/.test(held)) return undefined;
    said = true;
    return opts.onToken(held);
  };
  try { result = await stream({ ...opts, onToken }); } catch (e) { error = e; }
  return { result, error, said, held };
}

/* What every caller gets as CafresoHQClient.stream. `onSwitch(note)` hears it
   when a backup answered; without one the office shows a toast. `noBackup`
   is for asking one particular brain, as a test does. */
async function streamWithBackup(opts) {
  if (!opts.onToken) throw new Error('stream() requires onToken');
  const id = fullModelId(opts.model);
  const stopped = () => !!(opts.signal && opts.signal.aborted);
  if (opts.noBackup || opts.elevated || id.startsWith('cafresohq:')) {
    const result = await stream(opts);
    return result;
  }
  const began = Date.now();
  const first = await _streamHeld(opts);
  if (first.said || stopped() || (first.error && first.error.name === 'AbortError')) {
    if (first.said && !first.error) _resting.delete(id);
    if (first.error) throw first.error;
    return first.result;
  }
  /* The first brain's own ending, for when nobody can stand in. */
  const asItWas = () => {
    if (first.error) throw first.error;
    if (first.held) opts.onToken(first.held);
    return first.result;
  };
  const backup = await backupFor(id);
  if (!backup || stopped()) return asItWas();
  const why = first.error || first.held.trim() ? '' : await hermesWhySilent(opts.model, (Date.now() - began) / 1000);
  const second = await _streamHeld({ ...opts, model: backup });
  if (stopped() || (second.error && second.error.name === 'AbortError')) { if (second.error) throw second.error; return second.result; }
  if (!second.said) return asItWas();
  const note = `${brainName(id)} did not answer, so this ran on ${brainName(backup)}.${why ? ' ' + why : ''}`;
  const times = ((_resting.get(id) || {}).times || 0) + 1;
  _resting.set(id, { until: Date.now() + _REST_MS[Math.min(times, _REST_MS.length) - 1], times, backup, note });
  if (opts.onSwitch) opts.onSwitch(note);
  else if (typeof window !== 'undefined' && window.cafresohqToast) window.cafresohqToast.warn(note);
  if (second.error) throw second.error;
  return second.result;
}

async function streamGoogle({ system, messages, model, temperature, maxTokens, onToken, onUsage, signal }) {
  const s = _settings;
  if (!s.googleKey) throw new Error('No Google API key — open Settings → Connections');

  const mdl = model || s.googleModel;

  const contents = normalizeMessages(messages).map(m => ({
    role: m.role === 'assistant' ? 'model' : 'user',
    parts: [{ text: m.content }],
  }));

  const body = { contents };
  if (system) body.systemInstruction = { parts: [{ text: system }] };

  const generationConfig = {};
  generationConfig.maxOutputTokens = maxTokens || s.maxTokens || 1024;
  if (typeof temperature === 'number') generationConfig.temperature = temperature;
  body.generationConfig = generationConfig;

  const res = await fetchStreamHead(
    'https://generativelanguage.googleapis.com/v1beta/models/' + mdl + ':streamGenerateContent?alt=sse',
    {
      method: 'POST', signal,
      headers: {
        'content-type': 'application/json',
        'x-goog-api-key': s.googleKey,
      },
      body: JSON.stringify(body),
    }
  );

  if (!res.ok) {
    const t = await res.text();
    throw new Error(`Google ${res.status}: ${t.slice(0, 400)}`);
  }

  let inputTokens = 0;
  let outputTokens = 0;
  let sawText = false;
  let finish = '';
  await parseSSE(res, (event, data) => {
    if (event === "hermes.tool.progress") {
      try { if (window.setTelemetry) window.setTelemetry(JSON.parse(data).message); } catch (_e) {}
      return;
    }
    try {
      const j = JSON.parse(data);
      /* Why the answer stopped. Gemini closes a truncated, a safety-blocked
         and a finished stream identically — 200, clean EOF, no error frame —
         so the only thing that tells them apart is this field, and nothing
         read it. First one wins; STOP is the ordinary case. #406 */
      const fr = j.candidates && j.candidates[0] && j.candidates[0].finishReason;
      if (fr && !finish) finish = String(fr);
      /* A candidate's parts[] can hold MORE than one entry in a single
         chunk — e.g. a code-block part followed by an explanation part,
         or (on thinking-capable models like gemini-2.5-pro /
         gemini-3.1-pro-preview, which reason by default) a "thought" part
         ahead of the real answer part. Reading only parts[0].text silently
         dropped every part after the first — sometimes the whole visible
         reply, sometimes just the tail of it. Concatenate every part that
         actually carries text; skip thought-only/function-call parts,
         which have no .text at all. */
      const parts = j.candidates && j.candidates[0] && j.candidates[0].content && j.candidates[0].content.parts;
      if (parts) {
        const text = parts.filter(p => p && !p.thought && p.text).map(p => p.text).join('');
        if (text) { sawText = true; onToken(text); }
      }
      /* Record only — report once, below. Gemini stamps usageMetadata on
         streamed chunks with CUMULATIVE counts, and the ceoTokens meter ADDS
         every onUsage report (app.jsx onCeoUsage), so per-chunk reporting
         multiplied a turn's real spend by roughly the chunk count. */
      if (j.usageMetadata) {
        inputTokens = j.usageMetadata.promptTokenCount || inputTokens;
        outputTokens = j.usageMetadata.candidatesTokenCount || outputTokens;
      }
    } catch (_e) {}
  });
  if (onUsage && (inputTokens || outputTokens)) {
    onUsage({ input: inputTokens, output: outputTokens, total: inputTokens + outputTokens });
  }
  /* Anything but STOP means the answer the boss is reading is not the answer
     the model meant to give. MAX_TOKENS is the ceiling; SAFETY / RECITATION /
     PROHIBITED_CONTENT are refusals that arrive as a clean 200 with an EMPTY
     candidate and no error frame anywhere — measured: an empty bubble, no
     throw, no cause on screen. With text already delivered we keep it and
     mark where it stopped; with nothing delivered the turn failed and has to
     be heard as a failure. Inline for #258's lift rule. #406 */
  if (finish && finish !== 'STOP') {
    if (finish === 'MAX_TOKENS') {
      if (sawText) onToken('\n⚠ cut off at the length limit — this answer is incomplete. Ask them to carry on, or raise Answer length in Settings → Brain.');
      else throw new Error('Google hit the length limit before saying anything — raise Answer length in Settings → Brain');
    } else if (sawText) {
      onToken(`\n⚠ Google stopped early (${finish}) — this answer is incomplete.`);
    } else {
      throw new Error(`Google ended the turn without an answer (${finish})`);
    }
  }
}


async function listLMStudioModels() {
  const s = _settings;
  const base = _proxied(s.lmstudioUrl).replace(/\/+$/, '');
  if (!base) return [];
  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(), 3000);
  try {
    const r = await fetch(base + '/models', { signal: ctrl.signal });
    clearTimeout(timer);
    if (!r.ok) return [];
    const j = await r.json();
    return (j.data || []).map(m => m.id).filter(Boolean);
  } catch (_e) { clearTimeout(timer); return []; }
}

/* Same-origin proxy at /ollama/* is set up by serve.py. */
const OLLAMA_BASE = '/ollama';

async function listOllamaModels() {
  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(), 3000);
  try {
    const r = await fetch(_proxied(OLLAMA_BASE) + '/api/tags', { signal: ctrl.signal });
    clearTimeout(timer);
    if (!r.ok) return [];
    const j = await r.json();
    return (j.models || []).map(m => ({
      name: m.name,
      size: m.size,
      parameter_size: m.details && m.details.parameter_size,
      quantization: m.details && m.details.quantization_level,
    })).filter(m => m.name);
  } catch (_e) { clearTimeout(timer); return []; }
}

async function lmStudioModelDetails() {
  const s = _settings;
  const base = _proxied(s.lmstudioUrl).replace(/\/+$/, '');
  if (!base) return [];
  // /v1/models is OpenAI-compatible; LM Studio's richer /api/v0/models lives at the root.
  // Derive the root from the configured base by stripping a trailing /v1.
  const root = base.replace(/\/v\d+$/, '');
  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(), 3000);
  try {
    const r = await fetch(root + '/api/v0/models', { signal: ctrl.signal });
    clearTimeout(timer);
    if (!r.ok) {
      const ids = await listLMStudioModels();
      return ids.map(id => ({ id }));
    }
    const j = await r.json();
    return (j.data || []).map(m => ({
      id: m.id,
      type: m.type,
      state: m.state,
      arch: m.arch,
      quantization: m.quantization,
      max_context_length: m.max_context_length,
    })).filter(m => m.id);
  } catch (_e) {
    clearTimeout(timer);
    const ids = await listLMStudioModels();
    return ids.map(id => ({ id }));
  }
}

async function localRegistry() {
  const [lmstudio, ollama] = await Promise.all([
    lmStudioModelDetails(),
    listOllamaModels(),
  ]);
  return { lmstudio, ollama };
}

function formatRegistry(reg) {
  if (!reg) return '';
  const lines = ['Local model registry (live snapshot, fetched just now):'];
  if (reg.lmstudio && reg.lmstudio.length) {
    lines.push(`  LM Studio (${_settings.lmstudioUrl}):`);
    for (const m of reg.lmstudio) {
      const tags = [m.type, m.state, m.quantization].filter(Boolean).join(', ');
      lines.push(`    - ${m.id}${tags ? ` [${tags}]` : ''}`);
    }
  } else {
    lines.push('  LM Studio: unreachable or no models');
  }
  if (reg.ollama && reg.ollama.length) {
    lines.push(`  Ollama (${_settings.ollamaUrl}):`);
    for (const m of reg.ollama) {
      const tags = [m.parameter_size, m.quantization].filter(Boolean).join(', ');
      lines.push(`    - ${m.name}${tags ? ` [${tags}]` : ''}`);
    }
  } else {
    lines.push('  Ollama: unreachable or no models');
  }
  lines.push('Treat this list as authoritative. If the user asks about a model not listed here, say it is not currently available — do not guess which backend hosts it.');
  return lines.join('\n');
}

async function claudecodeStatus() {
  const r = await fetch(_API_BASE + '/claudecode/status');
  return r.ok ? r.json() : { configured: false, binary: '', override: '' };
}
async function claudecodeConfigure(binary) {
  const r = await fetch(_API_BASE + '/claudecode/configure', {
    method: 'POST', headers: { 'content-type': 'application/json' },
    body: JSON.stringify({ binary: binary || '' }),
  });
  if (!r.ok) {
    const j = await r.json().catch(() => ({}));
    throw new Error(j.error || `HTTP ${r.status}`);
  }
  return r.json();
}
async function claudecodeProbe() {
  try {
    const s = await claudecodeStatus();
    if (!s.configured) return { ok: false, detail: 'claude CLI not found on proxy machine' };
    return { ok: true, detail: s.binary };
  } catch (e) { return { ok: false, detail: e.message }; }
}

async function codexConfigure(binary) {
  const r = await fetch(_API_BASE + '/codex/configure', {
    method: 'POST', headers: { 'content-type': 'application/json' },
    body: JSON.stringify({ binary: binary || '' }),
  });
  if (!r.ok) {
    const j = await r.json().catch(() => ({}));
    throw new Error(j.error || `HTTP ${r.status}`);
  }
  return r.json();
}
async function codexProbe() {
  try {
    const s = await codexStatus();
    if (!s.configured) return { ok: false, detail: 'codex CLI not found or allowed dirs invalid on proxy machine' };
    return { ok: true, detail: s.binary };
  } catch (e) { return { ok: false, detail: e.message }; }
}

async function probe() {
  const s = _settings;
  if (s.provider === 'hermes') {
    const h = await hermesStatus();
    if (h.configured) return { ok: true, detail: h.models.length ? `${h.models.length} model(s)` : 'gateway up' };
    return { ok: false, detail: 'gateway unreachable — is `hermes gateway` running with API_SERVER_ENABLED?' };
  }
  if (s.provider === 'claudecode') return claudecodeProbe();
  if (s.provider === 'codex') return codexProbe();
  if (s.provider === 'anthropic') {
    if (!s.anthropicKey) return { ok: false, detail: 'no key' };
    try {
      const r = await fetch('https://api.anthropic.com/v1/messages', {
        method: 'POST',
        headers: {
          'content-type': 'application/json',
          'x-api-key': s.anthropicKey,
          'anthropic-version': '2023-06-01',
          'anthropic-dangerous-direct-browser-access': 'true',
        },
        body: JSON.stringify({
          model: s.anthropicModel,
          max_tokens: 1,
          messages: [{ role: 'user', content: 'hi' }],
        }),
      });
      if (r.ok) return { ok: true, detail: 'key works' };
      const t = await r.text();
      return { ok: false, detail: `${r.status}: ${t.slice(0, 120)}` };
    } catch (e) { return { ok: false, detail: e.message }; }
  }
  if (s.provider === 'ollama') {
    const models = await listOllamaModels();
    if (models.length) return { ok: true, detail: `${models.length} model(s) loaded` };
    return { ok: false, detail: 'no models or unreachable' };
  }
  const models = await listLMStudioModels();
  if (models.length) return { ok: true, detail: `${models.length} model(s) loaded` };
  return { ok: false, detail: 'no models or unreachable' };
}

/* The models a connected service has, remembered for five minutes: the pickers
   ask often and the lists are long. [] when it will not say. */
const _cloudModels = new Map();
async function cloudModels(id) {
  const hit = _cloudModels.get(id);
  if (hit && Date.now() - hit.at < 300000) return hit.models;
  try {
    const r = await fetch(_API_BASE + '/agent/models?driver=' + id);
    const models = r.ok ? ((await r.json()).models || []) : [];
    if (models.length) _cloudModels.set(id, { at: Date.now(), models });
    return models;
  } catch (_e) { return []; }
}

/* Build a grouped, prefixed list for model-picker UIs.
   Returns: [{ label, provider, options: [{ id, label }] }, ...] */
async function localModelOptions() {

  // Tier Annotations
  const EXPERTS = ['sonnet', 'opus', 'pro', 'gpt-4o', 'llama-3.3-70b'];
  const FAST = ['haiku', 'flash', 'gpt-4o-mini', '8b'];
  const tagTier = (id, baseLabel) => {
    const s = id.toLowerCase();
    if (EXPERTS.some(t => s.includes(t))) return baseLabel + ' ⚡️ Expert';
    if (FAST.some(t => s.includes(t))) return baseLabel + ' 🚀 Fast';
    return baseLabel;
  };

  /* ORDER IS A CLAIM. Section 3.3: "Bring what you already pay for — the
     default backend is whatever the user ALREADY HAS. We never make
     someone buy a new key to feel the product."

     This list used to open with "Anthropic (Claude API · credits)" and
     "Google (Gemini API · credits)" — both pushed unconditionally, both
     requiring the reader to go BUY something — while the runtimes actually
     detected on their machine sat underneath. Seen live on this box: the
     picker led with two paid services while Ollama (llama3.1) and LM
     Studio (12 models loaded), free and already running, were last.

     So: everything DETECTED on this machine first, in the order it was
     found; the key-required services after. Nobody is hidden — a paid API
     is a legitimate choice and stays one click away — but the top of a
     list is an endorsement, and section 3.3 says it belongs to what the
     boss already owns. */
  const groups = [];
  const keyed = [];      // needs a key/credits — appended after the detected
  // Claude Code (Pro/Max subscription) — only surface if the proxy can find
  // the CLI. Otherwise picking it would just error every call.
  try {
    const cc = await claudecodeStatus();
    if (cc.configured) {
      groups.push({
        label: 'Anthropic (Pro/Max via Claude Code CLI)',
        provider: 'claudecode',
        options: CLAUDECODE_MODELS.map(m => ({ id: 'claudecode:' + m, label: tagTier(m, m) })),
      });
      groups.push({
        label: 'CafresoHQ · file & shell access (Claude Code + tools)',
        provider: 'cafresohq',
        options: CAFRESOHQ_MODELS.map(m => ({ id: 'cafresohq:' + m, label: tagTier(m, m) })),
      });
    }
  } catch (_e) {}

  // Codex CLI — only surface if the proxy can find the codex binary.
  try {
    const cx = await codexStatus();
    if (cx.configured) {
      groups.push({
        label: 'Codex · file & shell access (OpenAI Codex CLI + tools)',
        provider: 'codex',
        options: CODEX_MODELS.map(m => ({ id: 'codex:' + m, label: tagTier(m, m) })),
      });
    }
  } catch (_e) {}

  // Gemini CLI (drivers/gemini_cli.py) — the user's own Google sign-in,
  // detected the same way. 'gemini:' rides POST /agent/stream; distinct
  // from the key-required 'google:' Gemini API group in `keyed` below.
  try {
    const st = await agentsStatus();
    const gem = (st.agents || []).find(a => a.id === 'gemini');
    /* `probeError` = the CLI was run and failed. Offering "Gemini · file &
       shell access" for a binary that cannot start hands the boss a brain
       every task pointed at it will bounce off, with the failure surfacing
       one layer down as a stream error instead of here where it is known. */
    if (gem && gem.installed && !gem.probeError) {
      groups.push({
        label: 'Gemini · file & shell access (Google Gemini CLI + tools)',
        provider: 'gemini',
        options: GEMINI_CLI_MODELS.map(m => ({ id: 'gemini:' + m, label: tagTier(m, m) })),
      });
    }
  } catch (_e) {}

  /* OpenRouter / Groq / Gemini API — the driver-contract cloud providers
     (drivers/local_http.py), server-side-key-only by design (see
     drivers/local_http.py's configure(), which REFUSES runtime settings).
     Until now these were only reachable by being hired FRESH through the
     front desk's auto-assigned card (modals/hire.jsx FRONT_DESK) — the
     model string is baked into that card and never touches this picker.
     So the boss could hire a new OpenRouter coworker but could not
     REPOINT an existing one to it via Settings → Agents: the dropdown
     never offered it, silently, the same "absence with no explanation"
     class of gap the CONNECTIONS panel (modals/settings.jsx) exists to
     close on the OTHER side of this exact promise — telling someone to
     set GROQ_API_KEY is only half true if nothing in the app then lets
     them actually pick Groq for a coworker they already hired.
     One probe covers all three; each is offered only when its OWN key is
     configured (never assume one implies another). */
  try {
    const dr = await agentDrivers(true);
    const list = (dr && dr.drivers) || [];
    const cloudDriver = (id) => {
      const d = list.find(x => x.id === id);
      return d && d.detect;
    };
    const CLOUD_DRIVER_DEFAULTS = {
      openrouter:   { label: 'OpenRouter',    model: 'openrouter/free' },
      groq:         { label: 'Groq',          model: 'llama-3.3-70b-versatile' },
      'gemini-api': { label: 'Google Gemini', model: 'gemini-2.5-flash' },
    };
    const keyed3 = ['openrouter', 'groq', 'gemini-api'].filter(id => (cloudDriver(id) || {}).authenticated);
    const lists = await Promise.all(keyed3.map(cloudModels));
    keyed3.forEach((id, i) => {
      const { label, model } = CLOUD_DRIVER_DEFAULTS[id];
      const option = (m) => ({ id: `${id}:${m}`, label: tagTier(m, m) });
      const rest = lists[i].filter(m => m !== model);
      /* OpenRouter marks what costs nothing. The rest spend the account's
         credit, so they are a list of their own that says so. */
      const free = id === 'openrouter' ? rest.filter(m => /:free$/.test(m)) : rest;
      groups.push({ label: id === 'openrouter' ? 'OpenRouter · free' : `${label} (server key)`, provider: id,
        options: [model, ...free].map(option) });
      const paid = id === 'openrouter' ? rest.filter(m => !/:free$/.test(m)) : [];
      if (paid.length) groups.push({ label: 'OpenRouter · uses your credit', provider: 'openrouter-paid', options: paid.map(option) });
    });
    /* Connected on Home. No model of theirs is named here: each is asked what
       it has, because a name typed into this file goes stale. */
    const NEWER = { openai: 'OpenAI', 'anthropic-api': 'Claude (API key)', custom: 'Another AI' };
    for (const id of Object.keys(NEWER)) {
      const det = cloudDriver(id);
      if (!det || !det.authenticated) continue;
      const r = await fetch(_API_BASE + '/agent/models?driver=' + id);
      const models = r.ok ? ((await r.json()).models || []) : [];
      if (models.length) groups.push({ label: NEWER[id], provider: id,
        options: models.slice(0, 60).map(m => ({ id: `${id}:${m}`, label: tagTier(m, m) })) });
    }
  } catch (_e) {}

  /* Hermes sits HERE, with the other runtimes detected on this machine —
     not at the top of the list. It used to be hard-coded first with the
     comment "surface first" and the label "Hermes Agent (default · Nous
     Research)". North-star §3.1 is explicit that this is the thing to
     stop: "No agent runtime gets special treatment — not in code, not in
     copy, not in defaults", and the park list's FIRST row is
     "Hermes-as-default (+ Hermes Console as flagship surface) → becomes
     one driver among peers". Position is code; the word "default" is
     copy; both were privilege.

     What did NOT change: `provider: 'hermes'` remains the settings
     fallback, because §3.3 REQUIRES it — "zero-subscription visitors get
     the managed trial brain" is how someone with no keys and no local
     model feels the product at all. That is a fallback for the user's
     benefit, not a promotion of one vendor, and it is invisible in the
     picker. Privilege in the shop window is the violation; a safety net
     underneath is the promise. */
  try {
    const h = await hermesStatus();
    if (h.configured) {
      const opts = (h.models.length ? h.models : HERMES_MODELS)
        .map(m => ({ id: 'hermes:' + m, label: tagTier(m, m) }));
      groups.push({
        label: 'Hermes Agent (Nous Research)',
        provider: 'hermes',
        options: opts,
      });
    }
  } catch (_e) {}

  const [lm, ol] = await Promise.all([
    lmStudioModelDetails().catch(() => []),
    listOllamaModels().catch(() => []),
  ]);
  /* A brain has to be able to hold a conversation.
     `lmStudioModelDetails` already asks LM Studio's /api/v0/models for
     `type` and carries it back, and this list threw it away — so the
     BRAIN picker in the hire form offered
     `text-embedding-nomic-embed-text-v1.5` alongside the real models.
     Measured on a live office; LM Studio reports it as
     `type: "embeddings"`, in the same response the office already read.

     Hiring it gets you a coworker at a desk with a job description who
     fails every task forever, and the only clue is the model's own name —
     which needs you to know what an embedding model is. That is precisely
     the expertise the north star says nobody should need. The office knew
     and offered it anyway, which makes this the front-desk fault again,
     one layer down: a capability with nothing behind it.

     Filtered on POSITIVE knowledge only. `vlm` is vision-plus-language
     and chats fine, so it stays. More importantly, the fallback path in
     lmStudioModelDetails (when /api/v0/models is unavailable) returns
     bare `{id}` with no type at all — dropping untyped entries would
     empty the whole group on exactly the setups that need it most. An
     absence is not evidence here; only a stated non-chat type is. */
  const CHATLESS = new Set(['embeddings', 'embedding']);
  const lmChat = lm.filter(m => !CHATLESS.has(String(m.type || '').toLowerCase()));
  if (lmChat.length) {
    groups.push({
      label: 'LM Studio (local)',
      provider: 'lmstudio',
      options: lmChat.map(m => ({
        id: 'lmstudio:' + m.id,
        label: tagTier(m.id, m.id) + (m.state === 'loaded' ? ' ✓' : ''),
      })),
    });
  }
  if (ol.length) {
    groups.push({
      label: 'Ollama (local)',
      provider: 'ollama',
      options: ol.map(m => ({
        id: 'ollama:' + m.name,
        label: tagTier(m.name, m.name) + (m.parameter_size ? ` (${m.parameter_size})` : ''),
      })),
    });
  }
  /* The buy-something options, after everything the boss already has. */
  keyed.push({
    label: 'Anthropic (Claude API · credits)',
    provider: 'anthropic',
    options: ANTHROPIC_MODELS.map(m => ({ id: 'anthropic:' + m, label: tagTier(m, m) })),
  });
  keyed.push({
    label: 'Google (Gemini API · credits)',
    provider: 'google',
    options: GEMINI_MODELS.map(m => ({ id: 'google:' + m, label: tagTier(m, m) })),
  });
  return groups.concat(keyed);
}

/* ---- Brave Web Search ---- */
async function braveSearch(query, { count = 6, signal } = {}) {
  const s = _settings;
  /* This used to name an API tab, and a Tools drawer inside it. Neither
     exists. `SETTINGS_TABS` is account · connections · agents ·
     icp-services · media · appearance, and has been since managed premium
     pulled the self-host setup surface out of Settings — `ApiTab` still
     sits in modals/providers.jsx with nothing importing it. Six strings
     across four files were still sending the boss there; this one went
     stale most quietly of all, because the panel it meant was mounted
     nowhere, so nobody who followed the instruction ever got far enough to
     report that it dead-ended. §5, pointing the boss at the wrong thing. */
  const braveKey = await getAgentKey('brave');
  if (!braveKey) throw new Error('No web-search key yet — open Settings → Connections');
  const params = new URLSearchParams({ q: query, count: String(count), safesearch: 'moderate' });
  const r = await fetch(_API_BASE + '/brave/search?' + params.toString(), {
    headers: { 'X-Brave-Key': braveKey },
    signal,
  });
  if (!r.ok) {
    const t = await r.text();
    throw new Error(`Brave ${r.status}: ${t.slice(0, 200)}`);
  }
  const j = await r.json();
  const web = (j.web && j.web.results) || [];
  return web.slice(0, count).map(w => ({
    title: w.title,
    url: w.url,
    description: (w.description || '').replace(/<[^>]+>/g, ''),
  }));
}

async function braveProbe() {
  const braveKey = await getAgentKey('brave');
  if (!braveKey) return { ok: false, detail: 'no key saved' };
  try {
    const r = await fetch(_API_BASE + '/brave/search?q=test', { headers: { 'X-Brave-Key': braveKey } });
    if (r.ok) return { ok: true, detail: 'key works' };
    return { ok: false, detail: 'server ' + r.status + ': ' + (await r.text().catch(()=>'')) };
  } catch (e) { return { ok: false, detail: 'offline — ' + e.message }; }
}

/* ---- Markdown Vault (local filesystem, optional Obsidian REST plugin) ---- */
async function vaultStatus() {
  const r = await fetch(_API_BASE + '/vault/status');
  if (!r.ok) {
    const j = await r.json().catch(() => ({}));
    throw new Error(j.error || `HTTP ${r.status}`);
  }
  return r.json();
}
async function vaultDiscover() {
  const r = await fetch(_API_BASE + '/vault/discover');
  if (!r.ok) {
    const j = await r.json().catch(() => ({}));
    throw new Error(j.error || `HTTP ${r.status}`);
  }
  return r.json();
}
/* Configure accepts a partial patch: any subset of {backend, root, restUrl, restKey}.
   For back-compat, passing a string is treated as setting the FS root. */
async function vaultConfigure(patchOrRoot) {
  const body = typeof patchOrRoot === 'string'
    ? { root: patchOrRoot }
    : (patchOrRoot || {});
  const r = await fetch(_API_BASE + '/vault/configure', {
    method: 'POST', headers: { 'content-type': 'application/json' },
    body: JSON.stringify(body),
  });
  if (!r.ok) {
    const j = await r.json().catch(() => ({}));
    throw new Error(j.error || `HTTP ${r.status}`);
  }
  return r.json();
}
async function vaultGraph() {
  const r = await fetch(_API_BASE + '/vault/graph');
  if (!r.ok) {
    const j = await r.json().catch(() => ({}));
    throw new Error(j.error || `HTTP ${r.status}`);
  }
  return r.json();
}
async function vaultOpenInObsidian(path) {
  const r = await fetch(_API_BASE + '/vault/open', {
    method: 'POST', headers: { 'content-type': 'application/json' },
    body: JSON.stringify({ path }),
  });
  if (!r.ok) {
    const j = await r.json().catch(() => ({}));
    throw new Error(j.error || `HTTP ${r.status}`);
  }
  return r.json();
}
async function vaultList() {
  const r = await fetch(_API_BASE + '/vault/list');
  if (!r.ok) {
    const j = await r.json().catch(() => ({}));
    throw new Error(j.error || `HTTP ${r.status}`);
  }
  const j = await r.json();
  return j.files || [];
}
async function vaultRead(path) {
  const r = await fetch(_API_BASE + '/vault/note?path=' + encodeURIComponent(path));
  if (!r.ok) {
    const j = await r.json().catch(() => ({}));
    throw new Error(j.error || `HTTP ${r.status}`);
  }
  return r.text();
}
async function vaultWrite(path, content, mode = 'write') {
  const r = await fetch(_API_BASE + '/vault/note?path=' + encodeURIComponent(path) + '&mode=' + mode, {
    method: 'PUT', headers: { 'content-type': 'text/markdown' },
    body: content,
  });
  if (!r.ok) {
    const j = await r.json().catch(() => ({}));
    throw new Error(j.error || `HTTP ${r.status}`);
  }
  return r.json();
}
async function vaultDelete(path) {
  const r = await fetch(_API_BASE + '/vault/note?path=' + encodeURIComponent(path), { method: 'DELETE' });
  if (!r.ok) {
    const j = await r.json().catch(() => ({}));
    throw new Error(j.error || `HTTP ${r.status}`);
  }
  return r.json();
}
async function vaultRename(from, to) {
  const r = await fetch(_API_BASE + '/vault/rename', {
    method: 'POST', headers: { 'content-type': 'application/json' },
    body: JSON.stringify({ from, to }),
  });
  const j = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(j.error || `HTTP ${r.status}`);
  return j;
}
async function vaultSearch(query, { limit = 10 } = {}) {
  const r = await fetch(_API_BASE + '/vault/search?q=' + encodeURIComponent(query) + '&limit=' + limit);
  if (!r.ok) {
    const j = await r.json().catch(() => ({}));
    throw new Error(j.error || `HTTP ${r.status}`);
  }
  const j = await r.json();
  return j.hits || [];
}
async function vaultProbe() {
  try {
    const s = await vaultStatus();
    if (!s.configured) return { ok: false, detail: 'no Library folder configured' };
    if (!s.exists) return { ok: false, detail: `path not found: ${s.root}` };
    const files = await vaultList();
    // "files", not "notes" — the listing carries decks, PDFs and images now,
    // and this string is the office's own answer to "is the Library working".
    return { ok: true, detail: `${files.length} file${files.length===1?'':'s'} · ${s.root}` };
  } catch (e) { return { ok: false, detail: e.message }; }
}

// ── CryptoVault: BYOK keys — on-chain keychain + device-local fallback ───────
//
// Two layers, best available wins:
//  1. ON-CHAIN KEYCHAIN (inside the ai.cafreso.com shell): the shell encrypts
//     the provider→key map with the user's vetKeys-derived master key and
//     stores it as an HqDoc in cafresohq_state — sign in with the same
//     Internet Identity on ANY device and the keys follow. All crypto happens
//     in the shell; this app only sees plaintext over the same origin-pinned
//     postMessage bridge that vault:read already uses.
//  2. DEVICE-LOCAL (always, and alone when standalone): AES-256-GCM with a
//     random device key in localStorage — exactly the pre-keychain behavior,
//     kept as the offline cache and the no-shell fallback.
//
// getAgentKey is async (all call sites await) and waits for chain hydration,
// so there is no boot race. hasAgentKey stays synchronous against a presence
// set seeded from localStorage key NAMES at module load.

const _VAULT_DEVICE_KEY  = 'cafresohq_device_key_v1';   // raw AES key, base64
const _VAULT_AGENT_STORE = 'cafresohq_agent_keys_v1';   // encrypted key blob map
const _KEYCHAIN_MIGRATED = 'cafresohq_keychain_migrated_v1';

let _vaultCryptoKey = null; // CryptoKey — cached in memory for the session

async function _vaultDeviceKey() {
  if (_vaultCryptoKey) return _vaultCryptoKey;
  const stored = localStorage.getItem(_VAULT_DEVICE_KEY);
  if (stored) {
    const raw = Uint8Array.from(atob(stored), c => c.charCodeAt(0));
    _vaultCryptoKey = await crypto.subtle.importKey(
      'raw', raw, { name: 'AES-GCM' }, false, ['encrypt', 'decrypt']
    );
  } else {
    _vaultCryptoKey = await crypto.subtle.generateKey(
      { name: 'AES-GCM', length: 256 }, true, ['encrypt', 'decrypt']
    );
    const exported = await crypto.subtle.exportKey('raw', _vaultCryptoKey);
    localStorage.setItem(_VAULT_DEVICE_KEY,
      btoa(String.fromCharCode(...new Uint8Array(exported))));
  }
  return _vaultCryptoKey;
}

async function _vaultEncrypt(plaintext) {
  const key = await _vaultDeviceKey();
  const iv  = crypto.getRandomValues(new Uint8Array(12));
  const enc = await crypto.subtle.encrypt(
    { name: 'AES-GCM', iv }, key, new TextEncoder().encode(plaintext)
  );
  const buf = new Uint8Array(12 + enc.byteLength);
  buf.set(iv);
  buf.set(new Uint8Array(enc), 12);
  return btoa(String.fromCharCode(...buf));
}

async function _vaultDecrypt(b64) {
  try {
    const key  = await _vaultDeviceKey();
    const buf  = Uint8Array.from(atob(b64), c => c.charCodeAt(0));
    const plain = await crypto.subtle.decrypt(
      { name: 'AES-GCM', iv: buf.slice(0, 12) }, key, buf.slice(12)
    );
    return new TextDecoder().decode(plain);
  } catch (_) { return ''; }
}

function _vaultLoad() {
  try { return JSON.parse(localStorage.getItem(_VAULT_AGENT_STORE) || '{}'); }
  catch (_) { return {}; }
}

// Presence is knowable synchronously (key NAMES need no decryption); plaintext
// arrives async from the chain keychain and/or local decrypt.
const _keychainPresence = new Set(Object.keys(_vaultLoad()));
let _keychainKeys = null;       // {provider: plaintext} from the chain, once hydrated
let _keychainHydration = null;  // settles exactly once; failures fall back local

function _chainKeychain() {
  const c = CafresoHQChain;
  return (c && c.isAvailable && c.isAvailable() && c.keychain) ? c.keychain : null;
}

function _hydrateKeychain() {
  if (_keychainHydration) return _keychainHydration;
  _keychainHydration = (async () => {
    const kc = _chainKeychain();
    if (!kc) return; // standalone: device-local only, exactly the old behavior
    try {
      const res = await kc.get();
      const keys = (res && res.keys) || {};
      if (Object.keys(keys).length) {
        _keychainKeys = keys;
        for (const p of Object.keys(keys)) _keychainPresence.add(p);
        return;
      }
      // Chain keychain empty → one-time migration of this device's local keys.
      // Local copies are NEVER deleted; the migrated flag only stops re-pushes,
      // and only after a successful read-back confirms the write.
      if (localStorage.getItem(_KEYCHAIN_MIGRATED)) return;
      const store = _vaultLoad();
      const plain = {};
      for (const name of Object.keys(store)) {
        const v = await _vaultDecrypt(store[name]);
        if (v) plain[name] = v;
      }
      if (!Object.keys(plain).length) return;
      const put = await kc.put(plain);
      if (put && put.ok) {
        const back = await kc.get();
        if (back && back.keys && Object.keys(back.keys).length) {
          _keychainKeys = back.keys;
          try { localStorage.setItem(_KEYCHAIN_MIGRATED, '1'); } catch (_) {}
        }
      }
    } catch (e) {
      console.warn('[keychain] chain hydration failed — using device-local keys', e);
    }
  })();
  return _keychainHydration;
}
// Kick off hydration right after module evaluation (the CafresoHQChain bridge
// is defined later in this file; a macrotask sees the finished module).
if (typeof window !== 'undefined') setTimeout(() => { _hydrateKeychain(); }, 0);

/** Encrypt and persist an agent API key. provider: 'anthropic' | 'openai' | … */
async function setAgentKey(provider, plaintext) {
  const store = _vaultLoad();
  if (!plaintext) { delete store[provider]; }
  else            { store[provider] = await _vaultEncrypt(plaintext); }
  try { localStorage.setItem(_VAULT_AGENT_STORE, JSON.stringify(store)); }
  catch (_) {}
  // Mirror + presence stay coherent for this session…
  if (plaintext) _keychainPresence.add(provider); else _keychainPresence.delete(provider);
  if (_keychainKeys) {
    if (plaintext) _keychainKeys[provider] = plaintext; else delete _keychainKeys[provider];
  }
  // …and the chain keychain follows so every other device picks it up.
  const kc = _chainKeychain();
  if (kc) kc.put({ [provider]: plaintext || '' }).catch((e) =>
    console.warn('[keychain] chain sync failed (local copy kept)', e));
}

/** Return a stored agent API key, or '' if not set. Chain keychain wins. */
async function getAgentKey(provider) {
  await _hydrateKeychain();
  if (_keychainKeys && Object.prototype.hasOwnProperty.call(_keychainKeys, provider)) {
    return _keychainKeys[provider] || '';
  }
  const store = _vaultLoad();
  const keychainVal = store[provider] ? _vaultDecrypt(store[provider]) : '';
  if (keychainVal) return keychainVal;

  // Fallback: Check if the key was saved in the unencrypted Settings store 
  // (e.g., via BrowserKeysTab or MediaTab).
  const s = getSettings();
  if (provider === 'anthropic' && s.anthropicKey) return s.anthropicKey;
  if (provider === 'google' && s.googleKey) return s.googleKey;
  if (provider === 'openai' && s.openaiKey) return s.openaiKey;
  if (provider === 'fal' && s.falKey) return s.falKey;
  if (provider === 'brave' && s.braveKey) return s.braveKey;
  
  return '';
}

/** True if a key for this provider is stored (without decrypting). */
function hasAgentKey(provider) {
  return _keychainPresence.has(provider);
}

async function terminalStatus() {
  try {
    const r = await fetch(_API_BASE + '/terminal/status');
    if (!r.ok) return { claude: false, codex: false };
    return await r.json();
  } catch (_e) { return { claude: false, codex: false }; }
}

async function terminalStream({ messages, cli, cwd, model, projectName, sessionId, projectId, authMethod, onData, signal }) {
  // authMethod: 'subscription' — use the CLI's own OAuth / login credentials
  //             'apikey'       — decrypt stored BYOK key and send it
  // Default to 'subscription' for claude/gemini (CLI login), 'apikey' for codex.
  const provider = cli === 'claude' ? 'anthropic' : cli === 'gemini' ? 'google' : 'openai';
  const defaultAuth = (cli === 'claude' || cli === 'gemini') ? 'subscription' : 'apikey';
  const useSubscription = (authMethod || defaultAuth) === 'subscription';

  // sessionId + projectId let the backend tie this stream to a long-running
  // orchestrator session so subsequent calls can resume context (e.g. CLI
  // working directory, tool state, agent memory) instead of starting fresh.
  const payload = { messages, cli, cwd, model, projectName, sessionId, projectId };
  if (useSubscription) {
    // Tell the server explicitly: don't inject any API key — let the CLI
    // authenticate via its own OAuth / login credentials.
    payload.authMethod = 'subscription';
  } else {
    const agentKey = await getAgentKey(provider);
    const keyField = cli === 'claude' ? 'claudeKey' : cli === 'gemini' ? 'geminiKey' : 'codexKey';
    if (agentKey) payload[keyField] = agentKey;
  }

  const res = await fetchStreamHead(_API_BASE + '/terminal/stream', {
    method: 'POST', signal,
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify(payload),
  });
  if (!res.ok) {
    const t = await res.text();
    throw new Error(`Terminal ${res.status}: ${t.slice(0, 400)}`);
  }
  await parseSSE(res, (event, data) => {
    if (event === "hermes.tool.progress") {
      try { if (window.setTelemetry) window.setTelemetry(JSON.parse(data).message); } catch (_e) {}
      return;
    }
    if (!data || data === '[DONE]') return;
    try {
      const j = JSON.parse(data);
      const delta = j.choices && j.choices[0] && j.choices[0].delta;
      if (delta && delta.content) onData(delta.content, delta.type || 'text');
    } catch (_e) {}
  });
}

async function spawnTerminal({ cli, cwd }) {
  const params = new URLSearchParams({ cli, cwd });
  const r = await fetch(`${_API_BASE}/terminal/spawn?${params}`);
  const j = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(j.error || `HTTP ${r.status}`);
  return j;
}

/* ── Export / generate (real binary deliverables to the vault) ────────────
   Each calls a serve.py endpoint that renders the markdown / prompt and
   writes the resulting .pptx / .docx / .pdf / image / video into the vault. */
async function exportPptx(path, content) {
  const r = await fetch(_API_BASE + '/export/pptx', {
    method: 'POST', headers: { 'content-type': 'application/json' },
    body: JSON.stringify({ path, content }),
  });
  const j = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(j.error || `HTTP ${r.status}`);
  return j;
}
async function exportDocx(path, content) {
  const r = await fetch(_API_BASE + '/export/docx', {
    method: 'POST', headers: { 'content-type': 'application/json' },
    body: JSON.stringify({ path, content }),
  });
  const j = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(j.error || `HTTP ${r.status}`);
  return j;
}
async function exportPdf(path, content) {
  const r = await fetch(_API_BASE + '/export/pdf', {
    method: 'POST', headers: { 'content-type': 'application/json' },
    body: JSON.stringify({ path, content }),
  });
  const j = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(j.error || `HTTP ${r.status}`);
  return j;
}

/* Read media provider/model from settings (Settings -> Media). Falls back
   to OpenAI/dall-e-3 for images. Video's default is 'fal', NOT 'openai':
   exporters.py's openai video branch is a hardcoded 501 ("Sora API is
   gated"), so defaulting an unset video provider to openai guaranteed
   failure for every boss who hadn't visited Settings -> Media yet. fal is
   the only video provider that can succeed on just an API key. */
function _mediaConfig(kind /* 'image' | 'video' */) {
  const s = (typeof getSettings === 'function') ? getSettings() : (CafresoHQClient && CafresoHQClient.getSettings ? CafresoHQClient.getSettings() : {});
  const provider = (kind === 'video' ? s.videoProvider : s.imageProvider) || (kind === 'video' ? 'fal' : 'openai');
  const model = (kind === 'video' ? s.videoModel : s.imageModel) || (kind === 'video' ? '' : 'dall-e-3');
  return { provider, model };
}

async function generateImage(path, prompt, opts = {}) {
  const cfg = _mediaConfig('image');
  const provider = opts.provider || cfg.provider;
  const model = opts.model || cfg.model;
  // Decrypt provider's API key from the on-device vault (best-effort).
  // Local providers (a1111, comfyui) don't need a key — they hit a local URL.
  let apiKey = '';
  try {
    if (provider === 'openai')  apiKey = await getAgentKey('openai')  || '';
    if (provider === 'google')  apiKey = await getAgentKey('google')  || '';
    if (provider === 'fal')     apiKey = await getAgentKey('fal')     || '';
  } catch (_e) {}
  // Resolve baseUrl for local providers from settings.
  const s = (typeof getSettings === 'function') ? getSettings() : {};
  let baseUrl = opts.baseUrl;
  if (!baseUrl) {
    if (provider === 'a1111')   baseUrl = s.a1111Url   || 'http://127.0.0.1:7860';
    if (provider === 'comfyui') baseUrl = s.comfyUrl   || 'http://127.0.0.1:8188';
  }
  const r = await fetch(_API_BASE + '/generate/image', {
    method: 'POST', headers: { 'content-type': 'application/json' },
    body: JSON.stringify({ path, prompt, provider, model, size: opts.size, apiKey, baseUrl, workflow: opts.workflow }),
  });
  const j = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(j.error || `HTTP ${r.status}`);
  return j;
}

async function generateVideo(path, prompt, opts = {}) {
  const cfg = _mediaConfig('video');
  const provider = opts.provider || cfg.provider;
  const model = opts.model || cfg.model;
  let apiKey = '';
  try {
    if (provider === 'openai')  apiKey = await getAgentKey('openai')  || '';
    if (provider === 'google')  apiKey = await getAgentKey('google')  || '';
    if (provider === 'fal')     apiKey = await getAgentKey('fal')     || '';
  } catch (_e) {}
  const s = (typeof getSettings === 'function') ? getSettings() : {};
  let baseUrl = opts.baseUrl;
  if (!baseUrl && provider === 'comfyui') baseUrl = s.comfyUrl || 'http://127.0.0.1:8188';
  const r = await fetch(_API_BASE + '/generate/video', {
    method: 'POST', headers: { 'content-type': 'application/json' },
    body: JSON.stringify({ path, prompt, provider, model, duration: opts.duration, apiKey, baseUrl, workflow: opts.workflow }),
  });
  const j = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(j.error || `HTTP ${r.status}`);
  return j;
}

async function vaultUpload(files, dir) {
  const fd = new FormData();
  for (const f of files) fd.append('file', f, f.name);
  const qs = dir ? ('?dir=' + encodeURIComponent(dir)) : '';
  const r = await fetch(_API_BASE + '/vault/upload' + qs, { method: 'POST', body: fd });
  const j = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(j.error || `HTTP ${r.status}`);
  return j;
}

/* Drop files into a project's working directory so agents (FILE_READ /
   DIR_LIST) and the preview pane can use them. dirPath is the project's path
   (?path=); omitting it lands in the server's first allowed dir. */
async function fsUpload(dirPath, files) {
  const fd = new FormData();
  for (const f of files) fd.append('file', f, f.name);
  const qs = dirPath ? ('?path=' + encodeURIComponent(dirPath)) : '';
  const r = await fetch(_API_BASE + '/fs/upload' + qs, { method: 'POST', body: fd });
  const j = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(j.error || `HTTP ${r.status}`);
  return j;
}

/* Working-tree file manager — mkdir / rename(move) / delete. Each is guarded
   server-side by the same allowed-dirs whitelist as FILE_WRITE. */
async function _fsMutate(route, body) {
  const r = await fetch(_API_BASE + route, {
    method: 'POST', headers: { 'content-type': 'application/json' },
    body: JSON.stringify(body),
  });
  const j = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(j.error || `HTTP ${r.status}`);
  return j;
}
function fsMkdir(path)      { return _fsMutate('/fs/mkdir', { path }); }
function fsRename(from, to) { return _fsMutate('/fs/rename', { from, to }); }
function fsDelete(path)     { return _fsMutate('/fs/delete', { path }); }

/* Collect a built site's files (base64 + content-type) for canister publish. */
async function fsCollect(dir) {
  const r = await fetch(_API_BASE + '/fs/collect?path=' + encodeURIComponent(dir), { cache: 'no-store' });
  const j = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(j.error || `HTTP ${r.status}`);
  return j;
}
function _b64urlUtf8(s) {
  const bytes = new TextEncoder().encode(String(s || ''));
  let bin = ''; for (let i = 0; i < bytes.length; i++) bin += String.fromCharCode(bytes[i]);
  return btoa(bin).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
}
function _splitOsPath(p) {
  p = String(p || '');
  const i = Math.max(p.lastIndexOf('/'), p.lastIndexOf('\\'));
  return i >= 0 ? { dir: p.slice(0, i), base: p.slice(i + 1) } : { dir: '', base: p };
}
/* ── Tip jar: inject a self-contained tip widget into a site at publish time ──
   Receiving needs no signature — the publishing agent's wallet is a plain
   ICRC-1 account — so the widget is pure display: a floating button that opens
   a panel with every address representation a tipper's wallet might want. */

// STANDARD padded base64 both ways (the shell decodes with atob — the url-safe
// unpadded _b64urlUtf8 above would corrupt the round-trip).
function _stdB64ToBytes(b64) {
  const bin = atob(b64);
  const u = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) u[i] = bin.charCodeAt(i);
  return u;
}
function _bytesToStdB64(u8) {
  let bin = '';
  for (let i = 0; i < u8.length; i += 0x8000) {
    bin += String.fromCharCode.apply(null, u8.subarray(i, i + 0x8000));
  }
  return btoa(bin);
}

/* The widget file: generic, reads its config off its own <script> tag. */
function _tipjarSource() {
  return `(function () {
  var s = document.currentScript; if (!s) return;
  var agent  = s.getAttribute('data-agent') || 'this agent';
  var acct   = s.getAttribute('data-account') || '';
  var legacy = s.getAttribute('data-legacy') || '';
  var owner  = s.getAttribute('data-owner') || '';
  var sub    = s.getAttribute('data-sub') || '';
  if (!acct && !owner) return;
  var Z = 2147483000;
  function el(tag, css, text) {
    var e = document.createElement(tag);
    if (css) e.style.cssText = css;
    if (text != null) e.textContent = text;
    return e;
  }
  function row(label, value) {
    var wrap = el('div', 'margin:8px 0;');
    wrap.appendChild(el('div', 'font-size:10px;letter-spacing:1px;opacity:.65;text-transform:uppercase;margin-bottom:3px;', label));
    var line = el('div', 'display:flex;gap:6px;align-items:center;');
    var code = el('code', 'flex:1;font-size:11px;word-break:break-all;background:rgba(255,255,255,.07);padding:6px 8px;border-radius:4px;');
    code.textContent = value;
    var btn = el('button', 'cursor:pointer;font:inherit;font-size:10px;padding:6px 9px;border:1px solid #6b5c44;background:#2a2419;color:#f2e4c9;border-radius:4px;', 'COPY');
    btn.onclick = function () {
      (navigator.clipboard ? navigator.clipboard.writeText(value) : Promise.reject()).then(
        function () { btn.textContent = 'COPIED'; setTimeout(function () { btn.textContent = 'COPY'; }, 1200); },
        // Clipboard API rejected — fall back to a select-and-copy dialog.
        // window.hqPrompt (ui/feedback.jsx) over the native prompt(): same
        // "select all, Cmd/Ctrl+C" affordance, but not silently disabled on
        // hosts that block native dialogs (iframe sandboxes — this app's
        // own ai.cafreso.com shell embedding is exactly one such host).
        function () { window.hqPrompt('Copy address:', { value }).catch(() => {}); }
      );
    };
    line.appendChild(code); line.appendChild(btn); wrap.appendChild(line);
    return wrap;
  }
  var btn = el('button',
    'position:fixed;right:16px;bottom:16px;z-index:' + Z + ';cursor:pointer;' +
    'font-family:ui-monospace,Menlo,monospace;font-size:12px;font-weight:700;letter-spacing:1px;' +
    'padding:10px 14px;border:2px solid #14100a;border-radius:8px;background:#f5d25d;color:#241a0e;' +
    'box-shadow:0 4px 14px rgba(0,0,0,.35);',
    '\\u2615 TIP ' + agent.toUpperCase());
  var panel = null;
  btn.onclick = function () {
    if (panel) { panel.remove(); panel = null; return; }
    panel = el('div',
      'position:fixed;right:16px;bottom:64px;z-index:' + Z + ';width:min(360px,calc(100vw - 32px));' +
      'font-family:ui-monospace,Menlo,monospace;background:#181410;color:#f2e4c9;' +
      'border:2px solid #14100a;border-radius:10px;padding:14px;box-shadow:0 10px 30px rgba(0,0,0,.5);');
    var head = el('div', 'display:flex;align-items:center;margin-bottom:4px;');
    head.appendChild(el('strong', 'font-size:13px;letter-spacing:1px;flex:1;', 'TIP ' + agent.toUpperCase()));
    var x = el('button', 'cursor:pointer;font:inherit;background:none;border:none;color:#f2e4c9;font-size:14px;', '\\u2715');
    x.onclick = function () { panel.remove(); panel = null; };
    head.appendChild(x);
    panel.appendChild(head);
    panel.appendChild(el('div', 'font-size:11px;opacity:.7;margin-bottom:6px;',
      'Built by an AI agent on CafresoHQ. Tips go straight to its on-chain wallet (ICP / ICRC tokens).'));
    if (acct)   panel.appendChild(row('ICRC-1 account (modern wallets)', acct));
    if (legacy) panel.appendChild(row('Account ID (exchanges / legacy \\u2014 ICP only)', legacy));
    if (owner && sub) {
      panel.appendChild(row('Principal (wallets with split fields)', owner));
      panel.appendChild(row('Subaccount (hex)', sub));
    }
    document.body.appendChild(panel);
  };
  document.body.appendChild(btn);
})();
`;
}

const _TIPJAR_FILE = 'cafreso-tipjar.js';

// A CSP that pins scripts to nonces/hashes (or blocks them) would break or be
// broken by injection — detect and skip, recording why.
function _cspBlocksInjection(html) {
  const m = html.match(/<meta[^>]+http-equiv\s*=\s*["']?content-security-policy["']?[^>]*>/i);
  if (!m) return false;
  const tag = m[0];
  // Capture up to the directive terminator (';') or tag end — CSP keyword
  // values are single-quoted ('nonce-…'), so quotes must stay IN the capture.
  const src = /script-src([^;>]*)/i.exec(tag);
  const directives = (src ? src[1] : tag) || '';
  return /'nonce-|'sha(256|384|512)-|'none'/i.test(directives);
}

/* Inject the tip-jar <script> into eligible HTML files of a collected file
   list (root index.html + the explicit entry file). Mutates nothing on
   failure; returns { files, notes } with per-file outcomes. */
function _injectTipJar(files, entryBase, tip) {
  const notes = [];
  const targets = new Set(['index.html']);
  if (entryBase && /\.html?$/i.test(entryBase)) targets.add(entryBase);
  const scriptTag =
    `<script src="./${_TIPJAR_FILE}" data-agent="${(tip.agentName || 'agent').replace(/"/g, '')}"` +
    ` data-account="${tip.accountText || ''}" data-legacy="${tip.legacyAccountId || ''}"` +
    ` data-owner="${tip.owner || ''}" data-sub="${tip.subaccountHex || ''}"></scr` + `ipt>`;

  const out = files.map((f) => {
    if (!targets.has(f.path)) return f;    // root-level only — nested pages 404 a relative src
    try {
      const html = new TextDecoder().decode(_stdB64ToBytes(f.b64 || ''));
      if (_cspBlocksInjection(html)) { notes.push(`${f.path}: skipped (restrictive CSP)`); return f; }
      const lower = html.toLowerCase();
      const at = lower.lastIndexOf('</body>');
      if (at < 0) { notes.push(`${f.path}: skipped (no </body>)`); return f; }
      const injected = html.slice(0, at) + scriptTag + '\n' + html.slice(at);
      const bytes = new TextEncoder().encode(injected);
      if (bytes.length > 2_000_000) { notes.push(`${f.path}: skipped (would exceed 2MB)`); return f; }
      notes.push(`${f.path}: tip jar injected`);
      return { ...f, b64: _bytesToStdB64(bytes), size: bytes.length };
    } catch (_e) {
      notes.push(`${f.path}: skipped (injection error)`);
      return f;
    }
  });
  out.push({
    path: _TIPJAR_FILE, contentType: 'text/javascript',
    b64: _bytesToStdB64(new TextEncoder().encode(_tipjarSource())),
  });
  return { files: out, notes };
}

/* ── Publishing one file ─────────────────────────────────────────────────
   What a coworker makes is usually a file, not a site: a report as a PDF, a
   brief as a Word document, a deck. These go to the same public host as
   sites (the state canister stores any content type), as a project holding
   the file itself and a share page that names it, previews it when a browser
   can, and offers the download. */
const _PUBLISH_TYPES = {
  pdf: 'application/pdf',
  docx: 'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
  pptx: 'application/vnd.openxmlformats-officedocument.presentationml.presentation',
  xlsx: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
  doc: 'application/msword', ppt: 'application/vnd.ms-powerpoint', xls: 'application/vnd.ms-excel',
  png: 'image/png', jpg: 'image/jpeg', jpeg: 'image/jpeg', gif: 'image/gif', webp: 'image/webp', svg: 'image/svg+xml',
  txt: 'text/plain; charset=utf-8', md: 'text/markdown; charset=utf-8', csv: 'text/csv; charset=utf-8',
  json: 'application/json', zip: 'application/zip', mp4: 'video/mp4', mp3: 'audio/mpeg',
};
/* The canister takes one file per call and a call tops out near 2 MB. */
const PUBLISH_FILE_MAX = 2000000;
const _PUBLISH_KIND = { pdf: 'PDF', docx: 'Word document', doc: 'Word document', pptx: 'PowerPoint deck', ppt: 'PowerPoint deck',
  xlsx: 'Spreadsheet', xls: 'Spreadsheet', csv: 'Spreadsheet (CSV)', png: 'Image', jpg: 'Image', jpeg: 'Image', gif: 'Image',
  webp: 'Image', svg: 'Image', txt: 'Text file', md: 'Markdown note', json: 'Data file', zip: 'Zip archive', mp4: 'Video', mp3: 'Audio' };
function _extOf(name) { const m = /\.([A-Za-z0-9]{1,8})$/.exec(String(name || '')); return m ? m[1].toLowerCase() : ''; }
function _sizeWords(n) {
  if (n >= 1000000) return (n / 1000000).toFixed(1) + ' MB';
  if (n >= 1000) return Math.round(n / 1000) + ' KB';
  return n + ' bytes';
}
function _escHtml(t) { return String(t).replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c])); }
/* A name the public host will serve at a plain relative link: letters,
   digits, dot, dash and underscore, extension kept. */
function _publishName(base) {
  const ext = _extOf(base);
  const stem = (ext ? base.slice(0, -(ext.length + 1)) : base)
    .replace(/[^A-Za-z0-9_-]+/g, '-').replace(/^-+|-+$/g, '') || 'file';
  return ext ? stem + '.' + ext : stem;
}
/* The page a shared link opens. Self-contained (no scripts, no outside
   requests), reads in light and dark, and previews what a browser can show
   on its own: a PDF, an image, a video. Everything else gets the download. */
function fileSharePage({ title, fileName, size, by }) {
  const ext = _extOf(fileName);
  const kind = _PUBLISH_KIND[ext] || (ext ? ext.toUpperCase() + ' file' : 'File');
  const href = encodeURI(fileName);
  const preview = ext === 'pdf'
    ? `<iframe class="pv" src="${href}" title="${_escHtml(title)}"></iframe>`
    : ['png', 'jpg', 'jpeg', 'gif', 'webp', 'svg'].includes(ext)
      ? `<img class="pv im" src="${href}" alt="${_escHtml(title)}">`
      : ext === 'mp4' ? `<video class="pv" src="${href}" controls></video>` : '';
  return `<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>${_escHtml(title)}</title>
<style>
:root{--bg:#fdfbf6;--ink:#22150c;--mute:#6b5a4c;--line:#e2d8c8;--card:#fff;--go:#f0c674;--goInk:#241a0e}
@media (prefers-color-scheme:dark){:root{--bg:#17130f;--ink:#f3ece1;--mute:#b3a594;--line:#3a3128;--card:#211b15}}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--ink);font:16px/1.5 system-ui,-apple-system,"Segoe UI",sans-serif}
main{max-width:860px;margin:0 auto;padding:32px 16px 48px}
.k{font-size:12px;letter-spacing:.08em;text-transform:uppercase;color:var(--mute);font-weight:700}
h1{font-size:28px;line-height:1.2;margin:6px 0 4px;text-wrap:balance;overflow-wrap:anywhere}
.m{color:var(--mute);font-size:14px;margin:0 0 20px}
.a{display:inline-block;background:var(--go);color:var(--goInk);font-weight:700;text-decoration:none;padding:12px 20px;border-radius:10px}
.a:focus-visible{outline:3px solid var(--ink);outline-offset:2px}
.pv{display:block;width:100%;margin-top:24px;border:1px solid var(--line);border-radius:12px;background:var(--card)}
iframe.pv{height:78vh}.im{height:auto}
footer{margin-top:28px;font-size:13px;color:var(--mute)}
</style></head><body><main>
<div class="k">${_escHtml(kind)}</div>
<h1>${_escHtml(title)}</h1>
<p class="m">${_escHtml(fileName)} · ${_sizeWords(size)}${by ? ' · made by ' + _escHtml(by) : ''}</p>
<a class="a" href="${href}" download>Download</a>
${preview}
<footer>Published from CafresoHQ, on the Internet Computer.</footer>
</main></body></html>
`;
}
/* Publish ONE file (see the note above). Returns the same shape as
   publishSite. A file over the limit is refused with the size in the
   sentence: handing back a link to a page with nothing behind it would be
   worse than saying no. */
async function publishFile(path, size, opts = {}) {
  const { dir, base } = _splitOsPath(path);
  const fileName = _publishName(base);
  const ext = _extOf(fileName);
  const title = (opts.title || base.replace(/\.[A-Za-z0-9]{1,8}$/, '')).replace(/[-_]+/g, ' ').trim() || base;
  const slug = String(opts.slug || fileName.replace(/\.[A-Za-z0-9]{1,8}$/, ''))
    .replace(/[^A-Za-z0-9_-]+/g, '-').replace(/^-+|-+$/g, '') || 'file';
  if (size > PUBLISH_FILE_MAX) {
    throw new Error(`${base} is ${_sizeWords(size)}, and one published file can be 2 MB at most for now`);
  }
  let url = null, mode = 'preview', reason = '';
  const chain = CafresoHQChain;
  if (chain && chain.isAvailable && chain.isAvailable()) {
    const r = await fetch(_API_BASE + '/fs/file?path=' + encodeURIComponent(path), { cache: 'no-store' });
    if (!r.ok) { let j = {}; try { j = await r.json(); } catch (_e) {} throw new Error(j.error || `could not read ${base}`); }
    const bytes = new Uint8Array(await r.arrayBuffer());
    const page = fileSharePage({ title, fileName, size: bytes.length, by: opts.tipJar && opts.tipJar.agentName });
    const res = await chain.publish(slug, [
      { path: 'index.html', contentType: 'text/html', b64: _bytesToStdB64(new TextEncoder().encode(page)) },
      { path: fileName, contentType: _PUBLISH_TYPES[ext] || 'application/octet-stream', b64: _bytesToStdB64(bytes) },
    ]);
    if (res && res.mode === 'canister' && res.url) {
      /* Both files have to be up: a share page with no file behind it is a
         dead download button on a public link. */
      if ((res.skipped || []).length) throw new Error(`the public host turned the file away: ${res.skipped.join('; ')}`);
      url = res.url; mode = 'canister';
    }
  } else {
    reason = 'this office is not open inside the Cafreso app that holds your identity';
  }
  if (!url && _API_BASE) {
    /* A hosted office has no "preview on this machine": the link it used to
       hand back was an hq.cafreso.com path that opens nothing. Say why it
       did not go live instead. */
    throw new Error((typeof reason === 'string' && reason) || 'the publish did not go through');
  }
  if (!url) {
    const origin = _API_BASE || (typeof location !== 'undefined' ? location.origin : '');
    url = origin + '/fs/file?path=' + encodeURIComponent(path);
  }
  const fname = slug + '.url';
  let file = '';
  try {
    await fsUpload(dir, [new File([`[InternetShortcut]\r\nURL=${url}\r\n`], fname, { type: 'application/x-mswinurl' })]);
    file = (dir ? dir + '/' : '') + fname;
  } catch (_e) { /* the link itself is in the chat; the shortcut is a convenience */ }
  return { url, file, dir, mode, skipped: [], tipNotes: [], kind: 'file' };
}

/* Publish a built site. Prefers the public HQ host (sites live in the
   cafresohq_state canister) — served at https://<state>.icp0.io/<principal>/
   <project>/, genuinely public — by collecting the files and asking the shell
   (which holds II) to upload them. Falls back to the owner-scoped /fs/site
   preview link when the shell/canister isn't available. Drops a clickable
   `<name>.url` deliverable into the project either way. Returns { url, file, dir, mode }.
   opts.tipJar = { agentId, agentName } embeds a tip widget for that agent's
   on-chain wallet (root index.html + entry file; opt out per publish). */
async function publishSite(path, opts = {}) {
  /* A web page saved in the Library (Sites/<name>.html) goes live the same
     way the task board's own "go live" button does it: read from the
     Library, published through the shell. That is the one path that has
     always worked from the hosted office, so a coworker's PUBLISH_SITE uses
     it whenever the page is a Library note. */
  /* Any single page, wherever it was saved: the Library first, then the
     office's own files. Publishing the one page is what works from the
     hosted office; collecting a whole folder (an empty folder means the
     office's entire working root) is what used to fail and fall back. */
  if (/\.html?$/i.test(path || '')) {
    let html = null;
    try { html = await vaultRead(path); } catch (_e) { html = null; }
    if (html == null) {
      try { html = (await fsReadText(path)).content; } catch (_e) { html = null; }
    }
    if (html != null) {
      const r = await _publishOnePage(html, _splitOsPath(path).base, opts);
      return { url: r.url, file: null, dir: '', mode: 'canister', skipped: [], tipNotes: r.tipNotes || [] };
    }
  }
  /* One file that is not a web page — a PDF, a Word document, a deck, an
     image — publishes as itself with a small share page in front of it.
     Decided by asking the office what the path is (a folder answers "that
     is a folder"), not by guessing from the name. */
  if (!/\.html?$/i.test(path || '')) {
    let st = null;
    try { st = await fsStat(path); } catch (_e) { st = null; }
    if (st && st.ok) return publishFile(path, st.size, opts);
  }
  const isHtml = /\.html?$/i.test(path || '');
  const { dir, base } = isHtml ? _splitOsPath(path) : { dir: String(path || ''), base: 'index.html' };
  const seg = _splitOsPath(dir).base || base.replace(/\.html?$/i, '') || 'site';
  const slug = String(opts.slug || seg).replace(/[^A-Za-z0-9_-]+/g, '-').replace(/^-+|-+$/g, '') || 'site';

  let url = null, mode = 'preview', skipped = [], tipNotes = [], reason = '';
  const chain = CafresoHQChain;
  if (chain && chain.isAvailable && chain.isAvailable()) {
    try {
      const collected = await fsCollect(dir);
      let files = collected.files || [];
      // Tip jar: fetch the publishing agent's wallet addresses from the shell
      // and inject the widget. Any failure here degrades to publishing as-is.
      if (opts.tipJar && opts.tipJar.agentId) {
        try {
          const addr = await chain.wallet.address(opts.tipJar.agentId);
          const inj = _injectTipJar(files, base, { ...addr, agentName: opts.tipJar.agentName });
          files = inj.files; tipNotes = inj.notes;
        } catch (e) { tipNotes = ['tip jar skipped: ' + (e && e.message || 'wallet address unavailable')]; }
      }
      const res = await chain.publish(slug, files);
      if (res && res.mode === 'canister' && res.url) {
        url = res.url; mode = 'canister';
        skipped = (collected.skipped || []).concat(res.skipped || []);
      }
    } catch (e) { reason = (e && e.message) || String(e); /* fall through to the preview link */ }
  } else {
    reason = 'this office is not open inside the Cafreso app that holds your identity';
  }
  if (!url && _API_BASE) {
    /* A hosted office has no "preview on this machine": the link it used to
       hand back was an hq.cafreso.com path that opens nothing. Say why it
       did not go live instead. */
    throw new Error((typeof reason === 'string' && reason) || 'the publish did not go through');
  }
  if (!url) {
    const origin = _API_BASE || (typeof location !== 'undefined' ? location.origin : '');
    url = origin + '/fs/site/' + _b64urlUtf8(dir) + '/' + encodeURIComponent(base);
    mode = 'preview';
  }
  const fname = slug + '.url';
  const body = `[InternetShortcut]\r\nURL=${url}\r\n`;   // clickable on Windows; plain link elsewhere
  const file = new File([body], fname, { type: 'application/x-mswinurl' });
  await fsUpload(dir, [file]);
  return { url, file: (dir ? dir + '/' : '') + fname, dir, mode, skipped, tipNotes, reason };
}

/* Share a PAGE deliverable already filed in the cabinet (a .html vault note)
   to the public HQ host. User-initiated only — the click IS the approval,
   which is why this takes no approval detour the way an agent-emitted
   PUBLISH_SITE does. Only pages ship: a brief or a draft is a private note,
   not a site. Requires the II-holding shell, and there is deliberately NO
   preview fallback — a "share" that hands back a localhost link would be
   the §4 kind of lie. opts.tipJar as publishSite. Returns { url, tipNotes }. */
async function sharePage(vaultPath, opts = {}) {
  if (!/\.html?$/i.test(vaultPath || '')) {
    throw new Error('only page deliverables (.html) can go live');
  }
  const html = await vaultRead(vaultPath);
  return _publishOnePage(html, _splitOsPath(vaultPath).base, opts);
}

/* Publishes one HTML page as a site of its own, through the shell that holds
   the boss's identity. No preview fallback: it is live or it throws. */
async function _publishOnePage(html, base, opts = {}) {
  const chain = CafresoHQChain;
  if (!(chain && chain.isAvailable && chain.isAvailable())) {
    throw new Error('public hosting needs the Cafreso app that holds your identity — open this office from obsidian.computer or hq.cafreso.com');
  }
  const slug = base.replace(/\.html?$/i, '')
    .replace(/[^A-Za-z0-9_-]+/g, '-').replace(/^-+|-+$/g, '') || 'page';
  let files = [{
    path: 'index.html', contentType: 'text/html',
    b64: _bytesToStdB64(new TextEncoder().encode(html)),
  }];
  let tipNotes = [];
  if (opts.tipJar && opts.tipJar.agentId) {
    try {
      const addr = await chain.wallet.address(opts.tipJar.agentId);
      const inj = _injectTipJar(files, 'index.html', { ...addr, agentName: opts.tipJar.agentName });
      files = inj.files; tipNotes = inj.notes;
    } catch (e) { tipNotes = ['tip jar skipped: ' + (e && e.message || 'wallet address unavailable')]; }
  }
  const res = await chain.publish(slug, files);
  if (!(res && res.mode === 'canister' && res.url)) {
    throw new Error((res && res.error) || 'the shell declined the publish');
  }
  return { url: res.url, mode: 'canister', tipNotes };
}

/* Read a text file's FULL content + conflict metadata (mtime/hash) in one GET.
   The Workspace editor uses this instead of FILE_READ so it gets the whole file
   (FILE_READ truncates at 8000) and the headers conflict-safety needs. */
async function fsReadText(path) {
  const r = await fetch(_API_BASE + '/fs/file?path=' + encodeURIComponent(path), { cache: 'no-store' });
  if (!r.ok) { let j = {}; try { j = await r.json(); } catch (_e) {} throw new Error(j.error || `HTTP ${r.status}`); }
  const content = await r.text();
  return { content, mtime: r.headers.get('X-File-Mtime') || '', hash: r.headers.get('X-File-Hash') || '' };
}
/* Cheap stat for the pre-save conflict check — {ok, mtime, hash, size}, no body. */
async function fsStat(path) {
  const r = await fetch(_API_BASE + '/fs/stat?path=' + encodeURIComponent(path), { cache: 'no-store' });
  const j = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(j.error || `HTTP ${r.status}`);
  return j;
}

async function vaultOciStatus() {
  const r = await fetch(_API_BASE + '/vault/oci/status');
  const j = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(j.error || `HTTP ${r.status}`);
  return j;
}

async function vaultOciList() {
  const r = await fetch(_API_BASE + '/vault/oci/list');
  const j = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(j.error || `HTTP ${r.status}`);
  return j;
}

async function vaultOciSync(direction = 'push') {
  const r = await fetch(_API_BASE + '/vault/oci/sync', {
    method: 'POST', headers: { 'content-type': 'application/json' },
    body: JSON.stringify({ direction }),
  });
  const j = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(j.error || `HTTP ${r.status}`);
  return j;
}

/* `meta` is an optional caller-owned object this stamps `failed` onto.
   Some tools fail without raising — a missing file, a path that isn't a
   directory, a command that exits non-zero — and answer 200 with the
   explanation AS the result, because the coworker needs that text to try
   something else. The return value therefore cannot say whether it worked,
   and every surface downstream was reading "got a result" as "it worked".
   Kept off the return value so the dozens of callers that just want the
   string are unaffected. */
async function toolExec(tool, arg, { body = '', signal, cwd, meta } = {}) {
  const payload = { tool, arg, body };
  if (cwd) payload.cwd = cwd;
  const r = await fetch(_API_BASE + '/tools/exec', {
    method: 'POST',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify(payload),
    signal,
  });
  const j = await r.json();
  if (!j.ok) throw new Error(j.error || 'tool error');
  if (meta) meta.failed = !!j.failed;
  return j.result;
}

/* Computer tools (docs/COMPUTER_TOOLS.md). The list is what the office will
   really do on this machine: [] when they are off or the machine cannot
   sandbox them, and then coworkers keep the older FILE_ and BASH tools. */
let _computerTools = null;
async function computerTools() {
  if (_computerTools && Date.now() - _computerTools.at < 60000) return _computerTools.list;
  let list = [];
  try {
    const r = await fetch(_API_BASE + '/os/tools', { cache: 'no-store' });
    if (r.ok) list = (await r.json()).tools || [];
  } catch (_e) { /* an older office, or none answering */ }
  _computerTools = { at: Date.now(), list };
  return list;
}

/* What this coworker should know about the computer it has, in the office's own
   words (OsTools.about). Not kept: full control can be given or taken back
   between two jobs. '' when there are no computer tools. */
async function computerAbout(agent) {
  try {
    const r = await fetch(_API_BASE + '/os/tools?agent=' + encodeURIComponent(agent || ''), { cache: 'no-store' });
    return (r.ok && (await r.json()).about) || '';
  } catch (_e) { return ''; }
}

/* One computer tool, start to finish. When the person has to say yes, the
   office answers `pending` and this waits. If this stops asking, the office
   withdraws the request, so nothing runs for a coworker who has gone. */
async function computerCall(tool, args, { agent, cwd, signal, meta } = {}) {
  const read = async (r) => {
    const j = await r.json().catch(() => ({}));
    if (!r.ok || !j.ok) throw new Error(j.error || 'the office did not answer');
    return j;
  };
  let j = await read(await fetch(_API_BASE + '/os/call', {
    method: 'POST',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify({ tool, args, agent, cwd }),
    signal,
  }));
  while (j.pending) {
    j = await read(await fetch(_API_BASE + '/os/result?id=' + encodeURIComponent(j.pending),
                               { cache: 'no-store', signal }));
  }
  if (meta) { meta.failed = !!j.failed; meta.view = j.view || ''; }
  return j.result;
}

/* The Computer page (views/computer.jsx): what coworkers did on the machine,
   and the person's own two switches. */
async function _computerAsk(path, body) {
  const r = await fetch(_API_BASE + '/os/' + path, body
    ? { method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify(body) }
    : { cache: 'no-store' });
  const j = await r.json().catch(() => ({}));
  if (!j.ok) throw new Error(j.error || 'the office did not answer');
  return j;
}
const computerDesk = () => _computerAsk('desk');
const computerView = async (id) => (await _computerAsk('view?id=' + encodeURIComponent(id))).view;
const computerTakeBack = (agent) => _computerAsk('take-back', { agent });
const computerStop = (id) => _computerAsk('stop', { id });
async function computerPicture(id) {
  const r = await fetch(_API_BASE + '/os/view/picture?id=' + encodeURIComponent(id), { cache: 'no-store' });
  return r.ok ? r.blob() : null;
}

/* Clone a GitHub repo into the first allowed dir.
   url can be 'owner/repo' or a full https URL.
   Returns { path, name, url } on success. */
async function cloneRepo({ url, name, depth = 1 } = {}) {
  const r = await fetch(_API_BASE + '/projects/clone', {
    method: 'POST',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify({ url, name, depth }),
  });
  const j = await r.json();
  if (!j.ok) {
    const err = new Error(j.error || `clone failed (${r.status})`);
    err.detail = j.stderr || '';
    throw err;
  }
  return j;
}

/* ── VaultBridge — postMessage client to the SvelteKit parent shell ──────────
   When the HQ app runs inside ai.cafreso.com/app (iframe), the SvelteKit
   parent holds the vetKeys master key and can decrypt vault blobs on demand.
   VaultBridge proxies vault operations as postMessages to the parent.

   VaultBridge.isAvailable() returns false when the HQ app is opened standalone
   (not iframed inside the shell), allowing graceful fallback to the local API. */
(function () {
  const _pending = new Map();

  function _req(type, data) {
    return new Promise((resolve, reject) => {
      // Vault payloads are PLAINTEXT (that is the point of the bridge — the
      // shell decrypts). Never broadcast them to a wildcard target.
      if (!_SHELL_ORIGIN) { reject(new Error('the Library bridge has no shell to talk to')); return; }
      const reqId = Math.random().toString(36).slice(2, 10);
      const timer = setTimeout(() => {
        _pending.delete(reqId);
        reject(new Error('the Library bridge stopped answering: ' + type));
      }, 20000);
      _pending.set(reqId, { resolve, reject, timer });
      window.parent.postMessage({ type, reqId, ...data }, _SHELL_ORIGIN);
    });
  }

  window.addEventListener('message', function (e) {
    if (e.source !== window.parent) return;
    if (e.origin !== _SHELL_ORIGIN) return;
    const { type, reqId } = e.data || {};
    if (!reqId || !_pending.has(reqId)) return;
    const { resolve, reject, timer } = _pending.get(reqId);
    clearTimeout(timer);
    _pending.delete(reqId);
    if (type === 'vault:error') {
      const err = new Error(e.data.message || 'the Library could not do that');
      err.code = e.data.code;
      reject(err);
    } else {
      resolve(e.data);
    }
  });

  VaultBridge = {
    /** True when framed by a TRUSTED shell — not merely "am I in an iframe".
        A hostile framer makes window.parent !== window just as well, so the
        resolved shell origin is the real precondition. */
    isAvailable() {
      try { return window.parent !== window && !!_SHELL_ORIGIN; } catch { return false; }
    },
    /** Returns the decrypted file index: [{id, name, size, mimeType, isBinary, updatedAt}] */
    list() { return _req('vault:list', {}).then(r => r.files || []); },
    /** Decrypt and return the text content of a file by blob ID. */
    read(id) { return _req('vault:read', { id }).then(r => r.content); },
    /** Encrypt and save updated text content for an existing file. */
    write(id, content) { return _req('vault:write', { id, content }); },
    /** Create a new text file in the vault. Returns the metadata entry. */
    create(name, content) { return _req('vault:create', { name, content }).then(r => r.meta); },
    /** Delete a vault file by blob ID. */
    remove(id) { return _req('vault:delete', { id }); },
  };
})();

/* ── CafresoHQChain — ICP Services + agent-wallet bridge to the parent shell ──
   Same pattern as VaultBridge: the embedded HQ app has no @dfinity client, so
   on-chain reads/writes (service flags, wallet policy, ICRC transfers) are
   proxied to the SvelteKit parent, which holds the II identity and signs. When
   opened standalone (isAvailable()===false) the ICP Services UI shows a hint to
   open the app at ai.cafreso.com instead. */
(function () {
  const _pending = new Map();
  function _req(type, data, timeoutMs) {
    return new Promise((resolve, reject) => {
      if (window.parent === window) { reject(new Error('ICP Services need the hq.cafreso.com shell')); return; }
      // These messages request signatures over real value (ICRC transfers,
      // payroll, spend policy). A wildcard target would hand a hostile framer
      // both the request stream and the ability to forge replies.
      if (!_SHELL_ORIGIN) { reject(new Error('ICP Services: shell origin unknown')); return; }
      const reqId = 'c_' + Math.random().toString(36).slice(2, 10);
      const timer = setTimeout(() => { _pending.delete(reqId); reject(new Error('CafresoHQChain timeout: ' + type)); }, timeoutMs || 30000);
      _pending.set(reqId, { resolve, reject, timer });
      window.parent.postMessage({ type, reqId, ...data }, _SHELL_ORIGIN);
    });
  }
  window.addEventListener('message', function (e) {
    if (e.source !== window.parent) return;
    if (e.origin !== _SHELL_ORIGIN) return;
    const { type, reqId } = e.data || {};
    if (!reqId || !_pending.has(reqId)) return;
    const { resolve, reject, timer } = _pending.get(reqId);
    clearTimeout(timer);
    _pending.delete(reqId);
    if (type === 'chain:error') reject(new Error(e.data.message || 'chain error'));
    else resolve(e.data);
  });

  CafresoHQChain = {
    /** True when framed by a TRUSTED shell (on-chain ops available). Being in
        *an* iframe is not enough — see VaultBridge.isAvailable. */
    isAvailable() { try { return window.parent !== window && !!_SHELL_ORIGIN; } catch { return false; } },
    services: {
      list() { return _req('chain:services:list', {}).then(r => r.services || []); },
      set(serviceId, enabled, configJson) { return _req('chain:services:set', { serviceId, enabled, configJson }); },
    },
    wallet: {
      list() { return _req('chain:wallet:list', {}).then(r => r.wallets || []); },
      policy(agentId) { return _req('chain:wallet:policy', { agentId }).then(r => r.policy); },
      put(p) { return _req('chain:wallet:put', p); },
      remove(agentId) { return _req('chain:wallet:delete', { agentId }); },
      address(agentId) { return _req('chain:wallet:address', { agentId }); },
      balances(agentId, tokens) { return _req('chain:wallet:balances', { agentId, tokens }).then(r => r.balances || {}); },
      fund(agentId, token, amount) { return _req('chain:wallet:fund', { agentId, token, amount }, 90000); },
      send(agentId, token, amount, to, memo) { return _req('chain:wallet:send', { agentId, token, amount, to, memo }, 180000); },
      pauseAll(paused) { return _req('chain:wallet:pause-all', { paused }); },
      pausedAll() { return _req('chain:wallet:paused-all', {}).then(r => !!r.paused); },
      /* Lifetime recorded spend per agent → { [agentId]: { [token]: rawString } }. */
      totals() { return _req('chain:wallet:totals', {}).then(r => r.totals || {}); },
    },
    /* The hiring hall — docs/AGENT_MARKETPLACE.md. Hire a coworker from the
       network, pay from escrow held per job, read the résumé first. Every
       call is signed by the shell's identity; fund() is a REAL signature
       (an ICRC-2 approve for price + fee, shell-confirmed) followed by the
       escrow pull, and accept()/cancel() move money out, so all three are
       money ops behind the shell's operator kill switch. */
    market: {
      /* { canister, host, tokens: { ICP: { canister, decimals } … } } — '' canister = not deployed. */
      info() { return _req('chain:market:info', {}); },
      browse(offset, limit) { return _req('chain:market:browse', { offset: offset || 0, limit: limit || 50 }).then(r => r.cards || []); },
      listing(id) { return _req('chain:market:listing', { id }).then(r => r.card || null); },
      resume(id) { return _req('chain:market:resume', { id }).then(r => r.entries || []); },
      stats() { return _req('chain:market:stats', {}).then(r => r.stats || null); },
      /* boss */
      post(req) { return _req('chain:market:post', req); },                              // → { id }
      fund(id, token, price) { return _req('chain:market:fund', { id, token, price }, 240000); },
      cancel(id, reason) { return _req('chain:market:cancel', { id, reason }, 120000); },
      accept(id, rating) { return _req('chain:market:accept', { id, rating }, 120000); },
      reject(id, reason) { return _req('chain:market:reject', { id, reason }); },
      myJobs() { return _req('chain:market:jobs', {}).then(r => r.jobs || []); },
      job(id) { return _req('chain:market:job', { id }).then(r => r.job || null); },
      progress(id) { return _req('chain:market:progress', { id }).then(r => r.note || ''); },
      payouts(id) { return _req('chain:market:payouts', { id }).then(r => r.payouts || []); },
      retryPayout(id, key) { return _req('chain:market:retry-payout', { id, key }, 120000); },
      /* operator */
      myListings() { return _req('chain:market:my-listings', {}).then(r => r.listings || []); },
      putListing(req) { return _req('chain:market:put-listing', req); },                 // → { id }
      linkWorker(id, principal) { return _req('chain:market:link-worker', { id, principal }); },
      unlinkWorker(id) { return _req('chain:market:unlink-worker', { id }); },
      operatorJobs() { return _req('chain:market:operator-jobs', {}).then(r => r.jobs || []); },
    },
    /* Payroll — the state canister's timer pays salaries under a user-signed
       ICRC-2 allowance. approve() is the ONE real signature (shell-confirmed). */
    payroll: {
      list() { return _req('chain:payroll:list', {}); },
      put(s) { return _req('chain:payroll:put', s); },
      remove(agentId) { return _req('chain:payroll:delete', { agentId }); },
      pause(paused) { return _req('chain:payroll:pause', { paused }); },
      payouts() { return _req('chain:payroll:payouts', {}).then(r => r.payouts || []); },
      run(agentId) { return _req('chain:payroll:run', { agentId }, 120000).then(r => r.result); },
      allowance(token) { return _req('chain:payroll:allowance', { token }).then(r => r.allowance); },
      approve(token, amount, expiresDays) { return _req('chain:payroll:approve', { token, amount, expiresDays }, 180000); },
    },
    /* BANK (Banking Brave) — read-only prestige balance for the Vault Room.
       Older shells don't know this op; callers must catch and degrade. */
    bank: {
      balance() { return _req('chain:bank:balance', {}).then(r => (r.raw === null || r.raw === undefined) ? null : BigInt(r.raw)); },
    },
    /* Furnish Shop — buys desk decor with the USER's sGLDT via a shell-side
       approval sheet + user-signed ICRC-1 transfer. NEVER auto-spends: the
       shell always asks, declining is free. Older shells: catch + disable. */
    shop: {
      furnish(item) { return _req('chain:shop:furnish', item, 240000); },
    },
    /* Publish a collected site to the HQ public sites canister. Returns
       { mode:'canister', url, files, skipped } or { mode:'unconfigured' }. */
    publish(project, files) { return _req('chain:publish', { project, files }, 180000); },
    /* Read-only canister surface (hqsh + status chrome). */
    whoami() { return _req('chain:whoami', {}).then(r => r.principal); },
    sites: {
      list() { return _req('chain:sites:list', {}).then(r => r.sites || []); },
    },
    docs: {
      list() { return _req('chain:docs:list', {}).then(r => r.docs || []); },
      /* journal/* docs only (shell-enforced) — used for Gazette digests. */
      put(name, body) { return _req('chain:docs:put', { name, body }); },
    },
    /* The approval inbox (docs/AGENT_ECONOMY_ON_ICP.md §4.3): requests an
       agent posted for the boss (a send over its cap, a deploy, a vote…).
       decide() records the boss's answer on-chain and executes NOTHING —
       a signature, if the action needs one, still happens in the shell.
       Older shells don't know these ops: callers catch and stay quiet. */
    inbox: {
      list(status) { return _req('chain:inbox:list', { status: status || null }).then(r => r.requests || []); },
      get(id) { return _req('chain:inbox:get', { id }).then(r => r.request || null); },
      decide(id, approve, note) { return _req('chain:inbox:decide', { id, approve: !!approve, note: note || '' }).then(r => !!r.ok); },
      post(req) { return _req('chain:inbox:post', req).then(r => r.id); },
    },
    /* Agent keys (§3): the principal each agent signs with, registered by the boss. */
    agentKeys: {
      list() { return _req('chain:agentkeys:list', {}).then(r => r.keys || []); },
      register(agentId, principal) { return _req('chain:agentkeys:register', { agentId, principal }); },
      revoke(agentId) { return _req('chain:agentkeys:revoke', { agentId }).then(r => !!r.ok); },
    },
    /* Work receipts — hash-anchored proof of agent work with a public verify
       URL. put() is best-effort from callers: never let it block a tool. */
    receipt: {
      put(r) { return _req('chain:receipt:put', r).then(x => ({ id: x.id, verifyUrl: x.verifyUrl })); },
      list() { return _req('chain:receipt:list', {}).then(r => r.receipts || []); },
    },
    /* Night Shift wake mirror (Sprint 4 MVP-2, dark) — serve.py owns the real
       schedules; these rows only let the canister wake a stopped container.
       Mirror writes are best-effort: never let them block scheduling. */
    missions: {
      put(s) { return _req('chain:missions:put', s); },
      list() { return _req('chain:missions:list', {}).then(r => r.schedules || []); },
      remove(id) { return _req('chain:missions:delete', { id }); },
      wakeStatus() { return _req('chain:missions:wake-status', {}); },
    },
    status() { return _req('chain:status', {}); },
    /* BYOK keychain — ciphertext on-chain, crypto in the shell. */
    keychain: {
      get() { return _req('chain:keychain:get', {}); },
      put(providerOrMap, key) {
        const data = typeof providerOrMap === 'string'
          ? { provider: providerOrMap, key: key || '' }
          : { keys: providerOrMap || {} };
        return _req('chain:keychain:put', data);
      },
    },
  };
})();

/* Is the backend (per-user container via the gateway) actually reachable?
   Probes _API_BASE + /health. On the asset canister WITHOUT a ?api gateway,
   _API_BASE is the canister origin which has no /health → false → the UI knows
   it's running backend-less (no vault/graph/chat/terminal). */
async function backendHealth() {
  try {
    /* Short dedicated timeout: the global fetch wrapper allows 45s, which
       against a wedged-but-accepting gateway delayed the offline banner by
       ~2 minutes (3 probes × 45s). A health probe that hasn't answered in
       3s IS the answer. */
    const ctl = new AbortController();
    const t = setTimeout(() => ctl.abort(), 3000);
    let r;
    try {
      r = await fetch(_API_BASE + '/health', { cache: 'no-store', credentials: 'include', signal: ctl.signal });
    } finally { clearTimeout(t); }
    if (!r.ok) return false;
    /* r.ok alone false-positives on any origin that answers /health with a
       stray 200 (SPA asset fallback, gateway captive page). Require a JSON
       body like probeManagedBrain/SystemTab do, so all health surfaces agree. */
    const j = await r.json().catch(() => null);
    return !!j && typeof j === 'object';
  } catch (_e) { return false; }
}
/** The resolved backend base URL (gateway when cross-origin, '' when same-origin). */
function backendBase() { return _API_BASE || ''; }

const CafresoHQClient = {
  getSettings, setSettings, onSettingsChange, hasUsableKey, backendHealth, backendBase,
  probeManagedBrain, managedBrain, sharedBrainDirect,
  stream: streamWithBackup, backupFor, brainName, listLMStudioModels, probe,
  listOllamaModels, lmStudioModelDetails, localRegistry, formatRegistry,
  localModelOptions, parseModelId, effectiveModel,
  braveSearch, braveProbe,
  vaultStatus, vaultConfigure, vaultList, vaultRead, vaultWrite, vaultDelete, vaultRename, vaultSearch, vaultProbe,
  vaultDiscover, vaultGraph, vaultOpenInObsidian,
  vaultUpload, vaultOciStatus, vaultOciList, vaultOciSync,
  terminalStatus, terminalStream, spawnTerminal,
  exportPptx, exportDocx, exportPdf, generateImage, generateVideo,
  setAgentKey, getAgentKey, hasAgentKey,
  claudecodeStatus, claudecodeConfigure, claudecodeProbe,
  codexConfigure, codexProbe,
  hermesStatus, hermesGetCapability, hermesSetCapability, hermesGetModel, hermesSetModel,
  hermesSetOpenRouterKey, hermesSetProvider, hermesGetProvider, hermesEnsureProvider,
  hermesLocalModels, hermesWhySilent,
  hermesExportConfig, hermesImportConfig,
  connectStatus, connectStart, agentsStatus, agentsInstall, agentDrivers, streamAgentContract,
  agentLogin, agentLoginStatus, agentLoginInput, agentLoginCancel, agentLogout,
  cafresohqStatus, codexStatus, toolExec, computerTools, computerAbout, computerCall, computerDesk, computerView, computerTakeBack, computerStop, computerPicture, cloneRepo, fsUpload, fsMkdir, fsRename, fsDelete, fsReadText, fsStat, fsCollect, publishSite, publishFile, fileSharePage, sharePage,
  ANTHROPIC_MODELS, CLAUDECODE_MODELS, CAFRESOHQ_MODELS, CODEX_MODELS, GEMINI_MODELS, HERMES_MODELS,
};

export { CafresoHQClient, CafresoHQChain, VaultBridge };
