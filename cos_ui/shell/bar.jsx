/* The command bar (Ctrl or Cmd K): open an app, run a command, or, the main
   act of the product, say what you want done and give it to a coworker.
   Everything works from the keyboard alone. */
import { useEffect, useMemo, useRef, useState } from 'react';
import { allApps } from '../kernel/apps.js';
import { Avatar, Button, Banner, Hint, Toggle, Row, Grow } from '../design/ui.jsx';
import { stored, store } from './store.js';
import { SearchIcon, SendIcon, BackIcon, ClockIcon, RoomIcon, DoorIcon, LetterIcon, TileIcon, DeskIcon, SunIcon } from './icons.jsx';

const recent = () => stored('recent', []);
export function remember(entry) {
  const same = (a) => (entry.ask ? a.ask === entry.ask : a.id === entry.id);
  store('recent', [entry].concat(recent().filter(a => !same(a))).slice(0, 8));
}

/* Who takes the job, and whether it works in a room of its own. Shared by
   the command bar and by Home. value = { coworker: '' | name, room: bool } */
export function GiveOptions({ os, value, onChange, name = 'who' }) {
  const people = os.people || [];
  const pick = (coworker) => onChange({ ...value, coworker });
  return (
    <div className="sh-give-opts">
      <div className="sh-who" role="radiogroup" aria-label="Who should do it">
        {[{ name: '' }].concat(people).map(p => (
          <label key={p.name || 'anyone'} className={'sh-who-one' + (value.coworker === p.name ? ' on' : '')}>
            <input type="radio" name={name} checked={value.coworker === p.name} onChange={() => pick(p.name)} />
            {p.name ? <Avatar name={p.name} size={20} /> : null}
            <span>{p.name || 'Whoever is free'}</span>
            {p.name && p.state === 'working' ? <i className="c-dot live sh-who-busy" title="Working on something now" /> : null}
          </label>
        ))}
      </div>
      <label className="sh-room-opt">
        <Toggle label="In its own room" checked={value.room} onChange={e => onChange({ ...value, room: e.target.checked })} />
        <span><strong>In its own room</strong>
          <span className="c-hint">{value.room
            ? ' It works on a copy of your project. Nothing leaves the room without your yes.'
            : ' It works straight in your real files, and still asks before it changes them.'}</span></span>
      </label>
    </div>
  );
}

const score = (c, words, q) => {
  const title = c.title.toLowerCase(), all = (c.title + ' ' + (c.hint || '') + ' ' + (c.words || '')).toLowerCase();
  if (!words.every(w => all.includes(w))) return 0;
  if (title.startsWith(q)) return 4;
  if (title.replace(/^open /, '').startsWith(q)) return 3.5;
  if (words.every(w => title.split(/\s+/).some(t => t.startsWith(w)))) return 3;
  return title.includes(q) ? 2 : 1;
};

