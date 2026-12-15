#!/usr/bin/env node
/**
 * Get everything the installer carries ready in electron/, before
 * electron-builder runs. One installer is built per system, on that system
 * (the CI workflow runs this on a Mac, a Windows and a Linux runner), because
 * the bundled Python and its packages are native code.
 *
 *   1. Build the office UI (npm ci + npm run build at the repo root).
 *   2. Copy what serve.py needs into electron/app-files/ (list: app-files.json).
 *   3. Copy the app icon into electron/build/icon.png.
 *   4. Download a self-contained Python (python-build-standalone) for this
 *      system into electron/python-runtime/, check it against the release's
 *      SHA256SUMS, and pip-install requirements-desktop.txt into it.
 *   5. Make the Python's command scripts (hermes) work from wherever the
 *      app is installed, and byte-compile the office's Python files.
 *
 * Flags: --skip-ui, --skip-python, --arch=x64|arm64 (default: this machine).
 * Downloads are cached in electron/.cache/.
 */
import { execFileSync } from 'node:child_process';
import crypto from 'node:crypto';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const ELECTRON = path.resolve(HERE, '..');
const ROOT = path.resolve(ELECTRON, '..');
const CACHE = path.join(ELECTRON, '.cache');
const STAGE = path.join(ELECTRON, 'app-files');
const RUNTIME = path.join(ELECTRON, 'python-runtime');

// python-build-standalone release and Python minor version. The exact patch
// version is read from the release's SHA256SUMS, so bumping is one line.
// hermes-agent 0.15.1 needs Python >= 3.11.
const PBS_RELEASE = '20261208';
const PY_MINOR = '3.12';
const PBS_BASE = `https://github.com/astral-sh/python-build-standalone/releases/download/${PBS_RELEASE}`;

const args = process.argv.slice(2);
const flag = name => args.includes(`--${name}`);
const opt = (name, dflt) => {
  const a = args.find(x => x.startsWith(`--${name}=`));
  return a ? a.slice(name.length + 3) : dflt;
};
const PLATFORM = process.platform;
const ARCH = opt('arch', process.arch);
const IS_WIN = PLATFORM === 'win32';

const TRIPLES = {
  'darwin-arm64': 'aarch64-apple-darwin',
  'darwin-x64': 'x86_64-apple-darwin',
  'win32-x64': 'x86_64-pc-windows-msvc',
  'linux-x64': 'x86_64-unknown-linux-gnu',
  'linux-arm64': 'aarch64-unknown-linux-gnu',
};

function log(msg) { console.log(`[prepare] ${msg}`); }
function fail(msg) { console.error(`[prepare] ERROR ${msg}`); process.exit(1); }

function run(cmd, argv, opts = {}) {
  log(`$ ${cmd} ${argv.join(' ')}`);
  execFileSync(cmd, argv, { stdio: 'inherit', shell: IS_WIN && /^npm/.test(cmd), ...opts });
}

// ── 1. UI ────────────────────────────────────────────────────────────────────
function buildUi() {
  if (!fs.existsSync(path.join(ROOT, 'node_modules'))) run('npm', ['ci'], { cwd: ROOT });
  run('npm', ['run', 'build'], { cwd: ROOT });
}

// ── 2. Stage serve.py and friends ────────────────────────────────────────────
function stageAppFiles() {
  const list = JSON.parse(fs.readFileSync(path.join(ELECTRON, 'app-files.json'), 'utf8'));
  if (!fs.existsSync(path.join(ROOT, 'dist-ui', 'manifest.json'))) {
    fail('dist-ui/manifest.json is missing: the office UI is not built. Run without --skip-ui.');
  }
  fs.rmSync(STAGE, { recursive: true, force: true });
  const skip = src => /(^|[\\/])(__pycache__|\.DS_Store)([\\/]|$)/.test(src) || src.endsWith('.pyc');
  for (const rel of list.files) {
    const src = path.join(ROOT, rel);
    if (!fs.existsSync(src)) fail(`${rel} is listed in app-files.json but does not exist`);
    fs.mkdirSync(path.dirname(path.join(STAGE, rel)), { recursive: true });
    fs.copyFileSync(src, path.join(STAGE, rel));
  }
  for (const rel of list.dirs) {
    const src = path.join(ROOT, rel);
    if (!fs.existsSync(src)) fail(`${rel}/ is listed in app-files.json but does not exist`);
    fs.cpSync(src, path.join(STAGE, rel), { recursive: true, filter: s => !skip(s) });
  }
  log(`staged ${list.files.length} files and ${list.dirs.length} folders in app-files/`);
}

// ── 3. Icon ──────────────────────────────────────────────────────────────────
function stageIcon() {
  const out = path.join(ELECTRON, 'build', 'icon.png');
  fs.mkdirSync(path.dirname(out), { recursive: true });
  fs.copyFileSync(path.join(ROOT, 'assets', 'icon-512.png'), out);
}

// ── 4. Python ────────────────────────────────────────────────────────────────
async function download(url, dest) {
  if (fs.existsSync(dest)) return;
  log(`downloading ${url}`);
  const res = await fetch(url, { redirect: 'follow' });
  if (!res.ok) fail(`download failed (${res.status}) ${url}`);
  const tmp = `${dest}.part`;
  fs.writeFileSync(tmp, Buffer.from(await res.arrayBuffer()));
  fs.renameSync(tmp, dest);
}

function sha256(file) {
  return crypto.createHash('sha256').update(fs.readFileSync(file)).digest('hex');
}

function pythonExe() {
  return IS_WIN ? path.join(RUNTIME, 'python.exe') : path.join(RUNTIME, 'bin', 'python3');
}

