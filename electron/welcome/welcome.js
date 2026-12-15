/* The welcome window's page. Talks to the app only through the narrow
   window.cafreso bridge in preload.js. */
'use strict';

const api = window.cafreso;
const $ = sel => document.querySelector(sel);
const $$ = sel => Array.from(document.querySelectorAll(sel));
let step = 1;
let state = null;

function show(n) {
  step = n;
  for (const s of $$('section.step')) s.hidden = Number(s.dataset.step) !== n;
  for (const li of $$('.steps li')) {
    const k = Number(li.dataset.step);
    if (k === n) li.setAttribute('aria-current', 'step'); else li.removeAttribute('aria-current');
    li.classList.toggle('done', k < n);
  }
  const h = $(`section.step[data-step="${n}"] h1`);
  if (h) { h.tabIndex = -1; h.focus({ preventScroll: true }); }
  if (n === 2 && !$('#brains').dataset.loaded) loadBrains();
}

function renderBrains(list) {
  const ul = $('#brains');
  ul.textContent = '';
  ul.setAttribute('aria-busy', 'false');
  ul.dataset.loaded = '1';
  if (!list.length || list.every(b => b.ready === null)) {
    const li = document.createElement('li');
    li.className = 'muted';
    li.textContent = 'The office could not check right now. It will look again when it opens.';
    ul.appendChild(li);
    ul.hidden = false;
    $('#none').hidden = true;
    return;
  }
  // Ready brains get a row each; the rest are one quiet line, so a machine
  // with nothing installed yet is not greeted by a wall of "Not found".
  const found = list.filter(b => b.ready);
  for (const b of found) {
    const li = document.createElement('li');
    li.className = 'ready';
    const dot = document.createElement('span');
    dot.className = 'dot ok';
    dot.setAttribute('aria-hidden', 'true');
    const name = document.createElement('span');
    const strong = document.createElement('strong');
    strong.textContent = b.name;
    name.append(strong, document.createTextNode(` · ${b.what}`));
    const st = document.createElement('span');
    st.className = 'state';
    st.textContent = 'Ready';
    li.append(dot, name, st);
    ul.appendChild(li);
  }
  ul.hidden = found.length === 0;
  const absent = list.filter(b => !b.ready && !b.cloud).map(b => b.name);
  $('#absent').textContent = found.length && absent.length ? `Not on this computer: ${absent.join(', ')}.` : '';
  const ready = list.filter(b => b.ready);
  $('#none').hidden = ready.length > 0;
  $('#brainline').textContent = ready.length
    ? `${ready.length === 1 ? ready[0].name + ' is' : ready.length + ' brains are'} ready. You will pick which one each coworker uses when you hire them at the front desk.`
    : '';
}

async function loadBrains() {
  const ul = $('#brains');
  ul.setAttribute('aria-busy', 'true');
  const btn = $('#recheck');
  btn.disabled = true;
  btn.textContent = 'Checking…';
  try {
    renderBrains(await api.brains());
  } finally {
    btn.disabled = false;
    btn.textContent = 'Check again';
  }
}

function fill(s) {
  state = s;
  $('#address').textContent = s.address;
  for (const el of [$('#trayword'), ...$$('.trayword')]) el.textContent = s.trayWord;
  $('#atlogin').checked = !!s.openAtLogin;
  $('#atlogin').closest('label').hidden = !s.canOpenAtLogin;
  $('#menuRow').hidden = !s.canAddToMenu;
  if (s.inMenu) { $('#addMenu').disabled = true; $('#addMenu').textContent = 'Added'; }
  if (!s.portFoundByShell) {
    $('#portNote').textContent = ` This office is on port ${s.port}: type ${s.port} once in the custom port box and press Connect.`;
  }
}

$$('[data-next]').forEach(b => b.addEventListener('click', () => show(step + 1)));
$$('[data-back]').forEach(b => b.addEventListener('click', () => show(step - 1)));
$$('[data-open]').forEach(b => b.addEventListener('click', () => api.open(b.dataset.open)));
$('#recheck').addEventListener('click', loadBrains);
$('#atlogin').addEventListener('change', async e => {
  e.target.checked = !!(await api.setOpenAtLogin(e.target.checked));
});
$('#addMenu').addEventListener('click', async () => {
  const r = await api.addToMenu();
  $('#addMenu').disabled = !!r.ok;
  $('#addMenu').textContent = r.ok ? 'Added' : 'Try again';
  $('#menuNote').textContent = r.message;
});
$('#finish').addEventListener('click', () => api.finish());
document.addEventListener('keydown', e => {
  if (e.key === 'Escape') api.finish();
});

api.state().then(fill);
