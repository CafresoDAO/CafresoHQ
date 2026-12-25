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
 *   4. Show a splash until the office page says it is drawn, then swap to it.
 *   5. Tray icon, app menu (menu.js), notifications about jobs (jobs.js).
 *   6. An office that stops is started again in place, the window stays open.
 *   7. Check GitHub Releases for an update (packaged builds only, updater.js).
 *
 * Logs go to <userData>/logs (office.log, hermes-gateway.log), because an app
 * opened from the Dock or a menu has no terminal to print to.
 */
'use strict';

const {
  app, BrowserWindow, Tray, Menu, nativeImage, nativeTheme, Notification,
  shell, dialog, clipboard, ipcMain, powerMonitor, powerSaveBlocker, screen, session,
} = require('electron');
const os = require('os');
const { spawn, spawnSync } = require('child_process');
const fs = require('fs');
const path = require('path');
const launcher = require('./launcher');
const { Updates } = require('./updater');
const { Store, placeWindow, isDark } = require('./store');
const { JobsWatch, noticeFor, countsLine } = require('./jobs');
const { appMenu, addContextMenu, addIconMenus } = require('./menu');

// ─── State ────────────────────────────────────────────────────────────────────
let mainWindow = null;
let loadingWin = null;
let tray = null;
let serverProc = null;
let officeUp = false;       // it has answered, so a stop from here on is news
let brain = null;
let port = 8787;
let python = null;
let welcomeWin = null;
let updates = null;
let store = null;
let jobs = null;
let officeReady = false;   // the page in mainWindow has drawn itself
let officeHears = false;   // …and listens for commands
let wanted = false;        // the person is waiting to see the office
let pending = null;        // a command chosen before the page could hear it
let officeEnvironment = null;
let awake = null;          // powerSaveBlocker id while a job runs
let stops = [];            // when the office stopped by itself, lately
const notices = new Set(); // shown notifications, kept or their clicks are lost
app.isQuitting = false;

// Opened at sign-in: start the office quietly in the tray, no windows.
// Worked out once the app is ready (macOS answers wasOpenedAtLogin then).
let startHidden = process.argv.includes('--hidden');

const appUrl = () => `http://localhost:${port}/`;

/** Is this address the office's own? Compared as an origin: the text
 * "http://localhost:8787@somewhere.else" starts the same way. */
