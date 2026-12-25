/**
 * CafresoHQ — desktop app (Electron main process)
 *
 * The installer carries everything the office needs: a Python of its own,
 * serve.py and the built UI (resources/app-files), and on Mac and Linux the
 * Hermes brain. Nothing has to be installed first.
 *
 * Startup:
 *   1. Single-instance lock (a second launch focuses the first window).
 *   2. Pick a port: reuse an office already running, step over a port another
 *      program holds (8787, then 8788, … — launcher.js).
 *   3. Start serve.py with the bundled Python, and in parallel start the
 *      Hermes gateway (or note why not). The office never waits on Hermes.
 *   4. Show a splash until /health answers, then open the office.
 *   5. Tray icon: office address, brain status, restart Hermes, logs, quit.
 *   6. Check GitHub Releases for an update (packaged builds only, updater.js).
 *
 * Logs go to <userData>/logs (office.log, hermes-gateway.log), because an app
 * opened from the Dock or a menu has no terminal to print to.
 */
'use strict';

const {
  app, BrowserWindow, Tray, Menu, nativeImage,
  shell, dialog, clipboard, ipcMain,
} = require('electron');
const os = require('os');
const { spawn, spawnSync } = require('child_process');
const fs = require('fs');
const path = require('path');
const launcher = require('./launcher');
const { Updates } = require('./updater');

// ─── State ────────────────────────────────────────────────────────────────────
let mainWindow = null;
let loadingWin = null;
let tray = null;
let serverProc = null;
let brain = null;
let port = 8787;
let python = null;
let welcomeWin = null;
let updates = null;
app.isQuitting = false;

// Opened at sign-in: start the office quietly in the tray, no windows.
// Worked out once the app is ready (macOS answers wasOpenedAtLogin then).
let startHidden = process.argv.includes('--hidden');

const appUrl = () => `http://localhost:${port}/`;

// ─── Linux AppImage sandbox ───────────────────────────────────────────────────
// An AppImage cannot carry Chromium's setuid sandbox helper, and Ubuntu 24.04
// blocks the user-namespace sandbox for unconfined apps, so the window never
// opens. The window only ever shows this machine's own office on localhost.
if (process.platform === 'linux' && process.env.APPIMAGE) {
  app.commandLine.appendSwitch('no-sandbox');
}

// ─── Paths ────────────────────────────────────────────────────────────────────
function serveDir() {
  return app.isPackaged
    ? path.join(process.resourcesPath, 'app-files')
    : path.resolve(__dirname, '..');
}

function iconPath() {
  return path.join(__dirname, 'build', 'icon.png');
}

function logsDir() {
  const d = path.join(app.getPath('userData'), 'logs');
  fs.mkdirSync(d, { recursive: true });
  return d;
}

/** Start each run with a log that cannot grow without end. */
function freshLog(name) {
  const p = path.join(logsDir(), name);
  try { if (fs.statSync(p).size > 5 * 1024 * 1024) fs.renameSync(p, `${p}.old`); } catch (_) { /* new */ }
  return p;
}

function tailOf(file, lines = 12) {
  try { return fs.readFileSync(file, 'utf8').trimEnd().split('\n').slice(-lines).join('\n'); }
  catch (_) { return ''; }
}

// ─── Environment for serve.py and Hermes ──────────────────────────────────────
async function officeEnv() {
  const first = [];
  if (python && python.binDir) first.push(python.binDir);
  if (python && python.root && process.platform === 'win32') first.push(python.root);
  const env = {
    ...process.env,
    PATH: launcher.buildPath({ first, shellPath: launcher.loginShellPath() }),
    PORT: String(port),
    // The office's own records live with this user's app data, not inside
    // the (read-only) app.
    CAFRESOHQ_HQ_STATE_DIR: path.join(app.getPath('userData'), 'hq-state'),
    HERMES_HOME: launcher.hermesHome(app.getPath('userData')),
    // That folder is the office's, so it is not offered as one to import from.
    CAFRESOHQ_OWN_HERMES: process.env.HERMES_HOME ? '' : '1',
    API_SERVER_ENABLED: 'true',
    PYTHONDONTWRITEBYTECODE: '1',
    PYTHONUNBUFFERED: '1',
    PYTHONIOENCODING: 'utf-8',
    CAFRESOHQ_DESKTOP: '1',
  };
  env.API_SERVER_KEY = process.env.API_SERVER_KEY || launcher.hermesServerKey(env.HERMES_HOME);
  // The office's proxy reads the first name, the gateway itself the second.
  const hermesPort = String(await launcher.findHermesPort(env.API_SERVER_KEY));
  env.HERMES_API_PORT = hermesPort;
  env.API_SERVER_PORT = hermesPort;
  return env;
}

