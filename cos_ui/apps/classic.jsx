/* The office as it was before: every existing screen, in a window. The old
   office is its own page; it opens here untouched, and its Computer screen
   can be opened directly (#classic/computer) because that page reads its own
   address for it. */
import { useState } from 'react';
import { registerApp } from '../kernel/apps.js';
import { Empty, Tabs, Row, Grow, Button } from '../design/ui.jsx';
import { OfficeIcon, OutIcon } from '../shell/icons.jsx';
import './home.css';

const PLACES = [['', 'Office'], ['computer', 'Computer']];
const addressOf = (place) => '/hq.html' + (place === 'computer' ? '#computer' : '');

function Classic({ os, params }) {
  const first = (params || '').split('/')[0] === 'computer' ? 'computer' : '';
  const [place, setPlace] = useState(first);
  const [seen, setSeen] = useState(first);
  if (seen !== first) { setSeen(first); setPlace(first); }
  if (os.demo) {
    return <div className="classic"><Empty title="Your office, as you know it">The pixel office, chat, projects, tasks and the terminal open in this window in the real app. Nothing about them changes.</Empty></div>;
  }
  return (
    <div className="classic">
      <Row gap={2} className="classic-bar">
        <Tabs tabs={PLACES} value={place} onChange={setPlace} />
        <Grow />
        <Button small kind="ghost" icon={<OutIcon size={16} />} onClick={() => window.open(addressOf(place), '_blank', 'noopener')}>Open in its own tab</Button>
      </Row>
      <iframe key={place} title="The office as before" src={addressOf(place)} />
    </div>
  );
}
registerApp({ id: 'classic', name: 'Office', icon: OfficeIcon, order: 95, component: Classic, size: { w: 1180, h: 760 },
  commands: (os) => [
    { id: 'office', title: 'Open the office as it was before', run: () => os.open('classic') },
    { id: 'computer', title: 'Open the old Computer screen', run: () => os.open('classic', 'computer') },
  ] });
