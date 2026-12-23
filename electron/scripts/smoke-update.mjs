#!/usr/bin/env node
/**
 * Updates a real installed app to the build in dist/ and checks that it
 * arrives. A broken updater cannot be repaired by an update, so this runs on
 * every pull request that touches the desktop app.
 *
 *   node scripts/smoke-update.mjs --from=published   the version members have now
 *   node scripts/smoke-update.mjs --from=build       this build, so the next update works too
 *   --later   choose Later and quit, instead of Restart now
 *
 * The app reads its feed from a local copy of dist/ offered as version 99.0.0.
 * Questions are answered through Node's inspector, because a system message
 * box cannot be clicked from here.
 *
 * It installs into, and reads the app data of, the account that runs it. Run
 * it on a build machine, not on a computer whose CafresoHQ you use.
 */
import { execFileSync, spawn } from 'node:child_process';
import crypto from 'node:crypto';
import fs from 'node:fs';
import http from 'node:http';
import os from 'node:os';
import path from 'node:path';

const DIST = path.join(import.meta.dirname, '..', 'dist');
const FEED_PORT = 9911;
const INSPECT_PORT = 9334;
const NEXT = '99.0.0';
const LATER = process.argv.includes('--later');
const FROM = (process.argv.find(a => a.startsWith('--from=')) || '--from=build').slice(7);
const { platform } = process;
const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'cafresohq-update-'));
const sleep = ms => new Promise(r => setTimeout(r, ms));
const sha = f => crypto.createHash('sha512').update(fs.readFileSync(f)).digest('hex');
const step = m => console.log(`[update] ${m}`);

if (!process.env.CI && !process.argv.includes('--here')) {
  console.error('This replaces the CafresoHQ installed on this account. Add --here if that is what you want.');
  process.exit(2);
}

async function until(what, seconds, fn) {
  const deadline = Date.now() + seconds * 1000;
  for (;;) {
    let got;
    try { got = await fn(); } catch (_) { /* not yet */ }
    if (got) return got;
    if (Date.now() > deadline) throw new Error(`Timed out: ${what}`);
    await sleep(500);
  }
}

// ─── The version to start from ───────────────────────────────────────────────
const SUFFIX = { darwin: `mac-${process.arch}.dmg`, win32: 'win-x64.exe', linux: 'linux-x86_64.AppImage' }[platform];

async function startingInstaller() {
  if (FROM === 'build') return path.join(DIST, fs.readdirSync(DIST).find(f => f.endsWith(SUFFIX)));
  const headers = process.env.GITHUB_TOKEN ? { authorization: `Bearer ${process.env.GITHUB_TOKEN}` } : {};
  const res = await fetch('https://api.github.com/repos/CafresoDAO/CafresoHQ/releases/latest', { headers });
  if (!res.ok) throw new Error(`GitHub answered ${res.status} for the latest release`);
  const asset = (await res.json()).assets.find(a => a.name.endsWith(SUFFIX));
  const file = path.join(tmp, asset.name);
  step(`downloading ${asset.name}`);
  fs.writeFileSync(file, Buffer.from(await (await fetch(asset.browser_download_url)).arrayBuffer()));
  return file;
}

