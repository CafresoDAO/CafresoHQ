/* Import from Hermes: a member who already runs Hermes Agent brings its agents
   here with their personality, memory and skills.

   hermes_import.py reads the folder and never changes it. This file shows what
   it found, and hires and files the notes through the office's usual doors: a
   coworker is an ordinary hire, its memory is its ordinary notes folder.

   Three pieces:
     HermesOffer    one line with a button; draws nothing unless there is
                    something to bring. It opens the window with an event, so it
                    can be put on any screen without wiring.
     HermesStep     the same offer as a step of Getting started on Home.
     HermesImport   the window itself, mounted once in app.jsx. */
import { CafresoHQClient } from '../claude-client.jsx';
import { HQ } from '../hq-runtime.jsx';
import { memoryRoot, startingBrain } from '../app/cast.jsx';
import { aiName } from '../ui/connect.jsx';
import { Step } from '../ui/first-run.jsx';
import { Modal } from './base.jsx';
import { candidateReady, realModel } from './hire.jsx';

const { useState, useEffect, useRef } = React;

const OPEN = 'cafresohq:openHermesImport';
export const openHermesImport = () => window.dispatchEvent(new CustomEvent(OPEN));

let looked = null;
function look(again) {
  if (!looked || again) {
    looked = fetch(`${window._API_BASE || ''}/import/hermes`, { credentials: 'include', cache: 'no-store' })
      .then(r => (r.ok ? r.json() : { found: false, agents: [] }))
      .catch(() => ({ found: false, agents: [] }));
  }
  return looked;
}

const many = (n, one, more) => `${n} ${n === 1 ? one : more || one + 's'}`;
const key = (row) => 'hermes:' + row.id;
const isHere = (row, agents) => (agents || []).some(a => a.importedFrom === key(row));

export function whatComes(row) {
  const notes = row.memory.length + row.aboutYou.length;
  return [
    row.soul && 'personality',
    notes && many(notes, 'memory', 'memories'),
    row.skills.length && many(row.skills.length, 'skill'),
    row.jobs.length && `a list of ${many(row.jobs.length, 'scheduled job')}`,
  ].filter(Boolean).join(' · ');
}

/* A name is an address here (see hireNeedsNote in hire.jsx), and two names can
   share one notes folder, so both have to be free. */
export function freeName(want, agents) {
  const taken = new Set((agents || []).map(a => memoryRoot(a).toLowerCase()));
  const base = String(want || '').trim() || 'Hermes';
  for (let i = 1; ; i++) {
    const name = i === 1 ? base : `${base} ${i}`;
    if (!taken.has(memoryRoot({ name }).toLowerCase())) return name;
  }
}

/* What lands in the coworker's own notes folder: [path inside it, text].
   MEMORY.md is the note a coworker always has in front of it, so it takes the
   Hermes one only while that is short and there is none yet. */
const ALWAYS_READ = 4000;
export function notesFor(row, hasMemory = false) {
  const out = [], used = new Set();
  const list = (xs) => xs.map(x => '- ' + x.replace(/\n/g, '\n  ')).join('\n');
  if (row.aboutYou.length) out.push(['notes/about-the-boss.md', `# About the boss\n\n${list(row.aboutYou)}\n`]);
  if (row.memory.length) {
    const text = `# What I learned in Hermes\n\n${list(row.memory)}\n`;
    out.push([hasMemory || text.length > ALWAYS_READ ? 'notes/hermes-memory.md' : 'MEMORY.md', text]);
  }
  if (row.jobs.length) {
    out.push(['notes/hermes-scheduled-jobs.md', '# Scheduled jobs in Hermes\n\nThese still run in Hermes. Nothing here starts them.\n\n'
      + row.jobs.map(j => `## ${j.name}\n\n${j.when || 'No time given'}${j.on ? '' : ' (paused)'}\n\n${j.prompt}\n`).join('\n')]);
  }
  for (const s of row.skills) {
    const base = s.name.toLowerCase().replace(/[^a-z0-9_-]+/g, '-').replace(/^-+|-+$/g, '') || 'skill';
    let slug = base;
    for (let i = 2; used.has(slug); i++) slug = `${base}-${i}`;
    used.add(slug);
    out.push([`skills/${slug}/SKILL.md`, s.text + '\n', s]);
  }
  return out;
}

/* Not a word about skills: the office offers a coworker the ones the person has
   read and switched on (coworker_kit.py), and these are not yet. */
