/* Home: say what you want done, see who is working, answer what waits. */
import { registerApp, dockApps } from '../kernel/apps.js';
import { Page, Card, Stack, Row, Grow, Label, Hint, Avatar, ago } from '../design/ui.jsx';
import { DoorCard } from '../shell/shell.jsx';

function Home({ os }) {
  const cards = dockApps().filter(a => a.summary);
  return (
    <Page title="Good to see you" sub="Your coworkers, their rooms and what needs you, in one place.">
      {os.doors.length ? <Stack gap={2}><Label>Needs your yes</Label>{os.doors.map(d => <DoorCard key={d.id} door={d} os={os} />)}</Stack> : null}
      <div style={{ display: 'grid', gap: 'var(--s-3)', gridTemplateColumns: 'repeat(auto-fill, minmax(280px, 1fr))' }}>
        {cards.map(a => { const S = a.summary; return <Card key={a.id} onPress={() => os.open(a.id)}><Stack gap={2}><Label>{a.name}</Label><S os={os} /></Stack></Card>; })}
      </div>
      <Stack gap={2}>
        <Label>Lately</Label>
        {os.events.slice(-8).reverse().map(e => (
          <Row key={e.id} gap={2}>{e.coworker ? <Avatar name={e.coworker} size={22} /> : null}<Grow>{e.text}</Grow><Hint>{ago(e.at)}</Hint></Row>
        ))}
        {!os.events.length ? <Hint>Nothing has happened yet today.</Hint> : null}
      </Stack>
    </Page>
  );
}
const HomeIcon = () => <svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round"><path d="M4 11.5 12 5l8 6.5V19a1 1 0 0 1-1 1h-4v-5h-6v5H5a1 1 0 0 1-1-1Z" /></svg>;
registerApp({ id: 'home', name: 'Home', icon: HomeIcon, order: 0, component: Home, badge: (os) => os.doors.length });
