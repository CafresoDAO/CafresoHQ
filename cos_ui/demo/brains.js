/* Preview answers for Your AIs, shaped exactly like cos/brains.py's routes.
   Mara is on Claude Code, Otto on the Cafreso GPU, Vera on LM Studio, Kai on Codex.
   Tests run step by step, cards reorder, and LM Studio goes quiet for a while so
   the preview shows a job moving on. Nothing leaves the page. */
import { demoEmit } from './index.js';

const now = () => Date.now() / 1000;
const NAMES = { there: 'Found', signed: 'Signed in', has: 'Something to run', talks: 'Answers', tools: 'Uses tools', speed: 'Speed' };
const st = (id, state, text = '') => ({ id, name: NAMES[id], state, text });
const free = { kind: 'free', typical: { amount: 0, currency: 'USD' }, words: 'Free. It runs on this computer.' };
const plan = { kind: 'plan', typical: { amount: 0, currency: 'USD' }, words: 'On the plan you already pay for. No charge for a job, up to your plan’s limits.' };
const unknown = { kind: 'unknown', typical: null, words: 'Paid by use. The office does not know its price, so it asks before moving a job here.' };
const NODE = 'It needs Node.js, which also gives you the "npm" command.';

const passed = (name, model, first, wps, cold) => [
  st('there', 'ok', `${name} is answering.`), st('has', 'ok', `It will run ${model}${cold ? ', which has to load first' : ''}.`),
  st('talks', 'ok', 'It answered a small question.'), st('tools', 'ok', 'It asked for a tool, got the result and used it.'),
  st('speed', 'ok', `First word after ${first}, then about ${wps} words a second.`)];
const toolPassed = (name, version, first) => [
  st('there', 'ok', `${name} is installed, version ${version}.`), st('signed', 'ok', `You are signed in, as far as ${name} will say without being asked a question.`),
  st('talks', 'ok', 'It answered.'), st('tools', 'ok', 'It opened a file by itself and read what was in it.'), st('speed', 'ok', `First word after ${first}.`)];