export function briefFor(row, name, notes) {
  const memory = notes.find(n => /(^|\/)(MEMORY|hermes-memory)\.md$/.test(n[0]));
  const parts = [row.soul || `You are ${name}.${row.description ? ' ' + row.description : ''} Be concise and warm.`];
  if (row.aboutYou.length) parts.push('What you know about the boss:\n' + row.aboutYou.map(x => '- ' + x).join('\n').slice(0, 1500));
  if (memory) parts.push(`Your memory holds ${memory[0]}, what you learned before you joined this office. Read it before work it could help with.`);
  return parts.join('\n\n');
}

/* Notes first, then the desk: a coworker is never hired onto notes that did
   not land. A note already in that folder is the office's, and stays. */
async function bringIn(rows, agents, model, onHire) {
  const have = new Set((await CafresoHQClient.vaultList()).map(f => String((f && f.path) || f).toLowerCase()));
  const team = [...(agents || [])], came = [];
  let kept = 0, skills = 0;
  for (const row of rows) {
    const name = freeName(row.name, team);
    const root = memoryRoot({ name });
    const notes = notesFor(row, have.has(`${root}/MEMORY.md`.toLowerCase()));
    try {
      for (const [path, text, skill] of notes) {
        const at = `${root}/${path}`;
        if (have.has(at.toLowerCase())) { kept++; continue; }
        await CafresoHQClient.vaultWrite(at, text);
        have.add(at.toLowerCase());
        if (skill) skills++;
      }
    } catch (e) {
      return { came, kept, skills, failed: name, why: (e && e.message) || '' };
    }
    const agent = {
      id: HQ.uid('a'), name, role: 'Assistant',
      color: HQ.AGENT_COLORS[team.length % HQ.AGENT_COLORS.length],
      tools: ['web', 'vault'], model, temperature: 0.4, elevated: false,
      systemPrompt: briefFor(row, name, notes), importedFrom: key(row),
      status: 'idle', task: 'reporting for duty',
      hiredAt: Date.now(), lastRun: 'just hired', nextRun: 'on demand',
    };
    onHire(agent);
    team.push(agent);
    came.push(name);
  }
  return { came, kept, skills, failed: '' };
}

/* What stays behind, said before the button is pressed. */
export function staysNote(rows) {
  const sum = (f) => rows.reduce((n, r) => n + f(r), 0);
  const links = [...new Set(rows.flatMap(r => r.connections))];
  return [
    'Your keys, sign-ins, chats and messaging bots stay in Hermes.',
    sum(r => r.jobs.length) > 0 && 'Scheduled jobs keep running there. You get a list of them here.',
    links.length > 0 && `Connected tools are not brought over: ${links.slice(0, 6).join(', ')}${links.length > 6 ? ` and ${links.length - 6} more` : ''}.`,
    sum(r => r.skillsWithFiles) > 0 && `${many(sum(r => r.skillsWithFiles), 'skill has', 'skills have')} extra files or scripts. Only the instructions come.`,
    sum(r => r.keysLeftOut) > 0 && `${many(sum(r => r.keysLeftOut), 'thing that looks', 'things that look')} like a key or password will be left out of the notes.`,
    sum(r => r.unread) > 0 && `${many(sum(r => r.unread), 'file')} could not be read and will be skipped.`,
  ].filter(Boolean);
}

const stillToCome = (rows, agents) => rows.filter(r => !isHere(r, agents));

function useStillToCome(agents) {
  const [rows, setRows] = useState([]);
  useEffect(() => {
    let live = true;
    look().then(d => { if (live) setRows(d.agents || []); });
    return () => { live = false; };
  }, []);
  return stillToCome(rows, agents);
}

const whoCouldCome = (fresh) => `Bring ${fresh.length === 1 ? fresh[0].name : `its ${fresh.length} coworkers`} here, with what they know.`;

export function HermesOffer({ agents = [], className = '' }) {
  const fresh = useStillToCome(agents);
  if (!fresh.length) return null;
  return (
    <div className={('hermes-offer ' + className).trim()}>
      <span>Hermes is on this computer. {whoCouldCome(fresh)}</span>
      <button type="button" className="px-btn secondary" onClick={openHermesImport}>Import from Hermes</button>
    </div>
  );
}

/* The same offer as a step of Getting started on Home. */
export function HermesStep({ agents = [] }) {
  const fresh = useStillToCome(agents);
  if (!fresh.length) return null;
  return (
    <Step title="Hermes is on this computer">
      <p className="hm-dim">{whoCouldCome(fresh)} You can also do this later in Settings.</p>
      <button type="button" className="hm-btn" onClick={openHermesImport}>Import from Hermes</button>
    </Step>
  );
}

