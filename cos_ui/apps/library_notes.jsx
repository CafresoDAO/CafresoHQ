/* Whole notes: reading one, and the list of them. Backend: cos/kit_notes.py. */
import { useState } from 'react';
import { Avatar, Button, Hint, Label, ago } from '../design/ui.jsx';

/* A note as a person reads it: headings, lists, bold, code and links to other
   notes. It makes elements, never HTML from the note's text. */
function words(text, onLink, key) {
  const out = [], re = /\[\[([^\]|#]+)(?:#[^\]|]*)?(?:\|([^\]]*))?\]\]|`([^`]+)`|\*\*([^*]+)\*\*|\[([^\]]+)\]\((https?:\/\/[^)\s]+)\)/g;
  let at = 0, m;
  while ((m = re.exec(text))) {
    if (m.index > at) out.push(text.slice(at, m.index));
    const k = key + '.' + m.index;
    if (m[1]) out.push(onLink ? <button key={k} type="button" className="library-link" onClick={() => onLink(m[1].trim())}>{m[2] || m[1]}</button> : <b key={k}>{m[2] || m[1]}</b>);
    else if (m[3]) out.push(<code key={k}>{m[3]}</code>);
    else if (m[4]) out.push(<b key={k}>{m[4]}</b>);
    else out.push(<a key={k} href={m[6]} target="_blank" rel="noopener noreferrer">{m[5]}</a>);
    at = m.index + m[0].length;
  }
  if (at < text.length) out.push(text.slice(at));
  return out;
}
export function ReadNote({ text, title, onLink }) {
  const out = [], lines = String(text || '').split('\n');
  let para = [], list = [], code = null;
  const flush = () => {
    if (para.length) out.push(<p key={out.length}>{words(para.join(' '), onLink, 'p' + out.length)}</p>);
    if (list.length) out.push(<ul key={out.length}>{list.map((l, i) => <li key={i}>{words(l, onLink, 'l' + i)}</li>)}</ul>);
    para = []; list = [];
  };
  lines.forEach((l) => {
    if (/^\s*```/.test(l)) { if (code) { out.push(<pre key={out.length}>{code.join('\n')}</pre>); code = null; } else { flush(); code = []; } return; }
    if (code) { code.push(l); return; }
    const h = /^(#{1,6})\s+(.*)$/.exec(l), li = /^\s*(?:[-*+]|\d+[.)])\s+(.*)$/.exec(l);
    if (h) { flush(); if (!(out.length === 0 && title && h[2].trim().toLowerCase() === title.toLowerCase())) out.push(<h4 key={out.length}>{words(h[2], onLink, 'h' + out.length)}</h4>); } else if (li) { if (para.length) flush(); list.push(li[1]); } else if (!l.trim()) flush();
    else if (list.length) list[list.length - 1] += ' ' + l.trim(); else para.push(l.trim());
  });
  if (code) out.push(<pre key={out.length}>{code.join('\n')}</pre>);
  flush();
  return <div className="library-read">{out}</div>;
}

/* The notes in one memory, or everyone's, newest first. */
export function Pages({ pages, onOpen, nameOf }) {
  const [show, setShow] = useState(12);
  if (!pages || !pages.length) return null;
  return (
    <section>
      <Label>Notes</Label>
      <ul className="library-facts">{pages.slice(0, show).map(p => (
        <li key={p.who + p.path} className="library-fact">
          <button type="button" className="library-fact-head" onClick={() => onOpen(p)}>
            {p.by && p.by !== 'person' ? <Avatar name={p.by} size={26} /> : <span className="library-you" aria-hidden="true">{p.by ? 'You' : '…'}</span>}
            <span className="c-grow"><b>{p.title}</b><span className="library-page-start">{p.start}</span>
              <small>{[nameOf && nameOf(p.who), p.by === 'person' ? 'You' : p.by, p.at ? ago(p.at) : '', p.words + (p.words === 1 ? ' word' : ' words')].filter(Boolean).join(', ')}</small></span>
          </button>
        </li>
      ))}</ul>
      {pages.length > show ? <Button small onClick={() => setShow(show + 40)}>Show more notes</Button> : null}
      <Hint>A coworker is reminded of the parts of a note that a job is about, and can open all of it.</Hint>
    </section>
  );
}
