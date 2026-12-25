/* Settings → Brain: every AI this office can use, and whether each one answers.
   A green light here has always been earned the same way as in the connect
   step: the brain was asked something and replied. Until it has been asked,
   it is only "found". */
import { CafresoHQClient } from '../claude-client.jsx';
import { tryAI } from '../ui/connect.jsx';
import { ModelPicker } from './base.jsx';

const { useState, useEffect, useRef } = React;

/* Less than this and a coworker's instructions alone nearly fill the model. */
const SMALL_ROOM = 8192;
const RECHECK_MS = 5 * 60 * 1000;

/* What the office found, one line per AI. `drivers` is GET /agent/drivers?probe=1. */
export function brainsFrom(drivers, office) {
  const det = (id) => ((drivers || []).find(d => d.id === id) || {}).detect || {};
  const rows = [];
  const mine = (prefix) => (String(office || '').startsWith(prefix + ':') ? office : '');
  for (const [id, how] of [
    ['lmstudio', 'Open LM Studio, go to the Developer tab and turn on “Start server”.'],
    ['ollama', 'Open Ollama, or start it with “ollama serve”.'],
  ]) {
    const d = det(id), models = d.models || [];
    const model = mine(id) || (models.length ? `${id}:${(d.loaded || [])[0] || models[0]}` : '');
    const name = model.slice(id.length + 1);
    const room = (d.room || {})[name] || 0;
    if (d.version !== 'reachable') rows.push({ id, model: mine(id), state: 'off', say: how });
    else if (!models.length) rows.push({ id, model: '', state: 'off', say: 'Running, but it has no model yet. Download one there.' });
    else if (mine(id) && !models.includes(name)) rows.push({ id, model, state: 'off', say: `It no longer has ${name}. Pick another model above.` });
    else rows.push({ id, model, state: 'found', loads: !(d.loaded || []).includes(name),
      say: room && room < SMALL_ROOM
        ? `Loaded with room for only ${room.toLocaleString('en-US')} tokens. Load it again with a context length of 16,000 or more.` : '' });
  }
  for (const [id, prefix, model, signIn] of [
    ['claude-code', 'claudecode', 'sonnet', 'Installed, not signed in. Sign in under Connections.'],
    ['codex', 'codex', 'default', 'Installed, not signed in. Sign in under Connections.'],
    ['openrouter', 'openrouter', 'openrouter/free', ''],
  ]) {
    const d = det(id), chosen = mine(prefix);
    const use = chosen || `${prefix}:${model}`;
    if (id !== 'openrouter' && !d.installed) { if (chosen) rows.push({ id: prefix, model: use, state: 'off', say: 'It is not installed on this computer any more.' }); }
    else if (d.probeError) rows.push({ id: prefix, model: use, state: 'off', say: `Installed, but it ${d.probeError}.` });
    else if (!d.authenticated) { if (signIn || chosen) rows.push({ id: prefix, model: use, state: 'off', say: signIn || 'It has no key. Add one under Connections.' }); }
    else rows.push({ id: prefix, model: use, state: 'found', say: '' });
  }
  if (office && !rows.some(r => r.model === office)) rows.unshift({ id: office.split(':')[0], model: office, state: 'found', say: '' });
  /* The office's own brain leads, then what works, then what needs a hand. */
  const rank = (r) => (r.model && r.model === office ? 0 : r.state === 'found' ? 1 : 2);
  return rows.map((r, i) => [r, i]).sort((a, b) => rank(a[0]) - rank(b[0]) || a[1] - b[1]).map(([r]) => r);
}

/* Kept between openings, so opening Settings twice does not ask twice. */
const _asked = new Map();        // model id → {at, ok, text}

