/* Your AIs. Placeholder until the brains piece lands; its owner replaces this whole file. */
import { registerApp } from '../kernel/apps.js';
import { Page, Empty } from '../design/ui.jsx';

function BrainsApp() {
  return <Page title="Your AIs"><Empty title="Being built">This part of the new HQ is on its way.</Empty></Page>;
}
registerApp({ id: 'brains', name: 'Your AIs', order: 40, component: BrainsApp });
