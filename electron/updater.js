/**
 * Updates.
 *
 * Reads the GitHub Releases feed that electron-builder bakes into the packaged
 * app (resources/app-update.yml, from "publish" in package.json). Only
 * published releases are offered: the release workflow makes drafts, so
 * nothing reaches members until the owner presses Publish on GitHub.
 *
 * Windows, Linux AppImage, and a Mac app signed with a Developer ID: the
 * update downloads in the background, then the member is asked once to
 * restart. "Later" installs it on the next quit.
 *
 * A Mac app without a Developer ID: macOS refuses to swap it in place, so the
 * member is told about the update, the new disk image is downloaded and
 * checked here, and they drag it into Applications as they did the first time.
 * Once a signed version is installed, later ones update by themselves.
 *
 * Stays off when:
 *   - the app is not packaged (npm start in a checkout)
 *   - CAFRESOHQ_NO_AUTO_UPDATE=1 is set
 * A failed check never blocks or crashes the app; it is logged and retried on
 * the next interval. Only a check the member asked for reports a failure.
 */
'use strict';

const { app, dialog, net, shell } = require('electron');
const { execFile } = require('child_process');
const crypto = require('crypto');
const fs = require('fs');
const path = require('path');
const launcher = require('./launcher');

const CHECK_EVERY_MS = 6 * 60 * 60 * 1000; // every six hours
const DOWNLOAD_PAGE = 'https://cafreso.com/download';

/** Does macOS know who made this app? Ad-hoc signed apps have no team. */
function macHasDeveloperId() {
  const bundle = path.resolve(path.dirname(app.getPath('exe')), '..', '..');
  return new Promise(resolve => {
    execFile('/usr/bin/codesign', ['-dv', '--verbose=2', bundle], { timeout: 15000 },
      (_err, out, err) => resolve(launcher.signedByATeam(`${out}${err}`)));
  });
}

class Updates {
  /**
   * getWindow:  the office window, or null
   * stopOffice: async; resolves when the office and the brain have exited
   * relaunch:   open the app again once it has quit
   * onChange:   the tray lines changed
   * onAppImageMoved: the Linux app file has a new path
   */
  constructor({ getWindow, stopOffice, relaunch, onChange, onAppImageMoved }) {
    this.getWindow = getWindow;
    this.stopOffice = stopOffice;
    this.relaunch = relaunch;
    this.onChange = onChange;
    this.onAppImageMoved = onAppImageMoved;
    this.updater = null;
    this.byHand = false;      // Mac without a Developer ID
    this.asked = false;       // the member pressed Check for updates
    this.offered = new Set(); // versions already offered in this run
    this.ready = null;        // version waiting for a restart (or, by hand, a download)
    this.busy = '';           // what the tray says while something is under way
    this.installing = false;
  }

  /** Ask in front of the office window, or on its own when that is hidden in
   * the tray: a question attached to a hidden window is never seen. */
  ask(options) {
    const win = this.getWindow();
    const opts = { title: 'CafresoHQ', type: 'info', ...options };
    return win && !win.isDestroyed() && win.isVisible()
      ? dialog.showMessageBox(win, opts) : dialog.showMessageBox(opts);
  }

  say(busy) {
    this.busy = busy;
    this.onChange();
  }

  async start() {
    if (!app.isPackaged || process.env.CAFRESOHQ_NO_AUTO_UPDATE === '1') return;
    try {
      ({ autoUpdater: this.updater } = require('electron-updater'));
    } catch (err) {
      console.warn('[updater] electron-updater not bundled, updates off:', err.message);
      return;
    }
    const u = this.updater;
    this.byHand = process.platform === 'darwin' && !(await macHasDeveloperId());
    u.autoDownload = !this.byHand;
    u.autoInstallOnAppQuit = !this.byHand;
    u.logger = {
      info: m => console.log('[updater]', m),
      warn: m => console.warn('[updater]', m),
      error: m => console.error('[updater]', m),
      debug: () => {},
    };
    u.on('error', err => this.failed(err));
    u.on('update-available', info => {
      if (this.byHand) return this.offerDiskImage(info);
      this.say(`Downloading CafresoHQ ${info.version}…`);
      if (this.asked) {
        this.asked = false;
        this.offered.delete(info.version);
        this.ask({ message: `CafresoHQ ${info.version} is downloading.`, detail: 'You can keep working. CafresoHQ asks you to restart when it is ready.', buttons: ['OK'] });
      }
    });
    u.on('update-not-available', () => {
      this.say('');
      if (!this.asked) return;
      this.asked = false;
      this.ask({ message: 'CafresoHQ is up to date.', detail: `You have version ${app.getVersion()}.`, buttons: ['OK'] });
    });
    u.on('update-downloaded', info => {
      this.ready = info.version;
      this.say('');
      this.offerRestart(info.version);
    });
    u.on('appimage-filename-updated', file => this.onAppImageMoved(file));

    this.onChange();
    this.check();
    setInterval(() => this.check(), CHECK_EVERY_MS).unref?.();
  }

  /** Resolves null when this copy cannot update itself. Errors arrive as the
   * updater's own 'error' event. */
  check() {
    return this.updater.checkForUpdates().catch(() => undefined);
  }

  async checkNow() {
    this.asked = true;
    if (await this.check() === null) {
      this.asked = false;
      this.cannot('This copy of CafresoHQ does not update itself.');
    }
  }

