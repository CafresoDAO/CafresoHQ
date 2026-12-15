/**
 * Auto-update hook.
 *
 * Reads the GitHub Releases feed that electron-builder bakes into the packaged
 * app (resources/app-update.yml, from "publish" in package.json). Only
 * published releases are offered: the release workflow makes drafts, so
 * nothing reaches members until the owner presses Publish on GitHub.
 *
 * Stays off when:
 *   - the app is not packaged (npm start in a checkout)
 *   - CAFRESOHQ_NO_AUTO_UPDATE=1 is set
 * A failed check never blocks or crashes the app; it is logged and retried on
 * the next interval. Note macOS only accepts an update into a signed app, so
 * on an unsigned Mac build the check logs an error and does nothing else.
 */
const { app, dialog } = require('electron');

const CHECK_EVERY_MS = 6 * 60 * 60 * 1000; // every six hours

function startAutoUpdate({ getWindow } = {}) {
  if (!app.isPackaged) return;
  if (process.env.CAFRESOHQ_NO_AUTO_UPDATE === '1') return;

  let autoUpdater;
  try {
    ({ autoUpdater } = require('electron-updater'));
  } catch (err) {
    console.warn('[updater] electron-updater not bundled, auto-update off:', err.message);
    return;
  }

  autoUpdater.autoDownload = true;
  autoUpdater.autoInstallOnAppQuit = true;
  autoUpdater.logger = {
    info: (m) => console.log('[updater]', m),
    warn: (m) => console.warn('[updater]', m),
    error: (m) => console.error('[updater]', m),
    debug: () => {},
  };

  autoUpdater.on('error', (err) => {
    console.warn('[updater] check failed:', err && err.message ? err.message : err);
  });

  autoUpdater.on('update-downloaded', async (info) => {
    const win = getWindow && getWindow();
    const { response } = await dialog.showMessageBox(win || undefined, {
      type: 'info',
      title: 'Update ready',
      message: `CafresoHQ ${info.version} is ready to install.`,
      detail: 'Restart now to use it, or it will install the next time you quit.',
      buttons: ['Restart now', 'Later'],
      defaultId: 0,
      cancelId: 1,
    });
    if (response === 0) {
      app.isQuitting = true;
      autoUpdater.quitAndInstall();
    }
  });

  const check = () => autoUpdater.checkForUpdates().catch(() => { /* logged above */ });
  check();
  setInterval(check, CHECK_EVERY_MS).unref?.();
}

module.exports = { startAutoUpdate };
