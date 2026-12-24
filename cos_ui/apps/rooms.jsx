/* Rooms. Placeholder until the rooms piece lands; its owner replaces this whole file. */
import { registerApp } from '../kernel/apps.js';
import { Page, Empty } from '../design/ui.jsx';

function RoomsApp() {
  return <Page title="Rooms"><Empty title="Being built">This part of the new HQ is on its way.</Empty></Page>;
}
registerApp({ id: 'rooms', name: 'Rooms', order: 20, component: RoomsApp });
