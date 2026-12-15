/**
 * CafresoHQ desktop — the parts of starting an office that do not need
 * Electron: which Python, which port, which PATH, and the Hermes brain.
 * Kept apart from main.js so they can be run and checked with plain node
 * (scripts/test_the_desktop_launcher_finds_a_port_and_keeps_the_brain_honest.mjs).
 */
'use strict';

const { spawn, execFileSync } = require('child_process');
const { EventEmitter } = require('events');
const crypto = require('crypto');
const fs = require('fs');
const http = require('http');
const net = require('net');
const os = require('os');
const path = require('path');

const IS_WIN = process.platform === 'win32';

// ─── Ports ────────────────────────────────────────────────────────────────────
// ai.cafreso.com's "Local machine" probe knocks on 8787 and 8788 by itself;
// any other port has to be typed once in its custom-port field. So try those
// two first, then keep going rather than failing on a clash.
const OFFICE_PORTS = [8787, 8788, 8789, 8790, 8791, 8792, 8793, 8794, 8795, 8796];

function isPortFree(port, host = '127.0.0.1') {
  return new Promise(resolve => {
    const s = net.createServer();
    s.once('error', () => resolve(false));
    s.once('listening', () => s.close(() => resolve(true)));
    s.listen(port, host);
  });
}

function getJson(url, timeoutMs = 1500) {
  return new Promise(resolve => {
    const req = http.get(url, { timeout: timeoutMs }, res => {
      let body = '';
      res.setEncoding('utf8');
      res.on('data', c => { body += c; if (body.length > 65536) req.destroy(); });
      res.on('end', () => {
        try { resolve({ status: res.statusCode, json: JSON.parse(body) }); }
        catch (_) { resolve({ status: res.statusCode, json: null }); }
      });
    });
    req.on('timeout', () => req.destroy());
    req.on('error', () => resolve(null));
  });
}

/** True when a CafresoHQ office (serve.py) answers on this port. Asks
 * 127.0.0.1, not localhost: a Docker port forward on the IPv6 side answers
 * nothing for a port it holds (docs/LOCAL_HQ.md). */
async function isOffice(port) {
  const r = await getJson(`http://127.0.0.1:${port}/health`);
  return !!(r && r.status === 200 && r.json && r.json.status === 'ok' && 'apiVersion' in r.json);
}

/** Pick the office's port. An office already running (the start script, the
 * Mac login agent, a second copy of this app) is reused rather than doubled;
 * a port some other program holds is stepped over. */
async function findOfficePort({ ports = OFFICE_PORTS, free = isPortFree, office = isOffice } = {}) {
  for (const port of ports) {
    if (await free(port)) return { port, existing: false };
    if (await office(port)) return { port, existing: true };
  }
  return null;
}

// ─── PATH ─────────────────────────────────────────────────────────────────────
/** A Mac app opened from Finder, and a Linux app opened from a menu, get a
 * bare system PATH, not the one the member's terminal has. The office looks
 * for claude, codex, gemini, ollama and node on PATH, so without this every
 * brain the member already has reads "not installed" (the same trap the
 * LaunchAgent hit, docs/LOCAL_HQ.md). Ask the login shell, briefly. */
function loginShellPath() {
  if (IS_WIN) return '';
  const shell = process.env.SHELL || (process.platform === 'darwin' ? '/bin/zsh' : '/bin/bash');
  try {
    const out = execFileSync(shell, ['-ilc', 'printf "__CAFRESO_PATH__%s" "$PATH"'],
      { encoding: 'utf8', timeout: 4000, stdio: ['ignore', 'pipe', 'ignore'] });
    const i = out.lastIndexOf('__CAFRESO_PATH__');
    return i >= 0 ? out.slice(i + '__CAFRESO_PATH__'.length).trim() : '';
  } catch (_) {
    return '';
  }
}

