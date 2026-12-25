/* The office as it was before: every existing screen, in a window. The old
   office is its own page; it opens here untouched, and its Computer screen
   can be opened directly (#classic/computer) because that page reads its own
   address for it. */
import { useState } from 'react';
import { registerApp } from '../kernel/apps.js';
import { useLoad, useAction, api } from '../kernel/os.jsx';
import { Empty, Tabs, Row, Grow, Button, Toggle } from '../design/ui.jsx';
import { OfficeIcon, OutIcon } from '../shell/icons.jsx';
import './home.css';

const PLACES = [['', 'Office'], ['computer', 'Computer']];
const addressOf = (place) => '/hq.html' + (place === 'computer' ? '#computer' : '');

function Classic({ os, params }) {
  const first = (params || '').split('/')[0] === 'computer' ? 'computer' : '';
  const [place, setPlace] = useState(first);
  const [seen, setSeen] = useState(first);
  if (seen !== first) { setSeen(first); setPlace(first); }
  const front = useLoad(os.demo ? '' : '/cos/front');
  const [run, busy] = useAction();
  const oldFirst = !!front.data && front.data.front === 'office';
  const choose = (e) => { const want = e.target.checked ? 'office' : 'desktop'; run(() => api.post('/cos/front', { front: want }), want === 'office' ? 'The old office opens first from now on' : 'This desktop opens first from now on').then(front.reload); };
  if (os.demo) {
    return <div className="classic"><Empty title="Your office, as you know it">The pixel office, chat, projects, tasks and the terminal open in this window in the real app. Nothing about them changes.</Empty></div>;
  }
  return (
    <div className="classic">
      <Row gap={2} className="classic-bar">
        <Tabs tabs={PLACES} value={place} onChange={setPlace} />
        <Grow />
        <label className="classic-first"><Toggle label="Open this one first" checked={oldFirst} disabled={busy || !front.data} onChange={choose} /> <span>Open this one first</span></label>
        <Button small kind="ghost" icon={<OutIcon size={16} />} onClick={() => window.open(addressOf(place), '_blank', 'noopener')}>Open in its own tab</Button>
      </Row>
      <iframe key={place} title="The office as before" src={addressOf(place)} />
    </div>
  );
}
registerApp({ id: 'classic', name: 'Office', tab: 'The old office', icon: OfficeIcon, order: 95, component: Classic, size: { w: 1180, h: 760 },
  commands: (os) => [
    { id: 'office', title: 'Open the office as it was before', run: () => os.open('classic') },
    { id: 'computer', title: 'Open the old Computer screen', run: () => os.open('classic', 'computer') },
  ] });
