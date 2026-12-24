/* The office as it was before: every existing screen, in a window. */
import { registerApp } from '../kernel/apps.js';
import { Page, Empty } from '../design/ui.jsx';

function Classic({ os }) {
  if (os.demo) return <Page title="Office"><Empty title="Your office, as before">The pixel office, chat, projects and terminal open here in the real app.</Empty></Page>;
  return <iframe title="Office" src="/hq.html" style={{ border: 0, width: '100%', height: '100%' }} />;
}
registerApp({ id: 'classic', name: 'Office', order: 95, component: Classic });