// ─── First run, welcome window ────────────────────────────────────────────────
const welcomeFile = () => path.join(app.getPath('userData'), 'welcome.json');
function welcomeDone() {
  try { return !!JSON.parse(fs.readFileSync(welcomeFile(), 'utf8')).done; } catch (_) { return false; }
}
function markWelcomeDone() {
  try { fs.writeFileSync(welcomeFile(), JSON.stringify({ done: true, at: new Date().toISOString() })); } catch (_) { /* next time */ }
}

const trayWord = () => ({ darwin: 'menu bar', win32: 'system tray' }[process.platform] || 'tray');

// Linux paths for an AppImage's menu entry and sign-in start.
const linuxApps = () => path.join(os.homedir(), '.local', 'share', 'applications', 'cafresohq.desktop');
const linuxAutostart = () => path.join(os.homedir(), '.config', 'autostart', 'cafresohq.desktop');
const linuxIcon = () => path.join(os.homedir(), '.local', 'share', 'icons', 'hicolor', '512x512', 'apps', 'cafresohq.png');

function canOpenAtLogin() {
  return process.platform !== 'linux' || !!process.env.APPIMAGE;
}

function openAtLogin() {
  if (process.platform === 'linux') return fs.existsSync(linuxAutostart());
  return app.getLoginItemSettings({ args: ['--hidden'] }).openAtLogin;
}

function writeLinuxEntry(file, hidden) {
  fs.mkdirSync(path.dirname(linuxIcon()), { recursive: true });
  fs.copyFileSync(iconPath(), linuxIcon());
  fs.mkdirSync(path.dirname(file), { recursive: true });
  fs.writeFileSync(file, launcher.linuxDesktopEntry({ appImage: process.env.APPIMAGE, icon: 'cafresohq', hidden }));
}

/** After an update the AppImage has a new name, so the apps-menu and sign-in
 * entries this app made would open nothing. */
function repointLinuxEntries(appImage) {
  for (const file of [linuxApps(), linuxAutostart()]) {
    try {
      const was = fs.readFileSync(file, 'utf8');
      const now = launcher.repointDesktopEntry(was, appImage);
      if (now !== was) fs.writeFileSync(file, now);
    } catch (_) { /* never added */ }
  }
}

function setOpenAtLogin(on) {
  if (process.platform === 'linux') {
    if (!process.env.APPIMAGE) return false;
    if (on) writeLinuxEntry(linuxAutostart(), true);
    else fs.rmSync(linuxAutostart(), { force: true });
    return on;
  }
  app.setLoginItemSettings({ openAtLogin: !!on, args: ['--hidden'] });
  return openAtLogin();
}

ipcMain.handle('welcome:state', () => ({
  trayWord: trayWord(),
  openAtLogin: canOpenAtLogin() ? openAtLogin() : false,
  canOpenAtLogin: canOpenAtLogin(),
  canAddToMenu: process.platform === 'linux' && !!process.env.APPIMAGE,
  inMenu: process.platform === 'linux' && fs.existsSync(linuxApps()),
}));
ipcMain.handle('welcome:open-at-login', (_e, on) => {
  try { return setOpenAtLogin(on); } catch (_) { return false; }
});
ipcMain.handle('welcome:add-to-menu', () => {
  if (!(process.platform === 'linux' && process.env.APPIMAGE)) return { ok: false, message: 'Only for the Linux AppImage.' };
  try {
    writeLinuxEntry(linuxApps(), false);
    return { ok: true, message: 'Added. Look for CafresoHQ in your apps menu. If you move the AppImage file, add it again.' };
  } catch (err) {
    return { ok: false, message: `Could not add it: ${err.message}` };
  }
});
/** The hosted office is a web page behind the member's own sign-in, so it opens
 * in their browser. This window stays, and asks again next time, until they
 * open an office here. */