const all = {
  lmstudio: {
    id: 'lmstudio', label: 'Your GPU (LM Studio)', name: 'LM Studio', kind: 'local', state: 'ready', speed: 54.6, by: 'address', near: true,
    why: 'LM Studio answers and can use tools. Ready for work.', driver: 'lmstudio', model: 'qwen3-14b-tools', chosen: '',
    runs: ['qwen3-14b-tools', 'gemma-3-12b', 'deepseek-r1-8b'], loaded: ['qwen3-14b-tools'], found: true, use: true, depth: 'full',
    steps: passed('LM Studio', 'qwen3-14b-tools', 'less than a second', 41), tested_at: now() - 420, checked_at: now() - 20, first_word_ms: 380,
    holds: 32768, version: '', testing: false, cost: free, extra: false,
    good_for: 'Private work that should never leave this computer, and long jobs where cost matters.',
    setup: { how: 'app', title: 'Use your own computer with LM Studio', link: 'https://lmstudio.ai',
             steps: ['Install LM Studio from lmstudio.ai and open it.', 'Download an AI in it. One marked for tool use works best for coworkers.', 'Open its Developer tab and turn on the server.'] } },
  cafreso: {
    id: 'cafreso', label: 'Cafreso GPU', name: 'The Cafreso GPU', kind: 'cafreso', state: 'ready', speed: 88.2, by: 'address', near: false,
    why: 'The Cafreso GPU answers and can use tools. Ready for work.', driver: 'lmstudio', model: 'cafreso-qwen3-32b', chosen: '',
    runs: ['cafreso-qwen3-32b'], loaded: ['cafreso-qwen3-32b'], found: true, use: true, depth: 'full',
    steps: passed('The Cafreso GPU', 'cafreso-qwen3-32b', 'less than a second', 66), tested_at: now() - 1500, checked_at: now() - 50, first_word_ms: 240,
    holds: 65536, version: '', testing: false, extra: false,
    cost: { kind: 'included', typical: { amount: 0, currency: 'USD' }, words: 'Comes with Cafreso Linux. No charge for a job.' },
    good_for: 'Everyday jobs with nothing to set up, on a GPU that Cafreso looks after.',
    setup: { how: 'cafreso', title: 'The Cafreso GPU', link: '', steps: ['The Cafreso GPU comes with Cafreso Linux. Open this office there and it is found by itself.'] } },
  'claude-code': {
    id: 'claude-code', label: 'Claude Code', name: 'Claude Code', kind: 'tool', state: 'ready', speed: null, by: 'tool', near: false,
    why: 'Claude Code answers and can use tools. Ready for work.', driver: 'claude-code', model: '', chosen: '', runs: [], loaded: null,
    found: true, use: true, depth: 'full', steps: toolPassed('Claude Code', '2.1.358', '3 seconds'), tested_at: now() - 86400 * 2, checked_at: now() - 200,
    first_word_ms: 2900, holds: 0, version: '2.1.358', testing: false, cost: plan, extra: false,
    good_for: 'Building and fixing software across many files, and jobs that need careful judgement.',
    setup: { how: 'tool', title: 'Use your Claude plan through Claude Code', link: 'https://claude.com/claude-code',
             steps: ['In a terminal, type "npm install -g @anthropic-ai/claude-code". ' + NODE, 'Type "claude" and sign in with your own account. The office never sees your sign-in.'] } },
  codex: {
    id: 'codex', label: 'Codex', name: 'Codex', kind: 'tool', state: 'ready', speed: null, by: 'tool', near: false,
    why: 'Codex is installed and signed in. Press Test now to see it do a small job.', driver: 'codex', model: '', chosen: '', runs: [], loaded: null,
    found: true, use: true, depth: 'light',
    steps: [st('there', 'ok', 'Codex is installed, version 0.180.0.'), st('signed', 'ok', 'You are signed in, as far as Codex will say without being asked a question.'),
            st('talks', 'skipped'), st('tools', 'skipped'), st('speed', 'skipped')],
    tested_at: 0, checked_at: now() - 100, first_word_ms: null, holds: 0, version: '0.180.0', testing: false, cost: plan, extra: false,
    good_for: 'Code changes, tests and reviews, on a ChatGPT plan you already have.',
    setup: { how: 'tool', title: 'Use your ChatGPT plan through Codex', link: 'https://developers.openai.com/codex',
             steps: ['In a terminal, type "npm install -g @openai/codex". ' + NODE, 'Type "codex" and sign in with your own account. The office never sees your sign-in.'] } },
  ollama: {
    id: 'ollama', label: 'Ollama', name: 'Ollama', kind: 'local', state: 'limited', speed: 23.1, by: 'address', near: true,
    why: 'Ollama writes its requests to use a tool as plain words, so the office cannot act on them and a coworker on it would get nowhere. In Ollama, pull one that lists tools among what it can do, then choose it on this card.',
    driver: 'ollama', model: 'llama3.2:3b', chosen: '', runs: ['llama3.2:3b', 'qwen3:8b'], loaded: ['llama3.2:3b'], found: true, use: true, depth: 'full',
    steps: [st('there', 'ok', 'Ollama is answering.'), st('has', 'ok', 'It will run llama3.2:3b.'), st('talks', 'ok', 'It answered a small question.'),
            st('tools', 'failed', 'Ollama writes its requests to use a tool as plain words, so the office cannot act on them and a coworker on it would get nowhere. In Ollama, pull one that lists tools among what it can do, then choose it on this card.'),
            st('speed', 'ok', 'First word after about a second, then about 17 words a second.')],
    tested_at: now() - 900, checked_at: now() - 30, first_word_ms: 1100, holds: 4096, version: '', testing: false, cost: free, extra: false,
    good_for: 'Chat and writing only for now: it cannot use tools, so coworkers cannot work on it.',
    setup: { how: 'app', title: 'Use your own computer with Ollama', link: 'https://ollama.com',
             steps: ['Install Ollama from ollama.com and start it.', 'In a terminal, type "ollama pull qwen3" and wait for it to finish.'] } },
};
const offer = (id, label, name, good_for, setup, extra, why) => ({
  id, label, name, kind: 'service', state: 'setup', speed: null, by: 'address', near: false, why: why || `${name} needs a key before it can be used. Add one under Add an AI.`,
  driver: id, model: '', chosen: '', runs: [], loaded: null, found: false, use: true, depth: '', steps: [], tested_at: 0, checked_at: now() - 60,
  first_word_ms: null, holds: 0, version: '', testing: false, cost: unknown, extra: !!extra, good_for, setup });
