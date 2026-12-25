/* The apps on the HQ desktop. Each app file calls registerApp once.

   registerApp({
     id: 'rooms',                 // also its address: #rooms, #rooms/<anything>
     name: 'Rooms',               // on screen
     tab: 'Rooms',                // optional: its tab in the place it belongs to
     icon: RoomsIcon,             // a component drawing a 24x24 svg in currentColor
     order: 30,                   // place in the dock, low first
     component: RoomsApp,         // gets { params, os }
     hidden: false,               // true keeps it out of the dock
     size: { w: 920, h: 640 },    // its window when first opened
     badge: (state) => 0,         // optional: a count on its icon, from useOS state
     commands: (os) => [{ id, title, hint, run }],   // optional: for the command bar
     summary: SummaryCard,        // optional: a small card for Home, gets { os }
   }) */
const apps = new Map();
const waiting = new Set();

export function registerApp(app) {
  if (!app || !app.id || !app.component) throw new Error('an app needs an id and a component');
  apps.set(app.id, { order: 100, size: { w: 920, h: 640 }, ...app });
  waiting.forEach(fn => fn());
}
export const allApps = () => [...apps.values()].sort((a, b) => a.order - b.order);
export const dockApps = () => allApps().filter(a => !a.hidden);
/* The few places on the dock. Each holds the apps that belong together, and
   its window has a tab for each. An app keeps its own address (#rooms), so
   nothing that opens one has to know where it lives. */
const PLACES = [
  { id: 'home', apps: ['home'] },
  { id: 'work', apps: ['work', 'rooms', 'watch'] },
  { id: 'library', apps: ['library'] },
  { id: 'build', apps: ['build', 'online', 'wallets'] },
  { id: 'settings', name: 'Settings', apps: ['brains', 'trust', 'computer', 'classic'] },
];
export function places() {
  const known = new Set(PLACES.flatMap(p => p.apps));
  const all = PLACES.map(p => ({ ...p, apps: p.apps.map(id => apps.get(id)).filter(a => a && !a.hidden) })).filter(p => p.apps.length)
    .map(p => ({ ...p, name: p.name || p.apps[0].name, icon: p.id === 'settings' ? undefined : p.apps[0].icon }));
  return all.concat(allApps().filter(a => !a.hidden && !known.has(a.id)).map(a => ({ id: a.id, name: a.name, icon: a.icon, apps: [a] })));
}
export const placeWith = (id) => places().find(p => p.apps.some(a => a.id === id));
export const appById = (id) => apps.get(id);
export const onAppsChanged = (fn) => { waiting.add(fn); return () => waiting.delete(fn); };
