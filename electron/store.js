/**
 * What the desktop app remembers between runs: where its window was, and a
 * few switches. One small JSON file in the app's data folder. No Electron in
 * here, so it can be checked with plain node.
 */
'use strict';

const fs = require('fs');
const path = require('path');

const DEFAULTS = { window: null, background: '', notify: true, keepAwake: true, toldAboutTray: false };

class Store {
  constructor(file) {
    this.file = file;
    let was = {};
    try { was = JSON.parse(fs.readFileSync(file, 'utf8')); } catch (_) { /* first run, or damaged: defaults */ }
    this.data = { ...DEFAULTS, ...(was && typeof was === 'object' && !Array.isArray(was) ? was : {}) };
  }

  get(key) { return this.data[key]; }

  set(key, value) {
    this.data[key] = value;
    try {
      fs.mkdirSync(path.dirname(this.file), { recursive: true });
      // Written beside and moved over, so a power cut cannot leave half a file.
      fs.writeFileSync(`${this.file}.new`, JSON.stringify(this.data));
      fs.renameSync(`${this.file}.new`, this.file);
    } catch (_) { /* remembered for this run only */ }
  }
}

/**
 * Where to open the window. The saved place is used only when enough of it is
 * on a screen that is still plugged in to grab and move; the size is kept
 * either way, cut to fit the screen.
 */
function placeWindow(saved, workAreas, { width = 1280, height = 820 } = {}) {
  const ok = saved && ['width', 'height'].every(k => Number.isFinite(saved[k]) && saved[k] > 0);
  const size = ok ? { width: saved.width, height: saved.height } : { width, height };
  const fit = a => ({ width: Math.round(Math.min(size.width, a.width)), height: Math.round(Math.min(size.height, a.height)) });
  if (ok && Number.isFinite(saved.x) && Number.isFinite(saved.y)) {
    for (const a of workAreas) {
      const across = Math.min(saved.x + size.width, a.x + a.width) - Math.max(saved.x, a.x);
      // The title bar is what a person drags, so it has to be on the screen.
      if (across >= 120 && saved.y >= a.y - 8 && saved.y <= a.y + a.height - 60) {
        return { x: Math.round(saved.x), y: Math.round(saved.y), ...fit(a) };
      }
    }
  }
  return workAreas.length ? fit(workAreas[0]) : size;
}

/** Is a css colour (rgb or rgba, as a page reports it) dark? null: not a colour. */
function isDark(css) {
  const m = /^rgba?\((\d{1,3}), ?(\d{1,3}), ?(\d{1,3})(?:, ?1)?\)$/.exec(css || '');
  if (!m) return null;
  return 0.299 * m[1] + 0.587 * m[2] + 0.114 * m[3] < 128;
}

module.exports = { Store, placeWindow, isDark };