Object.assign(all, {
  gemini: offer('gemini', 'Gemini', 'Gemini', 'Reading a great deal at once, and research.',
    { how: 'key', title: 'Use Gemini with a key from Google', link: 'https://aistudio.google.com/apikey', key_for: 'gemini-api',
      steps: ['Google ended the free sign-in for Gemini’s command line tool, so Gemini needs a key.', 'Get one at Google AI Studio and paste it below. It is kept where this office keeps its other keys, and is never shown again.'] }),
  openrouter: offer('openrouter', 'OpenRouter', 'OpenRouter', 'One key for hundreds of AIs, some of them free. A good spare for when the others are busy.',
    { how: 'key', title: 'Use OpenRouter with a key', link: 'https://openrouter.ai/keys', key_for: 'openrouter',
      steps: ['Make an account at openrouter.ai and create a key there.', 'Paste it below. It is kept where this office keeps its other keys, and is never shown again.'] }),
  groq: offer('groq', 'Groq', 'Groq', 'Very fast answers for short jobs.',
    { how: 'key', title: 'Use Groq with a key', link: 'https://console.groq.com/keys', key_for: 'groq', steps: ['Create a key at console.groq.com and paste it below.'] }, true),
  openai: offer('openai', 'OpenAI', 'OpenAI', 'OpenAI’s own AIs, paid by use. A ChatGPT plan goes through Codex instead.',
    { how: 'key', title: 'Use OpenAI with a key', link: 'https://platform.openai.com/api-keys', key_for: 'openai', steps: ['Create a key at platform.openai.com and paste it below.'] }, true),
  anthropic: offer('anthropic', 'Claude (with a key)', 'Claude', 'Claude, paid by use. A Claude plan goes through Claude Code instead.',
    { how: 'key', title: 'Use Claude with a key', link: 'https://platform.claude.com/settings/keys', key_for: 'anthropic-api', steps: ['Create a key at platform.claude.com and paste it below.'] }, true),
  custom: offer('custom', 'Another AI', 'Your other AI', 'Anything else that speaks the same language as OpenAI: a company gateway, vLLM, llama.cpp, Together, Mistral.',
    { how: 'address', title: 'Use another AI by its address', link: '', key_for: 'custom', steps: ['Give its address. It usually ends in /v1.', 'Add its key if it needs one.'] },
    true, 'Your other AI has no address yet. Add one under Add an AI.'),
});

let order = ['lmstudio', 'cafreso', 'claude-code', 'codex', 'ollama'];
const rules = { keep_near: false, paid: 'ask', quiet_tests: true };
const people = [{ name: 'Mara', role: 'Web builder', brain: 'claude-code' }, { name: 'Otto', role: 'Looks after Internet Computer apps', brain: 'cafreso' },
                { name: 'Vera', role: 'Research and writing', brain: 'lmstudio' }, { name: 'Kai', role: 'Tests and reviews', brain: 'codex' }];
const keyed = {};
const healthy = (b) => b.found && b.use && b.state === 'ready';

function listing() {
  const who = people.map(p => {
    const line = (p.brain && all[p.brain].found ? [p.brain] : []).concat(order.filter(i => i !== p.brain));
    return { ...p, uses: line.find(i => healthy(all[i])) || '' };
  });
  const mine = order.map(i => ({ ...all[i], coworkers: who.filter(p => p.uses === i).map(p => p.name) }));
  return { brains: mine, order: [...order], more: Object.values(all).filter(b => !b.found).map(b => ({ ...b, coworkers: [] })),
           rules: { ...rules }, coworkers: who, arranged: true, looking: false, typical: { reads: 60000, of_which_repeated: 40000, writes: 6000 } };
}

