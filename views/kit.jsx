/* Skills and tools — what each coworker remembers, knows how to do and is
   connected to (coworker_kit.py). It is the office's, not one AI's, so a
   coworker keeps it when its AI changes. */
import { CafresoHQClient } from '../claude-client.jsx';

const { useState, useEffect, useCallback, useId } = React;

const STARTERS = [
  { name: 'Web browser', about: 'Opens and uses web pages. Runs on this computer and needs Node.js.', from: 'npx -y @playwright/mcp@latest' },
  { name: 'Context7', about: 'Current documentation for code libraries.', from: 'https://mcp.context7.com/mcp' },
  { name: 'DeepWiki', about: 'Answers about any public GitHub project.', from: 'https://mcp.deepwiki.com/mcp' },
  { name: 'GitHub', about: 'Your repositories, issues and pull requests.', from: 'https://api.githubcopilot.com/mcp/', token: 'https://github.com/settings/personal-access-tokens' },
];
const RULES = [['auto', 'Go ahead'], ['ask', 'Ask me first'], ['off', 'Never']];
const plural = (n, one) => `${n} ${one}${n === 1 ? '' : 's'}`;

/* One change at a time, with what went wrong beside the thing that was pressed. */
function useChange(reload) {
  const [busy, setBusy] = useState(false), [err, setErr] = useState('');
  const change = useCallback(async (what, body) => {
    setBusy(true); setErr('');
    try { const r = await CafresoHQClient.kitChange(what, body); await reload(); setBusy(false); return r; }
    catch (e) { setErr(e.message); setBusy(false); return null; }
  }, [reload]);
  return { busy, err, change };
}
const Problem = ({ err }) => (err ? <p className="hm-err" role="alert">{err}</p> : null);

function Remove({ what, busy, onYes }) {
  const [sure, setSure] = useState(false);
  return sure
    ? <><span>Remove {what}?</span><button type="button" className="hm-btn danger" disabled={busy} onClick={onYes}>Remove</button>
      <button type="button" className="hm-btn" onClick={() => setSure(false)}>Keep</button></>
    : <button type="button" className="hm-btn" onClick={() => setSure(true)}>Remove…</button>;
}

/* One skill or connector: a line, a switch for this coworker, and the rest folded away. */
function Item({ title, note, about, on, onSwitch, busy, who, children }) {
  const [open, setOpen] = useState(false);
  const id = useId();
  return (
    <li className="kt-item">
      <div className="kt-line">
        <button type="button" className="kt-name" aria-expanded={open} aria-controls={id} onClick={() => setOpen(o => !o)}>
          <span aria-hidden="true">{open ? '▾' : '▸'}</span>
          <span><b>{title}</b>{note ? <span className="kt-note">{note}</span> : null}<span className="hm-dim">{about}</span></span>
        </button>
        {onSwitch && (
          <label className="kt-switch"><input type="checkbox" role="switch" checked={on} disabled={busy} aria-label={`${title}, for ${who}`} onChange={e => onSwitch(e.target.checked)} />
            <span aria-hidden="true">{on ? 'On' : 'Off'}</span></label>
        )}
      </div>
      {open && <div className="kt-more" id={id}>{children}</div>}
    </li>
  );
}

function Memory({ me, reload }) {
  const [text, setText] = useState(me.core);
  const { busy, err, change } = useChange(reload);
  useEffect(() => { setText(me.core); }, [me.id, me.core]);
  const dirty = text.trim() !== me.core;
  return (
    <section aria-label="Memory">
      <h2>Memory</h2>
      <p className="hm-dim">{me.id ? `${me.name} starts every job and chat with this in mind, and adds to it.` : 'Jobs on Home with no coworker start with this in mind, and add to it.'} Never put passwords or keys here.</p>
      <textarea rows={5} value={text} maxLength={4000} aria-label={`What ${me.name} remembers`} placeholder="Nothing yet. For example: I write dates day first." onChange={e => setText(e.target.value)} />
      {dirty && (
        <div className="hm-row">
          <button type="button" className="hm-btn primary" disabled={busy} onClick={() => change('memory', { agent: me.id, text })}>{busy ? 'Saving…' : 'Save'}</button>
          <button type="button" className="hm-btn" onClick={() => setText(me.core)}>Cancel</button>
        </div>
      )}
      <Problem err={err} />
      {me.notes.length > 0 && (
        <details><summary>{plural(me.notes.length, 'longer note')}, looked up when needed</summary>
          <p className="hm-dim">In the Library under {me.folder}:</p>
          <ul>{me.notes.map(n => <li key={n}>{n.replace(/\.md$/, '')}</li>)}</ul></details>
      )}
    </section>
  );
}

