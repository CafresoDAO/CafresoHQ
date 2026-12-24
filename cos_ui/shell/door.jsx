/* A card that asks for the person's yes. The same card everywhere: Home, the
   notification centre, any app. Only the person's own press answers it. */
import { useState } from 'react';
import { Button, Avatar, Pill, Row, Grow, Hint, ago, money } from '../design/ui.jsx';
import { DoorKindIcon } from './icons.jsx';

/* kind -> [what it is called, what a yes does, what the yes button says] */
export const DOOR_WORDS = {
  keep: ['Keep changes', 'A yes copies these changes out of the room into your real files.', 'Yes, keep them'],
  publish: ['Put online', 'A yes puts this where other people can open it.', 'Yes, put it online'],
  send: ['Send', 'A yes sends this out of the office.', 'Yes, send it'],
  spend: ['Spend', 'A yes spends this money. Money is always asked.', 'Yes, spend it'],
  install: ['Change this computer', 'A yes changes your real computer, not only the room.', 'Yes, change it'],
  reach: ['Use the internet', 'A yes lets the room reach further out than it is allowed to now.', 'Yes, allow it'],
  share: ['Share', 'A yes hands this to the coworker to use.', 'Yes, share it'],
  takeover: ['Take over', 'A yes lets someone else drive this room.', 'Yes, allow it'],
};

export function DoorCard({ door, os }) {
  const [busy, setBusy] = useState('');
  const go = async (allow) => { setBusy(allow ? 'yes' : 'no'); await os.answer(door, allow); setBusy(''); };
  const [what, means, yes] = DOOR_WORDS[door.kind] || ['Asks', 'A yes lets this out of the room.', 'Yes'];
  const who = door.coworker || 'A coworker';
  return (
    <article className="sh-door" data-door={door.kind} aria-label={who + ' asks: ' + door.title}>
      <Row gap={2}>
        <Avatar name={who} size={28} />
        <Grow><strong>{who}</strong> <span className="c-hint">asks · {ago(door.at * 1000)}</span></Grow>
        <Pill tone="asks"><DoorKindIcon kind={door.kind} size={13} />{what}</Pill>
      </Row>
      <div className="sh-door-title">{door.title}</div>
      {door.amount != null ? <div className="sh-door-amount">{money(Number(door.amount), door.currency || 'USD')}</div> : null}
      {door.detail ? <p className="sh-door-detail">{door.detail}</p> : null}
      {door.target ? <Hint>To: {door.target}</Hint> : null}
      <Hint>{means}</Hint>
      <Row gap={2} wrap className="sh-door-act">
        {door.room && os.has('rooms') ? <Button small kind="ghost" onClick={() => os.open('rooms', door.room)}>Look first</Button> : null}
        <Grow />
        <Button small disabled={!!busy} onClick={() => go(false)}>{busy === 'no' ? 'Saying no…' : 'No'}</Button>
        <Button small kind="primary" disabled={!!busy} onClick={() => go(true)}>{busy === 'yes' ? 'Saying yes…' : yes}</Button>
      </Row>
    </article>
  );
}