/* What a finished test finds for each AI in the preview. */
function outcome(b) {
  if (b.id === 'ollama') {
    if (b.chosen === 'qwen3:8b') return { state: 'ready', steps: passed('Ollama', 'qwen3:8b', 'about a second', 22), speed: 29.4, first_word_ms: 900, model: 'qwen3:8b',
                                           good_for: 'Private work on this computer, started from a terminal with nothing else to open.' };
    return { state: 'limited', steps: all.ollama.steps, speed: 23.1, first_word_ms: 1100 };
  }
  if (b.by === 'tool') return { state: 'ready', steps: toolPassed(b.name, b.version, b.id === 'codex' ? '4 seconds' : '3 seconds'), first_word_ms: b.id === 'codex' ? 4100 : 2900 };
  if (b.kind === 'service') {
    const model = { openrouter: 'openrouter/free', gemini: 'gemini-3.6-flash', groq: 'llama-3.3-70b-versatile', openai: 'gpt-6.1-terra', anthropic: 'claude-sonnet-5-6', custom: 'house-ai' }[b.id];
    const cost = b.id === 'openrouter' ? { kind: 'free', typical: { amount: 0, currency: 'USD' }, words: 'Free, with a daily limit set by OpenRouter.' }
      : b.id === 'custom' ? unknown
        : { kind: 'paid', typical: { amount: { gemini: 0.075, groq: 0.04, openai: 0.07, anthropic: 0.104 }[b.id], currency: 'USD' },
            words: `Paid by use: about ${{ gemini: '8 cents', groq: '4 cents', openai: '7 cents', anthropic: '10 cents' }[b.id]} for a typical job.` };
    return { state: 'ready', model, cost, speed: 96, first_word_ms: 620, holds: 200000, runs: [model],
             steps: [st('there', 'ok', `${b.name} is answering.`), st('signed', 'ok', 'It accepted the key.'), ...passed(b.name, model, 'less than a second', 72).slice(1)] };
  }
  return { state: 'ready', steps: passed(b.name, b.model, 'less than a second', Math.round(b.speed * 0.75)), speed: b.speed, first_word_ms: b.first_word_ms };
}

function runTest(b) {
  if (b.testing) return;
  if (b.kind === 'service' && !keyed[b.id]) {
    Object.assign(b, { steps: [st('there', 'skipped', 'Not asked: it has no key yet.'), st('signed', 'failed', b.why), st('has', 'skipped'), st('talks', 'skipped'), st('tools', 'skipped'), st('speed', 'skipped')] });
    return;
  }
  const end = outcome(b);
  const line = end.steps.map(s => s.id);
  b.testing = true;
  let done = 0;
  const show = () => { b.steps = line.map((id, i) => i < done ? end.steps[i] : st(id, i === done ? 'running' : 'waiting')); };
  show();
  const tick = setInterval(() => {
    done += 1;
    if (done < line.length) { show(); return; }
    clearInterval(tick);
    const first = !b.found;
    Object.assign(b, end, { testing: false, depth: 'full', tested_at: now(), checked_at: now(), found: true,
                            why: end.state === 'ready' ? `${b.name} answers and can use tools. Ready for work.` : end.steps.find(s => s.state === 'failed').text });
    if (first && !order.includes(b.id)) order.push(b.id);
    demoEmit({ kind: 'brain.tested', text: end.state === 'ready' ? `${b.name} passed its test.` : `${b.name} did not pass its test. ${b.why}`,
               data: { brain: b.id, label: b.label, state: b.state, speed: b.speed, by: 'person' } });
  }, 650);
}

const known = (id) => all[id] ? null : { ok: false, error: 'That AI is not one this office knows.' };