export function CommandBar({ os, wm, onClose, startText = '', onTray, onKeys }) {
  const [q, setQ] = useState(startText);
  const [at, setAt] = useState(0);
  const [stage, setStage] = useState('find');           // find | give
  const [opts, setOpts] = useState(() => ({ coworker: '', room: true }));
  const [sending, setSending] = useState(false);
  const [problem, setProblem] = useState('');
  const input = useRef(null);
  const list = useRef(null);
  useEffect(() => { if (input.current) input.current.focus(); }, [stage]);

  const commands = useMemo(() => {
    const out = [];
    for (const a of allApps()) {
      if (a.id === 'home') out.push({ id: 'open:home', title: 'Show Home', hint: 'Desk', icon: a.icon, run: () => os.open('home') });
      else out.push({ id: 'open:' + a.id, title: 'Open ' + a.name, hint: 'App', icon: a.icon, name: a.name, quiet: a.hidden, run: () => os.open(a.id) });
    }
    for (const a of allApps()) {
      if (!a.commands) continue;
      try { for (const c of a.commands(os) || []) out.push({ hint: a.name, icon: a.icon, name: a.name, ...c, id: a.id + ':' + c.id }); } catch { /* one app's list never breaks the bar */ }
    }
    for (const d of os.doors) out.push({ id: 'door:' + d.id, title: 'Answer: ' + d.title, hint: (d.coworker || 'A coworker') + ' asks', iconEl: <DoorIcon />, needs: true, run: onTray });
    for (const p of os.people || []) if (p.state === 'working' || p.state === 'asks') out.push({ id: 'who:' + p.name, title: 'See what ' + p.name + ' is doing', hint: p.title || 'Coworker', iconEl: <Avatar name={p.name} size={20} />, quiet: true, run: () => os.open('work', p.job) });
    const showing = wm.wins.filter(w => !w.min).length;
    if (!os.phone) {
      if (wm.wins.length > 1) out.push({ id: 'tile', title: 'Tile the open windows side by side', hint: 'Windows', iconEl: <TileIcon />, words: 'arrange split grid', run: () => os.tile() });
      const trio = ['work', 'rooms', 'watch'].filter(id => allApps().some(a => a.id === id));
      if (trio.length > 1) out.push({ id: 'tile:trio', title: 'Put ' + trio.map(id => allApps().find(a => a.id === id).name).join(', ').replace(/, ([^,]*)$/, ' and $1') + ' side by side', hint: 'Windows', iconEl: <TileIcon />, words: 'tile arrange split', quiet: true, run: () => os.tile(trio) });
      if (wm.front) {
        out.push({ id: 'win:left', title: 'Move this window to the left half', hint: 'Windows', iconEl: <TileIcon />, quiet: true, words: 'snap', run: () => wm.snap(wm.front.id, 'left') });
        out.push({ id: 'win:right', title: 'Move this window to the right half', hint: 'Windows', iconEl: <TileIcon />, quiet: true, words: 'snap', run: () => wm.snap(wm.front.id, 'right') });
        out.push({ id: 'win:max', title: 'Fill the desk with this window', hint: 'Windows', iconEl: <TileIcon />, quiet: true, words: 'maximise maximize full', run: () => wm.snap(wm.front.id, 'max') });
        out.push({ id: 'win:close', title: 'Close this window', hint: 'Windows', iconEl: <TileIcon />, quiet: true, run: () => os.close(wm.front.id) });
      }
      if (showing) out.push({ id: 'desk', title: 'Show the desk', hint: 'Windows', iconEl: <DeskIcon />, quiet: true, words: 'minimise all hide', run: () => os.open('home') });
    }
    const dark = document.documentElement.dataset.theme === 'dark';
    out.push({ id: 'theme', title: dark ? 'Turn the lights on' : 'Turn the lights down', hint: 'Look', iconEl: <SunIcon />, words: 'dark light theme night', run: () => os.setTheme(dark ? 'light' : 'dark') });
    if (os.theme !== 'auto') out.push({ id: 'theme:auto', title: 'Let the lights follow this computer', hint: 'Look', iconEl: <SunIcon />, quiet: true, words: 'dark light theme auto', run: () => os.setTheme('auto') });
    if (!os.phone && onKeys) out.push({ id: 'keys', title: 'Show the keyboard shortcuts', hint: 'Help', quiet: true, words: 'keys help how windows snap', run: onKeys });
    out.push({ id: 'tray', title: 'Open notifications', hint: 'Office', quiet: true, words: 'history happened bell', run: onTray });
    return out;
  }, [os, wm, onTray, onKeys]);

  const text = q.trim();
  const words = text.toLowerCase().split(/\s+/).filter(Boolean);
  const rows = useMemo(() => {
    const ask = text ? { id: 'ask', ask: true, title: text, hint: 'Give it to a coworker' } : null;
    if (!text) {
      const seen = recent().map(r => (r.ask ? { id: 'again:' + r.ask, ask: true, again: true, title: r.ask, coworker: r.coworker || '', hint: r.coworker ? 'Asked ' + r.coworker : 'Asked before' }
        : commands.find(c => c.id === r.id))).filter(Boolean).map(c => ({ ...c, section: 'Lately' }));
      const needs = commands.filter(c => c.needs).map(c => ({ ...c, section: 'Needs you' }));
      const ids = new Set(seen.map(c => c.id).concat(needs.map(c => c.id)));
      const rest = commands.filter(c => !c.quiet && !ids.has(c.id)).map(c => ({ ...c, section: 'Go to' }));
      return needs.concat(seen, rest);
    }
    const scored = commands.map(c => [score(c, words, text.toLowerCase()), c]).filter(([n]) => n > 0).sort((x, y) => y[0] - x[0]).slice(0, 8);
    const hits = scored.map(([, c]) => c);
    /* A sentence is a job for a coworker, unless it plainly names a command. */
    const askFirst = !hits.length || (words.length >= 3 && scored[0][0] < 3);
    return askFirst ? [ask].concat(hits) : hits.concat([ask]);
  }, [text, commands]);   // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    const el = list.current && list.current.querySelector('[aria-selected=true]');
    if (el && el.scrollIntoView) el.scrollIntoView({ block: 'nearest' });
  }, [at, rows]);

  const toGive = (prompt, coworker) => { setQ(prompt); setOpts(o => ({ ...o, coworker: coworker || '' })); setProblem(''); setStage('give'); };
  const run = (c) => {
    if (!c) return;
    if (c.ask) return toGive(c.title, c.coworker);
    remember({ id: c.id });
    onClose();
    c.run();
  };
  const can = os.has('runtime');
  const send = async () => {
    if (!text || sending || !can) return;
    setSending(true); setProblem('');
    try { await os.give(text, opts); onClose(); }
    catch (e) { setProblem(e.message); setSending(false); }
  };
  const people = os.people || [];
  const cycle = (by) => {
    const names = [''].concat(people.map(p => p.name));
    setOpts(o => ({ ...o, coworker: names[(names.indexOf(o.coworker) + by + names.length) % names.length] }));
  };

  let section = '';
  return (
    <div className="sh-bar-back" onMouseDown={e => { if (e.target === e.currentTarget) onClose(); }}>
      {stage === 'find' ? (
        <div className="sh-bar" role="dialog" aria-label="Ask or search">
          <div className="sh-bar-in">
            <SearchIcon />
            <input ref={input} value={q} placeholder="Say what you want done, or look for anything" role="combobox" aria-expanded="true" aria-controls="sh-bar-list"
                   aria-activedescendant={rows[at] ? 'sh-opt-' + at : undefined} autoComplete="off" spellCheck="false"
                   onChange={e => { setQ(e.target.value); setAt(0); }}
                   onKeyDown={e => {
                     if (e.key === 'ArrowDown') { e.preventDefault(); setAt(a => (a + 1) % Math.max(1, rows.length)); }
                     else if (e.key === 'ArrowUp') { e.preventDefault(); setAt(a => (a - 1 + rows.length) % Math.max(1, rows.length)); }
                     else if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) { e.preventDefault(); if (text) toGive(text); }
                     else if (e.key === 'Enter') { e.preventDefault(); run(rows[at]); }
                   }} />
          </div>
          <div role="listbox" id="sh-bar-list" ref={list} aria-label="What you can do">
            {rows.map((c, i) => {
              const head = c.section && c.section !== section ? (section = c.section) : '';
              const Icon = c.icon;
              return (
                <div key={c.id} role="presentation">
                  {head ? <div className="sh-bar-sec">{head}</div> : null}
                  <button id={'sh-opt-' + i} role="option" aria-selected={i === at} tabIndex={-1} className={c.ask && !c.again ? 'ask' : ''}
                          onMouseMove={() => { if (at !== i) setAt(i); }} onClick={() => run(c)}>
                    <span className="sh-bar-ico">{c.ask ? (c.again ? <ClockIcon /> : <SendIcon />) : c.iconEl || (Icon ? <Icon /> : <LetterIcon name={c.name || c.title} />)}</span>
                    <span className="sh-bar-title">{c.ask && !c.again ? <>Give to a coworker: <q>{c.title}</q></> : c.title}</span>
                    <em>{c.ask && !c.again && i !== 0 ? (navigator.platform.includes('Mac') ? '⌘ Enter' : 'Ctrl Enter') : c.hint}</em>
                  </button>
                </div>
              );
            })}
          </div>
          <div className="sh-bar-foot"><span><kbd>↑</kbd><kbd>↓</kbd> choose</span><span><kbd>Enter</kbd> do it</span><span><kbd>Esc</kbd> close</span></div>
        </div>
      ) : (
        <form className="sh-bar give" role="dialog" aria-label="Give this to a coworker" onSubmit={e => { e.preventDefault(); send(); }}
              onKeyDown={e => {
                if (e.altKey && (e.key === 'ArrowRight' || e.key === 'ArrowDown')) { e.preventDefault(); cycle(1); }
                if (e.altKey && (e.key === 'ArrowLeft' || e.key === 'ArrowUp')) { e.preventDefault(); cycle(-1); }
                if (e.altKey && e.key.toLowerCase() === 'r') { e.preventDefault(); setOpts(o => ({ ...o, room: !o.room })); }
              }}>
          <div className="sh-bar-in">
            <button type="button" className="sh-x" aria-label="Back to search" onClick={() => setStage('find')}><BackIcon /></button>
            <input ref={input} value={q} aria-label="What should get done" autoComplete="off" onChange={e => setQ(e.target.value)}
                   onKeyDown={e => { if (e.key === 'Backspace' && !q) setStage('find'); }} />
          </div>
          <div className="sh-give">
            <div className="sh-give-how">
              <span><RoomIcon size={16} /> {opts.coworker || 'A coworker'} does this {opts.room ? 'in a room of its own' : 'in your real files'}</span>
              <span><DoorIcon size={16} /> You are asked before anything {opts.room ? 'leaves the room' : 'is changed'}</span>
            </div>
            <GiveOptions os={os} value={opts} onChange={setOpts} name="bar-who" />
            {!can ? <Banner tone="info">Coworkers cannot take jobs in this office yet. The part that runs them is not switched on.</Banner> : null}
            {problem ? <Banner tone="bad">{problem}</Banner> : null}
            <Row gap={2} wrap>
              <Hint><kbd>Alt</kbd><kbd>→</kbd> next coworker · <kbd>Alt</kbd><kbd>R</kbd> room</Hint>
              <Grow />
              <Button type="button" kind="ghost" onClick={() => setStage('find')}>Back</Button>
              <Button type="submit" kind="primary" disabled={!text || sending || !can}>{sending ? 'Giving it…' : 'Give it to ' + (opts.coworker || 'a coworker')}<kbd>Enter</kbd></Button>
            </Row>
          </div>
        </form>
      )}
    </div>
  );
}