let choseHosted = false;
ipcMain.handle('welcome:hosted', async () => {
  try { await shell.openExternal('https://ai.cafreso.com/hq?enter=1'); choseHosted = true; } catch (_) { return false; }
  return true;
});
ipcMain.handle('welcome:finish', () => {
  markWelcomeDone();
  if (welcomeWin && !welcomeWin.isDestroyed()) welcomeWin.close();
  showWindow();
});

function showWelcome() {
  if (welcomeWin && !welcomeWin.isDestroyed()) { welcomeWin.show(); welcomeWin.focus(); return; }
  welcomeWin = new BrowserWindow({
    width: 560, height: 580, minWidth: 420, minHeight: 540,
    title: 'Welcome to CafresoHQ', backgroundColor: '#fff8ee', show: false, icon: iconPath(),
    autoHideMenuBar: true,
    webPreferences: {
      preload: path.join(__dirname, 'welcome', 'preload.js'),
      nodeIntegration: false, contextIsolation: true, sandbox: true,
    },
  });
  welcomeWin.loadFile(path.join(__dirname, 'welcome', 'welcome.html'));
  welcomeWin.once('ready-to-show', () => { closeSplash(); welcomeWin.show(); });
  welcomeWin.webContents.setWindowOpenHandler(() => ({ action: 'deny' }));
  welcomeWin.webContents.on('will-navigate', e => e.preventDefault());
  // Closing the welcome any way at all counts as done: it is a greeting,
  // not a gate, and it is one tray click away.
  welcomeWin.on('closed', () => {
    welcomeWin = null;
    if (!welcomeDone() && !choseHosted) { markWelcomeDone(); if (!app.isQuitting) showWindow(); }
  });
}

/** Mac: an app run straight from the disk image or Downloads is easy to lose
 * and cannot be updated in place. Offer to move it, once. */
async function offerMoveToApplications() {
  if (process.platform !== 'darwin' || !app.isPackaged || app.isInApplicationsFolder()) return;
  const asked = path.join(app.getPath('userData'), 'asked-to-move.json');
  if (fs.existsSync(asked)) return;
  try { fs.mkdirSync(path.dirname(asked), { recursive: true }); fs.writeFileSync(asked, '{}'); } catch (_) { /* ask again */ }
  const { response } = await dialog.showMessageBox({
    type: 'question',
    title: 'CafresoHQ',
    message: 'Move CafresoHQ to your Applications folder?',
    detail: 'Then you can open it from Launchpad and the Dock like your other apps.',
    buttons: ['Move to Applications', 'Not now'],
    defaultId: 0, cancelId: 1,
  });
  if (response !== 0) return;
  try { app.moveToApplicationsFolder(); } catch (err) {
    await dialog.showMessageBox({ type: 'info', title: 'CafresoHQ', message: 'CafresoHQ could not move itself.', detail: `${err.message}\n\nYou can drag it into Applications yourself.`, buttons: ['OK'] });
  }
}

// ─── Splash ───────────────────────────────────────────────────────────────────
const LOADING_HTML = `<!DOCTYPE html><html><head>
<meta charset="utf-8"/>
<style>
  * { margin:0; padding:0; box-sizing:border-box; }
  body {
    background: #fff8ee; font-family: -apple-system, "Segoe UI", system-ui, sans-serif;
    display: flex; flex-direction: column; align-items: center; justify-content: center;
    height: 100vh; user-select: none; -webkit-app-region: drag; color: #3b2e2a;
  }
  img { width: 72px; height: 72px; border-radius: 16px; }
  h1 { margin-top: 14px; font-size: 18px; font-weight: 700; }
  p  { margin-top: 8px; font-size: 12px; color: #7a6358; min-height: 1.4em; text-align: center; padding: 0 20px; }
  .bar { margin-top: 22px; width: 160px; height: 4px; background: #e8d8c0; border-radius: 2px; overflow: hidden; }
  .fill { height: 100%; width: 40%; background: #daa520; border-radius: 2px; animation: slide 1.4s ease-in-out infinite; }
  @keyframes slide { from { transform: translateX(-100%); } to { transform: translateX(250%); } }
  @media (prefers-reduced-motion: reduce) { .fill { animation: none; width: 100%; opacity: .6; } }
  @media (prefers-color-scheme: dark) { body { background: #1f1916; color: #f4e9da; } p { color: #c4b2a2; } .bar { background: #4a3c34; } }
</style></head><body>
  <img src="__ICON__" alt=""/>
  <h1>CafresoHQ</h1>
  <p id="s" role="status">Opening your office…</p>
  <div class="bar"><div class="fill"></div></div>
</body></html>`;