export default {
  routes: {
    'GET /cos/brains': () => listing(),
    'POST /cos/brains/find': () => listing(),
    'POST /cos/brains/order': ({ body }) => {
      const want = (Array.isArray(body.order) ? body.order : []).filter((i, n, a) => order.includes(i) && a.indexOf(i) === n);
      if (!want.length) return { ok: false, error: 'That order has none of your AIs in it. Nothing was changed.' };
      order = want.concat(order.filter(i => !want.includes(i)));
      return listing();
    },
    'POST /cos/brains/rules': ({ body }) => {
      if ('paid' in body && !['ask', 'never'].includes(body.paid)) return { ok: false, error: 'A paid AI can be asked about each time, or never used as a fallback. Nothing was changed.' };
      Object.assign(rules, body);
      return listing();
    },
    'POST /cos/brains/coworkers/<name>': ({ params, body }) => {
      const p = people.find(x => x.name === params.name);
      if (p) p.brain = body.brain || '';
      return listing();
    },
    'POST /cos/brains/<id>/test': ({ params, body }) => {
      const bad = known(params.id);
      if (bad) return bad;
      if (!body.quick) runTest(all[params.id]);
      return { brain: { ...all[params.id], coworkers: [] }, testing: all[params.id].testing };
    },
    'POST /cos/brains/<id>/use': ({ params, body }) => { const bad = known(params.id); if (bad) return bad; all[params.id].use = body.use !== false; return listing(); },
    'POST /cos/brains/<id>/runs': ({ params, body }) => {
      const bad = known(params.id);
      if (bad) return bad;
      const b = all[params.id];
      b.chosen = body.runs || '';
      b.model = b.chosen || b.runs[0] || '';
      Object.assign(b, { depth: 'light', speed: null, first_word_ms: null, state: 'ready', why: `${b.name} is there and has something to run. Press Test now to see it answer.`,
                         steps: [st('there', 'ok', `${b.name} is answering.`), st('has', 'ok', `It will run ${b.model}.`), st('talks', 'skipped'), st('tools', 'skipped'), st('speed', 'skipped')] });
      return listing();
    },
    /* The old office's own route for a key. In the preview the key goes nowhere at all. */
    'POST /agent/key': ({ body }) => {
      const b = Object.values(all).find(x => x.setup.key_for === body.driver);
      if (!b) return { ok: false, error: 'That AI does not take a key.' };
      if (b.setup.how === 'key' && String(body.key || '').length < 8) return { ok: false, error: 'That does not look like a key. Copy the whole thing and paste it again.' };
      keyed[b.id] = true;
      return { authenticated: true, reachable: true };
    },
  },
  events: [
    { kind: 'brain.tested', text: 'LM Studio passed its test.', at: Date.now() - 420000, data: { brain: 'lmstudio', label: 'Your GPU (LM Studio)', state: 'ready', by: 'office' } },
    { kind: 'brain.tested', text: 'Ollama did not pass its test. ' + all.ollama.why, at: Date.now() - 900000, data: { brain: 'ollama', label: 'Ollama', state: 'limited', by: 'office' } },
  ],
  /* While you watch: LM Studio is closed for a while, Vera's job moves on, then it is back. */
  start: (emit) => {
    const lm = all.lmstudio;
    const off = setTimeout(() => {
      if (lm.testing) return;
      const steps = lm.steps;
      Object.assign(lm, { state: 'down', why: 'LM Studio is open but its server is off. Turn on the server in its Developer tab.', depth: 'light', checked_at: now(),
                          steps: [st('there', 'failed', 'LM Studio is open but its server is off. Turn on the server in its Developer tab.'), st('has', 'skipped'), st('talks', 'skipped'), st('tools', 'skipped'), st('speed', 'skipped')] });
      emit({ kind: 'brain.down', text: 'LM Studio stopped answering. ' + lm.why, data: { brain: 'lmstudio', label: lm.label, why: lm.why, notify: true, app: 'brains', tone: 'bad' } });
      const to = order.map(i => all[i]).find(b => b.id !== 'lmstudio' && healthy(b) && !(rules.keep_near && !b.near));
      if (to) emit({ kind: 'brain.fell_back', text: `Vera’s job moved from Your GPU (LM Studio) to ${to.label}.`, coworker: 'Vera', job: 'job_weekly',
                     data: { brain: to.id, instead_of: 'lmstudio', label: to.label, notify: true, app: 'brains' } });
      back = setTimeout(() => {
        if (lm.state !== 'down') return;
        Object.assign(lm, { state: 'ready', why: 'LM Studio answers and can use tools. Ready for work.', depth: 'full', steps, tested_at: now(), checked_at: now() });
        emit({ kind: 'brain.back', text: 'LM Studio is answering again.', data: { brain: 'lmstudio', label: lm.label, notify: true, app: 'brains', tone: 'good' } });
      }, 30000);
    }, 40000);
    let back = 0;
    return () => { clearTimeout(off); clearTimeout(back); };
  },
};
