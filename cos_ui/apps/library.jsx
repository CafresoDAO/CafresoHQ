/* Library. Placeholder until the kit piece lands; its owner replaces this whole file. */
import { registerApp } from '../kernel/apps.js';
import { Page, Empty } from '../design/ui.jsx';

function LibraryApp() {
  return <Page title="Library"><Empty title="Being built">This part of the new HQ is on its way.</Empty></Page>;
}
registerApp({ id: 'library', name: 'Library', order: 50, component: LibraryApp });
