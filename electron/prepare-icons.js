/**
 * Puts the app icon where electron-builder looks for it: build/icon.png.
 *
 * electron-builder turns one 512x512 PNG into the .icns (Mac), .ico (Windows)
 * and the Linux icon set, so the brand icon in ../assets is all it needs.
 * make-icon.py (the older 256px placeholder) is only a fallback for a checkout
 * that lacks the asset.
 */
const fs = require('fs');
const path = require('path');
const { execFileSync } = require('child_process');

const src = path.resolve(__dirname, '..', 'assets', 'icon-512.png');
const outDir = path.join(__dirname, 'build');
const out = path.join(outDir, 'icon.png');

fs.mkdirSync(outDir, { recursive: true });
if (fs.existsSync(src)) {
  fs.copyFileSync(src, out);
  console.log(`OK  build/icon.png <- assets/icon-512.png`);
} else {
  console.warn('assets/icon-512.png missing, falling back to make-icon.py (256px, no Mac build)');
  for (const py of ['python3', 'python', 'py']) {
    try { execFileSync(py, ['make-icon.py'], { cwd: __dirname, stdio: 'inherit' }); process.exit(0); }
    catch (_) { /* try the next name */ }
  }
  process.exit(1);
}
