/**
 * build_ui_bundle.mjs — CafresoHQ UI build (replaces in-browser Babel).
 *
 * WHY: hq.html used to ship raw JSX + the full @babel/standalone compiler + the
 * React dev build from unpkg, transpiling ~1MB of JSX on the main thread on every
 * load. This script removes Babel entirely:
 *   1. Self-hosts the vendor UMD globals (React prod, ReactDOM prod, xterm, fit
 *      addon) from node_modules — drops the unpkg dependency.
 *   2. BUNDLES the app .jsx files into one IIFE chunk via a synthetic entry that
 *      imports each file. The files are real ES modules (named import/export
 *      between them); only late-bound runtime registries (window.CafresoHQGraph,
 *      window.CafresoHQMessages, toast/prompt hooks) and the vendor UMD globals
 *      still live on window. APP_FILES order is the entry's import order.
 *   3. BUNDLES the graph engine + analytics worker (npm imports: sigma/
 *      graphology) into their own IIFE chunks. Skipped when absent.
 *
 * Output: dist-ui/bundle/<name>-<hash>.{js,css} + dist-ui/manifest.json
 * The manifest drives placeholder substitution in hq.html (done by serve.py for
 * local/electron and by scripts/build_hq_ui.py for the asset canister).
 */
import { createHash } from 'node:crypto';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(__dirname, '..');

/* NODE PREFLIGHT — `## 405.`
   The README's prerequisite ("Node 18+") was never checked by anything. esbuild
   0.24.2 declares `engines.node >=18` and eslint declares its own floor, but npm
   treats `engines` as a WARNING unless `engine-strict` is set, so a tester on
   Node 16 got a clean-looking `npm install` and then an obscure failure from
   inside the bundler with nothing on screen naming Node. `.npmrc` now sets
   `engine-strict=true` so `npm install` refuses first; this guard is the second
   net, for anyone who runs the build script directly or copied node_modules in.

   The floor is read from package.json rather than hardcoded so there is exactly
   one place to raise it, and the comparison uses `process.version` (a plain
   string) so a test can drive the under-floor branch on any machine. */
function nodeFloorFromPackageJson() {
  try {
    const pkg = JSON.parse(fs.readFileSync(path.join(ROOT, 'package.json'), 'utf8'));
    const m = /(\d+)/.exec(String((pkg.engines || {}).node || ''));
    return m ? Number(m[1]) : 0;
  } catch { return 0; }
}
{
  const floor = nodeFloorFromPackageJson();
  const have = Number(/v?(\d+)/.exec(String(process.version))?.[1] ?? 0);
  if (floor && have && have < floor) {
    console.error(`[ui] Node ${process.version} is too old — CafresoHQ needs Node ${floor}+.`);
    console.error('[ui] The bundler (esbuild) and the linter both require it; on an older '
      + 'Node this build fails somewhere inside them with an error that never says so.');
    console.error(`[ui] Install Node ${floor} or newer from https://nodejs.org (or `
      + `\`nvm install ${floor} && nvm use ${floor}\`), then re-run: npm install && npm run build`);
    process.exit(1);
  }
}

/* DEPENDENCY PREFLIGHT — why esbuild is loaded dynamically below.
   dist-ui/ and node_modules/ are both gitignored, so a fresh clone has
   neither. Asking for hq.html then 500s with "HQ UI not built", and that
   page's own remedy is this script — which, when esbuild was a static
   top-level import, died during MODULE RESOLUTION, before a single line of
   the file ran, with a raw ERR_MODULE_NOT_FOUND stack that never says
   `npm install`. A new tester hit two dead ends before a pixel rendered,
   the second one being the app's own advice failing. The import moved
   behind a guard so this script can speak for itself. */
function depsMissing(what) {
  console.error(`[ui] ${what}`);
  console.error('[ui] Dependencies are not installed — this build reads esbuild and the '
    + 'vendor UMD files out of node_modules/, which is not in the repository.');
  console.error(`[ui] Run \`npm install\` in ${ROOT} first, then \`npm run build\`.`);
  process.exit(1);
}

const esbuild = await (async () => {
  try {
    return await import('esbuild');
  } catch (e) {
    const missing = e && (e.code === 'ERR_MODULE_NOT_FOUND'
      || /Cannot find (package|module)/.test(String(e.message || '')));
    if (missing) depsMissing('cannot load the bundler: package `esbuild` is not installed.');
    throw e;
  }
})();
const OUT = path.join(ROOT, 'dist-ui');
const BUNDLE = path.join(OUT, 'bundle');

const TARGET = ['es2019'];

// HQ app JSX files — ORDER IS LOAD-BEARING (mirrors the old hq.html script order).
const APP_FILES = [
  'tweaks-panel', 'sprites', 'claude-client', 'hq-runtime', 'ui',
  'modals', 'features', 'cooccur', 'cafreso-ecobar', 'views', 'missions', 'agent_runner', 'app',
];