function createLoadingWindow() {
  let icon = '';
  try { icon = 'data:image/png;base64,' + fs.readFileSync(iconPath()).toString('base64'); } catch (_) { /* none */ }
  loadingWin = new BrowserWindow({
    width: 360, height: 280, frame: false, resizable: false, center: true,
    backgroundColor: '#fff8ee', show: true,
    webPreferences: { nodeIntegration: false, contextIsolation: true },
  });
  loadingWin.loadURL('data:text/html;charset=utf-8,' + encodeURIComponent(LOADING_HTML.replace('__ICON__', icon)));
}

function splash(text) {
  if (!loadingWin || loadingWin.isDestroyed()) return;
  loadingWin.webContents
    .executeJavaScript(`document.getElementById('s').textContent = ${JSON.stringify(text)}`)
    .catch(() => {});
}

function closeSplash() {
  if (loadingWin && !loadingWin.isDestroyed()) loadingWin.close();
  loadingWin = null;
}

// ─── serve.py ─────────────────────────────────────────────────────────────────
function startServer(env, logFile) {
  const servePy = path.join(serveDir(), 'serve.py');
  if (!fs.existsSync(servePy)) throw new Error(`This copy of CafresoHQ is missing serve.py (${servePy}). Reinstall it.`);
  const out = fs.openSync(logFile, 'a');
  fs.writeSync(out, `\n── ${new Date().toISOString()} starting the office on port ${port} with ${python.exe}\n`);
  serverProc = spawn(python.exe, [servePy], {
    cwd: serveDir(), env, windowsHide: true, stdio: ['ignore', out, out],
  });
  fs.closeSync(out);
  serverProc.on('exit', code => {
    serverProc = null;
    if (!app.isQuitting && mainWindow) {
      dialog.showMessageBox({
        type: 'warning',
        title: 'CafresoHQ',
        message: 'The office stopped.',
        detail: `${tailOf(logFile, 8)}\n\nChoose Restart to open it again.`,
        buttons: ['Restart', 'Open logs', 'Quit'],
      }).then(({ response }) => {
        if (response === 0) { relaunch(); quit(); }
        else if (response === 1) shell.openPath(logsDir());
        else quit();
      });
    }
    void code;
  });
}

/** Resolves when /health says the office is up. Rejects early if serve.py
 * exits first, so a broken start is reported in seconds, not after a timeout. */
function waitForOffice(timeoutMs) {
  return new Promise((resolve, reject) => {
    const deadline = Date.now() + timeoutMs;
    const tick = async () => {
      if (await launcher.isOffice(port)) return resolve();
      if (serverProc === null) return reject(new Error('The office stopped while starting.'));
      if (Date.now() > deadline) return reject(new Error(`The office did not answer within ${Math.round(timeoutMs / 1000)} seconds.`));
      setTimeout(tick, 400);
    };
    tick();
  });
}

// ─── Main window ──────────────────────────────────────────────────────────────
function createMainWindow() {
  mainWindow = new BrowserWindow({
    width: 1280, height: 820, minWidth: 375, minHeight: 600,
    title: 'CafresoHQ', backgroundColor: '#fff8ee', show: false, icon: iconPath(),
    webPreferences: { nodeIntegration: false, contextIsolation: true, sandbox: true },
  });
  mainWindow.loadURL(appUrl());
  mainWindow.once('ready-to-show', () => { closeSplash(); mainWindow.show(); });

  mainWindow.on('close', e => {
    if (app.isQuitting) return;
    // Keep the office running in the tray / menu bar.
    e.preventDefault();
    mainWindow.hide();
  });
  mainWindow.on('closed', () => { mainWindow = null; });

  const local = url => url.startsWith(`http://localhost:${port}`) || url.startsWith(`http://127.0.0.1:${port}`);
  mainWindow.webContents.setWindowOpenHandler(({ url }) => {
    if (local(url)) return { action: 'allow' };
    if (/^https?:/i.test(url)) shell.openExternal(url);
    return { action: 'deny' };
  });
  mainWindow.webContents.on('will-navigate', (e, url) => {
    if (!local(url)) { e.preventDefault(); if (/^https?:/i.test(url)) shell.openExternal(url); }
  });
}