function buildPath({ first = [], inherited = process.env.PATH || '', shellPath = '' } = {}) {
  const home = os.homedir();
  const usual = IS_WIN ? [] : [
    path.join(home, '.local', 'bin'),
    '/opt/homebrew/bin',
    '/usr/local/bin',
    '/usr/bin',
    '/bin',
  ];
  const seen = new Set();
  const out = [];
  for (const part of [...first, ...shellPath.split(path.delimiter), ...inherited.split(path.delimiter), ...usual]) {
    if (!part || seen.has(part)) continue;
    seen.add(part);
    out.push(part);
  }
  return out.join(path.delimiter);
}

// ─── Python ───────────────────────────────────────────────────────────────────
/** The Python the installer carries, or null when running from a checkout. */
function bundledPython(resourcesPath) {
  if (!resourcesPath) return null;
  const root = path.join(resourcesPath, 'python');
  const exe = IS_WIN ? path.join(root, 'python.exe') : path.join(root, 'bin', 'python3');
  if (!fs.existsSync(exe)) return null;
  return { exe, binDir: IS_WIN ? path.join(root, 'Scripts') : path.join(root, 'bin'), root };
}

/** A Python 3.9+ already on this machine (running from a checkout). */
function systemPython() {
  for (const cmd of (IS_WIN ? ['py', 'python', 'python3'] : ['python3', 'python'])) {
    let out = '';
    try { out = execFileSync(cmd, ['--version'], { encoding: 'utf8', timeout: 4000, stdio: ['ignore', 'pipe', 'pipe'] }); }
    catch (e) { out = `${e.stdout || ''}${e.stderr || ''}`; }
    const m = /Python (\d+)\.(\d+)/.exec(out);
    if (m && (+m[1] > 3 || (+m[1] === 3 && +m[2] >= 9))) return { exe: cmd, binDir: '', root: '' };
  }
  return null;
}

// ─── Hermes ───────────────────────────────────────────────────────────────────
const HERMES_PORT = Number(process.env.HERMES_API_PORT || 8642);

function hermesHome() {
  return process.env.HERMES_HOME || path.join(os.homedir(), '.hermes');
}

function canConnect(port, host = '127.0.0.1', timeoutMs = 800) {
  return new Promise(resolve => {
    const s = net.createConnection({ port, host });
    const done = ok => { s.destroy(); resolve(ok); };
    s.setTimeout(timeoutMs, () => done(false));
    s.once('connect', () => done(true));
    s.once('error', () => done(false));
  });
}

/** The gateway's bearer key, shared with serve.py's /hermes proxy. Read from
 * HERMES_HOME/.env when Hermes has one; otherwise make a fresh random one on
 * this machine for the bootstrap to write there. It only ever guards a
 * loopback port; it is not a provider key and never leaves the machine. */
function hermesServerKey(home = hermesHome()) {
  try {
    const m = /^API_SERVER_KEY\s*=\s*([^\r\n]+)/m.exec(fs.readFileSync(path.join(home, '.env'), 'utf8'));
    if (m && m[1].trim()) return m[1].trim();
  } catch (_) { /* no .env yet */ }
  return crypto.randomBytes(24).toString('hex');
}

function resolveOnPath(cmd, pathValue) {
  for (const dir of (pathValue || '').split(path.delimiter)) {
    if (!dir) continue;
    const p = path.join(dir, cmd);
    try { if (fs.statSync(p).isFile()) return p; } catch (_) { /* keep looking */ }
  }
  return '';
}

/**
 * Starts and watches the Hermes gateway, the office's default brain.
 *
 * state: 'starting' | 'running' | 'down' | 'unsupported' | 'missing'
 *
 * Fallback: the office never waits on Hermes. serve.py starts at the same
 * time, and when Hermes is missing, unsupported (Windows) or will not stay
 * up, the office runs on the other brains it finds (Claude Code, Codex,
 * Gemini, Ollama, LM Studio) and the tray says so in a sentence. A gateway
 * that dies is restarted, three times at most, and a gateway serve.py
 * replaced itself (`hermes gateway restart` from Settings) is recognised as
 * alive rather than counted as a crash.
 */
