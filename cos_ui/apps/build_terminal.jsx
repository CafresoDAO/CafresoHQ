/* A terminal in the project's own folder: the person's own shell, on the
   computer the office runs on. It stays open while you look at other places and
   ends when you end it. No keys are ever sent to it. Server side: pty_server.py. */
import { useEffect, useRef, useState } from 'react';
import { Row, Grow, Hint, Button, Empty, Stack } from '../design/ui.jsx';

const NAMES = { shell: 'A plain terminal', claude: 'Claude Code', codex: 'Codex', gemini: 'Gemini', hermes: 'Hermes' };
const open = new Map();            // one per project: { term, fit, box, ws, id, cli, state, tell }
let loading = null;
function screen() {
  loading = loading || new Promise((ok, no) => {
    const css = Object.assign(document.createElement('link'), { rel: 'stylesheet', href: 'cos-terminal.css' });
    const js = Object.assign(document.createElement('script'), { src: 'cos-terminal.js', onload: () => ok(window.CafresoTerminal), onerror: () => { loading = null; no(new Error('The terminal could not load. Check that the office is running and try again.')); } });
    document.head.append(css, js);
  });
  return loading;
}
const say = (t, state, why = '') => { t.state = state; t.why = why; t.tell(); };
const size = (t) => {
  if (!t.box.clientWidth) return;
  t.fit.fit();
  if (t.ws && t.ws.readyState === 1) t.ws.send(JSON.stringify({ type: 'resize', cols: t.term.cols, rows: t.term.rows }));
};

async function connect(t, cwd) {
  say(t, 'opening');
  let nonce = '';
  try {
    const r = await fetch('/terminal/nonce');
    if (!r.ok) return say(t, 'closed', 'This terminal only opens on the computer the office runs on.');
    nonce = (await r.json()).nonce;
  } catch { return say(t, 'closed', 'The office did not answer. Try again in a moment.'); }
  if (t.gone) return;
  const q = new URLSearchParams({ cli: t.cli, cwd, cols: t.term.cols, rows: t.term.rows, session_id: t.id, nonce });
  const ws = t.ws = new WebSocket(`${location.protocol === 'https:' ? 'wss' : 'ws'}://${location.host}/terminal/pty?${q}`);
  const words = new TextDecoder();            // one for the whole stream: a letter can be split over two pieces
  ws.binaryType = 'arraybuffer';
  let was = false;
  ws.onopen = () => { was = true; ws.send(JSON.stringify({ type: 'init', auth_method: 'subscription' })); say(t, 'open'); size(t); t.term.focus(); };
  ws.onmessage = (e) => t.term.write(typeof e.data === 'string' ? e.data : words.decode(e.data, { stream: true }));
  ws.onclose = () => { if (!t.gone && t.ws === ws) say(t, 'closed', was ? 'This terminal has ended.' : `${NAMES[t.cli]} could not start here.`); };
}

function end(path) {
  const t = open.get(path);
  if (!t) return;
  open.delete(path);
  t.gone = true;
  if (t.ws) t.ws.close();
  fetch('/terminal/kill?session_id=' + t.id).catch(() => {});
  t.term.dispose();
}

/* What is on the screen now, for a coworker to look at. */
function lastLines(t) {
  const picked = t.term.getSelection().trim();
  if (picked) return picked.slice(0, 6000);
  const b = t.term.buffer.active, out = [];
  for (let i = Math.max(0, b.baseY + b.cursorY - 40); i <= b.baseY + b.cursorY; i++) { const l = b.getLine(i); if (l) out.push(l.translateToString(true)); }
  return out.join('\n').trim().slice(-6000);
}

export function Terminal({ p, os, onAsk }) {
  const at = useRef(null);
  const [, again] = useState(0);
  const [has, setHas] = useState({});
  const [error, setError] = useState('');
  const t = open.get(p.path);
  useEffect(() => {
    if (os.demo) return;
    fetch('/terminal/status').then(r => (r.ok ? r.json() : {})).then(setHas, () => {});
  }, [os.demo]);
  /* The same screen is put back each time you return to it. */
  useEffect(() => {
    if (!t || !at.current) return undefined;
    at.current.append(t.box);
    t.tell = () => again(n => n + 1);
    if (!t.shown) { t.shown = true; t.term.open(t.box); size(t); connect(t, p.path); } else { size(t); t.term.focus(); }
    const watch = new ResizeObserver(() => size(t));
    watch.observe(at.current);
    return () => { watch.disconnect(); t.tell = () => {}; t.box.remove(); };
  }, [t, p.path]);
  const start = async (cli) => {
    setError('');
    try {
      const { Terminal: Screen, FitAddon } = await screen();
      end(p.path);
      const term = new Screen({ fontFamily: 'ui-monospace, "JetBrains Mono", Menlo, Consolas, monospace', fontSize: 13, lineHeight: 1.35, cursorBlink: true, scrollback: 5000,
        screenReaderMode: false, theme: { background: '#15171a', foreground: '#e4e1da', cursor: '#ff8a5c', selectionBackground: 'rgba(255,138,92,.3)' } });
      const fit = new FitAddon();
      term.loadAddon(fit);
      const box = Object.assign(document.createElement('div'), { className: 'build-term-box' });
      const next = { term, fit, box, cli, id: 'cos-' + crypto.getRandomValues(new Uint32Array(4)).join('-'), state: 'opening', tell: () => {} };
      term.onData(d => { if (next.ws && next.ws.readyState === 1) next.ws.send(d); });
      /* Ctrl C copies while something is selected, and stops a program otherwise. */
      term.attachCustomKeyEventHandler(e => {
        if (e.type === 'keydown' && e.key.toLowerCase() === 'c' && (e.ctrlKey || e.metaKey) && term.hasSelection()) {
          navigator.clipboard.writeText(term.getSelection()).catch(() => {});
          term.clearSelection();
          return false;
        }
        return true;
      });
      open.set(p.path, next);
      again(n => n + 1);
    } catch (e) { setError(e.message); }
  };
  if (os.demo) return <Empty title="The terminal opens in your own office">This is a preview, so there is no computer behind it.</Empty>;
  if (!t) {
    if (has.pty_supported === false) return <Empty title="This office cannot open a terminal here">Use your computer’s own terminal, in the folder {p.path}.</Empty>;
    const ais = ['claude', 'codex', 'gemini', 'hermes'].filter(c => has[c]);
    return <Empty title={'A terminal in ' + p.name} action={<Row gap={2} wrap style={{ justifyContent: 'center' }}><Button kind="primary" onClick={() => start('shell')}>Open a terminal</Button>
      {ais.map(c => <Button key={c} onClick={() => start(c)}>{NAMES[c]}</Button>)}</Row>}>
      {error || 'Commands you type here run on your own computer, in the project’s own folder, right away. Nobody else types in it.'}</Empty>;
  }
  return (
    <Stack gap={2}>
      <Row gap={2} wrap><Grow><Hint>{t.state === 'opening' ? 'Opening…' : t.state === 'closed' ? t.why : `${NAMES[t.cli]} in your own folder. It stays open while you look elsewhere.`}</Hint></Grow>
        {onAsk ? <Button small onClick={() => onAsk('Look at what my terminal says, find out what is wrong and fix it:\n\n' + lastLines(t))}>Ask a coworker about this</Button> : null}
        {t.state === 'closed' ? <Button small kind="primary" onClick={() => start(t.cli)}>Open again</Button> : null}
        <Button small onClick={() => { end(p.path); again(n => n + 1); }}>End it</Button></Row>
      <div className="build-term" ref={at} />
    </Stack>
  );
}