function Skill({ s, me, reload }) {
  const { busy, err, change } = useChange(reload);
  const ready = s.state === 'ready';
  const facts = [s.by && `Written by ${s.by}`, s.from && `From ${s.from}`, s.used > 0 && `Used ${plural(s.used, 'time')}`, s.files.length > 0 && `Also has ${s.files.join(', ')}`].filter(Boolean);
  const note = { new: 'Waiting for you', changed: 'Changed, waiting for you', broken: 'Cannot be used' }[s.state] || (s.owner ? '' : 'Shared');
  return (
    <Item title={s.name.replace(/-/g, ' ')} note={note} about={s.about} who={me.name} busy={busy} on={!s.off.includes(me.id)}
      onSwitch={ready ? (on => change('skill', { do: 'who', path: s.path, off: on ? s.off.filter(x => x !== me.id) : [...s.off, me.id] })) : null}>
      {!ready && s.state !== 'broken' && (
        <p><b>Read this first.</b> Coworkers follow a skill as instructions, so switch it on only if you agree with all of it.
          {s.state === 'changed' ? ' It was edited outside the office since you agreed to it.' : ''}</p>
      )}
      {facts.length > 0 && <p className="hm-dim">{facts.join('. ')}.</p>}
      {/* Exactly what the coworker is told, so nothing in it can hide. */}
      {s.steps && <pre className="kt-steps" tabIndex={0} aria-label="The steps">{s.steps}</pre>}
      <div className="hm-row">
        {!ready && s.state !== 'broken' && <button type="button" className="hm-btn primary" disabled={busy} onClick={() => change('skill', { do: 'agree', path: s.path, steps: s.steps })}>I have read it, switch it on</button>}
        {ready && s.owner && <button type="button" className="hm-btn" disabled={busy} onClick={() => change('skill', { do: 'share', path: s.path })}>Share with everyone</button>}
        <Remove what="this skill" busy={busy} onYes={() => change('skill', { do: 'remove', path: s.path })} />
      </div>
      <Problem err={err} />
    </Item>
  );
}

function Skills({ me, skills, reload }) {
  const [adding, setAdding] = useState(false), [from, setFrom] = useState('');
  const { busy, err, change } = useChange(reload);
  const mine = skills.filter(s => !s.owner || 'Agents/' + s.owner === me.folder);
  const add = async (e) => {
    e.preventDefault();
    if (await change('skill', { do: 'add', from })) { setFrom(''); setAdding(false); }
  };
  return (
    <section aria-label="Skills">
      <div className="kt-head"><h2>Skills</h2><button type="button" className="hm-btn" aria-expanded={adding} onClick={() => setAdding(a => !a)}>{adding ? 'Cancel' : 'Add a skill'}</button></div>
      <p className="hm-dim">Written steps for work that comes up again. Coworkers save their own after a job goes well, and ask you before sharing one.</p>
      {adding && (
        <form className="kt-form" onSubmit={add}>
          <label>Paste a SKILL.md, or the GitHub address of a skill’s folder
            <textarea rows={4} required value={from} onChange={e => setFrom(e.target.value)} spellCheck={false} /></label>
          <p className="hm-dim">Any skill in the SKILL.md format works here, such as ones made for Claude, Codex or Hermes. Nobody uses it until you have read it.</p>
          <div className="hm-row"><button className="hm-btn primary" disabled={busy}>{busy ? 'Getting it…' : 'Add'}</button></div>
          <Problem err={err} />
        </form>
      )}
      {mine.length ? <ul className="kt-list">{mine.map(s => <Skill key={s.path} {...{ s, me, reload }} />)}</ul>
        : <p className="kt-none">No skills yet.</p>}
    </section>
  );
}

function Connector({ c, me, everyone, reload }) {
  const { busy, err, change } = useChange(reload);
  const ids = c.who === 'all' ? everyone : c.who;
  const set = (on) => change('connector', { do: 'who', id: c.id, who: on ? [...ids, me.id] : ids.filter(x => x !== me.id) });
  const usable = c.tools.filter(t => t.rule !== 'off').length;
  return (
    <Item title={c.name} note={!c.on ? 'Switched off' : c.error ? 'Not working' : ''} who={me.name} busy={busy}
      about={`${plural(usable, 'tool')}. ${c.who === 'all' ? 'For everyone, new coworkers too.' : `For ${plural(ids.length, 'coworker')}.`}`}
      on={ids.includes(me.id)} onSwitch={set}>
      {c.error && <p className="hm-err">{c.error}</p>}
      <p className="hm-dim">{c.program ? 'A program on this computer: ' : 'On the web: '}<code>{c.where}</code>{c.secrets.length ? `. Keeps ${c.secrets.join(', ')} for you, never shown again.` : ''}</p>
      <ul className="kt-tools">
        {c.tools.map(t => (
          <li key={t.name}>
            <span><b>{t.name.replace(/_/g, ' ')}</b><span className="hm-dim">{t.about}</span></span>
            <select aria-label={`${t.name}: may it be used?`} value={t.rule} disabled={busy} onChange={e => change('connector', { do: 'rule', id: c.id, tool: t.name, rule: e.target.value })}>
              {RULES.map(([v, w]) => <option key={v} value={v}>{w}</option>)}
            </select>
          </li>
        ))}
      </ul>
      <div className="hm-row">
        {c.who !== 'all' && <button type="button" className="hm-btn" disabled={busy} onClick={() => change('connector', { do: 'who', id: c.id, who: 'all' })}>Give to everyone</button>}
        <button type="button" className="hm-btn" disabled={busy} onClick={() => change('connector', { do: 'on', id: c.id, on: !c.on })}>{c.on ? 'Switch off for all' : 'Switch back on'}</button>
        <button type="button" className="hm-btn" disabled={busy} onClick={() => change('connector', { do: 'check', id: c.id })}>{busy ? 'Working…' : 'Check it'}</button>
        <Remove what={c.name} busy={busy} onYes={() => change('connector', { do: 'remove', id: c.id })} />
      </div>
      <Problem err={err} />
    </Item>
  );
}

