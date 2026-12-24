/* Watch. Placeholder until the watch piece lands; its owner replaces this whole file. */
import { registerApp } from '../kernel/apps.js';
import { Page, Empty } from '../design/ui.jsx';

function WatchApp() {
  return <Page title="Watch"><Empty title="Being built">This part of the new HQ is on its way.</Empty></Page>;
}
registerApp({ id: 'watch', name: 'Watch', order: 30, component: WatchApp });
