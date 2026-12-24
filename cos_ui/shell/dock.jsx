/* The dock: every app, which ones are open, what waits on each, and who is
   working right now. The launcher behind its first button. On a phone, a tab
   bar for the thumb and a More sheet. */
import { useEffect, useRef, useState } from 'react';
import { dockApps, allApps, appById } from '../kernel/apps.js';
import { Avatar, Label, STATE_WORDS } from '../design/ui.jsx';
import { GridIcon, LetterIcon, MoreIcon, TileIcon, DeskIcon, SearchIcon, CloseIcon, BellIcon, SunIcon, MoonIcon, AutoIcon } from './icons.jsx';

const badgeOf = (app, os) => { try { return app.badge ? app.badge(os) || 0 : 0; } catch { return 0; } };
const AppIcon = ({ app }) => { const Icon = app.icon; return Icon ? <Icon /> : <LetterIcon name={app.name} />; };

/* What a coworker is doing, as a sentence for a tip or a screen reader. */
export function sayState(p) {
  if (p.state === 'asks') return p.name + ' needs your yes' + (p.asks ? ': ' + p.asks : '');
  if (p.state === 'working') return p.name + ' is working' + (p.title ? ' on ' + p.title : '');
  if (p.state === 'waiting') return p.name + ' is waiting for a turn';
  const w = STATE_WORDS[p.state];
  return p.name + (w && p.state !== 'done' ? ': ' + w[1].toLowerCase() : ' is free');
}

export function Dock({ os, wm, onLauncher, launcherOpen }) {
  const frontId = wm.front ? wm.front.id : 'home';
  const press = (a) => {
    if (a.id === 'home') return os.open('home');
    const w = wm.wins.find(x => x.id === a.id);
    if (!w) return os.open(a.id);
    if (wm.front === w) return wm.minimise(a.id);
    return wm.focus(a.id);
  };
  /* Open apps that are kept out of the dock still need a place to come back from. */
  const extra = wm.wins.map(w => appById(w.id)).filter(a => a && a.hidden);
  const people = (os.people || []).slice(0, 6);
  return (
    <nav className="sh-dock" aria-label="Apps">
      <div className="sh-dock-in">
        <button className={'sh-app launch' + (launcherOpen ? ' on' : '')} onClick={onLauncher} aria-label="All apps" aria-expanded={launcherOpen} data-tip="All apps"><GridIcon size={24} /><span>Apps</span></button>
        <i className="sh-dock-sep" />
        {dockApps().concat(extra).map(a => {
          const n = badgeOf(a, os);
          const w = wm.wins.find(x => x.id === a.id);
          return (
            <button key={a.id} data-app={a.id} data-tip={a.name} aria-label={a.name + (n ? ', ' + n + ' waiting' : '') + (w ? ', open' : '')}
                    className={'sh-app' + (frontId === a.id ? ' on' : '') + (w ? ' open' : '') + (w && w.min ? ' away' : '')} onClick={() => press(a)}>
              <AppIcon app={a} /><span>{a.name}</span>{n ? <b>{n > 99 ? '99+' : n}</b> : null}
            </button>
          );
        })}
        {people.length ? <i className="sh-dock-sep" /> : null}
        {people.length ? (
          <div className="sh-crew" role="group" aria-label="Coworkers">
            {people.map(p => (
              <button key={p.name} className={'sh-crew-one ' + (p.state || '')} data-tip={sayState(p)} aria-label={sayState(p)}
                      onClick={() => (p.state === 'asks' && !p.job ? os.openTray() : appById('work') ? os.open('work', p.job) : os.openTray())}>
                <Avatar name={p.name} size={30} /><i aria-hidden="true" />
              </button>
            ))}
          </div>
        ) : null}
      </div>
    </nav>
  );
}

