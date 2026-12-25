/**
 * The one door between the office page and the desktop app.
 *
 * The office shows words written by AIs, so the page gets no Node, no files
 * and no raw IPC: it can say it is ready and how it looks, and it can hear
 * menu choices. main.js checks that every message comes from the office's own
 * address. Not loaded into frames or into windows the office opens.
 */
'use strict';

const { contextBridge, ipcRenderer } = require('electron');

contextBridge.exposeInMainWorld('cafresoDesktop', {
  platform: process.platform,
  /** Menu, tray and notification choices: { id, ... }. Returns "stop". */
  onCommand(fn) {
    const hear = (_e, command) => fn(command);
    ipcRenderer.on('office:command', hear);
    ipcRenderer.send('office:listening');
    return () => ipcRenderer.removeListener('office:command', hear);
  },
  /** The page's background colour, so the window frame can match it. */
  look(background) { ipcRenderer.send('office:look', String(background)); },
});

// hq.html says when the office is on screen. Wait for its typefaces too
// (served by the office, so a moment), or the first look changes shape.
window.addEventListener('cafresohq:ready', () => {
  Promise.race([document.fonts.ready, new Promise(r => setTimeout(r, 400))])
    .then(() => ipcRenderer.send('office:ready'));
}, { once: true });
