/* Preview answers for the build piece (cos/build.py). */
import { demoEmit } from './index.js';

const now = Date.now(), hour = 3600000;
const files = {
  'ckBAT Pulse': {
    'README.md': '# ckBAT Pulse\n\nShows the ckBAT price and how many people hold it.\nReads only; it never moves tokens.\n',
    'backend/backend.did': 'service : {\n  latest : () -> (record { price : float64; holders : nat }) query;\n}\n',
    'backend/mops.toml': '[toolchain]\nmoc = "1.14.0"\n',
    'backend/src/main.mo': '// Keeps the last price, asked for once an hour.\npersistent actor {\n  var price : Float = 0.1842;\n  var holders : Nat = 4218;\n\n  public query func latest() : async { price : Float; holders : Nat } {\n    { price; holders };\n  };\n};\n',
    'web/app.js': "const box = document.querySelector('#price');\n\nasync function show() {\n  const { price, holders } = await backend.latest();\n  box.textContent = price.toFixed(4) + ' USD';\n  document.title = `${holders} holders`;\n}\nshow();\nsetInterval(show, 60000);  // once a minute\n",
    'web/index.html': '<!doctype html>\n<html lang="en">\n<title>ckBAT Pulse</title>\n<main>\n  <b id="price"></b>\n</main>\n<script type="module" src="app.js"></script>\n</html>\n',
  },
};
const list = [['ckBAT Pulse', true, 'app_ckbat', 2], ['ckUNI tracker', true, 'app_ckuni', 20], ['Cycles calculator', true, 'app_cycles', 300], ['Website', false, '', 0.1], ['Weekly note', false, '', 5]]
  .map(([name, icp, app, ago]) => ({ id: name.toLowerCase().replace(/\W+/g, '-'), name, path: '/home/you/Projects/' + name, kind: icp ? 'An app for the Internet Computer' : name === 'Website' ? 'A web page' : 'A folder', icp, app, changed: now - ago * hour }));
const of = (id) => list.find(p => p.id === id);
const filesOf = (p) => (files[p.name] = files[p.name] || { 'README.md': `# ${p.name}\n`, ...(p.kind === 'A folder' ? {} : { 'index.html': `<h1>${p.name}</h1>\n` }) });
const gone = { ok: false, error: 'That project is not in your folders any more.' };

export default {
  routes: {
    'GET /cos/build': () => ({ projects: list }),
    'POST /cos/build': ({ body }) => { const name = (body.name || '').trim(); const p = { id: 'new-' + list.length, name, path: '/home/you/Projects/' + name, kind: 'An app for the Internet Computer', icp: true, app: '', changed: Date.now() };
      list.unshift(p); demoEmit({ kind: 'app.made', text: 'You made the app ' + name }); return { project: p }; },
    'GET /cos/build/<id>': ({ params }) => { const p = of(params.id); if (!p) return gone;
      return { project: p, files: Object.entries(filesOf(p)).map(([path, t]) => ({ path, size: t.length })), more: false, preview: p.kind === 'A folder' ? '' : 'preview' }; },
    'GET /cos/build/<id>/file': ({ params, query }) => { const p = of(params.id); if (!p) return gone; const text = filesOf(p)[query.path];
      return text === undefined ? { ok: false, error: 'That file is not there any more.' } : { path: query.path, text, size: text.length, hash: 'h' + text.length }; },
    'POST /cos/build/<id>/file': ({ params, body }) => { const p = of(params.id); if (!p) return gone; filesOf(p)[body.path] = body.text;
      demoEmit({ kind: 'project.saved', text: `You saved ${body.path} in ${p.name}` }); return { path: body.path, hash: 'h' + body.text.length }; },
  },
};