/* Every app, big enough to read, with a box to find one by name. */
export function Launcher({ os, wm, onClose }) {
  const [q, setQ] = useState('');
  const input = useRef(null);
  const grid = useRef(null);
  useEffect(() => { if (input.current) input.current.focus(); }, []);
  const apps = allApps().filter(a => (q ? a.name.toLowerCase().includes(q.trim().toLowerCase()) : !a.hidden));
  const go = (a) => { onClose(); os.open(a.id); };
  const step = (e) => {
    const all = [...grid.current.querySelectorAll('button')], i = all.indexOf(document.activeElement);
    const by = { ArrowRight: 1, ArrowLeft: -1, ArrowDown: 4, ArrowUp: -4 }[e.key];
    if (!by) return;
    e.preventDefault();
    if (i < 0) { if (all[0]) all[0].focus(); return; }
    if (i + by < 0) return input.current.focus();
    (all[Math.min(all.length - 1, i + by)] || all[i]).focus();
  };
  return (
    <div className="sh-launch-back" onMouseDown={e => { if (e.target === e.currentTarget) onClose(); }}>
      <div className="sh-launch" role="dialog" aria-label="All apps">
        <div className="sh-bar-in"><SearchIcon /><input ref={input} value={q} placeholder="Find an app" aria-label="Find an app" onChange={e => setQ(e.target.value)}
          onKeyDown={e => { if (e.key === 'Enter' && apps[0]) go(apps[0]); if (e.key === 'ArrowDown') step(e); }} /></div>
        <div className="sh-launch-grid" ref={grid} onKeyDown={step}>
          {apps.map(a => {
            const n = badgeOf(a, os), open = wm.wins.some(w => w.id === a.id);
            return <button key={a.id} className={'sh-tile' + (open ? ' open' : '')} onClick={() => go(a)}><span className="sh-tile-ico"><AppIcon app={a} />{n ? <b>{n}</b> : null}</span><span>{a.name}</span></button>;
          })}
          {!apps.length ? <p className="c-hint">No app is called that.</p> : null}
        </div>
        {os.phone ? null : (
          <div className="sh-launch-foot">
            <button onClick={() => { onClose(); os.tile(); }} disabled={wm.wins.length < 2}><TileIcon size={16} /> Tile the open windows</button>
            <button onClick={() => { onClose(); os.open('home'); }} disabled={!wm.front}><DeskIcon size={16} /> Show the desk</button>
          </div>
        )}
      </div>
    </div>
  );
}

/* Ctrl+`: the open windows, most recent first, and the desk last. */
export function Switcher({ wm, at }) {
  const list = switchList(wm);
  return (
    <div className="sh-switch" role="dialog" aria-label="Switch window">
      {list.map((id, i) => { const a = appById(id); return a ? <div key={id} className={'sh-tile' + (i === at % list.length ? ' on' : '')}><span className="sh-tile-ico"><AppIcon app={a} /></span><span>{id === 'home' ? 'Desk' : a.name}</span></div> : null; })}
    </div>
  );
}
export const switchList = (wm) => wm.wins.filter(w => !w.min).map(w => w.id).reverse().concat(wm.wins.filter(w => w.min).map(w => w.id).reverse(), ['home']);

/* A phone: five apps under the thumb and the rest behind More. */
export function PhoneTabs({ os, wm, onMore, moreOpen }) {
  const frontId = wm.front ? wm.front.id : 'home';
  const tabs = dockApps().slice(0, 5);
  const elsewhere = !tabs.some(a => a.id === frontId);
  const rest = dockApps().slice(5).reduce((n, a) => n + badgeOf(a, os), 0);
  return (
    <nav className="sh-tabs" aria-label="Apps">
      {tabs.map(a => {
        const n = badgeOf(a, os);
        return <button key={a.id} data-app={a.id} className={frontId === a.id && !moreOpen ? 'on' : ''} aria-current={frontId === a.id ? 'page' : undefined} onClick={() => os.open(a.id)}><span className="sh-tab-ico"><AppIcon app={a} />{n ? <b>{n}</b> : null}</span><span>{a.name}</span></button>;
      })}
      <button className={moreOpen || elsewhere ? 'on' : ''} aria-expanded={moreOpen} onClick={onMore}><span className="sh-tab-ico"><MoreIcon size={24} />{rest ? <b>{rest}</b> : null}</span><span>More</span></button>
    </nav>
  );
}

const THEMES = [['light', 'Lights on', SunIcon], ['dark', 'Lights down', MoonIcon], ['auto', 'Follow this phone', AutoIcon]];
export function MoreSheet({ os, onClose, onBar }) {
  const ref = useRef(null);
  useEffect(() => { if (ref.current) ref.current.focus(); }, []);
  const frontId = window.location.hash.slice(1).split('/')[0];
  return (
    <div className="sh-more-back" onMouseDown={e => { if (e.target === e.currentTarget) onClose(); }}>
      <div className="sh-more" role="dialog" aria-label="More apps" tabIndex={-1} ref={ref}>
        <div className="sh-more-head"><strong className="c-grow">More</strong><button className="sh-x" aria-label="Close" onClick={onClose}><CloseIcon /></button></div>
        <div className="sh-launch-grid">
          {dockApps().slice(5).map(a => { const n = badgeOf(a, os); return <button key={a.id} data-app={a.id} className={'sh-tile' + (frontId === a.id ? ' open' : '')} onClick={() => { onClose(); os.open(a.id); }}><span className="sh-tile-ico"><AppIcon app={a} />{n ? <b>{n}</b> : null}</span><span>{a.name}</span></button>; })}
        </div>
        <div className="sh-more-rows">
          <button onClick={() => { onClose(); onBar(); }}><SearchIcon /> Ask or search</button>
          <button onClick={() => { onClose(); os.openTray(); }}><BellIcon /> Notifications</button>
        </div>
        <Label>Look</Label>
        <div className="sh-seg" role="radiogroup" aria-label="Look">
          {THEMES.map(([id, label, Icon]) => <button key={id} role="radio" aria-checked={os.theme === id} onClick={() => os.setTheme(id)}><Icon size={18} /> {label}</button>)}
        </div>
      </div>
    </div>
  );
}
