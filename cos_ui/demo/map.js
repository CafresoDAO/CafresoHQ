/* Preview notes for the map in the Library, shaped like cos/kit_map.py's answer:
   enough of them that the brain looks the way it does after a few months. */
const DAY = 86400000;
const SAID = {
  Pricing: ['Mara', 'Mara', ['Why Team is the highlighted plan', 'Yearly pricing is ten months', 'How the pricing page is built', 'What readers asked about pricing', 'Pricing on phones', 'Fleet has no number on the page', 'Pricing history since September', 'Pricing table on small screens', 'Three pricing pages we compared', 'Currency on the pricing page', 'Refund words', 'Who looks at pricing twice']],
  Cycles: ['Otto', 'Otto', ['How fast each app burns cycles', 'Cycles prices this month', 'Topping up safely', 'Why cycles dropped after an update', 'Cycles for a new app', 'An alarm before members notice', 'What an update costs', 'How the calculator counts', 'Cycles left at the weekend', 'Ninety days is the floor']],
  'Weekly note': ['Vera', 'Vera', ['Voice and length', 'Sections that get replies', 'What readers asked in December', 'Note of 12 December', 'Note of 19 December', 'Sending checklist', 'Subject lines that worked', 'Pictures in the note', 'Quotes need a date']],
  ckBAT: ['Otto', 'Vera', ['How ckBAT moves between chains', 'Holders and who they are', 'Price sources compared', 'A transfer that got stuck', 'Fees in plain words', 'What each number on Pulse means', 'Supply is read on chain', 'Bridging needs two approvals', 'Pulse on a phone']],
  Tests: ['Kai', 'Kai', ['Tests that only fail at night', 'What to run before a page ships', 'How long the tests take', 'Tests in a fresh room', 'Checking at phone width', 'Tests for the sign-in page', 'What the slow tests waited for', 'Tests we removed and why', 'Say what you ran']],
  Website: ['Mara', 'Kai', ['Pictures go through one step', 'Links that broke', 'Words we do not use', 'What is left before launch', 'Fonts on the site', 'Speed on a slow phone', 'The footer', 'The site in Spanish', 'How the build works', 'Colours people could not read']],
  Rooms: ['Kai', 'Otto', ['Rooms rewind in seconds', 'What a room may reach', 'Rooms on Windows', 'When a room runs out of space', 'A room compared with a rented computer', 'Shared folders', 'Keeping work from a room']],
  'Sign-in': ['Otto', 'Kai', ['Signing in with a passkey', 'The day sign-in ran out of cycles', 'A second device', 'Questions from members', 'Words on the sign-in page', 'Signing out everywhere']],
  Competitors: ['Vera', 'Vera', ['How competitors charge', 'Free plans compared', 'First run compared', 'What others call an agent', 'Their phone apps', 'Who else runs on chain']],
  Launch: ['Vera', 'Mara', ['Launch plan for El Salvador', 'Launch day, hour by hour', 'Launch checklist', 'Questions we expect', 'Launch words in Spanish', 'What could go wrong', 'Who to tell first']],
  'Everything else': ['Mara', 'Kai', ['How Anthony likes updates', 'Lisbon hours', 'Office holidays', 'Reading list']],
};
const PARTS = ['We tried it in a fresh room first, so nothing on the live site was touched. The first go left out the case where somebody has no plan yet.',
  'The short version: do the small thing first and check it on a phone.', '## What to do next time\n\n- Read the numbers on the day, not from this note\n- Ask before anything is paid for\n- Write down what was run, not only that it passed',
  'People look for one answer, and every extra line moves it further down the page.', 'This was wrong until 14 December. The older figure is still in two places.',
  'Anthony said yes to this as long as it can be undone in one step.'];
let seed = 11;
const roll = () => { seed = (seed * 16807) % 2147483647; return seed / 2147483647; };

const notes = [], links = [], texts = {}, first = Date.now();
const subjects = Object.keys(SAID).map(name => ({ name, other: name === 'Everything else' }));
Object.entries(SAID).forEach(([, [main, second, titles]], subject) => titles.forEach((title) => {
  const by = roll() < 0.72 ? main : second, path = `Agents/${by}/notes/pages/${title.toLowerCase().replace(/[^a-z0-9]+/g, '-')}.md`;
  notes.push({ path, title, where: `${by}'s notes`, open: { tab: 'memory', who: 'coworker:' + by }, by, you: false, who: 'coworker:' + by, at: first - (roll() < 0.12 ? roll() * 0.8 : 1 + roll() ** 1.7 * 75) * DAY, words: 0, subject });
}));
notes.forEach((n, i) => {
  const near = notes.map((m, j) => j).filter(j => j !== i && notes[j].subject === n.subject), mine = [near[Math.floor(roll() * near.length)]];
  if (roll() < 0.5) mine.push(near[Math.floor(roll() * near.length)]);
  if (roll() < 0.35) mine.push(Math.floor(roll() * notes.length));
  const to = [...new Set(mine)].filter(j => j !== i);
  to.forEach(j => { if (!links.some(([a, b]) => (a === i && b === j) || (a === j && b === i))) links.push([i, j]); });
  const body = PARTS.filter(() => roll() < 0.45);
  texts[n.path] = `# ${n.title}\n\n${[...(body.length ? body : [PARTS[1]]), 'See also ' + to.map(j => `[[${notes[j].title}]]`).join(' and ') + '.'].join('\n\n')}\n`;
  n.words = texts[n.path].split(/\s+/).length;
});
const tied = new Map();
links.forEach(([a, b]) => { const s = notes[a].subject, t = notes[b].subject; if (s !== t) { const k = Math.min(s, t) + ',' + Math.max(s, t); tied.set(k, (tied.get(k) || 0) + 2); } });
const near = [...tied].map(([k, w]) => [...k.split(',').map(Number), w]);

export const noteHits = (q) => { const want = q.toLowerCase().split(/\s+/).filter(Boolean);
  return notes.filter(n => want.every(w => (n.title + ' ' + subjects[n.subject].name + ' ' + texts[n.path]).toLowerCase().includes(w)))
    .map(n => ({ path: n.path, kind: 'memory', title: n.title, where: n.where, open: n.open, snippet: texts[n.path].split('\n\n')[1].slice(0, 140), changed: n.at, score: 1 })); };
export default {
  routes: {
    'GET /cos/kit/map': () => ({ notes, links, subjects, near, total: notes.length, elsewhere: '' }),
    'POST /cos/kit/map/texts': ({ body }) => ({ texts: Object.fromEntries((body.paths || []).filter(p => texts[p]).map(p => [p, texts[p]])) }),
  },
};
