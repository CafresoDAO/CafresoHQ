/**
 * CafresoHQ desktop — the parts of starting an office that do not need
 * Electron: which Python, which port, which PATH, and the Hermes brain.
 * Kept apart from main.js so they can be run and checked with plain node
 * (scripts/test_the_desktop_launcher_finds_a_port_and_keeps_the_brain_honest.mjs).
 */
'use strict';

const { spawn, execFile, execFileSync } = require('child_process');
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

function getJson(url, timeoutMs = 1500, headers = {}) {
  return new Promise(resolve => {
    const req = http.get(url, { timeout: timeoutMs, headers }, res => {
      let body = '';
      res.setEncoding('utf8');
      res.on('data', c => { body += c; if (body.length > 4 << 20) req.destroy(); });
      res.on('end', () => {
        try { resolve({ status: res.statusCode, json: JSON.parse(body) }); }
        catch (_) { resolve({ status: res.statusCode, json: null }); }
      });
    });
    req.on('timeout', () => req.destroy());
    req.on('error', () => resolve(null));
  });
}

/** The office's newest jobs. Throws when it does not answer. */
async function recentJobs(port) {
  const key = process.env.CAFRESOHQ_API_KEY;
  const r = await getJson(`http://127.0.0.1:${port}/runs?limit=40`, 5000, key ? { 'X-API-Key': key } : {});
  if (!(r && r.status === 200 && r.json && Array.isArray(r.json.runs))) throw new Error('no answer');
  return r.json.runs;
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
 * LaunchAgent hit, docs/LOCAL_HQ.md). Ask the login shell, briefly, and
 * without holding the app up: a shell with nvm in it takes a second or more,
 * and the splash could not even be drawn while this waited. */
function loginShellPath() {
  if (IS_WIN) return Promise.resolve('');
  const shell = process.env.SHELL || (process.platform === 'darwin' ? '/bin/zsh' : '/bin/bash');
  return new Promise(resolve => {
    const child = execFile(shell, ['-ilc', 'printf "__CAFRESO_PATH__%s" "$PATH"'],
      { encoding: 'utf8', timeout: 4000, killSignal: 'SIGKILL' }, (err, out) => {
        const i = err ? -1 : out.lastIndexOf('__CAFRESO_PATH__');
        resolve(i >= 0 ? out.slice(i + '__CAFRESO_PATH__'.length).trim() : '');
      });
    child.stdin.on('error', () => {});
    child.stdin.end(); // a shell start-up file that asks something gets no answer, not a wait
  });
}

