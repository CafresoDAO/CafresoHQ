/* Preview answers for one fact at a time (cos/kit_facts.py): read out of the
   preview's own notes, so a change shows everywhere. */
const day = 86400000;
const CORE_MAX = 4000;
const flat = (t) => t.replace(/\s+/g, ' ').trim();
const idOf = (who, text) => { let h = 7; for (const c of who + '|' + flat(text)) h = (h * 31 + c.charCodeAt(0)) >>> 0; return h.toString(36); };

export function factsOf({ memory, scope, titleOf, now, coworkers, hasKey, refuse, said }) {
  const J = { pricing: ['job_pricing', 'Rebuild the pricing page'], cycles: ['job_cycles', 'Top up the cycles of the four apps'], note: ['job_note', 'Draft this week’s note'] };
  /* What the preview knows about where a fact came from: a few words of it, who, the job, days ago, the jobs told it. */
  const known = [
    ['three plans', 'Mara', J.pricing, 0.1, [J.pricing]], ['npm test before saying a page', 'Mara', null, 6, [J.pricing]], ['one long page over tabs', 'person', null, 12, [J.pricing]],
    ['19 to 24 euros', 'Mara', J.pricing, 4, [J.pricing]], ['no number on the page', 'Mara', J.pricing, 1, [J.pricing]], ['squoosh', 'Mara', null, 13, [J.pricing]],
    ['Four apps are on', 'Otto', J.cycles, 2, [J.cycles]], ['Top-ups always ask', 'person', null, 20, [J.cycles]], ['burns about 0.4', 'Otto', J.cycles, 3, [J.cycles]],
    ['weekly note goes out', 'person', null, 30, [J.note]], ['Quote sources', 'Vera', null, 16, [J.note]], ['rented cloud computer', 'Vera', J.note, 5, [J.note]],
    ['Second person', 'Vera', null, 24, [J.note]], ['fresh room', 'person', null, 18, []], ['Report what was run', 'Kai', null, 9, []],
    ['from Lisbon', 'person', null, 40, [J.pricing, J.note, J.cycles]], ['without his yes', 'person', null, 40, [J.cycles, J.pricing]],
    ['three projects are', 'person', null, 33, [J.note, J.pricing]], ['Plain words on every', 'person', null, 33, [J.pricing]], ['Short, what changed', 'person', null, 6, [J.note]],
    ['Warm paper', 'Mara', null, 22, [J.pricing]], ['only through the Online', 'person', null, 15, [J.pricing]], ['under 200 KB', 'Kai', null, 9, [J.pricing]], ['It never moves tokens', 'Otto', null, 25, [J.cycles]],
  ];
  const origins = {}, changes = [];
  let n = 0;
  const lookUp = (text) => {
    const key = flat(text);
    if (!origins[key]) {
      const k = known.find(x => key.includes(x[0]));
      origins[key] = k ? { by: k[1], job: k[2] ? k[2][0] : '', job_title: k[2] ? k[2][1] : '', at: now - k[3] * day, changed: 0, used: k[4].length + (k[3] > 10 ? 7 : 0),
        jobs: k[4].map(([id, title], i) => ({ id, title, at: now - (i + 0.1) * day })) } : { by: '', job: '', job_title: '', at: 0, changed: 0, used: 0, jobs: [] };
    }
    return origins[key];
  };
  const read = (who) => {
    const m = scope(who);
    const out = m.core.split('\n').filter(Boolean).map(l => ({ text: l.replace(/^- /, ''), path: 'MEMORY.md', always: true, topic: '', date: '' }));
    for (const [path, [text]] of Object.entries(m.notes)) {
      if (path.includes('before-last')) continue;
      for (const part of text.split(/\n\s*\n/)) {
        if (/^#+ /.test(part)) continue;
        const d = /^(\d{4}-\d\d-\d\d)\n/.exec(part);
        const said_ = d ? part.slice(d[0].length) : part;
        if (said_.trim()) out.push({ text: said_.trim(), path, always: false, topic: titleOf(path), date: d ? d[1] : '' });
      }
    }
    return out.map(f => ({ ...f, who, id: idOf(who, f.text), ...lookUp(f.text) }));
  };
  const all = () => ['team', ...coworkers.map(c => 'coworker:' + c), ...Object.keys(memory).filter(k => k.startsWith('project:'))].flatMap(read);
  const cut = (f) => {
    const m = scope(f.who);
    if (f.path === 'MEMORY.md') m.core = m.core.split('\n').filter(l => flat(l.replace(/^- /, '')) !== flat(f.text)).join('\n');
    else if (m.notes[f.path]) {
      const left = m.notes[f.path][0].split(/\n\s*\n/).filter(p => flat(p.replace(/^\d{4}-\d\d-\d\d\n/, '')) !== flat(f.text));
      if (left.every(p => /^#+ /.test(p))) delete m.notes[f.path]; else m.notes[f.path] = [left.join('\n\n'), 0];
    }
  };
  const put = (who, path, text, date) => {
    const m = scope(who);
    if (path === 'MEMORY.md') m.core = (m.core ? m.core + '\n' : '') + '- ' + flat(text);
    else m.notes[path] = [(m.notes[path] ? m.notes[path][0] : '# ' + titleOf(path)) + '\n\n' + (date ? date + '\n' : '') + text, 0];
  };
  const log = (what, gone, fresh) => changes.unshift({ id: 'chg' + (++n), at: Date.now(), what, by: 'person', job: '', gone, new: fresh, undone: false });
  const j = changes.push.bind(changes);
  j({ id: 'chg_a', at: now - 0.1 * day, what: 'added', by: 'Mara', job: 'job_pricing', undone: false, gone: [], new: read('coworker:Mara').slice(0, 1) });
  j({ id: 'chg_b', at: now - 9 * day, what: 'changed', by: 'person', job: '', undone: false, gone: [{ who: 'coworker:Mara', path: 'MEMORY.md', text: 'The pricing page has two plans.', date: '', always: true }], new: read('coworker:Mara').slice(0, 1) });

  const act = {
    change: (f, b) => { if (hasKey(b.text || '')) return refuse('That looks like it has a password or a key in it, and those are never saved in the Library. Leave it out.');
      const o = lookUp(f.text), g = { ...f, text: b.text.trim() };
      cut(f); put(f.who, f.path, g.text, f.date); origins[flat(g.text)] = { ...o, changed: Date.now() }; log('changed', [f], [g]); return { id: idOf(f.who, g.text) }; },
    forget: (f) => { cut(f); log('forgotten', [f], []); return { id: f.id }; },
    always: (f, b) => { const path = b.on ? 'MEMORY.md' : 'notes/more-to-remember.md'; cut(f); put(f.who, path, f.text, f.date); log(b.on ? 'always' : 'sometimes', [f], [{ ...f, path }]); return { id: f.id }; },
    give: (f, b) => { cut(f); put(b.to, f.path, f.text, f.date); log('moved', [f], [{ ...f, who: b.to }]); return { id: idOf(b.to, f.text), who: b.to }; },
  };
  return { routes: {
    'GET /cos/kit/facts': ({ query }) => { const facts = query.who ? read(query.who) : all(); return { facts, total: facts.length, core_max: CORE_MAX, core_size: query.who ? { [query.who]: scope(query.who).core.length } : {} }; },
    'POST /cos/kit/facts/<act>': ({ params, body }) => { const f = read(body.who).find(x => x.id === body.id);
      if (!f) return refuse('That is not in the Library any more. It may have been changed or removed since you opened this.');
      const out = act[params.act](f, body); if (out.ok !== false) said('kit.remembered', 'You changed something in the Library', '', { by: 'person' }); return out; },
    'GET /cos/kit/changes': () => ({ changes, days: 30 }),
    'POST /cos/kit/changes/<id>/undo': ({ params }) => { const c = changes.find(x => x.id === params.id); if (!c || c.undone) return refuse('That change cannot be put back any more.');
      c.new.forEach(cut); c.gone.forEach(f => put(f.who, f.path, f.text, f.date)); c.undone = true; said('kit.remembered', 'You put a change in the Library back as it was', '', { by: 'person' }); return {}; },
    'GET /cos/kit/jobs/<id>': ({ params }) => { const facts = all().filter(f => f.jobs.some(x => x.id === params.id));
      const title = (facts[0] ? facts[0].jobs.find(x => x.id === params.id).title : '') || '';
      const who = { job_pricing: 'Mara', job_cycles: 'Otto', job_note: 'Vera' }[params.id];
      return { job: params.id, title, learned: all().filter(f => f.job === params.id),
        told: who ? { coworker: who, at: now - 52 * 60000, facts: facts.map(f => ({ ...f, still: true })), left_out: [], project: '', others: ['the list of skills', 'the connectors'] } : null }; },
  } };
}