// Vendor UMD globals copied verbatim from node_modules (each sets a window global:
// React / ReactDOM / Terminal / FitAddon — the same files unpkg served).
const VENDOR = [
  { name: 'react',     src: 'node_modules/react/umd/react.production.min.js' },
  { name: 'react-dom', src: 'node_modules/react-dom/umd/react-dom.production.min.js' },
  { name: 'xterm',     src: 'node_modules/xterm/lib/xterm.js' },
  { name: 'xterm-fit', src: 'node_modules/xterm-addon-fit/lib/xterm-addon-fit.js' },
];
const VENDOR_CSS = [
  { name: 'xterm-css', src: 'node_modules/xterm/css/xterm.css' },
];

// Phase-1 bundles (npm-importing). Built only if the entry file exists.
const ENGINE_BUNDLES = [
  { name: 'graph-engine',     entry: 'graph-engine.js',     key: 'graphEngine' },
  { name: 'analytics-worker', entry: 'analytics.worker.js', key: 'analyticsWorker' },
];

function shortHash(buf) {
  return createHash('sha256').update(buf).digest('hex').slice(0, 10);
}

function writeHashed(name, ext, content) {
  const hash = shortHash(content);
  const file = `${name}-${hash}.${ext}`;
  fs.writeFileSync(path.join(BUNDLE, file), content);
  return `bundle/${file}`;
}

async function bundleApp() {
  // Bundle the 11 HQ files into ONE IIFE. This is what the original
  // <script type="text/babel"> setup did implicitly: @babel/standalone executes
  // each script in an ISOLATED scope, so the files' top-level const/class names do
  // NOT share a global lexical env. Loading them as plain classic scripts would
  // collapse them into one shared scope and throw "already declared". A bundle
  // gives each module its own closure — matching Babel — while cross-file comms
  // stay via window.CafresoHQ* globals. React/ReactDOM/xterm are read as window
  // globals provided by the vendor UMD scripts loaded before this bundle.
  const entry = APP_FILES.map((n) => `import './${n}.jsx';`).join('\n');
  const r = await esbuild.build({
    stdin: { contents: entry, resolveDir: ROOT, loader: 'js', sourcefile: 'hq-entry.js' },
    bundle: true,
    format: 'iife',
    target: TARGET,
    jsx: 'transform',
    jsxFactory: 'React.createElement',
    jsxFragment: 'React.Fragment',
    loader: { '.jsx': 'jsx' },
    minify: true,                          // safe: one module graph, consistent renames
    sourcemap: false,
    legalComments: 'none',
    write: false,
  });
  return [writeHashed('hq-app', 'js', r.outputFiles[0].contents)];
}

function copyVendor() {
  const js = [];
  for (const v of VENDOR) {
    const abs = path.join(ROOT, v.src);
    if (!fs.existsSync(abs)) depsMissing(`vendor file missing: ${v.src}`);
    js.push(writeHashed(v.name, 'js', fs.readFileSync(abs)));
  }
  const css = [];
  for (const v of VENDOR_CSS) {
    const abs = path.join(ROOT, v.src);
    if (fs.existsSync(abs)) css.push(writeHashed(v.name, 'css', fs.readFileSync(abs)));
  }
  return { js, css };
}

// Public read-only graph viewer (Phase 2). Bundled to a FIXED name so the static
// graph-viewer.html can reference it without manifest injection. Small: sigma +
// graphology core only (no FA2 layout / analytics worker — all precomputed).
async function buildViewer() {
  const entry = path.join(ROOT, 'graph-viewer.js');
  if (!fs.existsSync(entry)) return null;
  const r = await esbuild.build({
    entryPoints: [entry], bundle: true, format: 'iife', target: TARGET,
    minify: true, sourcemap: false, write: false, legalComments: 'none',
    define: { 'process.env.NODE_ENV': '"production"' },
  });
  fs.writeFileSync(path.join(OUT, 'graph-viewer.js'), r.outputFiles[0].contents);
  return 'graph-viewer.js';
}

// The new HQ desktop (cos_ui/, docs/os/CONTRACTS.md). Its own page (cos.html)
// and its own bundle, React included, at fixed names like the graph viewer.
async function buildCos() {
  const entry = path.join(ROOT, 'cos_ui', 'index.jsx');
  if (!fs.existsSync(entry)) return null;
  // The terminal is a file of its own, fetched the first time one is opened.
  const r = await esbuild.build({
    entryPoints: { 'cos-shell': entry, 'cos-terminal': path.join(ROOT, 'cos_ui', 'apps', 'terminal_screen.js') },
    bundle: true, format: 'iife', target: TARGET, jsx: 'automatic', loader: { '.jsx': 'jsx', '.js': 'js', '.css': 'css' },
    minify: true, sourcemap: false, write: false, legalComments: 'none',
    outdir: OUT,
    define: { 'process.env.NODE_ENV': '"production"' },
  });
  for (const f of r.outputFiles) fs.writeFileSync(f.path, f.contents);
  return 'cos-shell.js';
}

