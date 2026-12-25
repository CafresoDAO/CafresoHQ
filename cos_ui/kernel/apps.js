/* The apps on the HQ desktop. Each app file calls registerApp once.

   registerApp({
     id: 'rooms',                 // also its address: #rooms, #rooms/<anything>
     name: 'Rooms',               // on screen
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
export const appById = (id) => apps.get(id);
export const onAppsChanged = (fn) => { waiting.add(fn); return () => waiting.delete(fn); };
