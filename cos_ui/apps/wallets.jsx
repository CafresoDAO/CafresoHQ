/* Wallets. Placeholder until the chain piece lands; its owner replaces this whole file. */
import { registerApp } from '../kernel/apps.js';
import { Page, Empty } from '../design/ui.jsx';

function WalletsApp() {
  return <Page title="Wallets"><Empty title="Being built">This part of the new HQ is on its way.</Empty></Page>;
}
registerApp({ id: 'wallets', name: 'Wallets', order: 70, component: WalletsApp });
