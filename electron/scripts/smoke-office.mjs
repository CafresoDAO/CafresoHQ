#!/usr/bin/env node
/**
 * Before packaging: start the staged office (electron/app-files/serve.py) with
 * the Python the installer will carry, on a free port with a throwaway state
 * folder, and check that it answers /health and serves the office page. On
 * Mac and Linux also check that the bundled `hermes` command runs from its
 * new home. Exits non-zero, with the office's own output, when anything fails.
 *
 *   node scripts/smoke-office.mjs            # uses electron/python-runtime
 *   node scripts/smoke-office.mjs --system   # uses python3 on PATH instead
 */
import { spawn, execFileSync } from 'node:child_process';
import fs from 'node:fs';
import http from 'node:http';
import os from 'node:os';
import path from 'node:path';
import { createRequire } from 'node:module';
import { fileURLToPath } from 'node:url';

const require = createRequire(import.meta.url);
const launcher = require('../launcher.js');

const ELECTRON = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const STAGE = path.join(ELECTRON, 'app-files');
const IS_WIN = process.platform === 'win32';

function bundled() {
  // In the installer, resources/python is python-runtime/ renamed.
  const root = path.join(ELECTRON, 'python-runtime');
  const exe = IS_WIN ? path.join(root, 'python.exe') : path.join(root, 'bin', 'python3');
  return fs.existsSync(exe) ? { exe, binDir: IS_WIN ? path.join(root, 'Scripts') : path.join(root, 'bin'), root } : null;
}

const python = process.argv.includes('--system') ? launcher.systemPython() : bundled();
if (!python) { console.error('[smoke] no Python to test with (run scripts/prepare.mjs first)'); process.exit(1); }

function get(url) {
  return new Promise(resolve => {
    http.get(url, res => {
      let body = '';
      res.on('data', c => { body += c; });
      res.on('end', () => resolve({ status: res.statusCode, body }));
    }).on('error', () => resolve(null));
  });
}

const failures = [];
const check = (name, ok, detail = '') => {
  console.log(`${ok ? '    ok  ' : '    FAIL'}  ${name}${!ok && detail ? ` — ${detail}` : ''}`);
  if (!ok) failures.push(name);
};

const pick = await launcher.findOfficePort({ ports: [18787, 18788, 18789, 18790], office: async () => false });
if (!pick) { console.error('[smoke] no free port'); process.exit(1); }
const state = fs.mkdtempSync(path.join(os.tmpdir(), 'cafresohq-smoke-'));
const env = {
  ...process.env,
  PATH: launcher.buildPath({ first: [python.binDir].filter(Boolean) }),
  PORT: String(pick.port),
  CAFRESOHQ_HQ_STATE_DIR: state,
  HERMES_HOME: path.join(state, 'hermes'),
  PYTHONDONTWRITEBYTECODE: '1',
  PYTHONIOENCODING: 'utf-8',
};

let output = '';
const proc = spawn(python.exe, [path.join(STAGE, 'serve.py')], { cwd: STAGE, env, windowsHide: true });
proc.stdout.on('data', d => { output += d; });
proc.stderr.on('data', d => { output += d; });
let exited = null;
proc.on('exit', code => { exited = code; });

const deadline = Date.now() + 60000;
let up = false;
while (Date.now() < deadline && exited === null) {
  if (await launcher.isOffice(pick.port)) { up = true; break; }
  await new Promise(r => setTimeout(r, 400));
}
check(`the office answers /health on port ${pick.port}`, up, exited !== null ? `serve.py exited (${exited})` : 'no answer in 60s');

if (up) {
  const page = await get(`http://127.0.0.1:${pick.port}/hq.html`);
  check('the office page is served, built UI included',
    !!page && page.status === 200 && page.body.includes('dist-ui/'),
    page ? `status ${page.status}` : 'no answer');
  const viewer = await get(`http://127.0.0.1:${pick.port}/graph-viewer.html`);
  check('the graph viewer is there too', !!viewer && viewer.status === 200, viewer ? `status ${viewer.status}` : 'no answer');
}

if (!IS_WIN && !process.argv.includes('--system')) {
  const bin = launcher.resolveOnPath('hermes', env.PATH);
  let ran = '';
  try { ran = execFileSync(bin, ['--version'], { env, encoding: 'utf8', timeout: 60000 }); } catch (e) { ran = `${e.stdout || ''}${e.stderr || ''}${e.message}`; }
  check('the bundled hermes command runs', !!bin && bin.startsWith(python.binDir) && /hermes/i.test(ran), ran.slice(0, 300));
}

// The office holds its state files open until it is gone, and Windows will not
// delete an open file.
if (exited === null && proc.exitCode === null && proc.signalCode === null) {
  const gone = new Promise(r => proc.once('exit', r));
  proc.kill();
  await gone;
}
fs.rmSync(state, { recursive: true, force: true });
if (failures.length) {
  console.log('\n[smoke] office output:\n' + output.slice(-4000));
  console.log(`\n${failures.length} FAILED`);
  process.exit(1);
}
console.log('\nall smoke checks passed');