function showWindow() {
  if (!mainWindow) createMainWindow();
  else { mainWindow.show(); mainWindow.focus(); }
}

// ─── Tray / menu bar ──────────────────────────────────────────────────────────
function rebuildTray() {
  if (!tray) return;
  const office = `http://localhost:${port}`;
  const knocks = port === 8787 || port === 8788;
  tray.setContextMenu(Menu.buildFromTemplate([
    { label: `CafresoHQ ${app.getVersion()}`, enabled: false },
    { label: `Office: ${office}`, enabled: false },
    ...(knocks ? [] : [{ label: `ai.cafreso.com: type port ${port} once under Local machine`, enabled: false }]),
    { label: brain ? brain.sentence() : 'Brain: checking…', enabled: false },
    { type: 'separator' },
    { label: 'Open CafresoHQ', click: showWindow },
    { label: 'Open in browser', click: () => shell.openExternal(appUrl()) },
    { label: 'Copy office address', click: () => clipboard.writeText(office) },
    { label: 'Welcome window…', click: showWelcome },
    { type: 'separator' },
    { label: 'Restart Hermes', enabled: !!brain && brain.state !== 'unsupported', click: () => brain && brain.restart() },
    { label: 'Open logs folder', click: () => shell.openPath(logsDir()) },
    ...(updates ? updates.menuItems() : []),
    { type: 'separator' },
    { label: 'Quit CafresoHQ', click: quit },
  ]));
}

function createTray() {
  let img = nativeImage.createEmpty();
  try { img = nativeImage.createFromPath(iconPath()).resize({ width: 18, height: 18 }); } catch (_) { /* empty */ }
  tray = new Tray(img);
  tray.setToolTip('CafresoHQ');
  tray.on('double-click', showWindow);
  rebuildTray();
}

/** Stop the office and the brain, and wait until the office has let go of its
 * port and files. An office someone else started is left alone. */
async function stopOffice() {
  const proc = serverProc;
  if (brain) brain.stop();
  if (!proc) return;
  const gone = new Promise(resolve => proc.once('exit', resolve));
  if (process.platform === 'win32') {
    // Its helpers run from the folder the installer is about to replace.
    spawn('taskkill', ['/F', '/T', '/PID', String(proc.pid)], { windowsHide: true, stdio: 'ignore' }).on('error', () => proc.kill());
  } else {
    proc.kill();
  }
  const hard = setTimeout(() => proc.kill('SIGKILL'), 5000);
  await Promise.race([gone, new Promise(r => setTimeout(r, 8000))]);
  clearTimeout(hard);
}

/** Quitting, now. Elsewhere the office ends its own helpers when asked to leave;
 * on Windows it is not asked, only stopped, so they are stopped with it. */
function endOffice(proc) {
  try {
    if (process.platform === 'win32') spawnSync('taskkill', ['/F', '/T', '/PID', String(proc.pid)], { windowsHide: true, stdio: 'ignore', timeout: 5000 });
    else proc.kill();
  } catch (_) { /* gone */ }
}

/** Open again after quitting. An AppImage's own files are gone by then, so it
 * has to be started from the AppImage itself. */
function relaunch() {
  app.relaunch(process.env.APPIMAGE ? { execPath: process.env.APPIMAGE, args: [] } : undefined);
}

function quit() {
  app.isQuitting = true;
  app.quit();
}

