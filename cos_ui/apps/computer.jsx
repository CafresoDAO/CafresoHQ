/* Computer. Placeholder until the machine piece lands; its owner replaces this whole file. */
import { registerApp } from '../kernel/apps.js';
import { Page, Empty } from '../design/ui.jsx';

function ComputerApp() {
  return <Page title="Computer"><Empty title="Being built">This part of the new HQ is on its way.</Empty></Page>;
}
registerApp({ id: 'computer', name: 'Computer', order: 90, component: ComputerApp });
