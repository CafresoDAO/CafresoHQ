// Signs the Mac app with a local ("ad-hoc") signature when there is no Developer ID certificate.
//
// electron-builder 25 skips signing when it has no certificate, even with `identity: "-"`. The app
// is then left with Electron's own signature, which no longer matches its contents, and macOS calls
// a downloaded copy "damaged" and offers only the Trash. With a whole signature it shows the
// ordinary "could not verify" step, which System Settings > Privacy & Security can allow.
//
// Runs as electron-builder's afterPack hook, before the .dmg and .zip are made. With a certificate
// (CSC_LINK) it does nothing and electron-builder signs as usual.
const { execFileSync } = require('node:child_process');
const path = require('node:path');

exports.default = async function adhocSign({ electronPlatformName, appOutDir, packager }) {
  if (electronPlatformName !== 'darwin' || process.env.CSC_LINK) return;
  const app = path.join(appOutDir, `${packager.appInfo.productFilename}.app`);
  execFileSync('codesign', ['--force', '--deep', '--sign', '-', app], { stdio: 'inherit' });
  execFileSync('codesign', ['--verify', '--deep', '--strict', app], { stdio: 'inherit' });
  console.log(`  • signed ad hoc and verified  ${app}`);
};