async function fetchPython() {
  const triple = TRIPLES[`${PLATFORM}-${ARCH}`];
  if (!triple) fail(`no bundled Python for ${PLATFORM}-${ARCH}`);
  fs.mkdirSync(CACHE, { recursive: true });

  const sumsFile = path.join(CACHE, `SHA256SUMS-${PBS_RELEASE}`);
  await download(`${PBS_BASE}/SHA256SUMS`, sumsFile);
  const sums = fs.readFileSync(sumsFile, 'utf8').split('\n')
    .map(l => l.trim().split(/\s+/)).filter(p => p.length === 2);
  // Prefer the stripped build (no debug symbols, far smaller); fall back to
  // the plain one on a release that does not publish it.
  const pick = flavor => sums.find(([, name]) =>
    name.startsWith(`cpython-${PY_MINOR}.`) &&
    name.endsWith(`+${PBS_RELEASE}-${triple}-${flavor}.tar.gz`));
  const hit = pick('install_only_stripped') || pick('install_only');
  if (!hit) fail(`release ${PBS_RELEASE} has no Python ${PY_MINOR} build for ${triple}`);
  const [want, name] = hit;

  const marker = path.join(RUNTIME, '.cafresohq-python');
  const reqs = fs.readFileSync(path.join(ELECTRON, 'requirements-desktop.txt'), 'utf8');
  const stamp = `${name}\n${crypto.createHash('sha256').update(reqs).digest('hex')}\n`;
  if (fs.existsSync(marker) && fs.readFileSync(marker, 'utf8') === stamp) {
    log(`python-runtime/ is already ${name}, packages unchanged`);
    return;
  }

  const archive = path.join(CACHE, name);
  await download(`${PBS_BASE}/${encodeURIComponent(name)}`, archive);
  const got = sha256(archive);
  if (got !== want) {
    fs.rmSync(archive, { force: true });
    fail(`checksum mismatch for ${name}: expected ${want}, got ${got}`);
  }
  log(`checksum ok ${name}`);

  // The archive's top folder is python/. Unpack beside, then rename.
  const unpack = path.join(CACHE, 'unpack');
  fs.rmSync(unpack, { recursive: true, force: true });
  fs.mkdirSync(unpack, { recursive: true });
  run('tar', ['-xzf', archive, '-C', unpack]);
  fs.rmSync(RUNTIME, { recursive: true, force: true });
  fs.renameSync(path.join(unpack, 'python'), RUNTIME);

  // pip installs into the bundled Python itself (not a venv), so the app
  // carries one folder and nothing points back at this build machine.
  run(pythonExe(), ['-m', 'pip', 'install', '--no-cache-dir', '--disable-pip-version-check',
    '--no-warn-script-location', '-r', path.join(ELECTRON, 'requirements-desktop.txt')],
  { env: { ...process.env, PIP_REQUIRE_VIRTUALENV: '0' } });

  if (!IS_WIN) relocateScripts();
  pruneRuntime();
  fs.writeFileSync(marker, stamp);
}

/** pip writes console scripts (bin/hermes, bin/pip…) with this build
 * machine's absolute Python path in the first line, which is wrong the moment
 * the app is installed anywhere else. Rewrite each one to find the python3
 * that sits next to it, wherever that is. The two-language first lines are
 * the same trick pip and uv use for relocatable scripts. */
function relocateScripts() {
  const bin = path.join(RUNTIME, 'bin');
  const header = '#!/bin/sh\n' +
    "'''exec' \"$(dirname -- \"$0\")/python3\" \"$0\" \"$@\"\n" +
    "' '''\n";
  let n = 0;
  for (const f of fs.readdirSync(bin)) {
    const p = path.join(bin, f);
    if (!fs.lstatSync(p).isFile()) continue;
    const buf = fs.readFileSync(p);
    const nl = buf.indexOf(10);
    if (nl < 0) continue;
    const first = buf.subarray(0, nl).toString('utf8');
    if (!first.startsWith('#!') || !/python/.test(first)) continue;
    if (!first.includes('python-runtime')) continue; // only the ones pip pointed here
    fs.writeFileSync(p, header + buf.subarray(nl + 1).toString('utf8'));
    fs.chmodSync(p, 0o755);
    n += 1;
  }
  log(`made ${n} command scripts relocatable`);
}

/** Drop what an installed office never runs: the test suite, idle and
 * tkinter (no Tk UI), and the build-only headers. */
function pruneRuntime() {
  const lib = IS_WIN ? path.join(RUNTIME, 'Lib') : path.join(RUNTIME, 'lib', `python${PY_MINOR}`);
  for (const d of ['test', 'idlelib', 'tkinter', 'turtledemo', 'ensurepip']) {
    fs.rmSync(path.join(lib, d), { recursive: true, force: true });
  }
  fs.rmSync(path.join(RUNTIME, 'include'), { recursive: true, force: true });
}

// ── 5. Byte-compile the office ───────────────────────────────────────────────
function compileOffice() {
  // The installed app folder is read-only on a Mac (signed bundle) and in an
  // AppImage, so Python could never write these at run time; do it now, with
  // the same Python that will run them.
  if (!fs.existsSync(pythonExe())) return;
  run(pythonExe(), ['-m', 'compileall', '-q', STAGE]);
}

async function main() {
  if (!flag('skip-ui')) buildUi();
  stageAppFiles();
  stageIcon();
  if (!flag('skip-python')) await fetchPython();
  compileOffice();
  log('ready for electron-builder');
}

main().catch(e => fail(e.stack || String(e)));
