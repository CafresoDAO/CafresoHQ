/* Settings → Account → PHONES. Shows a code for the CafresoHQ phone app to
   scan, and the phones already let in. The office side is phone.py: the code
   works once, for five minutes, and each phone gets a key of its own that can
   be taken away here. Offices on this computer only; a hosted office is
   reached with the Cafreso sign-in instead.

   Under them, the Obsidian.Computer desktops allowed to borrow this office's
   AI (desk.py). Those are connected from the desktop, so here they are only
   listed and removed. */
import qrcode from 'qrcode-generator';
const { useState, useEffect, useRef } = React;

const api = async (path, method = 'GET') => {
  const r = await fetch((window._API_BASE || '') + path, {
    method, cache: 'no-store', credentials: 'include',
    ...(method === 'POST' ? { headers: { 'Content-Type': 'application/json' }, body: '{}' } : {}),
  });
  const j = await r.json().catch(() => null);
  if (!r.ok) throw new Error((j && j.error) || 'The office did not answer. Try again.');
  return j;
};

/* Dark squares on white in every theme, with the quiet border a camera needs. */
function QrCode({ text, size = 232 }) {
  const qr = qrcode(0, 'M');
  qr.addData(text);
  qr.make();
  const n = qr.getModuleCount();
  let d = '';
  for (let y = 0; y < n; y++) for (let x = 0; x < n; x++) if (qr.isDark(y, x)) d += `M${x + 4} ${y + 4}h1v1h-1z`;
  return (
    <svg width={size} height={size} viewBox={`0 0 ${n + 8} ${n + 8}`} shapeRendering="crispEdges"
         role="img" aria-label="Code for the CafresoHQ phone app to scan" style={{ maxWidth: '100%', height: 'auto' }}>
      <rect width="100%" height="100%" fill="#fff" />
      <path d={d} fill="#000" />
    </svg>
  );
}

const BTN = { fontSize: 9, padding: '8px 10px' };
const day = (secs) => new Date(secs * 1000).toLocaleDateString();

export function PhonePanel() {
  const [phones, setPhones] = useState(null);     // null = not read yet
  const [desktops, setDesktops] = useState([]);
  const [pair, setPair] = useState(null);
  const [left, setLeft] = useState(0);
  const [note, setNote] = useState('');
  const [busy, setBusy] = useState(false);
  const known = useRef(null);                     // ids on the list when the code was shown

  const load = async () => {
    const got = await api('/devices');
    setPhones(got.devices);
    setDesktops(got.desktops || []);
    return got.devices;
  };
  useEffect(() => { load().catch(() => setPhones([])); }, []);

  // While a code is up: count it down, and notice the phone that used it.
  useEffect(() => {
    if (!pair) return undefined;
    let over = false;
    const tick = async () => {
      const secs = Math.max(0, Math.round(pair.expiresAt - Date.now() / 1000));
      setLeft(secs);
      if (!secs) { setPair(null); setNote('That code has expired. Show a new one when you are ready.'); return; }
      try {
        const fresh = (await load()).find(p => !known.current.has(p.id));
        if (fresh && !over) { setPair(null); setNote(`✓ ${fresh.name} is connected`); }
      } catch (_e) { /* the next tick asks again */ }
    };
    tick();
    const t = setInterval(tick, 2000);
    return () => { over = true; clearInterval(t); };
  }, [pair]);

  const show = async () => {
    setBusy(true); setNote('');
    try {
      known.current = new Set((await load()).map(p => p.id));
      setPair(await api('/devices/pair', 'POST'));
    } catch (e) { setNote(e.message); }
    setBusy(false);
  };

  const remove = async (p) => {
    if (!(await window.hqConfirm(`Remove ${p.name}? It can't reach this office until you connect it again.`,
      { okLabel: 'Remove', danger: true }))) return;
    try { await api('/devices/' + p.id, 'DELETE'); await load(); setNote(`${p.name} was removed`); }
    catch (e) { setNote(e.message); }
  };

  return (
    <div className="cb-panel phone-panel">
      <h4>PHONES</h4>
      <div className="row-knob">
        <div>
          <div className="lbl">Connect a phone</div>
          <div className="sub">use the CafresoHQ app on the same Wi-Fi. A phone can chat, give jobs, answer questions and read the Library. It can't open the terminal or change files.</div>
        </div>
        <button className="px-btn" style={BTN} disabled={busy} onClick={pair ? () => setPair(null) : show}>
          {busy ? 'ONE MOMENT…' : pair ? 'HIDE CODE' : 'SHOW CODE'}
        </button>
      </div>
      {pair && (
        <div style={{ textAlign: 'center', padding: '12px 0' }}>
          <QrCode text={pair.link} />
          <div className="sub" style={{ marginTop: 8 }}>
            Scan this in the app. It works once, for {Math.floor(left / 60)}:{String(left % 60).padStart(2, '0')} more.
          </div>
        </div>
      )}
      {(phones || []).map(p => (
        <div className="row-knob" key={p.id}>
          <div><div className="lbl">{p.name}</div><div className="sub">connected {day(p.createdAt)} · last here {day(p.lastSeen)}</div></div>
          <button className="px-btn" style={BTN} onClick={() => remove(p)}>REMOVE</button>
        </div>
      ))}
      {desktops.length > 0 && <h4 style={{ marginTop: 14 }}>DESKTOPS</h4>}
      {desktops.map(d => (
        <div className="row-knob" key={d.id}>
          <div><div className="lbl">{d.name}</div><div className="sub">can use this office's AI and save apps here · connected {day(d.createdAt)} · last here {day(d.lastSeen)}</div></div>
          <button className="px-btn" style={BTN} onClick={() => remove(d)}>REMOVE</button>
        </div>
      ))}
      {note && <div className="hint" role="status" style={{ marginTop: 8 }}>{note}</div>}
    </div>
  );
}