async function buildEngines() {
  const result = {};
  for (const b of ENGINE_BUNDLES) {
    const entry = path.join(ROOT, b.entry);
    if (!fs.existsSync(entry)) { result[b.key] = null; continue; }
    const r = await esbuild.build({
      entryPoints: [entry],
      bundle: true,
      format: 'iife',
      target: TARGET,
      minify: true,
      sourcemap: false,
      define: { 'process.env.NODE_ENV': '"production"' },
      write: false,
      legalComments: 'none',
    });
    result[b.key] = writeHashed(b.name, 'js', r.outputFiles[0].contents);
  }
  return result;
}

async function build() {
  fs.rmSync(OUT, { recursive: true, force: true });
  fs.mkdirSync(BUNDLE, { recursive: true });

  const vendor = copyVendor();
  const app = await bundleApp();
  const engines = await buildEngines();
  const viewer = await buildViewer();
  await buildCos();

  const manifest = {
    vendor: vendor.js,
    vendorCss: vendor.css,
    app,
    graphEngine: engines.graphEngine,
    analyticsWorker: engines.analyticsWorker,
    viewer,
  };
  fs.writeFileSync(path.join(OUT, 'manifest.json'), JSON.stringify(manifest, null, 2));
  const total = vendor.js.length + vendor.css.length + app.length +
    (engines.graphEngine ? 1 : 0) + (engines.analyticsWorker ? 1 : 0);
  console.log(`[ui] built ${total} assets -> dist-ui/  (graphEngine=${!!engines.graphEngine})`);
  return manifest;
}

/* The same source set serve.py's staleness check walks (_ui_sources).
   Two implementations of one fact, in two languages — kept honest by
   scripts/test_the_bundle_says_when_it_is_stale.py, which runs both and
   requires them to agree on the file count. */
function listUiSources(root) {
  const skip = new Set(['node_modules', 'dist-ui', '.git', '__pycache__', '.dfx']);
  const out = [];
  const walk = (dir) => {
    let entries;
    try { entries = fs.readdirSync(dir, { withFileTypes: true }); } catch { return; }
    for (const e of entries) {
      if (e.isDirectory()) {
        if (!skip.has(e.name) && !e.name.startsWith('.')) walk(path.join(dir, e.name));
      } else if (e.name.endsWith('.jsx')
                 || e.name === 'graph-engine.js' || e.name === 'graph-canvas.js' || e.name === 'graph-brain.js' || e.name === 'analytics.worker.js') {
        out.push(path.join(dir, e.name));
      }
    }
  };
  walk(root);
  return out;
}

async function main() {
  await build();
  if (process.argv.includes('--watch')) {
    console.log('[ui] watching for changes…');
    // APP_FILES are BARRELS. Watching only those thirteen meant an edit to
    // any of the 45 .jsx files they import — modals/settings.jsx,
    // app/cast.jsx, essentially all the real UI code — never triggered a
    // rebuild, so --watch reported itself as watching while the browser
    // kept serving the previous build. The recursive watch below is the
    // actual dependency set; these stay listed because a named file is
    // still watched if the recursive watch is unavailable.
    const watched = new Set([
      ...APP_FILES.map((n) => path.join(ROOT, `${n}.jsx`)),
      ...ENGINE_BUNDLES.map((b) => path.join(ROOT, b.entry)),
    ]);
    let timer = null;
    const rebuild = () => {
      clearTimeout(timer);
      timer = setTimeout(() => {
        build().catch((e) => console.error('[ui] build error:', e.message));
      }, 120);
    };
    for (const f of watched) {
      try { fs.watch(f, rebuild); } catch { /* file may not exist yet */ }
    }
    // Recursive, so a change under modals/ or app/ is seen. `fname` is a
    // path relative to ROOT here, not a bare basename, which is why the
    // old non-recursive watch could not have matched them even if it had
    // been notified: a write inside modals/ surfaces as "modals", and
    // "modals".endsWith('.jsx') is false.
    const onChange = (_ev, fname) => {
      if (!fname) return;
      const f = String(fname);
      if (f.includes('node_modules') || f.includes('dist-ui')) return;
      if (f.endsWith('.jsx') || f === 'graph-engine.js' || f === 'graph-canvas.js' || f === 'graph-brain.js' || f === 'analytics.worker.js') rebuild();
    };
    try {
      fs.watch(ROOT, { recursive: true }, onChange);
    } catch {
      // Recursive watch is not available on every platform (Linux, notably).
      // Fall back to one watcher per directory that holds a source file, so
      // the blind spot does not silently come back.
      const dirs = new Set();
      for (const f of listUiSources(ROOT)) dirs.add(path.dirname(f));
      for (const d of dirs) {
        try { fs.watch(d, onChange); } catch { /* unreadable dir */ }
      }
      console.log(`[ui] recursive watch unavailable — watching ${dirs.size} directories`);
    }
  }
}

main().catch((e) => { console.error(e); process.exit(1); });
