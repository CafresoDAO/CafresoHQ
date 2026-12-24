/* Online. Placeholder until the chain piece lands; its owner replaces this whole file. */
import { registerApp } from '../kernel/apps.js';
import { Page, Empty } from '../design/ui.jsx';

function OnlineApp() {
  return <Page title="Online"><Empty title="Being built">This part of the new HQ is on its way.</Empty></Page>;
}
registerApp({ id: 'online', name: 'Online', order: 60, component: OnlineApp });
