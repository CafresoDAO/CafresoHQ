/* Trust. Placeholder until the trust piece lands; its owner replaces this whole file. */
import { registerApp } from '../kernel/apps.js';
import { Page, Empty } from '../design/ui.jsx';

function TrustApp() {
  return <Page title="Trust"><Empty title="Being built">This part of the new HQ is on its way.</Empty></Page>;
}
registerApp({ id: 'trust', name: 'Trust', order: 80, component: TrustApp });
