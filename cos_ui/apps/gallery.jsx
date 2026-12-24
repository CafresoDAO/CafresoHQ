/* Every building block on one page, for checking the look. Placeholder; the design piece owns it. */
import { registerApp } from '../kernel/apps.js';
import { Page, Button, Pill, Row } from '../design/ui.jsx';

function Gallery() {
  return <Page title="Building blocks"><Row wrap><Button kind="primary">Primary</Button><Button>Plain</Button><Pill tone="working" live>Working</Pill><Pill tone="asks">Needs your yes</Pill></Row></Page>;
}
registerApp({ id: 'gallery', name: 'Building blocks', hidden: true, component: Gallery });
