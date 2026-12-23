import { CafresoHQClient } from '../claude-client.jsx';
import { keyOpener } from '../app/floor.jsx';
const { useState, useEffect, useLayoutEffect, useRef, useMemo, createContext, useContext } = React;
const NOTIF_KIND_ICON = {
  receipt:  '📋',
  agent:    '✦',
  mission:  '🔬',
  approval: '⚖',
  system:   'ℹ',
};
const NOTIF_FILTERS = [
  { value: 'all',      label: 'All' },
  { value: 'approval', label: 'Approvals' },
  { value: 'receipt',  label: 'Receipts' },
  { value: 'agent',    label: 'Coworkers' },
  { value: 'mission',  label: 'Missions' },
  { value: 'system',   label: 'System' },
];

function fmtRelative(ts) {
  if (!ts) return '';
  const dt = Date.now() - ts;
  if (dt < 60_000)  return 'just now';
  if (dt < 3_600_000) return Math.floor(dt / 60_000) + 'm ago';
  if (dt < 86_400_000) return Math.floor(dt / 3_600_000) + 'h ago';
  return Math.floor(dt / 86_400_000) + 'd ago';
}

/* ─────────────────────────────────────────────────────────────────────
   <OnboardingTour>
   First-launch coach marks. Each step is { id, title, body, target?, action? }.
     - target: optional CSS selector or DOMRect getter — if present, a
       spotlight ring draws around the element and the card anchors near it.
     - action: optional fn invoked when the step is shown (e.g. switch view).
   Skippable; "Don't show again" persists to localStorage.

   Props:
     open       bool
     steps      array of step objects
     onClose    fn (called on Skip / Finish)
     onComplete fn — called when finishing successfully (vs skipping)
   ───────────────────────────────────────────────────────────────────── */
/* Find a step's target and hand back the rect to ring, as soon as the
   target exists — not at the next tick of a timer that happens to be
   running. Calls onRect(rect) once, or onRect(null) if the budget runs out.
   Returns a cancel fn; the caller must call it (see the effect below).

   Lives out here as a plain function, and not inside the effect where it
   grew up, because all three of its exits — found, gave up, cancelled —
   were untestable while it was a closure over React state.
   scripts/test_the_ring_lands_when_the_thing_lands.py lifts it by name and
   drives it against a stand-in document, so the environment it touches is
   injectable rather than global. */
function resolveSpotlight(target, onRect, env) {
  const e = env || {};
  const doc = e.doc || (typeof document !== 'undefined' ? document : null);
  const Obs = e.MutationObserver
    || (typeof MutationObserver !== 'undefined' ? MutationObserver : null);
  const setT = e.setTimeout || ((f, ms) => setTimeout(f, ms));
  const clearT = e.clearTimeout || ((t) => clearTimeout(t));
  const every = e.every || 100;
  /* 2.5s, not 0.5s. A step whose action navigates has to wait for the whole
     view to mount: the floor took ~1.4s to put .mas-plus on screen, well
     past six 80ms attempts, so the old budget gave up on a control that was
     about to appear — and with the ring cleared up front, giving up early
     means no ring at all. */
  const budget = e.budget || 2500;

  let done = false, timer = null, mo = null, waited = 0;

  const stop = () => {
    if (timer) { clearT(timer); timer = null; }
    if (mo) { mo.disconnect(); mo = null; }
  };
  const finish = (rect) => {
    if (done) return;
    done = true; stop(); onRect(rect);
  };
  const look = () => {
    if (done) return true;
    const el = typeof target === 'string'
      ? (doc && doc.querySelector(target))
      : (typeof target === 'function' ? target() : null);
    if (el && el.getBoundingClientRect) {
      const r = el.getBoundingClientRect();
      if (r.width > 0 && r.height > 0) {
        finish({
          left: r.left - 6, top: r.top - 6,
          width: r.width + 12, height: r.height + 12,
        });
        return true;
      }
    }
    return false;
  };

  if (look()) return () => {};

  /* Watch, don't only wait. Measured on the mobile first-run (office 9280,
     2026-08-16): the card turned over to "Hire your first coworker", the
     .mas-plus it names was in the DOM at a real 36×36 **55ms later** — and
     the ring did not appear until the next retry tick, long after the thing
     it points at was sitting on screen. The boss reads an instruction that
     highlights nothing while the control is right there. The first attempt
     runs in the same tick as step.action(), before React has rendered the
     view that action opened, so on any navigating step it cannot succeed —
     which made the ring's arrival a property of the poll interval rather
     than of the target. A mutation is the actual event we are waiting for;
     wait for that instead. */
  if (Obs && doc && doc.body) {
    mo = new Obs(() => { look(); });
    mo.observe(doc.body, { childList: true, subtree: true });
  }
  /* The poll stays, as a backstop rather than the mechanism: a target
     already in the DOM at zero size that grows through layout alone — a
     transition settling, an image finally measuring — mutates nothing, and
     the observer would never fire for it. It also owns the deadline. */
  const tick = () => {
    if (done) return;
    waited += every;
    if (look()) return;
    if (waited >= budget) {
      /* Give up pointing rather than keep pointing at the last thing.
         A step whose target never resolves used to fall out of this retry
         loop leaving `spotlight` exactly where the PREVIOUS step put it —
         so the ring stayed on the control the boss had already been shown
         while the card described a different one. Seen on the last step of
         the mobile first-run: the spotlight sat on the command-palette
         button (56×56 at 315,632) while the card said to tap a button in
         the topbar. An unfindable target is a bug in the step, and the
         honest render of it is no highlight at all. */
      finish(null);
      return;
    }
    timer = setT(tick, every);
  };
  timer = setT(tick, every);

  return () => { if (!done) { done = true; stop(); } };
}