function buildPath({ first = [], inherited = process.env.PATH || '', shellPath = '' } = {}) {
  const home = os.homedir();
  const usual = IS_WIN ? [path.join(home, '.local', 'bin')] : [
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

/** The office's Hermes keeps its own folder. It used to work inside ~/.hermes,
 * where a member who also runs Hermes keeps theirs: usually a different
 * version, so two programs shared one database, one settings file and one set
 * of keys, and whichever was newer rewrote them under the other. */
function hermesHome(userData) {
  return process.env.HERMES_HOME || path.join(userData, 'hermes');
}

const OFFICE_KEYS = ['OPENROUTER_API_KEY', 'GOOGLE_API_KEY', 'GROQ_API_KEY', 'CAFRESOHQ_OPENAI_KEY',
  'CAFRESOHQ_ANTHROPIC_KEY', 'CAFRESOHQ_CUSTOM_URL', 'CAFRESOHQ_CUSTOM_KEY'];

/** An office from before that change saved its connections in ~/.hermes. Bring
 * those over once, so an update does not disconnect it: the keys this app
 * saves, and which model it was on. Everything else there may belong to the
 * member's own Hermes, and ~/.hermes itself is only read. A new office brings
 * nothing: it was never told it may use those keys. */
function adoptOldHermes({ home, before, old = path.join(os.homedir(), '.hermes') }) {
  if (fs.existsSync(home)) return false;
  fs.mkdirSync(home, { recursive: true, mode: 0o700 });
  if (!before || path.resolve(home) === path.resolve(old)) return false;
  const read = name => { try { return fs.readFileSync(path.join(old, name), 'utf8'); } catch (_) { return ''; } };
  const keys = read('.env').split(/\r?\n/).filter(l => OFFICE_KEYS.some(k => l.startsWith(k + '=')));
  if (keys.length) fs.writeFileSync(path.join(home, '.env'), keys.join('\n') + '\n', { mode: 0o600 });
  const model = /^model:[ \t]*\r?\n(?:[ \t]+.*(?:\r?\n|$))+/m.exec(read('config.yaml'));
  // docker/hermes-bootstrap.py builds the new settings file around this.
  if (model) fs.writeFileSync(path.join(home, 'model.yaml'), model[0].trimEnd() + '\n', { mode: 0o600 });
  return keys.length > 0 || !!model;
}

/** Does the gateway on this port open to our key? */
function answersKey(port, key) {
  return new Promise(resolve => {
    const req = http.get({ host: '127.0.0.1', port, path: '/v1/models', timeout: 3000,
      headers: { Authorization: `Bearer ${key}` } }, res => { res.resume(); resolve(res.statusCode === 200); });
    req.on('timeout', () => req.destroy());
    req.on('error', () => resolve(false));
  });
}

/** Hermes's usual port, unless the member's own Hermes is on it: that one
 * has another key, so the office would be turned away. Then the next free. */
async function findHermesPort(key, { from = HERMES_PORT, taken = canConnect, ours = answersKey } = {}) {
  if (process.env.HERMES_API_PORT || process.env.HERMES_HOME) return from;
  for (let port = from; port < from + 10; port++) {
    if (!(await taken(port)) || await ours(port, key)) return port;
  }
  return from;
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
function hermesServerKey(home) {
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
    await this.bootstrap();
    return this.launch();
  }

  bootstrap() {
    if (!this.bootstrapPy || !fs.existsSync(this.bootstrapPy)) return undefined;
    return new Promise(resolve => {
      execFile(this.pythonExe, [this.bootstrapPy], { env: this.env, timeout: 20000, windowsHide: true }, err => {
        if (err) this.log(`[launcher] hermes bootstrap failed (continuing): ${err.message}\n`);
        resolve();
      }).stdin.end();
    });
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

// ─── Updates ──────────────────────────────────────────────────────────────────
/** Reads `codesign -dv` output: an ad-hoc signature has no team. */
function signedByATeam(codesignOutput) {
  const m = /^TeamIdentifier=(.+)$/m.exec(codesignOutput);
  return !!m && m[1].trim() !== 'not set';
}

/** The disk image for this kind of Mac among a release's files. */
function diskImageFor(files, arch) {
  return files.find(f => String(f.url).endsWith(`-${arch}.dmg`) && f.info && f.info.sha512) || null;
}

function sha512(file) {
  return new Promise((resolve, reject) => {
    const hash = crypto.createHash('sha512');
    fs.createReadStream(file).on('error', reject).on('data', d => hash.update(d))
      .on('end', () => resolve(hash.digest('base64')));
  });
}

/** An update gives a Linux AppImage a new file name. Point a menu entry made
 * for the old one at the new one; leave entries that already match alone. */
function repointDesktopEntry(text, appImage) {
  const exec = /^Exec=(.*)$/m.exec(linuxDesktopEntry({ appImage, icon: '', hidden: / --hidden( |$)/m.test(text) }))[0];
  return text.replace(/^Exec=.*$/m, () => exec);
}

module.exports = {
  recentJobs,
  signedByATeam,
  diskImageFor,
  sha512,
  repointDesktopEntry,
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
  adoptOldHermes,
  findHermesPort,
  hermesServerKey,
  resolveOnPath,
  canConnect,
  HermesBrain,
  linuxDesktopEntry,
};