// ─── Startup ──────────────────────────────────────────────────────────────────
async function boot() {
  if (process.platform === 'darwin') {
    try { startHidden = startHidden || app.getLoginItemSettings().wasOpenedAtLogin; } catch (_) { /* no */ }
  }
  if (!startHidden) await offerMoveToApplications();
  if (!startHidden) createLoadingWindow();

  python = launcher.bundledPython(app.isPackaged ? process.resourcesPath : '') || launcher.systemPython();
  if (!python) {
    closeSplash();
    // Only reachable when running from a checkout: installers carry Python.
    await dialog.showMessageBox({
      type: 'error', title: 'CafresoHQ',
      message: 'CafresoHQ needs Python 3.9 or newer to run from source.',
      detail: 'Install Python from python.org, or use the CafresoHQ installer, which includes it.',
      buttons: ['Quit'],
    });
    return quit();
  }

    const pick = await launcher.findOfficePort();
  if (!pick) {
    closeSplash();
    await dialog.showMessageBox({
      type: 'error', title: 'CafresoHQ',
      message: 'Every port CafresoHQ can use is taken.',
      detail: `Ports ${launcher.OFFICE_PORTS[0]} to ${launcher.OFFICE_PORTS[launcher.OFFICE_PORTS.length - 1]} are held by other programs. Close one and open CafresoHQ again.`,
      buttons: ['Quit'],
    });
    return quit();
  }
  port = pick.port;

  try {
    launcher.adoptOldHermes({
      home: launcher.hermesHome(app.getPath('userData')),
      before: fs.existsSync(path.join(app.getPath('userData'), 'hq-state')),
    });
  } catch (_) { /* the office runs without it; its AIs can be connected again */ }
  const env = await officeEnv();
  const officeLog = freshLog('office.log');

  // The brain starts alongside the office and never holds it up.
  brain = new launcher.HermesBrain({
    env,
    port: Number(env.HERMES_API_PORT),
    pythonExe: python.exe,
    bootstrapPy: path.join(serveDir(), 'docker', 'hermes-bootstrap.py'),
    logFile: freshLog('hermes-gateway.log'),
  });
  brain.on('state', () => rebuildTray());
  brain.start().catch(() => {});

  if (pick.existing) {
    splash('Your office is already running. Opening it…');
  } else {
    splash('Starting your office…');
    try {
      startServer(env, officeLog);
      // A first start byte-compiles nothing (the installer did), but a slow
      // disk or an antivirus scan of a fresh install can still take a while.
      await waitForOffice(60000);
    } catch (err) {
      closeSplash();
      const { response } = await dialog.showMessageBox({
        type: 'error', title: 'CafresoHQ',
        message: 'Your office did not start.',
        detail: `${err.message}\n\n${tailOf(officeLog)}`.trim(),
        buttons: ['Try again', 'Open logs', 'Quit'],
      });
      if (response === 0) relaunch();
      else if (response === 1) await shell.openPath(logsDir());
      return quit();
    }
  }

  createTray();
  if (process.platform === 'linux' && process.env.APPIMAGE) repointLinuxEntries(process.env.APPIMAGE);
  // Packaged builds only: looks for a newer published GitHub Release.
  updates = new Updates({
    getWindow: () => mainWindow,
    stopOffice,
    relaunch,
    onChange: rebuildTray,
    onAppImageMoved: repointLinuxEntries,
  });
  updates.start();
  if (startHidden) return;
  if (!welcomeDone()) showWelcome();
  else createMainWindow();
}

// Just updated on Linux: the old version opens this one while it is still
// closing. Give it a moment, or this copy meets its lock and leaves, or reuses
// the old office that is about to stop.
if (process.env.APPIMAGE_SILENT_INSTALL) {
  delete process.env.APPIMAGE_SILENT_INSTALL;
  Atomics.wait(new Int32Array(new SharedArrayBuffer(4)), 0, 0, 1500);
}

const gotLock = app.requestSingleInstanceLock();
if (!gotLock) {
  app.quit();
} else {
  app.on('second-instance', showWindow);
  app.whenReady().then(boot);

  // Closing the window keeps the office running in the tray / menu bar.
  app.on('window-all-closed', () => {});
  app.on('activate', () => { if (tray) showWindow(); });

  app.on('before-quit', () => {
    app.isQuitting = true;
    if (brain) brain.stop();
    if (serverProc) { endOffice(serverProc); serverProc = null; }
  });
}