export function HermesImport({ agents, onHire }) {
  const [open, setOpen] = useState(false);
  const [found, setFound] = useState(null);
  const [off, setOff] = useState({});
  const [model, setModel] = useState(undefined);       // undefined: still looking
  const [busy, setBusy] = useState(false);
  const [done, setDone] = useState(null);
  const turn = useRef(0);

  useEffect(() => {
    const show = () => {
      const mine = ++turn.current;
      const now = (f) => (v) => { if (turn.current === mine) f(v); };
      setOpen(true); setFound(null); setOff({}); setModel(undefined); setDone(null); setBusy(false);
      look(true).then(now(setFound));
      CafresoHQClient.agentDrivers(true)
        .then(d => { const all = d.drivers || []; return realModel(startingBrain(all.filter(candidateReady).map(x => x.id)), all) || ''; })
        .catch(() => '').then(now(setModel));
    };
    window.addEventListener(OPEN, show);
    return () => window.removeEventListener(OPEN, show);
  }, []);
  if (!open) return null;

  const rows = (found && found.agents) || [];
  const picked = rows.filter(r => !off[r.id] && !isHere(r, agents));
  const close = () => { if (!busy) setOpen(false); };
  const go = async () => {
    setBusy(true);
    let r;
    try { r = await bringIn(picked, agents, model, onHire); }
    catch (e) { r = { came: [], kept: 0, failed: 'your coworkers', why: (e && e.message) || '' }; }
    setBusy(false); setDone(r);
  };

  return (
    <Modal open onClose={close} dismissable={!busy} title="IMPORT FROM HERMES" size="md"
      footer={done
        ? <button className="px-btn primary" onClick={close}>Done</button>
        : <>
            <button className="px-btn secondary" onClick={close} disabled={busy}>Cancel</button>
            <button className="px-btn primary" onClick={go} disabled={busy || !picked.length || !model}>
              {busy ? 'Bringing them in…' : picked.length ? `Import ${many(picked.length, 'coworker')}` : 'Import'}
            </button>
          </>}>
      <div className="hermes-import">
        {done ? (
          <div role="status">
            {done.came.length > 0 && <p><b>{done.came.join(', ')}</b> {done.came.length === 1 ? 'is' : 'are'} on your team. Their memory and skills are in the Library, in the folder Agents/.</p>}
            {done.skills > 0 && <p>{many(done.skills, 'skill')} {done.skills === 1 ? 'waits' : 'wait'} for you on the Skills and tools page. Read {done.skills === 1 ? 'it and switch it' : 'them and switch them'} on, and your coworkers can use {done.skills === 1 ? 'it' : 'them'}.</p>}
            {done.kept > 0 && <p>{many(done.kept, 'note')} with the same name {done.kept === 1 ? 'was' : 'were'} already in your Library, so yours {done.kept === 1 ? 'was' : 'were'} kept.</p>}
            {done.failed && <p className="hermes-bad">Could not finish bringing in {done.failed}. {done.why || 'The Library did not answer.'} Nothing changed in Hermes, so you can try again.</p>}
          </div>
        ) : !found ? <p role="status">Looking for Hermes on this computer…</p>
          : !rows.length ? <p role="status">No one in Hermes with a personality, memory or skills of their own was found on this computer.</p>
          : <>
              <p>Found in {found.folder}. It is only read, so nothing in Hermes changes.</p>
              <ul>
                {rows.map(r => {
                  const here = isHere(r, agents);
                  return (
                    <li key={r.id}>
                      <label>
                        <input type="checkbox" checked={!here && !off[r.id]} disabled={here || busy}
                          onChange={e => { const on = e.target.checked; setOff(o => ({ ...o, [r.id]: !on })); }} />
                        <span><b>{r.name}</b><small>{here ? 'Already on your team' : whatComes(r)}</small></span>
                      </label>
                    </li>
                  );
                })}
              </ul>
              {picked.length > 0 && staysNote(picked).map(s => <p key={s} className="hermes-stays">{s}</p>)}
              <p className="hermes-stays" role="status">
                {model === undefined ? 'Looking for an AI for them to use…'
                  : model ? `They will use ${aiName(model)}. You can change it for each one later.`
                  : 'Connect an AI first, in Settings under Brain. Then they can work.'}
              </p>
            </>}
      </div>
    </Modal>
  );
}