/** Installs it and returns { exe, resources, env, appImage }. */
function install(file) {
  if (platform === 'win32') {
    execFileSync(file, ['/S'], { stdio: 'inherit' });
    const dir = ['cafresohq', 'CafresoHQ'].map(n => path.join(process.env.LOCALAPPDATA, 'Programs', n)).find(d => fs.existsSync(path.join(d, 'CafresoHQ.exe')));
    if (!dir) throw new Error('The installer left no CafresoHQ.exe');
    return { exe: path.join(dir, 'CafresoHQ.exe'), resources: path.join(dir, 'resources'), env: {} };
  }
  if (platform === 'darwin') {
    const out = execFileSync('hdiutil', ['attach', '-nobrowse', '-readonly', file], { encoding: 'utf8' });
    const volume = /\/Volumes\/.*/.exec(out)[0].trim();
    const bundle = '/Applications/CafresoHQ.app';
    fs.rmSync(bundle, { recursive: true, force: true });
    execFileSync('ditto', [path.join(volume, 'CafresoHQ.app'), bundle]);
    execFileSync('hdiutil', ['detach', volume]);
    return { exe: path.join(bundle, 'Contents', 'MacOS', 'CafresoHQ'), resources: path.join(bundle, 'Contents', 'Resources'), env: {}, bundle };
  }
  // Linux: run it unpacked, so its feed address can be changed, but tell it
  // the AppImage it came from: that is the file an update replaces.
  const appImage = path.join(tmp, 'Apps', 'CafresoHQ-0.0.1-linux-x86_64.AppImage');
  fs.mkdirSync(path.dirname(appImage));
  fs.copyFileSync(file, appImage);
  fs.chmodSync(appImage, 0o755);
  execFileSync(appImage, ['--appimage-extract'], { cwd: tmp, stdio: 'ignore', maxBuffer: 1 << 28 });
  const root = path.join(tmp, 'squashfs-root');
  const home = path.join(tmp, 'home');
  fs.mkdirSync(home);
  return {
    exe: path.join(root, 'cafresohq'), resources: path.join(root, 'resources'), appImage, home,
    // Build machines have no FUSE, so the new AppImage unpacks itself to run.
    env: { APPIMAGE: appImage, APPIMAGE_EXTRACT_AND_RUN: '1', HOME: home, XDG_CONFIG_HOME: path.join(home, '.config'), XDG_CACHE_HOME: path.join(home, '.cache') },
  };
}

// ─── The feed ────────────────────────────────────────────────────────────────
function serveFeed() {
  const server = http.createServer((req, res) => {
    const name = path.basename(new URL(req.url, 'http://x').pathname);
    const file = path.join(DIST, name);
    if (!fs.existsSync(file)) return res.writeHead(404).end();
    if (name.endsWith('.yml')) return res.end(fs.readFileSync(file, 'utf8').replace(/^version:.*$/m, `version: ${NEXT}`));
    res.writeHead(200, { 'content-length': fs.statSync(file).size });
    return fs.createReadStream(file).pipe(res);
  });
  return new Promise(r => server.listen(FEED_PORT, '127.0.0.1', () => r(server)));
}

// ─── The running app ─────────────────────────────────────────────────────────
/** Evaluate in the app's main process. */
async function inApp(expression) {
  const [target] = await (await fetch(`http://127.0.0.1:${INSPECT_PORT}/json/list`)).json();
  return new Promise((resolve, reject) => {
    const ws = new WebSocket(target.webSocketDebuggerUrl);
    ws.onopen = () => ws.send(JSON.stringify({ id: 1, method: 'Runtime.evaluate', params: { expression, awaitPromise: true, returnByValue: true } }));
    ws.onmessage = m => {
      const d = JSON.parse(m.data);
      if (d.id !== 1) return;
      ws.close();
      if (d.result?.exceptionDetails) reject(new Error(d.result.exceptionDetails.exception?.description || 'failed'));
      else resolve(d.result?.result?.value);
    };
    ws.onerror = () => reject(new Error('the app did not answer'));
  });
}

async function office() {
  for (let port = 8787; port < 8797; port++) {
    try {
      const r = await fetch(`http://127.0.0.1:${port}/health`, { signal: AbortSignal.timeout(1500) });
      if (r.ok && 'apiVersion' in await r.json()) return port;
    } catch (_) { /* next */ }
  }
  return 0;
}

function stopEverything(app) {
  const quiet = (cmd, args) => { try { execFileSync(cmd, args, { stdio: 'ignore' }); } catch (_) { /* none */ } };
  if (platform === 'win32') quiet('taskkill', ['/F', '/T', '/IM', 'CafresoHQ.exe']);
  else if (platform === 'darwin') quiet('pkill', ['-f', '/Applications/CafresoHQ.app/']);
  else {
    // The updated copy runs from wherever the AppImage unpacked itself.
    quiet('pkill', ['-f', tmp]);
    quiet('pkill', ['-f', 'appimage_extracted_']);
  }
  try { app?.kill('SIGKILL'); } catch (_) { /* gone */ }
}