export function BrainShelf({ office, refreshKey }) {
  const C = CafresoHQClient;
  const [rows, setRows] = useState(null);
  const [, redraw] = useState(0);
  const [busy, setBusy] = useState([]);
  const [backup, setBackup] = useState(() => C.getSettings().backupBrain || 'auto');
  const [standIn, setStandIn] = useState(null);   // null = looking · '' = nobody
  const alive = useRef(true);
  useEffect(() => { alive.current = true; return () => { alive.current = false; }; }, []);

  const ask = async (model) => {
    if (_asked.get(model) && _asked.get(model).busy) return;
    _asked.set(model, { busy: true });
    setBusy(b => [...b, model]);
    const t0 = performance.now();
    const r = await tryAI(model);
    _asked.set(model, { at: Date.now(), ok: r.ok, text: r.ok ? `Answered in ${((performance.now() - t0) / 1000).toFixed(1)} s` : r.reason });
    if (alive.current) setBusy(b => b.filter(m => m !== model));
  };
  const stale = (m) => { const a = _asked.get(m); return !a || (!a.busy && Date.now() - a.at > RECHECK_MS); };

  /* Look again when the boss comes back from switching something on. */
  useEffect(() => {
    let live = true;
    C.agentDrivers(true).then(j => {
      if (!live) return;
      const found = brainsFrom((j && j.drivers) || [], office);
      setRows(found);
      /* The office's own brain is asked straight away. The rest wait for the
         button: a question can load gigabytes, or use up a paid plan. */
      const own = found.find(r => r.model === office && r.state === 'found');
      if (own && stale(own.model)) ask(own.model);
    });
    return () => { live = false; };
  }, [office, refreshKey]);

  useEffect(() => {
    let live = true;
    setStandIn(null);
    if (backup === 'off' || !office) { setStandIn(''); return undefined; }
    C.backupFor(office).then(m => { if (live) setStandIn(m); });
    return () => { live = false; };
  }, [office, backup, refreshKey]);

  /* One at a time, so two local models are not loaded together. */
  const askAll = async () => {
    for (const r of rows || []) if (r.state === 'found' && alive.current) await ask(r.model);
    if (alive.current) redraw(n => n + 1);
  };
  const choose = (v) => { const next = v || 'auto'; C.setSettings({ backupBrain: next }); setBackup(next); };

  const light = (r) => {
    const a = _asked.get(r.model) || {};
    if (busy.includes(r.model) || a.busy) return { dot: 'warn', text: r.loads ? 'Asking it. A large model can take a few minutes to load…' : 'Asking it…' };
    if (r.state === 'off') return { dot: 'idle', text: r.say };
    if (a.at) return { dot: !a.ok ? 'err' : r.say ? 'warn' : 'ok', text: a.ok && r.say ? r.say : a.text };
    return { dot: 'idle', text: r.say || (r.loads ? 'Found. It loads when first asked.' : 'Found, not asked yet') };
  };
  const working = busy.length > 0;
  return (
    <div className="cb-panel" data-brain-shelf>
      <h4>YOUR AIS</h4>
      {!rows && <div className="hint" role="status">Looking for AIs on this computer…</div>}
      {rows && !rows.length && <div className="hint">None found yet. Connect one under Connections.</div>}
      {(rows || []).map(r => {
        const l = light(r);
        return (
          <div className="row-knob brain-row" key={r.id + r.model} data-brain={r.id}>
            <div>
              <div className="lbl">
                <span className={`sn-dot ${l.dot}`} aria-hidden="true" />
                {C.brainName(r.id + ':')}
                {r.model === office && office ? <span className="brain-tag">office brain</span> : null}
                {r.model && r.model === standIn ? <span className="brain-tag">backup</span> : null}
              </div>
              <div className="brain-say" role="status">
                {r.model && r.state === 'found' && !r.model.endsWith(':default') ? <b>{r.model.slice(r.model.indexOf(':') + 1)}</b> : null} {l.text}
              </div>
            </div>
            {r.state === 'found' && (
              <button className="px-btn brain-btn" onClick={() => ask(r.model)} disabled={working}
                aria-label={`Test ${C.brainName(r.id + ':')}`}>TEST</button>
            )}
          </div>
        );
      })}
      {(rows || []).filter(r => r.state === 'found').length > 1 && (
        <div className="row-knob">
          <div><div className="brain-say">Asks each one a short question, one after another.</div></div>
          <button className="px-btn brain-btn" onClick={askAll} disabled={working}>{working ? 'TESTING…' : 'TEST ALL'}</button>
        </div>
      )}
      <div className="row-knob" data-brain-backup>
        <div>
          <div className="lbl">If the office brain does not answer</div>
          <div className="brain-say" role="status">
            {backup === 'off' ? 'The message fails and says why.'
              : standIn === null ? 'Looking for a backup…'
              : standIn ? `${C.brainName(standIn)} answers instead, and the reply says so.`
              : 'There is no backup right now. A brain on this computer is only backed up by another one on this computer, unless you pick one here.'}
          </div>
        </div>
        <ModelPicker value={backup} onChange={choose} label="Backup brain" omit="cafresohq" refreshKey={refreshKey}
          lead={[{ id: 'auto', label: 'Choose for me' }, { id: 'off', label: 'Do not switch' }]} />
      </div>
    </div>
  );
}
