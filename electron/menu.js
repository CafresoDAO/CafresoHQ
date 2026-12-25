/**
 * The app menu, the right-click menu, the Dock menu and the Windows jump list.
 *
 * On Windows and Linux the menu bar stays out of sight until Alt is pressed;
 * its shortcuts work either way. A page that uses a chord itself (the
 * terminal's Ctrl+C, the palette's Ctrl+K) keeps it: the menu only gets keys
 * the page did not take.
 */
'use strict';

const { app, clipboard, Menu, shell } = require('electron');

const IS_MAC = process.platform === 'darwin';

/** `on` holds what main.js does: send(command), openInBrowser, logs, welcome,
 * quit, store, updateItems(), changed(). */
function appMenu(on) {
  const go = (label, view, accelerator) => ({ label, accelerator, click: () => on.send({ id: 'go', view }) });
  const sep = { type: 'separator' };
  const settings = { label: 'Settings…', accelerator: 'CmdOrCtrl+,', click: () => on.send({ id: 'settings' }) };
  const flip = (label, key) => ({
    label, type: 'checkbox', checked: !!on.store.get(key),
    click: item => { on.store.set(key, item.checked); on.changed(key); },
  });
  const switches = [
    flip('Notify me about jobs', 'notify'),
    flip('Keep this computer awake while a job runs', 'keepAwake'),
  ];
  return Menu.buildFromTemplate([
    ...(IS_MAC ? [{
      label: app.name,
      submenu: [
        { role: 'about' }, ...on.updateItems(), sep, settings, ...switches, sep,
        { role: 'services' }, sep, { role: 'hide' }, { role: 'hideOthers' }, { role: 'unhide' }, sep, { role: 'quit' },
      ],
    }] : []),
    {
      label: '&File',
      submenu: [
        { label: 'New job', accelerator: 'CmdOrCtrl+N', click: () => on.send({ id: 'new-job' }) },
        { label: 'Hire a coworker…', accelerator: 'CmdOrCtrl+Shift+N', click: () => on.send({ id: 'hire' }) },
        sep,
        { label: 'Open in browser', click: on.openInBrowser },
        ...(IS_MAC ? [sep, { role: 'close' }]
          : [sep, settings, ...switches, sep, { label: 'Close window', accelerator: 'Ctrl+W', role: 'close' },
            { label: 'Quit CafresoHQ', accelerator: 'Ctrl+Q', click: on.quit }]),
      ],
    },
    {
      label: '&Edit',
      submenu: [
        { role: 'undo' }, { role: 'redo' }, sep, { role: 'cut' }, { role: 'copy' }, { role: 'paste' },
        { role: 'pasteAndMatchStyle' }, { role: 'selectAll' },
      ],
    },
    {
      label: '&Go',
      submenu: [
        // Same order as the number keys inside the office (NAV_ITEMS).
        go('Home', 'home', 'CmdOrCtrl+1'), go('Office', 'visual', 'CmdOrCtrl+2'), go('Library', 'vault', 'CmdOrCtrl+3'),
        go('Projects', 'projects', 'CmdOrCtrl+4'), go('Tasks', 'tasks', 'CmdOrCtrl+5'), sep, go('Chat', 'chat', 'CmdOrCtrl+J'), sep,
        { label: 'Find a command…', accelerator: 'CmdOrCtrl+K', click: () => on.send({ id: 'palette' }) },
      ],
    },
    {
      label: '&View',
      submenu: [
        { label: 'Day or night', accelerator: 'CmdOrCtrl+Shift+D', click: () => on.send({ id: 'night' }) }, sep,
        { role: 'resetZoom' }, { role: 'zoomIn' }, { role: 'zoomOut' }, sep,
        { role: 'togglefullscreen' }, sep, { role: 'reload' }, { role: 'toggleDevTools' },
      ],
    },
    { role: 'windowMenu' },
    {
      role: 'help',
      submenu: [
        { label: 'Keyboard shortcuts', accelerator: 'CmdOrCtrl+/', click: () => on.send({ id: 'shortcuts' }) },
        { label: 'Welcome window…', click: on.welcome },
        { label: 'Open logs folder', click: on.logs },
        { label: 'cafreso.com', click: () => shell.openExternal('https://cafreso.com') },
        ...(IS_MAC ? [] : [...on.updateItems(), { role: 'about' }]),
      ],
    },
  ]);
}

/** Electron shows nothing on a right click unless it is asked to. */
function addContextMenu(win) {
  win.webContents.on('context-menu', (_e, p) => {
    const wc = win.webContents;
    const can = p.editFlags;
    const items = [];
    if (p.misspelledWord) {
      for (const word of p.dictionarySuggestions.slice(0, 5)) items.push({ label: word, click: () => wc.replaceMisspelling(word) });
      if (!p.dictionarySuggestions.length) items.push({ label: 'No spelling suggestions', enabled: false });
      items.push({ label: 'Add to dictionary', click: () => wc.session.addWordToSpellCheckerDictionary(p.misspelledWord) }, { type: 'separator' });
    }
    if (/^https?:/i.test(p.linkURL)) {
      items.push({ label: 'Open link', click: () => shell.openExternal(p.linkURL) },
        { label: 'Copy link', click: () => clipboard.writeText(p.linkURL) }, { type: 'separator' });
    }
    if (p.mediaType === 'image' && p.hasImageContents) items.push({ label: 'Copy picture', click: () => wc.copyImageAt(p.x, p.y) }, { type: 'separator' });
    if (p.isEditable) {
      items.push({ role: 'cut', enabled: can.canCut }, { role: 'copy', enabled: can.canCopy },
        { role: 'paste', enabled: can.canPaste }, { role: 'selectAll' });
    } else if (p.selectionText.trim()) items.push({ role: 'copy' });
    while (items.length && items[items.length - 1].type === 'separator') items.pop();
    if (items.length) Menu.buildFromTemplate(items).popup({ window: win });
  });
}

/** Right click on the Dock icon (Mac) or the taskbar icon (Windows). */
function addIconMenus(on) {
  if (IS_MAC && app.dock) {
    app.dock.setMenu(Menu.buildFromTemplate([{ label: 'New job', click: () => on.send({ id: 'new-job' }) }]));
  } else if (process.platform === 'win32') {
    app.setUserTasks([{
      program: process.execPath, arguments: '--new-job', iconPath: process.execPath, iconIndex: 0,
      title: 'New job', description: 'Open CafresoHQ, ready for a new job',
    }]);
  }
}

module.exports = { appMenu, addContextMenu, addIconMenus };