class HermesBrain extends EventEmitter {
  constructor({ env, pythonExe, bootstrapPy, logFile, port = HERMES_PORT,
    connect = canConnect, spawnFn = spawn, platform = process.platform,
    upWithinMs = 30000, backoffMs = [2000, 5000, 15000] } = {}) {
    super();
    this.env = env;
    this.pythonExe = pythonExe;
    this.bootstrapPy = bootstrapPy;
    this.logFile = logFile;
    this.port = port;
    this.connect = connect;
    this.spawnFn = spawnFn;
    this.platform = platform;
    this.upWithinMs = upWithinMs;
    this.backoffMs = backoffMs;
    this.child = null;
    this.restarts = 0;
    this.stopped = false;
    this.state = 'starting';
    this.detail = '';
  }

  set(state, detail = '') {
    if (state === this.state && detail === this.detail) return;
    this.state = state;
    this.detail = detail;
    this.emit('state', state, detail);
  }

  /** One plain sentence for the tray and the splash. */
  sentence() {
    switch (this.state) {
      case 'running': return 'Brain: Hermes is running.';
      case 'starting': return 'Brain: starting Hermes…';
      case 'unsupported': return 'Brain: Hermes runs on Mac and Linux. Here the office uses Claude Code, Codex, Gemini or a local model. Pick one in Settings.';
      case 'missing': return 'Brain: Hermes is not installed. The office uses the other brains it finds. Pick one in Settings.';
      default: return 'Brain: Hermes stopped. The office keeps working with the other brains it finds. Pick one in Settings, or choose Restart Hermes.';
    }
  }

  async waitUp(ms) {
    const deadline = Date.now() + ms;
    while (Date.now() < deadline) {
      if (this.stopped) return false;
      if (await this.connect(this.port)) return true;
      await new Promise(r => setTimeout(r, 500));
    }
    return false;
  }

  async start() {
    this.stopped = false;
    if (this.platform === 'win32') return this.set('unsupported');
    if (await this.connect(this.port)) {
      // Someone else's gateway (the start script, a terminal): use it, do
      // not manage it.
      return this.set('running', 'already running');
    }
    const bin = resolveOnPath('hermes', this.env.PATH);
    if (!bin) return this.set('missing');
    this.bin = bin;
    this.set('starting');
    this.bootstrap();
    return this.launch();
  }

  bootstrap() {
    if (!this.bootstrapPy || !fs.existsSync(this.bootstrapPy)) return;
    try {
      execFileSync(this.pythonExe, [this.bootstrapPy],
        { env: this.env, timeout: 20000, stdio: ['ignore', 'pipe', 'pipe'] });
    } catch (e) {
      this.log(`[launcher] hermes bootstrap failed (continuing): ${e.message}\n`);
    }
  }

  log(text) {
    if (!this.logFile) return;
    try { fs.appendFileSync(this.logFile, text); } catch (_) { /* best effort */ }
  }

  async launch() {
    if (this.stopped) return;
    let out = 'ignore';
    try { out = fs.openSync(this.logFile, 'a'); } catch (_) { /* no log */ }
    const child = this.spawnFn(this.bin, ['gateway', 'run'],
      { env: this.env, stdio: ['ignore', out, out], windowsHide: true });
    if (typeof out === 'number') { try { fs.closeSync(out); } catch (_) { /* fine */ } }
    this.child = child;
    child.on('exit', code => {
      if (this.child === child) this.child = null;
      this.onExit(code);
    });
    child.on('error', err => this.log(`[launcher] could not start hermes: ${err.message}\n`));
    if (await this.waitUp(this.upWithinMs)) this.set('running');
    else if (this.child === child) this.set('down', 'did not answer in time');
  }

  async onExit(code) {
    if (this.stopped) return;
    this.log(`[launcher] hermes gateway exited (${code})\n`);
    // `hermes gateway restart` replaces the process; the new one is not our
    // child. If the port answers again shortly, the brain is fine.
    if (await this.waitUp(20000)) return this.set('running', 'restarted');
    if (this.restarts >= this.backoffMs.length) return this.set('down', `exited (${code})`);
    const wait = this.backoffMs[this.restarts];
    this.restarts += 1;
    this.set('starting', `restart ${this.restarts}`);
    await new Promise(r => setTimeout(r, wait));
    return this.launch();
  }

