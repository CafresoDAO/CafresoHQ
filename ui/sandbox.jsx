/* The sandbox for commands on Windows. It takes one administrator's yes, which
   Windows asks for itself. Everywhere else there is nothing to switch, and
   these draw nothing. */
const { useState, useEffect } = React;

async function sandbox(on) {
  let r;
  try {
    r = await fetch((window._API_BASE || '') + '/runs/sandbox', on === undefined
      ? { cache: 'no-store', credentials: 'include' }
      : { method: 'POST', credentials: 'include', headers: { 'content-type': 'application/json' }, body: JSON.stringify({ on }) });
  } catch (_e) { throw new Error('Your office is not answering. Check it is running, then try again.'); }
  const doc = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(doc.error || 'The office could not do that. Try again.');
  return doc;
}

function useSandbox(onChange) {
  const [state, setState] = useState(null), [busy, setBusy] = useState(false), [err, setErr] = useState('');
  useEffect(() => { let live = true; sandbox().then(s => { if (live) setState(s); }).catch(() => {}); return () => { live = false; }; }, []);
  const turn = async (on) => {
    setBusy(true); setErr('');
    try { const s = await sandbox(on); setState(s); if (onChange) onChange(s); }
    catch (e) { setErr(e.message); }
    setBusy(false);
  };
  return { state, busy, err, turn };
}

/* Beside a command that is waiting for a yes. */
export function TurnOnSandbox({ onChange }) {
  const { state, busy, err, turn } = useSandbox(onChange);
  if (!state || !state.canTurnOn) return null;
  return (
    <div>
      <button type="button" className="hm-btn" disabled={busy} onClick={() => turn(true)}>
        {busy ? 'Waiting for your yes in Windows…' : 'Turn on the sandbox'}
      </button>
      <p className="hm-dim">Windows asks once for an administrator's yes. After that, commands cannot open your files.</p>
      {err && <p className="hm-err" role="alert">{err}</p>}
    </div>
  );
}

/* In Settings, where it can also be taken away again. */
export function SandboxPanel() {
  const { state, busy, err, turn } = useSandbox();
  if (!state || !(state.canTurnOn || state.canTurnOff)) return null;
  return (
    <div className="cb-panel">
      <h4>COMMAND SANDBOX</h4>
      <div className="row-knob">
        <div>
          <div className="lbl">{state.on ? 'On' : 'Off'}</div>
          <div className="sub">{state.on
            ? 'Commands in Home jobs use a limited Windows account that cannot open your files. Turn this off before you uninstall CafresoHQ, so the account goes too.'
            : 'A command you say yes to can open anything you can. Turning this on needs an administrator’s yes, once.'}</div>
        </div>
        <button type="button" className="px-btn" style={{ fontSize: 9, padding: '8px 10px' }} disabled={busy} onClick={() => turn(!state.on)}>
          {busy ? 'WAITING FOR WINDOWS…' : state.on ? 'TURN OFF' : 'TURN ON'}
        </button>
      </div>
      {err && <div className="hint" role="alert">{err}</div>}
    </div>
  );
}
