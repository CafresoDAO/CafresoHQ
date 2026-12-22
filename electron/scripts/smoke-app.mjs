#!/usr/bin/env node
/**
 * Opens the packaged app and checks that its first window really appears.
 *
 * smoke-office.mjs only proves the bundled Python office starts. This runs the
 * app itself, so a new Electron that cannot load main.js, the welcome page or
 * its preload fails the build instead of a member's first run.
 *
 * Run after electron-builder: node scripts/smoke-app.mjs
 */
import { execFileSync, spawn } from 'node:child_process';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';

const DIST = path.join(import.meta.dirname, '..', 'dist');
const DEBUG_PORT = 9333;
const WAIT_MS = 120000;

const inside = {
  darwin: ['CafresoHQ.app', 'Contents', 'MacOS', 'CafresoHQ'],
  win32: ['CafresoHQ.exe'],
  linux: ['cafresohq'],
}[process.platform];
const exe = fs.readdirSync(DIST).map(d => path.join(DIST, d, ...inside)).find(f => fs.existsSync(f));
if (!exe) throw new Error(`No packaged app in ${DIST}`);

const userData = fs.mkdtempSync(path.join(os.tmpdir(), 'cafresohq-smoke-'));
// The Mac's "move to Applications?" question would wait for a person.
fs.writeFileSync(path.join(userData, 'asked-to-move.json'), '{}');

const args = [`--user-data-dir=${userData}`, `--remote-debugging-port=${DEBUG_PORT}`];
if (process.platform === 'linux') args.push('--no-sandbox'); // as the AppImage does
const app = spawn(exe, args, {
  stdio: 'inherit',
  detached: process.platform !== 'win32',
  env: { ...process.env, CAFRESOHQ_NO_AUTO_UPDATE: '1' },
});

function stop() {
  try {
    if (process.platform === 'win32') execFileSync('taskkill', ['/F', '/T', '/PID', String(app.pid)], { stdio: 'ignore' });
    else process.kill(-app.pid, 'SIGKILL');
  } catch (_) { /* gone */ }
}

/** Ask the page itself: is the bridge its preload makes there? */
function evaluate(url, expression) {
  return new Promise((resolve, reject) => {
    const ws = new WebSocket(url);
    ws.onopen = () => ws.send(JSON.stringify({ id: 1, method: 'Runtime.evaluate', params: { expression, awaitPromise: true, returnByValue: true } }));
    ws.onmessage = m => { ws.close(); resolve(JSON.parse(m.data).result?.result?.value); };
    ws.onerror = () => reject(new Error('the page did not answer'));
  });
}

let seen = [];
const deadline = Date.now() + WAIT_MS;
let ok = false;
while (!ok && Date.now() < deadline && app.exitCode === null) {
  await new Promise(r => setTimeout(r, 1000));
  try {
    seen = await (await fetch(`http://127.0.0.1:${DEBUG_PORT}/json/list`)).json();
    const page = seen.find(p => p.url.endsWith('/welcome.html'));
    if (page) ok = await evaluate(page.webSocketDebuggerUrl, 'cafreso.state().then(s => typeof s.trayWord === "string")');
  } catch (_) { /* not up yet */ }
}
stop();
if (!ok) {
  console.error('The app did not open its welcome window.', seen.map(p => p.url.slice(0, 80)));
  for (const f of ['office.log', 'hermes-gateway.log']) {
    try { console.error(`--- ${f}\n${fs.readFileSync(path.join(userData, 'logs', f), 'utf8').slice(-3000)}`); } catch (_) { /* none */ }
  }
  process.exit(1);
}
console.log('The app opened its welcome window, and the page can talk to the app.');
process.exit(0);