  /** From the tray: try again from scratch. */
  async restart() {
    this.stop();
    this.restarts = 0;
    return this.start();
  }

  stop() {
    this.stopped = true;
    if (this.child) {
      try { this.child.kill(); } catch (_) { /* gone */ }
      this.child = null;
    }
  }
}


// ─── Brains, for the welcome window ───────────────────────────────────────────
// Plain names, in the order a new member is most likely to have them. The
// readiness rule is the office's own (modals/hire.jsx candidateReady), so the
// welcome window and the front desk never disagree about what is ready.
const BRAINS = [
  { id: 'hermes', name: 'Hermes', what: 'Cafreso’s default brain' },
  { id: 'claude-code', name: 'Claude Code', what: 'uses your Claude subscription' },
  { id: 'codex', name: 'Codex', what: 'uses your ChatGPT subscription' },
  { id: 'gemini', name: 'Gemini CLI', what: 'uses your Google account' },
  { id: 'ollama', name: 'Ollama', what: 'free, runs on this computer' },
  { id: 'lmstudio', name: 'LM Studio', what: 'free, runs on this computer' },
  { id: 'openrouter', name: 'OpenRouter', what: 'your OpenRouter key', cloud: true },
  { id: 'groq', name: 'Groq', what: 'your Groq key', cloud: true },
  { id: 'gemini-api', name: 'Google AI', what: 'your Google AI key', cloud: true },
];

function driverReady(d) {
  const det = (d && d.detect) || {};
  if (d.id === 'lmstudio' || d.id === 'ollama') return det.version === 'reachable';
  if (d.id === 'hermes') return !!det.installed && det.version === 'gateway up';
  const b = BRAINS.find(x => x.id === d.id);
  if (b && b.cloud) return !!det.authenticated;
  return !!det.installed && !det.probeError;
}

/** /agent/drivers?probe=1 → the welcome window's list. Cloud keys are only
 * listed when one is already set: a new member is never asked for a key here.
 * `ready: null` means the office could not be asked. */
function brainsFromDrivers(json) {
  const drivers = (json && Array.isArray(json.drivers)) ? json.drivers : null;
  return BRAINS.map(b => {
    const d = drivers && drivers.find(x => x.id === b.id);
    const ready = drivers ? !!(d && driverReady(d)) : null;
    return { id: b.id, name: b.name, what: b.what, ready, cloud: !!b.cloud };
  }).filter(b => !b.cloud || b.ready);
}

async function officeBrains(port) {
  const r = await getJson(`http://127.0.0.1:${port}/agent/drivers?probe=1`, 15000);
  return brainsFromDrivers(r && r.status === 200 ? r.json : null);
}

// ─── Linux menu entry and sign-in start ───────────────────────────────────────
/** A freedesktop .desktop file for an AppImage. `hidden` adds --hidden, for
 * the autostart copy, so signing in starts the office in the tray only. */
function linuxDesktopEntry({ appImage, icon, hidden = false }) {
  const q = s => `"${String(s).replace(/(["`$\\])/g, '\\$1')}"`;
  return [
    '[Desktop Entry]',
    'Type=Application',
    'Name=CafresoHQ',
    'Comment=Your own CafresoHQ office',
    `Exec=${q(appImage)}${hidden ? ' --hidden' : ''} %U`,
    `Icon=${icon}`,
    'Terminal=false',
    'Categories=Office;',
    'StartupWMClass=CafresoHQ',
    ...(hidden ? ['X-GNOME-Autostart-enabled=true'] : []),
    '',
  ].join('\n');
}

module.exports = {
  OFFICE_PORTS,
  HERMES_PORT,
  isPortFree,
  isOffice,
  findOfficePort,
  loginShellPath,
  buildPath,
  bundledPython,
  systemPython,
  hermesHome,
  hermesServerKey,
  resolveOnPath,
  canConnect,
  HermesBrain,
  BRAINS,
  driverReady,
  brainsFromDrivers,
  officeBrains,
  linuxDesktopEntry,
};