/* True when a keydown originated inside something the user types into.
   The tour's window-level keydown handler treats Enter/ArrowRight as Next
   and ArrowLeft as Back — correct for a slideshow, wrong the moment a step
   embeds a form: the "Your AI brain" step's key input saves on Enter and
   never stops propagation, so hitting Enter after pasting a key saved it
   AND advanced the tour in the same keystroke — the next step's action()
   navigates views, so the boss was yanked to the office floor before the
   "✓ Key saved" line could render, left unsure whether the save happened.
   Arrow keys were worse: moving the text cursor inside the key field
   flipped tour steps, unmounting the input mid-edit and eating the key.
   Escape is exempt on purpose — closing the tour from inside a field is
   the one navigation a typist still means.

   Lives out here as a plain function (see resolveSpotlight above for the
   precedent): scripts/test_tour_keys_dont_fire_while_typing.py lifts it by
   name and drives it against stand-in targets. */
function isTypingTarget(t) {
  if (!t) return false;
  const tag = (t.tagName || '').toUpperCase();
  if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT') return true;
  return !!t.isContentEditable;
}

function OnboardingTour({ open, steps = [], onClose, onComplete }) {
  const [idx, setIdx] = useState(0);
  const [spotlight, setSpotlight] = useState(null);

  const step = steps[idx];

  /* Reopening the tour starts it over. `idx` is component state and the host
     keeps <OnboardingTour> mounted permanently with open={false} (app.jsx
     renders it unconditionally), so nothing ever put the deck back to the
     first card. Two ways that reached the boss:

       - Finish, then replay. app.jsx wires `cafresohq:replayTour` (the
         command palette's "Take the tour") to setTourOpen(true) with no
         reset, so the replayed tour opened on the LAST card — "Step 10 of
         10", one Finish button — and was over in a click.
       - Leave mid-tour and come back. The "Your AI brain" step's "bring your
         own brain →" button dispatches `cafresohq:openSettings`, whose
         handler calls setTourOpen(false); reopening resumed at whatever step
         the boss had walked away from.

     Worse across widths, because the two decks are different lengths: the
     desktop steps array has 10 entries and the mobile one 9. A tour finished
     on a laptop and replayed at phone width indexed steps[9] === undefined,
     so `step` was undefined and the component rendered NOTHING — while
     `tourOpen` stayed true, which also suppresses <GettingStarted>. A boss
     who asked for the tour got a blank office and lost the checklist too. */
  React.useEffect(() => { if (open) setIdx(0); }, [open]);

  React.useEffect(() => {
    if (!open || !step) { setSpotlight(null); return; }
    if (step.action) try { step.action(); } catch (_e) {}
    if (!step.target) { setSpotlight(null); return; }
    /* Drop the previous step's ring first. React batches this with the
       synchronous first look inside resolveSpotlight, so a target that
       resolves immediately never flickers — but one that has to wait for a
       view to mount no longer leaves the old ring sitting under the new
       words. Timed on the mobile first-run: the step before this one rings
       the command palette, and the ring stayed there for ~1s after the card
       had already changed to "Hire your first coworker" while the floor
       came up. A second of pointing at the wrong control is still pointing
       at the wrong control. */
    setSpotlight(null);
    /* Returned as the cleanup, which this effect did not have. Without it
       the retry chain outlives the step that started it: press Next twice
       and step 8's search for `.palette-fab` is still running under step
       9's card, free to call setSpotlight with the PREVIOUS step's rect
       after the new one has already landed. Two chains racing, and the one
       that wins is whichever target mounts last. */
    return resolveSpotlight(step.target, setSpotlight);
  }, [open, idx]);

  React.useEffect(() => {
    if (!open) return;
    const onKey = (e) => {
      if (e.key === 'Escape') onClose && onClose();
      if (isTypingTarget(e.target)) return;  // see isTypingTarget above
      if (e.key === 'ArrowRight' || e.key === 'Enter') next();
      if (e.key === 'ArrowLeft') back();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [open, idx, steps.length]);

  if (!open || !step) return null;

  const next = () => {
    if (idx >= steps.length - 1) {
      onComplete && onComplete();
      onClose && onClose();
    } else {
      setIdx(i => i + 1);
    }
  };
  const back = () => setIdx(i => Math.max(0, i - 1));

  /* Anchor card position: mobile → bottom sheet above tab bar;
     desktop → anchored near spotlight or centered. */
  const isMobileTour = typeof window !== 'undefined' && window.innerWidth <= 768;
  const cardStyle = isMobileTour
    ? { bottom: 'calc(72px + env(safe-area-inset-bottom))', left: '8px', right: '8px', top: 'auto', transform: 'none' }
    : spotlight ? (() => {
      const cardW = 420, cardH = 220;
      const margin = 16;
      const W = window.innerWidth, H = window.innerHeight;
      const below = spotlight.top + spotlight.height + margin + cardH < H;
      let top = below
        ? spotlight.top + spotlight.height + margin
        : spotlight.top - cardH - margin;
      if (top < margin) top = margin;
      let left = spotlight.left + spotlight.width / 2 - cardW / 2;
      if (left < margin) left = margin;
      if (left + cardW > W - margin) left = W - cardW - margin;
      return { top: top + 'px', left: left + 'px', transform: 'none' };
    })() : { top: '50%', left: '50%', transform: 'translate(-50%, -50%)' };

  return (
    <>
      <div className="oc-tour-backdrop" onClick={onClose} />
      {spotlight && <div className="oc-tour-spotlight" style={spotlight} aria-hidden="true" />}
      <div
        className={'oc-tour-card' + (spotlight ? ' is-anchored' : '')}
        style={cardStyle}
        role="dialog"
        aria-modal="true"
        aria-labelledby="oc-tour-title"
      >
        <div className="oc-tour-step">Step {idx + 1} of {steps.length}</div>
        <div className="oc-tour-title" id="oc-tour-title">{step.title}</div>
        <div className="oc-tour-body">{step.body}</div>
        <div className="oc-tour-foot">
          <div className="oc-tour-progress" aria-hidden="true">
            {steps.map((_, i) => (
              <span key={i} className={i === idx ? 'is-active' : i < idx ? 'is-done' : ''} />
            ))}
          </div>
          <button
            className="px-btn ghost"
            style={{fontSize: 'var(--text-9)'}}
            onClick={onClose}
          >Skip</button>
          {idx > 0 && (
            <button
              className="px-btn secondary"
              style={{fontSize: 'var(--text-10)'}}
              onClick={back}
            >Back</button>
          )}
          <button
            className="px-btn primary"
            style={{fontSize: 'var(--text-10)'}}
            onClick={next}
          >{idx >= steps.length - 1 ? 'Finish' : 'Next →'}</button>
        </div>
      </div>
    </>
  );
}

/* ─────────────────────────────────────────────────────────────────────
   <OnboardingKeyStep>
   The "Get your free AI key" body used inside a tour step. Walks the user
   through creating a free OpenRouter key and pasting it in. Persists via
   CafresoHQClient.hermesSetOpenRouterKey() (server-side container env
   when the endpoint exists; otherwise local settings — see client helper).
   Styled with the same tokens as the rest of the tour card.
   ───────────────────────────────────────────────────────────────────── */
function OnboardingKeyStep() {
  const C = CafresoHQClient;
  const existing = (C && C.getSettings && C.getSettings().openrouterKey) || '';
  const [key, setKey] = useState(existing);
  const [saving, setSaving] = useState(false);
  const [saved, setSaved] = useState(existing ? 'have' : null); // 'have' | 'ok' | 'gw' | 'err'
  const [saveDetail, setSaveDetail] = useState('');            // the server's own words
  // Trial brain: when this deployment ships a shared free key, a brand-new HQ
  // ALREADY works with no signup — so this step is an optional upgrade, not a
  // gate. Fetch the live status so the copy tells the truth for THIS container.
  const [trial, setTrial] = useState(null); // null=unknown, {active, remaining, cap}
  useEffect(() => {
    let dead = false;
    fetch((window._API_BASE || '') + '/hermes/trial-status')
      .then(r => r.ok ? r.json() : null)
      .then(d => { if (!dead && d) setTrial(d); })
      .catch(() => {});
    return () => { dead = true; };
  }, []);
  /* The OTHER zero-config path — a fleet-managed HQ with its own brain wired
     server-side (LMSTUDIO_BASE_URL, see /health's `brain` field in serve.py
     and probeManagedBrain() in claude-client.jsx). This is a DIFFERENT
     mechanism from the shared OpenRouter trial above: it writes no
     trial.json, so /hermes/trial-status.active stays false on exactly the
     boxes this covers. Before this, the check above was the ONLY thing this
     step asked, so a managed container that already has a working brain
     — confirmed by the topbar's own ⚠ ADD AI KEY chip staying hidden, by
     app.jsx's hasKey/officeCanWork, by the getting-started checklist's
     "Your AI brain" step reading DONE — still had this step tell the boss
     "it needs your own free key from OpenRouter" and walk them through
     signing up for one they do not need. Same class of bug as the CEO's old
     opening line (app.jsx) and emptyOfficeNote (app/cast.jsx): a fixed
     string answering a question this component never actually asked.
     `managedBrain()` returns the cached answer (null unknown, object found,
     false checked-and-none) from the SAME probe those other surfaces read,
     so this step can only ever agree with them. */
  const [managedBrain, setManagedBrain] = useState(() => (C && C.managedBrain) ? C.managedBrain() : null);
  useEffect(() => {
    let dead = false;
    const onProbe = (e) => { if (!dead) setManagedBrain(e.detail); };
    window.addEventListener('cafresohq:managedBrain', onProbe);
    if (managedBrain == null && C && C.probeManagedBrain) {
      C.probeManagedBrain().then(b => { if (!dead) setManagedBrain(b || false); }).catch(() => {});
    }
    return () => { dead = true; window.removeEventListener('cafresohq:managedBrain', onProbe); };
     
  }, []);
  const onTrial = (!!managedBrain || (!!(trial && trial.active))) && !existing;

  const save = async () => {
    const trimmed = (key || '').trim();
    if (!trimmed || saving) return;
    setSaving(true); setSaved(null); setSaveDetail('');
    /* `hermesSetOpenRouterKey` NEVER throws and never returns ok:false — a
       400 from the container comes back as {ok: true, serverStored: false,
       detail: 'server 400: invalid OpenRouter key'}, and so does an office
       the browser could not reach at all. So `serverStored` is the only
       thing in the reply that means the key landed, and the old code read
       its falsehood as the cheerful state 'local' — a rejected key, a
       truncated paste, a stray space, all of it under a green tick reading
       "✓ Key saved. (Stored in this browser — your container will pick it
       up.)" Nothing would ever pick it up; there was nothing to pick up.
       Settings → Connections has always read this correctly (see saveKey in
       modals/providers.jsx), and this step is that same read. */
    try {
      const r = (C && C.hermesSetOpenRouterKey)
        ? await C.hermesSetOpenRouterKey(trimmed)
        : { ok: true, serverStored: false, detail: 'no connection to your office' };
      if (!(r && r.serverStored)) {
        setSaved('err'); setSaveDetail((r && r.detail) || '');
      } else if (r.restarted === false) {
        /* The key IS on file — and the gateway it is for never came back.
           `gateway_restart` in drivers/hermes.py is a best-effort Popen of a
           `hermes` binary that may not exist; when it doesn't, the server
           still answers 200 with the note "gateway reloading", and only the
           `restarted: false` beside it tells the truth. Without this branch
           the tester is told they are ready and then every message fails
           with "couldn't reach that brain", a sentence that names neither
           Hermes nor the script that would have started it. */
        setSaved('gw');
      } else {
        setSaved('ok');
      }
    } catch (e) {
      setSaved('err'); setSaveDetail((e && e.message) || '');
    } finally { setSaving(false); }
  };

  const rowStyle = { display: 'flex', gap: 'var(--sp-2)', marginTop: 'var(--sp-3)' };
  const linkStyle = { color: 'var(--accent-rose, #c45)', fontWeight: 700, textDecoration: 'underline' };

  return (
    <div>
      {onTrial ? (
        <p style={{ margin: '0 0 var(--sp-3)' }}>
          {/* Two different reasons this box can already be "set", and only one
              of them is metered — see the managedBrain note above. A managed
              container's own brain has no daily cap to report, so the
              remaining-count clause only ever fires for the shared trial. */}
          <strong>You're already set.</strong> {managedBrain
            ? "Your HQ ships with its own AI brain built in — hire a coworker and it works right now, no signup."
            : "Your HQ runs on Cafreso's free shared brain out of the box — hire a coworker and it works right now, no signup."}
          {!managedBrain && trial && typeof trial.remaining === 'number' && (
            <span style={{ color: 'var(--ink-3)' }}>{' '}({trial.remaining} of {trial.cap} free
            messages left today.)</span>
          )}{' '}Want your own model, faster replies, or higher limits? Add a free key
          below — totally optional.
        </p>
      ) : (
        <>
          <p style={{ margin: '0 0 var(--sp-3)' }}>
            Your HQ runs on a free, open-weights AI brain — but it needs <strong>your own
            free key</strong> from OpenRouter. It takes about a minute and stays unique to you.
          </p>
          <ol style={{ margin: '0 0 var(--sp-3)', paddingLeft: '1.2em', lineHeight: 'var(--lh-normal)' }}>
            <li>Open{' '}
              <a href="https://openrouter.ai/keys" target="_blank" rel="noopener noreferrer" style={linkStyle}>
                openrouter.ai/keys
              </a>{' '}and sign up (it's free).</li>
            <li>Click <strong>Create Key</strong>, give it any name.</li>
            <li>Copy the key (starts with <code>sk-or-…</code>).</li>
            <li>Paste it below and hit <strong>Save</strong>.</li>
          </ol>
        </>
      )}
      <div style={rowStyle}>
        <input
          type="password"
          className="oc-input sz-sm"
          placeholder="sk-or-v1-…"
          value={key}
          onChange={e => { setKey(e.target.value); setSaved(null); }}
          onKeyDown={e => { if (e.key === 'Enter') save(); }}
          style={{ flex: 1, fontSize: 'var(--text-11)' }}
          autoComplete="off"
          spellCheck={false}
          /* "OpenRouter key", not "OpenRouter API key": §6 bans the latter
             on onboarding by name, and the visible copy around this input
             never used it anyway — it says "Copy the key (starts with
             sk-or-…)". So the accessible name was the ONLY place the banned
             phrase appeared, which also meant a screen-reader user heard
             different vocabulary than a sighted user read. Now they match.

             The larger question §6 really asks of this step — whether a
             newcomer should be pasting a key at all rather than signing in —
             is a content decision about the bring-your-own path, not
             something to settle by editing an aria-label. */
          aria-label="OpenRouter key"
        />
        <button className="px-btn secondary" style={{ fontSize: 'var(--text-10)' }}
          onClick={save} disabled={saving || !(key || '').trim()}>
          {saving ? '…' : 'Save'}
        </button>
      </div>
      <div style={{ marginTop: 'var(--sp-2)', fontSize: 'var(--text-9)', minHeight: '1.2em',
        color: saved === 'err' ? 'var(--danger, #c33)'
             : saved === 'gw' ? 'var(--warn, #d4952a)' : 'var(--ink-3)' }}>
        {saved === 'ok'    && '✓ Key saved to your container. You\'re ready.'}
        {saved === 'gw'    && '⚠ Key saved — but the Hermes gateway didn\'t start, so nothing is '
                            + 'listening on 127.0.0.1:8642 yet. Run Start-CafresoHQ.sh, or pick a '
                            + 'different brain in Settings → Connections.'}
        {saved === 'have'  && '✓ A key is already set. Paste a new one to replace it.'}
        {/* One sentence, naming the cause AND the way out — keyOpener's job.
            What stood here appended `r.detail` verbatim in brackets, and
            that field is a diagnostic, not prose: the reader of a tour card
            met `(server 400: {"error": "invalid OpenRouter key"})`, a status
            code and a JSON body on the first surface in the app. Worse, the
            lead sentence blamed their key whatever the cause, so an office
            that was simply not running answered "check the key and try
            again. (offline — saved locally)" — wrong diagnosis, and it
            contradicts itself. See KEY_CAUSES in app/floor.jsx. */}
        {saved === 'err'   && ('✕ ' + keyOpener(saveDetail) + '.')}
        {!saved && (onTrial
          ? 'Optional — your own key gives unlimited use and lets you pick the model.'
          /* No tab named here on purpose. This line is read on a managed
             container as often as a self-hosted one, and CONNECTIONS — the
             tab that would be right for a self-hoster — is filtered out of
             the nav on managed. A destination that exists for only half the
             readers is the §5 problem, not the fix for it. */
          : 'Free · unique to you · you can change it anytime in Settings.')}
      </div>
      <div style={{ marginTop: 'var(--sp-2)', fontSize: 'var(--text-9)', color: 'var(--ink-3)' }}>
        Want stronger output or have an existing key? Plug in Gemini, Claude, GPT, or local models —{' '}
        <button
          type="button"
          onClick={() => window.dispatchEvent(new CustomEvent('cafresohq:openSettings', { detail: { tab: 'keys' } }))}
          style={{ background: 'none', border: 'none', padding: 0, font: 'inherit', cursor: 'pointer', ...linkStyle }}
        >configure in Settings →</button>
      </div>
    </div>
  );
}

/* Persistent getting-started checklist. Unlike the one-shot tour, this survives
   a tour-skip and stays until every step is done (or the user dismisses it), so
   a new user is never left at a dead end (e.g. agents that error with no key).
   Steps auto-check from live app state passed in as props. */
/* `onCollapsedChange` exists because this card is not the only bottom-anchored
   onboarding surface: app.jsx also renders a coach-mark pill, and the pill
   only exists while this checklist is undismissed — so on a phone they are
   ALWAYS both on screen at once. Measured at 375×812: the pill covered this
   card by 155px, its entire height. The owner of that collision is app.jsx
   (it renders both), so it needs to know whether this card is expanded.
   Still local state — this only reports, never obeys. */
/* The card remembers being collapsed. It used to open fully on every load,
   so a boss who had tucked it away found it back on top of their work each
   time — and it sits over every view's content until all six steps are done.
   One reader for both the card and app.jsx's mirror of it, so the two can
   never start out disagreeing. The key holds "gettingStarted" so Settings →
   Account → New-user guide → Reset clears it with the rest. */
const GS_COLLAPSED_KEY = 'cafresohq:gettingStartedCollapsed';
function gsCollapsedSeed() {
  try {
    const kept = localStorage.getItem(GS_COLLAPSED_KEY);
    /* On a phone the open card covers most of every screen, "Create your
       first project" included, so there it starts as its pill. */
    if (kept == null) return window.matchMedia('(max-width: 768px)').matches;
    return kept === '1';
  } catch (_e) { return false; }
}
function gsCollapsedStore(v) {
  try { if (v) localStorage.setItem(GS_COLLAPSED_KEY, '1'); else localStorage.setItem(GS_COLLAPSED_KEY, '0'); } catch (_e) {}
}
function GettingStarted({ hasKey, hired, chatted, assigned, built, sawWork, onAddKey, onHire, onChat, onTasks, onProjects, onWatch, onDismiss, onCollapsedChange, view }) {
  const [collapsed, setCollapsedState] = useState(gsCollapsedSeed);
  const setCollapsed = (v) => {
    setCollapsedState(v);
    gsCollapsedStore(v);
    if (onCollapsedChange) onCollapsedChange(v);
  };
  /* Going to another screen tucks it too, for the reason a followed step does:
     the person has gone to look at that screen, not at this card. */
  const fromView = React.useRef(view);
  useEffect(() => {
    if (fromView.current === view) return;
    fromView.current = view;
    if (!collapsed) setCollapsed(true);
  }, [view]);
  const steps = [
    /* The hint renders under `!s.done` and nowhere else, so this sentence
       is on screen in EXACTLY the state that makes it false: it announced
       "Gemma 4 by Cafreso is included" only to bosses whose office had no
       brain at all. Managed containers do include Gemma, which is why the
       line was written — but on those the step is already ticked and the
       hint never renders, so the true reading was the one nobody saw.
       Two messages away the CEO says "We don't have a shared brain here".

       Names no tab on purpose: CONNECTIONS, the right door for a
       self-hoster, is filtered out of the nav on managed — see the note on
       OnboardingKeyStep's footer for why naming a half-existing
       destination is the §5 problem rather than the fix for it. The button
       below exists for every reader. */
    { k: 'key',   done: !!hasKey,   n: 1, label: 'Connect an AI',            hint: 'Your plan, a free account, or this computer.', act: onAddKey, cta: 'Connect' },
    { k: 'hire',  done: !!hired,    n: 2, label: 'Hire a coworker', hint: 'Click an empty desk.', act: onHire,  cta: 'Hire' },
    { k: 'chat',  done: !!chatted,  n: 3, label: 'Chat with your team',      hint: 'Say hi to your CEO.',            act: onChat,  cta: 'Open chat' },
    { k: 'task',  done: !!assigned, n: 4, label: 'Give them a task',          hint: 'Add a task and drop it on a desk.',    act: onTasks, cta: 'Open tasks' },
    { k: 'build', done: !!built,    n: 5, label: 'Start a Project',  hint: 'Docs, decks, code and sites.', act: onProjects, cta: 'New Project' },
    { k: 'watch', done: !!sawWork,  n: 6, label: 'Watch them work',           hint: 'Desks light up as they work.', act: onWatch, cta: 'Open office' },
  ];
  const doneCount = steps.filter(s => s.done).length;
  const allDone = doneCount === steps.length;

  // When the last step completes, celebrate briefly then dismiss on the
  // user's behalf — a finished checklist shouldn't sit on screen forever.
  useEffect(() => {
    if (!allDone || !onDismiss) return;
    const t = setTimeout(onDismiss, 6000);
    return () => clearTimeout(t);
  }, [allDone]);

  const card = {
    /* No `left` or `bottom` here on purpose — .gs-coach in styles.css owns
       both, so each offset stays next to the thing it has to clear. See the
       notes there: at left:14 this sat squarely on the rail's SETTINGS
       button, and at bottom:14 it ran underneath the mobile tab bar. An
       inline value would silently outrank the breakpoint override that
       fixes either one. */
    position: 'fixed', zIndex: 40, width: 274, maxWidth: 'calc(100vw - 28px)',
    background: 'rgba(24,20,14,0.95)', backdropFilter: 'blur(8px)',
    border: '1px solid rgba(245,210,93,0.28)', borderRadius: 12, padding: '12px 13px',
    color: '#e9e2d4', font: '12px Inter, system-ui, sans-serif', boxShadow: '0 14px 44px rgba(0,0,0,0.42)',
  };
  if (collapsed) {
    return React.createElement('button', {
      onClick: () => setCollapsed(false),
      // gs-coach-mini so the mobile stylesheet can tell the collapsed pill
      // (fixed 44px, always single-line) from the expanded card — the coach
      // mark stacks on top of this exact height. See styles.css.
      className: 'gs-coach gs-coach-mini',
      // `left`/`bottom` come from .gs-coach in styles.css — see the card below.
      style: { position: 'fixed', zIndex: 40, cursor: 'pointer', border: '1px solid rgba(245,210,93,0.3)', borderRadius: 20, padding: '7px 12px', background: 'rgba(24,20,14,0.95)', color: '#F5D25D', font: '600 12px Inter, system-ui, sans-serif', boxShadow: '0 10px 30px rgba(0,0,0,0.4)' },
      title: 'Getting started',
    }, '✦ Getting started · ' + doneCount + '/' + steps.length);
  }
  return React.createElement('div', { className: 'gs-coach', style: card },
    React.createElement('div', { style: { display: 'flex', alignItems: 'center', gap: 8, marginBottom: 8 } },
      React.createElement('div', { style: { fontWeight: 700, color: '#F5D25D', flex: 1 } }, allDone ? "You're all set 🎉" : 'Getting started'),
      React.createElement('span', { style: { color: '#8f8676' } }, doneCount + '/' + steps.length),
        /* `gs-collapse` / `gs-dismiss`: a hook that is identity, not prose.
         Five headless-layout harnesses in scripts/ opened this card and then
         clicked `.gs-coach button[title="Dismiss"]` to get it out of the way
         — pinning a user-facing tooltip, so the moment that sentence had to
         change (see the ✕ below) four of them stopped being able to render
         the office at all and failed on "the app rendered so it could be
         measured". The prose is what this test file asserts; the class is
         what everything else should reach for. No CSS claims either name. */
      React.createElement('button', { onClick: () => setCollapsed(true), className: 'gs-collapse', title: 'Collapse', style: { cursor: 'pointer', background: 'none', border: 'none', color: '#8f8676', fontSize: 14, lineHeight: 1, padding: 2 } }, '–'),
      /* `## 412.` The tooltip names the way back, because the click is otherwise
         indistinguishable from the "–" beside it: same 14px, same grey,
         same 2px padding, and only one of the two is permanent. It used to
         read "Dismiss" full stop — the shorter word for the more expensive
         button. See the `cafresohq:showGettingStarted` listener in app.jsx. */
      React.createElement('button', { onClick: onDismiss, className: 'gs-dismiss', title: 'Dismiss — bring it back from the command palette (Show getting started checklist)', style: { cursor: 'pointer', background: 'none', border: 'none', color: '#8f8676', fontSize: 14, lineHeight: 1, padding: 2 } }, '✕'),
    ),
    steps.map((s) => React.createElement('div', { key: s.k, style: { display: 'flex', alignItems: 'flex-start', gap: 9, padding: '6px 0', borderTop: '1px solid rgba(255,255,255,0.05)' } },
      React.createElement('span', { style: { flex: '0 0 auto', width: 18, height: 18, borderRadius: '50%', display: 'flex', alignItems: 'center', justifyContent: 'center', fontSize: 11, fontWeight: 700, marginTop: 1, background: s.done ? 'rgba(165,196,161,0.25)' : 'rgba(245,210,93,0.14)', color: s.done ? '#A5C4A1' : '#F5D25D', border: '1px solid ' + (s.done ? 'rgba(165,196,161,0.5)' : 'rgba(245,210,93,0.4)') } }, s.done ? '✓' : s.n),
      React.createElement('div', { style: { flex: 1, minWidth: 0 } },
        React.createElement('div', { style: { fontWeight: 600, textDecoration: s.done ? 'line-through' : 'none', color: s.done ? '#8f8676' : '#e9e2d4' } }, s.label),
        !s.done && React.createElement('div', { style: { color: '#9b938a', fontSize: 11, lineHeight: 1.35, margin: '1px 0 4px' } }, s.hint),
        !s.done && s.act && React.createElement('button', {
          /* Follow a step and the card tucks itself into its pill. It used to
             stay open over the very view it had just sent the boss to: "Open
             tasks" landed on a board whose starter cards were under the card. */
          onClick: () => { s.act(); setCollapsed(true); }, style: { cursor: 'pointer', border: '1px solid rgba(245,210,93,0.4)', borderRadius: 6, padding: '3px 9px', background: 'rgba(245,210,93,0.12)', color: '#F5D25D', font: '600 11px Inter, system-ui, sans-serif' } }, s.cta + ' →'),
      ),
    )),
    allDone && React.createElement('button', { onClick: onDismiss, style: { marginTop: 9, width: '100%', cursor: 'pointer', border: '1px solid rgba(165,196,161,0.45)', borderRadius: 7, padding: '6px', background: 'rgba(165,196,161,0.14)', color: '#A5C4A1', font: '600 12px Inter, system-ui, sans-serif' } }, 'Dismiss'),
  );
}

function NotificationBell({ unreadCount = 0, onClick, title }) {
  return (
    <button
      type="button"
      className="oc-notif-bell"
      onClick={onClick}
      title={title || `${unreadCount} unread notification${unreadCount === 1 ? '' : 's'}`}
      aria-label={`Notifications (${unreadCount} unread)`}
    >
      <span aria-hidden="true">🔔</span>
      {unreadCount > 0 && <span className="oc-notif-badge">{unreadCount > 99 ? '99+' : unreadCount}</span>}
    </button>
  );
}

function NotificationCenter({
  open, onClose,
  notifications = [],
  onMarkAllRead,
  onClear,
  emptyHint = 'You\'re all caught up.',
}) {
  const [filter, setFilter] = useState('all');

  React.useEffect(() => {
    if (!open) return;
    const onKey = (e) => { if (e.key === 'Escape') onClose && onClose(); };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [open, onClose]);

  if (!open) return null;

  const filtered = notifications.filter(n =>
    filter === 'all' ? true : n.kind === filter
  );
  const filteredSorted = filtered.slice().sort((a, b) => (b.ts || 0) - (a.ts || 0));
  const unreadCount = notifications.filter(n => n.unread).length;

  return (
    <>
      <div className="oc-notif-backdrop" onClick={onClose} />
      <aside
        className="oc-notif-panel"
        role="dialog"
        aria-modal="true"
        aria-label="Notification center"
      >
        <div className="oc-notif-head">
          <span aria-hidden="true">🔔</span>
          <span className="oc-notif-title">Notifications</span>
          {unreadCount > 0 && (
            <button
              className="px-btn ghost"
              style={{fontSize: 'var(--text-9)'}}
              onClick={onMarkAllRead}
              title="Mark all as read"
            >Mark all read</button>
          )}
          <button
            className="px-btn ghost"
            onClick={onClose}
            aria-label="Close notification center"
            title="Close (Esc)"
          >✕</button>
        </div>
        <div className="oc-notif-filters" role="tablist">
          {NOTIF_FILTERS.map(f => {
            const count = f.value === 'all'
              ? notifications.length
              : notifications.filter(n => n.kind === f.value).length;
            if (f.value !== 'all' && count === 0) return null;
            return (
              <button
                key={f.value}
                className={'oc-notif-filter' + (filter === f.value ? ' is-active' : '')}
                onClick={() => setFilter(f.value)}
              >{f.label} {count > 0 && <span style={{opacity:0.7}}>· {count}</span>}</button>
            );
          })}
        </div>
        <div className="oc-notif-list">
          {filteredSorted.length === 0 && (
            <div className="oc-notif-empty">
              {filter === 'all' ? emptyHint : `No ${filter} notifications.`}
            </div>
          )}
          {filteredSorted.map(n => (
            <div
              key={n.id}
              className={'oc-notif-row' + (n.unread ? ' is-unread' : '')}
              onClick={() => n.onClick && n.onClick(n)}
              role="button"
              tabIndex={0}
              onKeyDown={(e) => { if (e.key === 'Enter' && n.onClick) n.onClick(n); }}
            >
              <span className="oc-notif-icon" aria-hidden="true">
                {n.icon || NOTIF_KIND_ICON[n.kind] || '·'}
              </span>
              <div className="oc-notif-body">
                <div className="oc-notif-msg">{n.msg}</div>
                <div className="oc-notif-meta">
                  {n.source && <span>{n.source}</span>}
                  {n.source && n.ts && <span>·</span>}
                  {n.ts && <span>{fmtRelative(n.ts)}</span>}
                </div>
              </div>
            </div>
          ))}
        </div>
        {(notifications.length > 0 && onClear) && (
          <div className="oc-notif-foot">
            <span>{notifications.length} total</span>
            <button
              className="px-btn ghost"
              style={{fontSize: 'var(--text-9)'}}
              onClick={async () => { if (await window.hqConfirm('Clear all notifications? Nothing is deleted — this just clears the bell.', { danger: true, okLabel: 'Clear all' })) onClear(); }}
            >CLEAR ALL</button>
          </div>
        )}
      </aside>
    </>
  );
}


export { gsCollapsedSeed, gsCollapsedStore, GettingStarted, NotificationBell, NotificationCenter, OnboardingKeyStep, OnboardingTour };
