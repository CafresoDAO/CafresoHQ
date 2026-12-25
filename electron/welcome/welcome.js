/* The welcome window's page: one screen. Connecting an AI and hiring happen
   in the office itself (ui/connect.jsx), where a real reply can be checked.
   Talks to the app only through the narrow window.cafreso bridge in
   preload.js. */
'use strict';

const api = window.cafreso;
const $ = sel => document.querySelector(sel);

$('#finish').addEventListener('click', () => api.finish());
$('#hosted').addEventListener('click', async () => {
  $('#hostedNote').hidden = !(await api.openHosted());
});
$('#atlogin').addEventListener('change', async e => {
  e.target.checked = !!(await api.setOpenAtLogin(e.target.checked));
});
$('#addMenu').addEventListener('click', async () => {
  const r = await api.addToMenu();
  $('#addMenu').disabled = !!r.ok;
  $('#addMenu').textContent = r.ok ? 'Added' : 'Try again';
  $('#menuNote').textContent = r.message;
});
document.addEventListener('keydown', e => {
  if (e.key === 'Escape') window.close();
});

api.state().then(s => {
  $('#trayword').textContent = s.trayWord;
  $('#atlogin').checked = !!s.openAtLogin;
  $('#loginRow').hidden = !s.canOpenAtLogin;
  $('#menuRow').hidden = !s.canAddToMenu;
  if (s.inMenu) { $('#addMenu').disabled = true; $('#addMenu').textContent = 'Added'; }
  $('#finish').focus({ preventScroll: true });
});