function isLocal(url) {
  try { return [`http://localhost:${port}`, `http://127.0.0.1:${port}`].includes(new URL(url).origin); }
  catch (_) { return false; }
}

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
async function officeEnv(shellPath) {
  const first = [];
  if (python && python.binDir) first.push(python.binDir);
  if (python && python.root && process.platform === 'win32') first.push(python.root);
  const env = {
    ...process.env,
    PATH: launcher.buildPath({ first, shellPath }),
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
const LOADING_HTML = `<!DOCTYPE html><html lang="en"><head>
<meta charset="utf-8"/><title>CafresoHQ</title>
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
  if (loadingWin && !loadingWin.isDestroyed()) return;
  let icon = '';
  try { icon = 'data:image/png;base64,' + fs.readFileSync(iconPath()).toString('base64'); } catch (_) { /* none */ }
  loadingWin = new BrowserWindow({
    width: 360, height: 280, frame: false, resizable: false, center: true,
    title: 'CafresoHQ', icon: iconPath(),
    backgroundColor: nativeTheme.shouldUseDarkColors ? '#1f1916' : '#fff8ee', show: true,
    webPreferences: { nodeIntegration: false, contextIsolation: true, sandbox: true },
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
  const proc = serverProc;
  proc.on('exit', () => {
    if (serverProc === proc) serverProc = null;
    if (!app.isQuitting && officeUp) officeStopped(logFile);
  });
}

/** The office stopped by itself. Start it again behind the open window; ask
 * only when that keeps failing. */
async function officeStopped(logFile) {
  officeUp = false;
  const now = Date.now();
  stops = stops.filter(t => now - t < 10 * 60 * 1000).concat(now);
  if (stops.length <= 3) {
    try {
      startServer(officeEnvironment, logFile);
      await waitForOffice(60000);
      officeUp = true;
      if (mainWindow && officeHears) send({ id: 'restarted' }, { show: false });
      return;
    } catch (_) { /* ask below */ }
  }
  if (app.isQuitting) return;
  const { response } = await dialog.showMessageBox({
    type: 'warning', title: 'CafresoHQ',
    message: 'The office stopped.',
    detail: `${tailOf(logFile, 8)}\n\nChoose Restart to open it again.`,
    buttons: ['Restart', 'Open logs', 'Quit'], defaultId: 0,
  });
  if (response === 1) await shell.openPath(logsDir());
  if (response === 0) relaunch();
  quit();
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
      setTimeout(tick, 100);
    };
    tick();
  });
}

// ─── Main window ──────────────────────────────────────────────────────────────
/** Give the title bar and the splash the page's own light or dark. */
function matchFrame(background) {
  const dark = isDark(background);
  if (dark === null) return;
  nativeTheme.themeSource = dark ? 'dark' : 'light';
  if (mainWindow && !mainWindow.isDestroyed()) mainWindow.setBackgroundColor(background);
}

/** Messages count only from the office page itself, in the main window. */
function fromOffice(e) {
  return !!mainWindow && !mainWindow.isDestroyed() && e.sender === mainWindow.webContents
    && !!e.senderFrame && isLocal(e.senderFrame.url);
}
ipcMain.on('office:ready', e => { if (fromOffice(e)) officeDrawn(); });
ipcMain.on('office:listening', e => {
  if (!fromOffice(e)) return;
  officeHears = true;
  if (pending) { mainWindow.webContents.send('office:command', pending); pending = null; }
});
ipcMain.on('office:look', (e, background) => {
  if (!fromOffice(e) || isDark(background) === null || store.get('background') === background) return;
  store.set('background', background);
  matchFrame(background);
});

/** The page is on screen quality now: swap the splash for it. */
function officeDrawn() {
  officeReady = true;
  if (!wanted || !mainWindow) return;
  mainWindow.show();
  mainWindow.focus();
  closeSplash();
}

/** Only the office may ask for anything, and only for what it uses. */
function guardPermissions() {
  const may = new Set(['clipboard-read', 'clipboard-sanitized-write', 'fullscreen']);
  const ses = session.defaultSession;
  ses.setPermissionRequestHandler((_wc, what, answer, d) => answer(may.has(what) && isLocal(d.requestingUrl)));
  ses.setPermissionCheckHandler((_wc, what, origin) => may.has(what) && isLocal(origin));
}

const AWAY_HTML = `<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"/><title>CafresoHQ</title><style>
  body { margin: 0; height: 100vh; display: grid; place-content: center; text-align: center; gap: 8px;
    font: 15px/1.5 -apple-system, "Segoe UI", system-ui, sans-serif; background: #fff8ee; color: #3b2e2a; }
  h1 { font-size: 20px; margin: 0; } p { margin: 0; color: #7a6358; }
  @media (prefers-color-scheme: dark) { body { background: #1f1916; color: #f4e9da; } p { color: #c4b2a2; } }
</style></head><body><h1>Your office is not answering</h1><p role="status">Trying again. This page opens it by itself.</p></body></html>`;

function rememberWindow() {
  if (!mainWindow || mainWindow.isDestroyed()) return;
  store.set('window', { ...mainWindow.getNormalBounds(), maximized: mainWindow.isMaximized(), fullScreen: mainWindow.isFullScreen() });
}

function createMainWindow() {
  const saved = store.get('window');
  mainWindow = new BrowserWindow({
    ...placeWindow(saved, [screen.getPrimaryDisplay(), ...screen.getAllDisplays()].map(d => d.workArea)),
    minWidth: 375, minHeight: 600,
    title: 'CafresoHQ', backgroundColor: isDark(store.get('background')) === null ? '#fff8ee' : store.get('background'),
    show: false, icon: iconPath(), autoHideMenuBar: true,
    webPreferences: {
      preload: path.join(__dirname, 'preload.js'),
      nodeIntegration: false, contextIsolation: true, sandbox: true,
    },
  });
  const win = mainWindow, wc = win.webContents;
  officeReady = officeHears = false;
  // maximize() also shows the window, so it waits for the first show.
  win.once('show', () => {
    if (saved && saved.fullScreen) win.setFullScreen(true);
    else if (saved && saved.maximized) win.maximize();
    let soon = null;
    const later = () => { clearTimeout(soon); soon = setTimeout(rememberWindow, 500); };
    for (const what of ['resize', 'move', 'maximize', 'unmaximize', 'enter-full-screen', 'leave-full-screen']) win.on(what, later);
  });

  let looking = null;
  wc.on('did-start-navigation', d => { if (d.isMainFrame && !d.isSameDocument) officeHears = false; });
  // A page that never says it is ready is still shown, after a while.
  wc.on('did-finish-load', () => setTimeout(() => { if (mainWindow === win && !officeReady) officeDrawn(); }, 8000));
  wc.on('did-fail-load', (_e, code, _why, _url, isMain) => {
    if (!isMain || code === -3 || looking) return; // -3: another page took over
    wc.loadURL('data:text/html;charset=utf-8,' + encodeURIComponent(AWAY_HTML)).then(officeDrawn, () => {});
    looking = setInterval(async () => {
      if (win.isDestroyed()) return clearInterval(looking);
      if (!looking || !await launcher.isOffice(port) || !looking) return;
      clearInterval(looking); looking = null;
      wc.loadURL(appUrl()).catch(() => {});
    }, 1000);
  });
  wc.on('render-process-gone', (_e, d) => {
    if (d.reason === 'clean-exit' || app.isQuitting) return;
    fs.appendFileSync(path.join(logsDir(), 'office.log'), `[desktop] the window stopped (${d.reason}), opening it again\n`);
    setTimeout(() => { if (!win.isDestroyed()) wc.reload(); }, 500);
  });

  win.on('close', e => {
    if (app.isQuitting) return;
    // Keep the office running in the tray / menu bar.
    e.preventDefault();
    rememberWindow();
    wanted = false;
    if (win.isFullScreen()) { win.once('leave-full-screen', () => win.hide()); win.setFullScreen(false); } // else a Mac keeps an empty black screen
    else win.hide();
    if (!store.get('toldAboutTray')) {
      store.set('toldAboutTray', true);
      notify({ title: 'CafresoHQ is still open', body: `Jobs keep running. Find it in the ${trayWord()}, and choose Quit there to close it.` }, () => showWindow());
    }
  });
  win.on('closed', () => { if (mainWindow === win) mainWindow = null; });

  addContextMenu(win);
  wc.setWindowOpenHandler(({ url }) => {
    // Without the bridge: only the office page itself talks to the app.
    if (isLocal(url)) return { action: 'allow', overrideBrowserWindowOptions: { autoHideMenuBar: true, icon: iconPath(), webPreferences: { preload: undefined, nodeIntegration: false, contextIsolation: true, sandbox: true } } };
    if (/^https?:/i.test(url)) shell.openExternal(url);
    return { action: 'deny' };
  });
  wc.on('will-navigate', (e, url) => {
    if (!isLocal(url)) { e.preventDefault(); if (/^https?:/i.test(url)) shell.openExternal(url); }
  });
  wc.loadURL(appUrl()).catch(() => { /* did-fail-load answers */ });
}

function showWindow() {
  wanted = true;
  if (!mainWindow) createMainWindow();
  if (!officeReady) return createLoadingWindow();
  if (mainWindow.isMinimized()) mainWindow.restore();
  mainWindow.show();
  mainWindow.focus();
}

/** Hand the page a menu, tray or notification choice, opening it if need be. */
function send(command, { show = true } = {}) {
  if (show) showWindow();
  if (officeHears && mainWindow) mainWindow.webContents.send('office:command', command);
  else pending = command;
}

// ─── Jobs: notifications, badge, staying awake ────────────────────────────────
function notify({ title, body }, onClick) {
  if (!Notification.isSupported()) return;
  const n = new Notification({ title, body, icon: process.platform === 'darwin' ? undefined : iconPath() });
  const forget = () => notices.delete(n);
  notices.add(n);
  n.on('click', () => { forget(); onClick(); });
  n.on('close', forget);
  // macOS refuses them for an app it cannot identify. The Dock still can say it.
  n.on('failed', () => { forget(); if (app.dock) app.dock.bounce('informational'); });
  n.show();
  if (notices.size > 50) notices.delete(notices.values().next().value);
}

function watchJobs() {
  jobs = new JobsWatch({ list: () => launcher.recentJobs(port) });
  const tell = kind => run => {
    // Someone looking at the office sees it there.
    if (!store.get('notify') || (mainWindow && mainWindow.isVisible() && mainWindow.isFocused())) return;
    notify(noticeFor(kind, run), () => send(run.kind === 'work' ? { id: 'open-job', job: run.id } : { id: 'go', view: 'home' }));
    if (kind === 'needs' && process.platform === 'win32' && mainWindow) mainWindow.flashFrame(true);
  };
  jobs.on('needs', tell('needs'));
  jobs.on('over', tell('over'));
  jobs.on('counts', () => { jobsChanged(); rebuildTray(); });
  jobs.start();
}

function jobsChanged() {
  const { running, waiting } = jobs ? jobs.counts : { running: 0, waiting: 0 };
  app.setBadgeCount(waiting);
  // A computer that falls asleep stops the job on it. The screen may go dark,
  // and a job waiting for a yes does not hold the computer up.
  const hold = running > waiting && store.get('keepAwake');
  if (hold && awake === null) awake = powerSaveBlocker.start('prevent-app-suspension');
  if (!hold && awake !== null) { powerSaveBlocker.stop(awake); awake = null; }
}

/** Quitting stops an office this app started, and the jobs in it. Look first:
 * the last look may be from before the newest job began. */
let askingToQuit = false;
async function quitUnlessBusy() {
  if (askingToQuit) return;
  askingToQuit = true;
  await Promise.race([jobs.tick(), new Promise(r => setTimeout(r, 1500))]);
  const n = jobs.counts.running;
  if (!n) return quit();
  const { response } = await dialog.showMessageBox({
    type: 'question', title: 'CafresoHQ',
    message: n === 1 ? 'A job is still running. Quit anyway?' : `${n} jobs are still running. Quit anyway?`,
    detail: `Quitting stops ${n === 1 ? 'it' : 'them'} part-way. Open CafresoHQ again within 10 minutes and the work picks up by itself; later, press Carry on in the job. To keep working in the background, close the window instead.`,
    buttons: ['Quit', 'Keep running'], defaultId: 1, cancelId: 1,
  });
  askingToQuit = false;
  if (response === 0) quit();
}

// ─── Tray / menu bar ──────────────────────────────────────────────────────────
function rebuildTray() {
  if (!tray) return;
  const office = `http://localhost:${port}`;
  const knocks = port === 8787 || port === 8788;
  const line = jobs ? countsLine(jobs.counts) : 'No jobs running';
  tray.setToolTip(`CafresoHQ: ${line}`);
  tray.setContextMenu(Menu.buildFromTemplate([
    { label: line, enabled: false },
    { type: 'separator' },
    { label: 'Open CafresoHQ', click: showWindow },
    { label: 'New job', click: () => send({ id: 'new-job' }) },
    { type: 'separator' },
    {
      label: 'Office and brain',
      submenu: [
        { label: `Office: ${office}`, enabled: false },
        ...(knocks ? [] : [{ label: `ai.cafreso.com: type port ${port} once under Local machine`, enabled: false }]),
        { label: brain ? brain.sentence() : 'Brain: checking…', enabled: false },
        { type: 'separator' },
        { label: 'Open in browser', click: openInBrowser },
        { label: 'Copy office address', click: () => clipboard.writeText(office) },
        { label: 'Restart Hermes', enabled: !!brain && brain.state !== 'unsupported', click: () => brain && brain.restart() },
        { label: 'Open logs folder', click: () => shell.openPath(logsDir()) },
      ],
    },
    { label: 'Welcome window…', click: showWelcome },
    ...(updates ? updates.menuItems() : []),
    { type: 'separator' },
    { label: `Version ${app.getVersion()}`, enabled: false },
    { label: 'Quit CafresoHQ', click: () => app.quit() },
  ]));
}

function createTray() {
  let img = nativeImage.createEmpty();
  // Electron finds the sharper @2x copies, and "Template" lets macOS colour it
  // for a light or dark menu bar.
  try { img = nativeImage.createFromPath(path.join(__dirname, 'tray', process.platform === 'darwin' ? 'trayTemplate.png' : 'tray.png')); } catch (_) { /* empty */ }
  tray = new Tray(img);
  // On a Mac a click opens the menu; elsewhere it opens the office.
  if (process.platform !== 'darwin') tray.on('click', showWindow);
  rebuildTray();
}

const openInBrowser = () => shell.openExternal(appUrl());

function rebuildMenus() {
  rebuildTray();
  Menu.setApplicationMenu(appMenu({
    send, store, openInBrowser, welcome: showWelcome,
    logs: () => shell.openPath(logsDir()),
    quit: () => app.quit(),
    updateItems: () => (updates ? updates.menuItems() : []),
    changed: key => { if (key === 'keepAwake') jobsChanged(); },
  }));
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
  store = new Store(path.join(app.getPath('userData'), 'desktop.json'));
  matchFrame(store.get('background'));
  guardPermissions();
  // The computer is shutting down: do not hold it up with a question.
  powerMonitor.on('shutdown', () => { app.isQuitting = true; });
  if (!startHidden) await offerMoveToApplications();
  if (!startHidden) createLoadingWindow();
  const asked = { shellPath: launcher.loginShellPath(), pick: launcher.findOfficePort() };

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

  const pick = await asked.pick;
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
  const env = officeEnvironment = await officeEnv(await asked.shellPath);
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
      officeUp = true;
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
    onChange: rebuildMenus,
    onAppImageMoved: repointLinuxEntries,
  });
  updates.start();
  watchJobs();
  rebuildMenus();
  addIconMenus({ send });
  if (startHidden) return;
  if (!welcomeDone()) {
    showWelcome();
    createMainWindow(); // drawn behind the greeting, so it is there when that closes
  } else if (process.argv.includes('--new-job')) send({ id: 'new-job' });
  else showWindow();
}

// Just updated on Linux: the old version opens this one while it is still
// closing. Give it a moment, or this copy meets its lock and leaves, or reuses
// the old office that is about to stop.
if (process.env.APPIMAGE_SILENT_INSTALL) {
  delete process.env.APPIMAGE_SILENT_INSTALL;
  Atomics.wait(new Int32Array(new SharedArrayBuffer(4)), 0, 0, 1500);
}

// Windows shows notifications only for an app that says which one it is
// (the installer's shortcut carries the same id).
if (process.platform === 'win32') app.setAppUserModelId('com.cafreso.hq');

const gotLock = app.requestSingleInstanceLock();
if (!gotLock) {
  app.quit();
} else {
  app.on('second-instance', (_e, argv) => {
    if (!tray) return; // still opening
    if (argv.includes('--new-job')) send({ id: 'new-job' });
    else showWindow();
  });
  app.whenReady().then(boot);

  // Closing the window keeps the office running in the tray / menu bar.
  app.on('window-all-closed', () => {});
  app.on('activate', () => { if (tray) showWindow(); });

  app.on('before-quit', e => {
    if (!app.isQuitting && serverProc && jobs) {
      e.preventDefault();
      quitUnlessBusy();
      return;
    }
    app.isQuitting = true;
    if (jobs) jobs.stop();
    if (brain) brain.stop();
    if (serverProc) { endOffice(serverProc); serverProc = null; }
  });
}