// ─── Run ─────────────────────────────────────────────────────────────────────
let app;
let log = '';
let failed = null;
let server;
try {
  if (await office()) throw new Error('An office is already running here. Close it first.');
  const at = install(await startingInstaller());
  const marker = path.join(at.resources, 'before-the-update.txt');
  fs.writeFileSync(marker, 'An update replaces this folder.');
  fs.writeFileSync(path.join(at.resources, 'app-update.yml'),
    `provider: generic\nurl: http://127.0.0.1:${FEED_PORT}/\nupdaterCacheDirName: cafresohq-updater\n`);
  if (at.bundle) execFileSync('codesign', ['--force', '--deep', '--sign', '-', at.bundle], { stdio: 'inherit' });

  const menuEntry = at.home && path.join(at.home, '.local', 'share', 'applications', 'cafresohq.desktop');
  if (menuEntry) {
    fs.mkdirSync(path.dirname(menuEntry), { recursive: true });
    fs.writeFileSync(menuEntry, `[Desktop Entry]\nType=Application\nName=CafresoHQ\nExec="${at.appImage}" %U\n`);
  }

  server = await serveFeed();
  step(`opening the app (${FROM}, ${LATER ? 'later' : 'restart now'})`);
  app = spawn(at.exe, [`--inspect=${INSPECT_PORT}`], { env: { ...process.env, ...at.env }, stdio: ['ignore', 'pipe', 'pipe'] });
  for (const s of [app.stdout, app.stderr]) s.on('data', d => { log += d; });
  const exited = new Promise(r => app.once('exit', r));

  // Answer every question, and remember what was asked. Only the last one,
  // about restarting, is answered Later when that is what is being tried.
  await until('the app answers its inspector', 60, () => inApp(`(() => {
    const { dialog } = process.mainModule.require('electron');
    globalThis.asked = [];
    dialog.showMessageBox = async (...a) => {
      const o = a[a.length - 1];
      asked.push(o.message);
      return { response: ${LATER} && (o.buttons || []).includes('Later') ? 1 : 0 };
    };
    return true;
  })()`));

  if (LATER) {
    await until('the update is offered', 180, async () => (await inApp('asked')).some(m => m.includes(NEXT)));
    step('chose Later; quitting');
    await sleep(1000);
    await inApp(`void setTimeout(() => process.mainModule.require('electron').app.quit(), 100)`);
  }
  await Promise.race([exited, sleep(180000).then(() => { throw new Error('Timed out: the app closes to update'); })]);
  step('the app closed');

  if (platform === 'darwin') {
    // No Developer ID on these builds: the new disk image opens instead.
    // Its folder shows up a moment before what is in it does.
    const volume = await until('the new disk image opens with the app in it', 60, () => fs.readdirSync('/Volumes')
      .find(v => v.startsWith('CafresoHQ') && fs.existsSync(path.join('/Volumes', v, 'CafresoHQ.app'))));
    step(`the new version's disk image is open: ${volume}`);
    execFileSync('hdiutil', ['detach', '-force', path.join('/Volumes', volume)]);
  } else {
    if (platform === 'linux') {
      const built = path.join(DIST, fs.readdirSync(DIST).find(f => f.endsWith(SUFFIX)));
      const now = path.join(path.dirname(at.appImage), path.basename(built));
      await until('the AppImage is replaced', 60, () => sha(now) === sha(built));
      if (fs.existsSync(at.appImage)) throw new Error('The old AppImage is still there');
      // 1.0.1 could not do this itself; the new version does when it opens.
      if (FROM === 'build' || !LATER) {
        await until('the apps-menu entry opens the new file', 60, () => fs.readFileSync(menuEntry, 'utf8').includes(`"${now}"`));
      }
    } else {
      const built = path.join(DIST, 'win-unpacked', 'resources', 'app.asar');
      await until('the installed files are the new ones', 180, () => !fs.existsSync(marker)
        && sha(path.join(at.resources, 'app.asar')) === sha(built));
    }
    step('the new version is installed');
    if (!LATER) step(`the new version opened by itself and its office answers on ${await until('the updated office answers', 90, office)}`);
  }
} catch (err) {
  failed = err;
  try { console.error('Questions asked:', await inApp('asked')); } catch (_) { /* closed */ }
}
stopEverything(app);
server?.close();
server?.closeAllConnections();
await sleep(2000);
const lines = log.split('\n').filter(l => l.includes('[updater]') || (failed && l.trim()));
console.log(lines.slice(-60).join('\n'));
try { fs.rmSync(tmp, { recursive: true, force: true }); } catch (_) { /* Windows may hold a file a little longer */ }
if (failed) { console.error(failed); process.exit(1); }
console.log('The update arrived.');
process.exit(0);