  async cannot(message, detail = '') {
    const { response } = await this.ask({
      type: 'warning', message,
      detail: `${detail}\n\nYou can get the newest version from the download page. Your office and its records stay as they are.`.trim(),
      buttons: ['Open the download page', 'Close'], defaultId: 0, cancelId: 1,
    });
    if (response === 0) shell.openExternal(DOWNLOAD_PAGE);
  }

  async failed(err) {
    const why = (err && err.message ? err.message : String(err)).split('\n')[0].slice(0, 300);
    console.warn('[updater] failed:', why);
    this.say('');
    if (this.installing) {
      // The office was already stopped for the restart, so open it again.
      this.updater.autoInstallOnAppQuit = false;
      await this.cannot('The update could not be installed.', why);
      this.relaunch();
      app.quit();
    } else if (this.asked) {
      this.asked = false;
      await this.cannot('CafresoHQ could not check for updates.', why);
    }
  }

  // ─── Windows, Linux, signed Mac ─────────────────────────────────────────────
  async offerRestart(version) {
    if (this.offered.has(version)) return; // the tray keeps the offer open
    this.offered.add(version);
    const { response } = await this.ask({
      message: `CafresoHQ ${version} is ready.`,
      detail: 'Restarting takes a few seconds and stops anything your coworkers are doing right now. Choose Later to have it installed when you next quit.',
      buttons: ['Restart now', 'Later'], defaultId: 0, cancelId: 1,
    });
    if (response === 0) await this.restart();
  }

  async restart() {
    if (this.installing) return;
    this.installing = true;
    app.isQuitting = true;
    // The new version starts while this one is still closing. It must not find
    // the old office on the port and reuse it, and Windows cannot replace
    // files that are still running.
    await this.stopOffice();
    this.updater.quitAndInstall();
  }

  // ─── Mac without a Developer ID ─────────────────────────────────────────────
  async offerDiskImage(info) {
    const asked = this.asked;
    this.asked = false;
    this.ready = info.version;
    this.info = info;
    this.onChange();
    if (this.offered.has(info.version) && !asked) return;
    this.offered.add(info.version);
    const { response } = await this.ask({
      message: `CafresoHQ ${info.version} is available.`,
      detail: `You have version ${app.getVersion()}. Download it now? You can keep working while it downloads.`,
      buttons: ['Download', 'Later'], defaultId: 0, cancelId: 1,
    });
    if (response === 0) await this.getDiskImage(info);
  }

  async getDiskImage(info) {
    if (this.busy) return;
    let file;
    try {
      this.say(`Downloading CafresoHQ ${info.version}…`);
      file = await this.download(info);
    } catch (err) {
      this.say('');
      console.warn('[updater] download failed:', err.message);
      return this.cannot('The update could not be downloaded.', err.message);
    }
    this.say('');
    const { response } = await this.ask({
      message: `CafresoHQ ${info.version} is ready to install.`,
      detail: 'CafresoHQ will close and a window with the new version will open. Drag CafresoHQ onto Applications, choose Replace, then open it again. Your office and its records stay as they are.',
      buttons: ['Close and install', 'Later'], defaultId: 0, cancelId: 1,
    });
    if (response !== 0) return;
    const problem = await shell.openPath(file);
    if (problem) return this.cannot('The new version could not be opened.', problem);
    app.isQuitting = true;
    app.quit();
  }

  /** Download the disk image for this Mac and check it against the feed. */
  async download(info) {
    const arch = app.runningUnderARM64Translation ? 'arm64' : process.arch;
    const files = this.updater.updateInfoAndProvider.provider.resolveFiles(info);
    const dmg = launcher.diskImageFor(files, arch);
    if (!dmg) throw new Error('This release has no disk image for this Mac.');
    const dir = path.join(app.getPath('userData'), 'updates');
    const file = path.join(dir, `CafresoHQ-${arch}.dmg`);
    // Asked again after "Later": the copy already here will do.
    if (fs.existsSync(file) && await launcher.sha512(file) === dmg.info.sha512) return file;
    fs.rmSync(dir, { recursive: true, force: true });
    fs.mkdirSync(dir, { recursive: true });
    const res = await net.fetch(String(dmg.url));
    if (!res.ok) throw new Error(`The download server answered ${res.status}.`);
    const hash = crypto.createHash('sha512');
    const out = await fs.promises.open(file, 'w');
    try {
      for await (const chunk of res.body) { hash.update(chunk); await out.write(chunk); }
    } finally {
      await out.close();
    }
    if (hash.digest('base64') !== dmg.info.sha512) {
      fs.rmSync(file, { force: true });
      throw new Error('The download did not arrive whole. Try again in a moment.');
    }
    return file;
  }

  // ─── Tray ───────────────────────────────────────────────────────────────────
  menuItems() {
    if (!this.updater) return [];
    if (this.busy) return [{ label: this.busy, enabled: false }];
    if (this.ready) {
      return this.byHand
        ? [{ label: `Update to ${this.ready}…`, click: () => this.getDiskImage(this.info) }]
        : [{ label: `Restart to update to ${this.ready}`, click: () => this.restart() }];
    }
    return [{ label: 'Check for updates…', click: () => this.checkNow() }];
  }
}

module.exports = { Updates };