function Connectors({ me, connectors, everyone, reload }) {
  const [adding, setAdding] = useState(false), [from, setFrom] = useState(''), [token, setToken] = useState(''), [all, setAll] = useState(false);
  const [some, setSome] = useState('');
  const { busy, err, change } = useChange(reload);
  const web = /^\s*https?:/.test(from), starter = STARTERS.find(s => s.from === from.trim());
  const add = async (e) => {
    e.preventDefault();
    const r = await change('connector', { do: 'add', from, token: web ? token : '', who: all ? 'all' : [me.id] });
    setToken('');
    if (r) { setFrom(''); setAdding(false); setSome((r.wrong || []).join(' ')); }
  };
  return (
    <section aria-label="Connectors">
      <div className="kt-head"><h2>Connectors</h2><button type="button" className="hm-btn" aria-expanded={adding} onClick={() => setAdding(a => !a)}>{adding ? 'Cancel' : 'Add a connector'}</button></div>
      <p className="hm-dim">Other apps and services, through any MCP server. Tools that only read go ahead. Anything else asks you first, unless you say otherwise.</p>
      {adding && (
        <form className="kt-form" onSubmit={add}>
          <div className="kt-starters">
            {STARTERS.map(s => (
              <button type="button" key={s.name} aria-pressed={starter === s} onClick={() => setFrom(s.from)}><b>{s.name}</b><span className="hm-dim">{s.about}</span></button>
            ))}
          </div>
          <label>Address, command, or the settings block from the connector’s own page
            <textarea rows={3} required value={from} onChange={e => setFrom(e.target.value)} spellCheck={false} /></label>
          {web && (
            <label>Access token, if it needs one
              <input type="password" autoComplete="off" value={token} onChange={e => setToken(e.target.value)} />
              {starter && starter.token && <a href={starter.token} target="_blank" rel="noopener noreferrer">Get a token ↗</a>}</label>
          )}
          {from.trim() && !web && <p>This runs a program on this computer with your access. Add only ones you trust.</p>}
          <label className="kt-check"><input type="checkbox" checked={all} onChange={e => setAll(e.target.checked)} /> Give it to every coworker, not only {me.name}</label>
          <div className="hm-row"><button className="hm-btn primary" disabled={busy}>{busy ? 'Connecting, this can take a minute…' : 'Connect'}</button></div>
          <Problem err={err} />
        </form>
      )}
      <Problem err={some} />
      {connectors.length ? <ul className="kt-list">{connectors.map(c => <Connector key={c.id} {...{ c, me, everyone, reload }} />)}</ul>
        : <p className="kt-none">Nothing connected yet.</p>}
    </section>
  );
}

function KitView() {
  const [kit, setKit] = useState(null), [err, setErr] = useState(''), [who, setWho] = useState('');
  const load = useCallback(async () => {
    try { setKit(await CafresoHQClient.kitOverview()); setErr(''); } catch (e) { setErr(e.message); }
  }, []);
  useEffect(() => {
    load();
    const t = setInterval(() => { if (!document.hidden) load(); }, 15000);      // coworkers add to it as they work
    return () => clearInterval(t);
  }, [load]);
  if (!kit) return <div className="hm kt"><p className={err ? 'hm-err' : 'hm-dim'} role="status">{err || 'Opening…'}</p></div>;
  const me = kit.coworkers.find(a => a.id === who) || kit.coworkers[0];
  const shared = { me, reload: load };
  return (
    <div className="hm kt">
      <div className="kt-page">
        <h1>Skills and tools</h1>
        <p className="hm-sub">What each coworker remembers, knows how to do, and can reach. It stays with them on any AI.</p>
        <div className="kt-who" role="group" aria-label="Coworker">
          {kit.coworkers.map(a => <button type="button" key={a.id} aria-pressed={a.id === me.id} onClick={() => setWho(a.id)}>{a.name}</button>)}
        </div>
        <Problem err={err} />
        <Memory key={'m' + me.id} {...shared} />
        <Skills key={'s' + me.id} {...shared} skills={kit.skills} />
        <Connectors key={'c' + me.id} {...shared} connectors={kit.connectors} everyone={kit.coworkers.map(a => a.id)} />
      </div>
    </div>
  );
}

export { KitView };
