/* Work. Placeholder until the runtime piece lands; its owner replaces this whole file. */
import { registerApp } from '../kernel/apps.js';
import { Page, Empty } from '../design/ui.jsx';

function WorkApp() {
  return <Page title="Work"><Empty title="Being built">This part of the new HQ is on its way.</Empty></Page>;
}
registerApp({ id: 'work', name: 'Work', order: 10, component: WorkApp });
