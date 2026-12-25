/* ── Floor language (OFFICE_AS_INTERFACE §4) ──────────────────────────────
   Pure helpers that translate runtime events into the office's physical
   vocabulary. The mapping is the ANIMATION API: one table, every backend.
   Kept import-free so scripts/test_floor.py can run this file verbatim.

   §4's binding rules apply to everything here:
   - honest   — a prop visit only plays while that tool is REALLY running;
                the snag line never claims anything but what happened.
   - cheap    — these return strings/classnames for CSS the floor already
                has (away placards, bubbles); no new animation tech.       */

/* Which prop a tool call walks the coworker to. Search wins over storage
   (VAULT_SEARCH is a bookshelf trip, not a cabinet one); anything we can't
   place honestly stays at the desk with the tool chip. */
function toolProp(name) {
  const n = String(name || '').toUpperCase();
  if (!n) return null;
  if (/SEARCH|LIBRARY|RESEARCH/.test(n)) return 'bookshelf';
  if (/WEB|HTTP|FETCH|URL|BROWSE/.test(n)) return 'phone';
  if (/VAULT|FILE|DIR|MEMORY|NOTE/.test(n)) return 'cabinet';
  return null;
}

/* What the placard says while they're away from the desk. Office words
   only (§6): the action, never the tool. */
const PROP_PLACARD = {
  cabinet:   'at the filing cabinet',
  bookshelf: 'at the bookshelf',
  phone:     'on the phone',
};

/* ── One vocabulary for a tool visit ──────────────────────────────────────
   §6's table has a binding row: `tool call` → "shown as the action itself:
   reading files, searching". FOUR surfaces were breaking it, each with its
   own hand-rolled string:

     desk bubble    🔍 memory_read: facts/france.md
     activity row   memory_read("facts/france.md")
     chat echo      📡 MEMORY_READ("facts/france.md") →
     delivery note  - Read facts/france.md         ← the only honest one

   The first three print the tool's internal name on the floor, in the most
   prominent place a coworker has (their own speech bubble). One table now,
   and the tenses differ only because the surfaces do: a bubble describes
   what is happening NOW, a log and a filed note describe what happened.

   Same taxonomy and same order as toolProp above — search before web,
   because WEB_SEARCH contains both words and is a trip to the bookshelf. */
/* MEMORY_WRITE and FILE_WRITE both came out "Opened notes/x.md" — the coworker
   saved something and the floor said they looked at it — and EXPORT_PPTX fell
   through to the default as "Checked deck.pptx" for work that produced a file. */
/* `fail` is the third tense, and it is not decoration. A tool can fail WITHOUT
   raising — a missing file, a path that isn't a directory, a command that exits
   non-zero all answer normally, with the explanation as the result, because the
   coworker needs that text to try something else. */
const VISIT_WORDS = [
  /* Asking a colleague (ASK_COWORKER). Neither a look nor a save: the
     coworker walked to another desk, and the answer is the result under
     the header. Ahead of the noun rows so nothing in the name matches one. */
  [/ASK_COWORKER/,               { now: 'asking',        past: 'Asked',     fail: "Couldn't ask",      icon: '🗣' }],
  /* One marker for the whole machine, so the subject is the tool's own name
     (run_command, move_files). No verb is claimed that the name may not be. */
  [/^COMPUTER$/,                 { now: 'at the computer:', past: 'On the computer:', fail: "Couldn't, on the computer:", icon: '🖥' }],
  [/^TOOLBOX$/,                  { now: 'using',         past: 'Used',      fail: "Couldn't use",      icon: '🧰' }],
  [/SEARCH|LIBRARY|RESEARCH/,    { now: 'searching for', past: 'Looked up', fail: "Couldn't look up", icon: '🔎' }],
  /* Asking, not doing. PUBLISH_SITE is the one tool here whose SUCCESS is a
     request: `run()` queues an approval and returns "Asked the boss to
     publish X — waiting for the stamp. Nothing is public yet." on every
     path. Its own doc says NOTHING is public until they stamp it, and the
     actual publish happens later, in the approval handler.
     Measured live 2026-08-15, office 9262:

       🌍 Published index.html
       Asked the boss to publish "index.html" — waiting for the stamp.
       Nothing is public yet.

     The heading and the line under it are about the same event and they
     disagree, and the heading is the half a boss skims. The table above
     models three outcomes — doing, did, failed — and this is a fourth:
     succeeded at ASKING. */
  [/PUBLISH/,                    { now: 'asking to publish', past: 'Asked to publish', fail: "Couldn't ask to publish", icon: '🌍' }],
  /* WALLET_SEND matched nothing above and fell to VISIT_DEFAULT, so the one tool
     in the registry that moves the boss's funds was captioned by the office as */
  [/SEND|TRANSFER|PAYOUT/,       { now: 'sending',       past: 'Sent',      fail: "Couldn't send",     icon: '💸',
                                   refused: 'Refused, so did not send', pending: 'Asked the boss to send' }],
  [/EXPORT|GENERATE/,            { now: 'making',        past: 'Made',      fail: "Couldn't make",     icon: '🖨' }],
  [/WRITE|APPEND|SAVE|NEW|CREATE/, { now: 'saving',      past: 'Saved',     fail: "Couldn't save",     icon: '📝' }],
  [/WEB|HTTP|FETCH|URL|BROWSE/,  { now: 'reading',       past: 'Read',      fail: "Couldn't read",     icon: '🌐' }],
  [/VAULT|FILE|DIR|MEMORY|NOTE/, { now: 'opening',       past: 'Opened',    fail: "Couldn't open",     icon: '📁' }],
];
/* Anything we don't recognise still gets an ACTION, never the tool's name.
   "Checked X" claims less than a wrong-but-confident verb would. */
const VISIT_DEFAULT = { now: 'checking', past: 'Checked', fail: "Couldn't check", icon: '🗒',
                        refused: 'Was refused, so did not', pending: 'Asked the boss about' };
/* One icon for every failed trip, whatever the prop. The verb is the honest
   part, but a boss skims icons first, and six different icons for six ways
   of not working is six chances to miss that nothing happened. */
const VISIT_FAIL_ICON = '⚠';
/* The two exceptions to that rule, and they earn it: neither is a thing
   that broke. A refusal is a decision, and a wait is not over yet — ⚠ over
   the second one would read as an outcome when there isn't one. Both still
   fall on the not-a-success side of the icon, which is the bit that matters
   at skim distance. */
const VISIT_OUTCOME_ICON = { refused: '🚫', pending: '⏳' };

/* Which of the tenses above a finished trip should be told in. A tool that
   only knows whether it worked keeps the two it always had; a tool that
   knows more says so on `meta.outcome` and gets the words for it. Unknown
   outcomes read as a plain failure rather than as a success — a caption the
   office cannot justify must claim less, never more. */
function visitTense(ev) {
  if (!ev || !ev.failed) return 'past';
  const o = String(ev.outcome || '');
  return (o === 'refused' || o === 'pending') ? o : 'fail';
}

function visitWords(name) {
  const n = String(name || '').toUpperCase();
  for (const [re, words] of VISIT_WORDS) if (re.test(n)) return words;
  return VISIT_DEFAULT;
}

/* What they visited, said plainly. The scheme is plumbing to a reader who
   can see it's a web address, and quotes around it are machine syntax. */
function visitSubject(arg, cap) {
  const s = String(arg || '').trim().replace(/^https?:\/\//i, '').replace(/\s+/g, ' ');
  const max = cap || 88;
  return s.length > max ? s.slice(0, max - 1).trimEnd() + '…' : s;
}

const VISIT_WHERE = [
  [/^MEMORY_/,               'in their notes'],
  /* EXPORT_* and GENERATE_* take a vault path and their own docs say "save
     to the vault", so they land in the same place VAULT_* does and get the
     same words. Checked against the registry rather than assumed. */
  [/^(VAULT|EXPORT|GENERATE)_/, 'in the cabinet'],
  [/^(FILE|DIR)_/,           'in the project'],
];

function visitWhere(name) {
  const n = String(name || '').toUpperCase();
  for (const [re, where] of VISIT_WHERE) if (re.test(n)) return where;
  return '';
}

/* The one-liner each surface composes from. `tense` is 'now' for a live
   bubble, 'past' for a log line or a filed note, and 'fail' / 'refused' /
   'pending' for the three ways a trip can end without having happened.
   Returns null when there's no subject to name — a visit with no argument
   has nothing honest to say beyond the walk the sprite is already doing. */
function visitLine(name, arg, tense, cap) {
  const subject = visitSubject(arg, cap);
  if (!subject) return null;
  const w = visitWords(name);
  /* A row that never spelled out the newer tenses borrows the default's
     words rather than falling back to `past`: a missing entry must not
     turn a refusal into "Sent". */
  const verb = tense === 'now' ? w.now
    : tense === 'past' ? w.past
    : (w[tense] || VISIT_DEFAULT[tense] || w.fail);
  /* Not on a trip that didn't happen. "Couldn't save x in their notes"
     reads as a place the attempt got to and a save that then failed there;
     the honest shape is the one without a destination. */
  const where = (tense === 'now' || tense === 'past') ? visitWhere(name) : '';
  return `${verb} ${subject}${where ? ' ' + where : ''}`;
}

/* Some tools take no argument at all — MEMORY_LIST is "show me everything on the
   shelf". */
function visitPlace(name, tense) {
  const prop = toolProp(name);
  /* A trip that did not happen must not borrow the placard: "the bookshelf"
     reads as a place they got to. Say plainly that they didn't. Every tense
     except the two that describe a trip that ARRIVED lands here — an
     unlisted one must fall on the honest side, or a `refused` with no
     argument walks the boss back to the placard. */
  if (tense !== 'now' && tense !== 'past') return "couldn't do that";
  if (prop && PROP_PLACARD[prop]) return PROP_PLACARD[prop];
  return tense === 'now' ? 'looking something up' : 'looked something up';
}

/* A visit, as structured data for the UI to render — never as text.
   Capped here rather than at each render site so one long page fetch can't
   push the coworker's actual answer off the screen. */
const VISIT_RESULT_CAP = 600;

function toVisit(ev) {
  if (!ev || !ev.name) return null;
  const tense = visitTense(ev);
  const head = visitLine(ev.name, ev.arg, tense, 60) || visitPlace(ev.name, tense);
  const raw = String(ev.result === undefined || ev.result === null ? '' : ev.result);
  const body = raw.length > VISIT_RESULT_CAP
    ? raw.slice(0, VISIT_RESULT_CAP).trimEnd() + '\n…'
    : raw;
  /* `name` and `arg` are not for the screen — `head` is what the boss
     reads, and it says the same thing in the office's words. They are here
     because a visit is also the office's only record of what a tool came
     back with, and `chatToMessages` replays that record to the brain when
     a coworker is asked to carry on from where they left off. Replaying a
     result needs the frame it arrived in: `[TOOL_RESULT: <name>]`, and the
     call above it, or the coworker is handed a page of text with nothing
     to say which of its own questions the text answers. Stored whole and
     uncapped, unlike `body` — an arg is a path or a query, short by
     nature, and a path cut short is a different path. */
  return {
    icon: ev.failed ? (VISIT_OUTCOME_ICON[tense] || VISIT_FAIL_ICON) : visitWords(ev.name).icon,
    head, body: body.trim(), at: ev.at || null, failed: !!ev.failed,
    /* Carried, not just consumed. `failed` alone was enough while there was
       one way to not-work; now the FILED note re-derives its own tense from
       this record long after the event is gone, and dropping the outcome
       here would leave that surface — the one that outlives everything —
       reading "Couldn't send" over a send still waiting for a stamp. */
    outcome: ev.outcome ? String(ev.outcome) : '',
    name: ev.name, arg: ev.arg === undefined || ev.arg === null ? '' : String(ev.arg).trim(),
    /* The computer tools keep a record the boss can open (views/computer.jsx). */
    ...(ev.view ? { view: String(ev.view) } : {}),
  };
}

/* Attach a visit to the message currently streaming. One helper because
   five call sites need it, and five hand-rolled copies is how the office
   ends up describing the same trip five ways (it already did, four times,
   before `visitLine`). */
function attachVisit(setChat, msgId, ev) {
  const visit = toVisit(ev);
  if (!visit || !setChat || !msgId) return false;
  setChat(prev => prev.map(m => m.id === msgId
    ? Object.assign({}, m, { visits: (m.visits || []).concat([visit]) })
    : m));
  return true;
}

/* The office's voice is not the coworker's to borrow. */
const _VISIT_VERBS = (() => {
  const words = VISIT_WORDS.map(([, w]) => w).concat([VISIT_DEFAULT]);
  const all = [];
  /* `fail` belongs here for the same reason past and now do: it is office
     voice, so a coworker must not be able to type it and have it render as
     the office reporting. A forged failure is as damaging as a forged
     success — it blames the tools for work they never declined to do. */
  for (const w of words) for (const v of [w.past, w.now, w.fail]) if (v && all.indexOf(v) === -1) all.push(v);
  return all;
})();
const _VISIT_ICONS = VISIT_WORDS.map(([, w]) => w.icon).concat([VISIT_DEFAULT.icon, VISIT_FAIL_ICON]);

/* Written HERE, next to the visit templates, because they are the same kind of
   sentence: the office narrating, inside someone else's speech bubble. */
const CHAT_CUT_NOTE = '_(cut off here — this reply stopped when the page reloaded. '
  + 'Ask again if you need the rest.)_';
const CHAT_GONE_NOTE = '_(nothing came back — this reply stopped when the page reloaded. '
  + 'Ask again when you want it.)_';

function _officeVoiceRe() {
  const icons = _VISIT_ICONS.map(i => i.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')).join('|');
  const verbs = _VISIT_VERBS.map(v => v.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')).join('|');
  const notes = [CHAT_CUT_NOTE, CHAT_GONE_NOTE]
    .map(n => n.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')).join('|');
  return new RegExp(
    `^[ \\t]*(?:📡[^\\n]*→|(?:${icons})[ \\t]+(?:${verbs})\\b[^\\n]*|(?:${notes}))[ \\t]*$`,
    'gm');
}

function stripOfficeVoice(text) {
  return String(text || '').replace(_officeVoiceRe(), '').replace(/\n{3,}/g, '\n\n').trim();
}

/* What a coworker says when a run fails (§4 error row, §7 "no raw error dumps —
   every failure is one honest sentence plus try again / ask differently / pick
   another coworker"). */
const SNAG_CAUSES = [
  /* The prompt did not fit the model. First, because these lines carry token
     counts that the status patterns below would read as HTTP codes. */
  [/context (?:length|size|window)|n_keep|n_ctx|tokens to keep|context[^\n]{0,20}overflow|prompt is too long|model ran out of room/i,
   'that model ran out of room — load it again with a larger context length, or pick a bigger one'],
  /* serve.py's own two-sentence answer, which the cap below cut off at
     "…is answering as a model, so there…". */
  [/office has no brain yet/i,
   'this office has no AI yet — connect one in Settings → Connections'],
  [/no api key|api[- ]?key (?:not|isn'?t) |missing api key|unauthor|invalid bearer|\b401\b/i,
   "that brain isn't signed in yet — add it in Settings, or give this to someone else"],
  [/\b429\b|rate.?limit|too many requests/i,
   'that brain is rate-limited right now — worth trying again in a minute'],
  [/insufficient|quota|billing|payment required|\b402\b/i,
   "that brain's account is out of credit — top it up or pick another coworker"],
  /* Every browser words a dead connection differently, and this pattern originally
     spoke only Chrome. */
  [/econnrefused|connection refused|enotfound|failed to fetch|network ?error|load failed|dns/i,
   "couldn't reach that brain — it looks offline from here"],
  /* "did not start responding" is how a cold LOCAL model reads: the driver
     gives up before the weights finish loading. Caught live — a first call
     to a freshly-woken Ollama produced `backend did not start responding
     within 20s`, which matched nothing here and so fell through to the raw
     first line, putting the §6-banned word "backend" straight into the
     floor bubble. Its own sentence, because "warming up" is the actionable
     part and "try again" really does work the second time (it did). */
  [/did ?n[o']?t start responding|did ?n[o']?t respond|not responding/i,
   "that brain didn't answer in time — it may still be warming up, so try again in a moment"],
  [/timed? ?out|etimedout|\b504\b/i,
   'that took too long, so I stopped waiting — try again or ask for less at once'],
  [/\b5\d\d\b|internal server error|service unavailable/i,
   "that brain's service is having trouble — not something you did"],
  /* Caught live by pointing a coworker at `ollama:model-that-does-not-exist`: the
     raw line "Ollama 404: model … not found" fell through the table and put a
     vendor name and an HTTP code on the floor bubble, which is exactly the raw
     dump §7 forbids. */
  [/(?:\b404\b[^\n]{0,40})?(?:model[^\n]{0,60}(?:not found|does ?n[o']?t exist)|no such model|unknown model|pull the model)/i,
   "that brain isn't installed on this machine — pick another coworker, or install it and try again"],
];

/* Just the cause, as a clause: "that brain isn't signed in yet — …".

   Surfaces that already supply their own subject and verb (an escalation
   headline naming the coworker, a card that says "blocked by") need this
   half without the "hit a snag" spine. They must NOT get it by stripping
   the prefix off snagSentence — that is exactly how the inbox ended up
   printing "Kenji that brain isn't signed in yet", a sentence with no
   verb. One classifier, two shapes, no regex surgery at the call site. */
function snagCause(raw) {
  const text = String(raw || '');
  for (const [re, sentence] of SNAG_CAUSES) {
    if (re.test(text)) return sentence;
  }
  return cleanCause(text);
}

/* The sanitiser WITHOUT the diagnosis — snagCause's own fallback, given a
   name so surfaces whose subject is not a brain can use it.

   Every sentence in SNAG_CAUSES says "that brain", because the table was
   written for coworker dispatch. Point it at a failure whose subject is
   something else and it answers confidently and wrongly: a failed probe of
   the office's OWN backend came back "couldn't reach that brain — it looks
   offline from here", which names the wrong thing and sends the boss to
   check the wrong place. (Same shape as the open note about file saves
   reporting a brain outage.) Routing those surfaces through snagCause trades
   a raw dump for a confident misdiagnosis, which is the worse of the two.

   So: use snagCause where a brain really is the subject, and cleanCause
   where it is not. This still satisfies §7's "no raw error dumps" — URLs,
   JSON shrapnel and multi-line stacks are stripped and the line is capped —
   it just declines to name a cause it cannot identify, which is the same
   call as the graph panel's "unformed". */
/* Splitting snagCause and cleanCause fixed the misattribution but threw away
   something useful: the patterns themselves are right, it is only the NOUN that
   was wrong. A vault delete that fails offline is not "couldn't reach that
   brain", but neither is it nothing — "the office isn't answering" is both true
   and actionable, and the office is what actually failed. */
const OFFICE_CAUSES = [
  [/econnrefused|connection refused|enotfound|failed to fetch|network ?error|load failed|dns/i,
   "the office isn't answering — check it's still running"],
  [/timed? ?out|etimedout|\b504\b/i,
   'that took too long, so I stopped waiting — try again'],
  [/\b5\d\d\b|internal server error|service unavailable/i,
   'the office ran into trouble doing that — not something you did'],
  /* Before the missing-file rule: a folder IS found, so falling through to
     "couldn't find that" told the boss the opposite of what happened. This
     one has a fix in it, which the generic sentence cannot offer. */
  [/is a folder, not a file|is a directory|eisdir/i,
   "that's a folder — open one of the files inside it"],
  /* 404 only — 403 belongs to the permission rule below. */
  [/\b404\b|not found|no such file|enoent/i,
   "the office couldn't find that — it may have been moved or renamed"],
  [/eacces|permission denied|\b403\b/i,
   "the office isn't allowed to touch that file"],
  [/enospc|no space left/i,
   'this machine is out of disk space'],
];

function officeCause(raw) {
  const text = String(raw || '');
  for (const [re, sentence] of OFFICE_CAUSES) {
    if (re.test(text)) return sentence;
  }
  return cleanCause(text);
}

/* A fourth subject: the REPOSITORY the boss asked the office to fetch. Same
   argument as officeCause — the patterns are fine, the noun matters. */
const REPO_CAUSES = [
  [/already exists and is not an empty directory/i,
   'there’s already a folder here with that name — give it a different one'],
  [/could not read username|authentication failed|permission denied \(publickey\)|terminal prompts disabled|invalid username or password/i,
   'that one’s private, and this machine isn’t signed in to GitHub'],
  [/could not resolve host|unable to access|failed to connect|network is unreachable/i,
   'couldn’t reach GitHub from this machine — check the connection'],
  [/repository not found|remote branch .* not found|does not appear to be a git repository/i,
   'no repository by that name — check the owner and name, and that it isn’t private'],
];

function repoCause(raw) {
  const text = String(raw || '');
  for (const [re, sentence] of REPO_CAUSES) {
    if (re.test(text)) return sentence;
  }
  return officeCause(text);
}

/* A fifth subject: OBSIDIAN, a separate app on the boss's machine reached
   through its Local REST API plugin. Same lesson as repoCause, found the same
   way — by running it. */
const OBSIDIAN_CAUSES = [
  [/econnrefused|connection refused|failed to fetch|network ?error|load failed/i,
   "Obsidian isn't running, or its Local REST API plugin is switched off"],
  [/\b401\b|\b403\b|unauthori[sz]ed|invalid.{0,12}(api )?key/i,
   'Obsidian turned down the API key — copy it again from its Local REST API settings'],
  [/timed? ?out|etimedout/i,
   "Obsidian didn't answer in time — it may still be starting up"],
  /* Gated out of reach by the vault pane, but a backend can change under a
     pane that is already open. The boss must not meet the raw sentence. */
  [/requires rest backend/i,
   'the Library is not pointed at Obsidian right now — switch it back in Connections'],
  [/\b404\b|not found/i,
   "Obsidian doesn't have a note at that path — its vault may be a different folder"],
];

function obsidianCause(raw) {
  const text = String(raw || '');
  for (const [re, sentence] of OBSIDIAN_CAUSES) {
    if (re.test(text)) return sentence;
  }
  return officeCause(text);
}

/* A sixth subject: the KEY the boss pastes on their FIRST run, and what the
   office said when asked to keep it. */
const KEY_CAUSES = [
  [/offline|no connection|failed to fetch|network ?error|load failed|econnrefused|enotfound/i,
   "couldn't reach your office to save that key — check it's still running, then hit Save again"],
  [/\b5\d\d\b|internal server error|service unavailable|write \.env|no space left|enospc/i,
   'your office could not write that key down — that is the office, not your key; the window it is running in will say why'],
  [/invalid[^\n]{0,24}key|key[^\n]{0,24}(?:is )?(?:invalid|malformed|not valid)/i,
   'your office read that key and turned it down as the wrong shape — copy it again from openrouter.ai/keys, whole, including the sk-or-v1 prefix'],
  [/unknown provider/i,
   "your office doesn't know that brain — pick a different one in Settings → Connections"],
];

/* The office's own words, dug out of the diagnostic wrapper: drop the
   `server 400: ` prefix and lift `error` out of the JSON body, so the
   fallback repeats a sentence a person wrote rather than the envelope a
   machine wrapped it in. cleanCause still runs over the result — it is the
   sanctioned sanitiser, and an office that answers with an HTML error page
   instead of JSON must not put a page of markup in a tour card. */
function serverWords(raw) {
  const t = String(raw || '').replace(/^\s*server\s+\d{3}\s*:\s*/i, '');
  const m = /"error"\s*:\s*"([^"]{1,200})"/.exec(t);
  return m ? m[1] : t;
}

function keyCause(raw) {
  const text = String(raw || '').trim();
  /* An office that refused and said nothing at all. cleanCause's own
     fallback ("something went wrong on the last run") is a floor line with
     no way out in it, and a card the reader is standing in front of, having
     just pressed a button, has to leave them somewhere to go. */
  if (!text) {
    return 'your office turned that key down without saying why — check it is running, then hit Save again';
  }
  for (const [re, sentence] of KEY_CAUSES) {
    if (re.test(text)) return sentence;
  }
  return 'your office turned that key down — ' + cleanCause(serverWords(text));
}

/* The clause as its own sentence, for a card whose subject is already the
   save the reader just asked for. Same shape and same reason as
   snagOpener: capitalising a clause by hand at the call site is exactly
   how the three snag shapes drifted apart the first time. */
function keyOpener(raw) {
  const c = keyCause(raw);
  return c.charAt(0).toUpperCase() + c.slice(1);
}

function cleanCause(raw) {
  const first = String(raw || '').split('\n')[0]
    .replace(/https?:\/\/\S+/g, '')            // URLs are noise in a bubble
    .replace(/[{}[\]"\\]/g, ' ')               // JSON shrapnel
    .replace(/\s+/g, ' ')
    .trim();
  const line = first || 'something went wrong on the last run';
  return line.length > 90 ? line.slice(0, 89).trimEnd() + '…' : line;
}

function snagSentence(raw) {
  return 'hit a snag — ' + snagCause(raw);
}

/* The third shape: the clause standing alone as its own sentence, for surfaces
   where the speaker is already obvious because the bubble IS them — the
   coworker's error bubble and the CEO's. */
function snagOpener(raw) {
  const c = snagCause(raw);
  return c.charAt(0).toUpperCase() + c.slice(1);
}

/* Driven by `agent.tools` — the capability the boss ACTUALLY granted at hire —
   so a room furnishes to what its occupant can really do, and the §4 walk
   destinations exist in the room the walk happens in. */
const KIT_RULES = [
  [/^(vault|files?|fs|disk|memory)$/i, 'cabinet'],
  [/^(web|email|mail|http|browse|slack)$/i, 'phone'],
  [/^(search|library|research|db|index)$/i, 'bookshelf'],
];

function deskKit(tools) {
  const list = Array.isArray(tools) ? tools : [];
  const out = [];
  for (const t of list) {
    for (const [re, prop] of KIT_RULES) {
      if (re.test(String(t)) && out.indexOf(prop) === -1) out.push(prop);
    }
  }
  if (!out.length) out.push('bookshelf');
  return out.slice(0, 2);
}

/* ── The wire between the runtime and the floor ───────────────────────────
   Six events carry every beat the office plays. They were raw string
   literals at ~30 sites across 10 files, and a typo in one is a SILENTLY
   dead beat: nothing throws, no warning appears, the animation simply
   never plays. (`cafresohq:coffee` was added that way — by hand, twice,
   in two files.) One table now, and the names are checked.

   Guarded for headless: scripts/test_floor.py runs this file verbatim
   under node, where there is no window. */
const FLOOR_EVENT = {
  tool:     'cafresohq:agentTool',       // { agentId, name, phase: start|done }
  screen:   'cafresohq:agentScreen',     // { agentId, text, phase }
  artifact: 'cafresohq:artifact',        // { agentId }
  walkIn:   'cafresohq:walkIn',          // { id, color }
  coffee:   'cafresohq:coffee',          // { agentId }
  activity: 'cafresohq:agentActivity',   // { agentId, agentName, color, kind }
};

/* Every floor beat is ABOUT a coworker: with no id the office has no room
   to play it in and drops the event on the floor (literally). Catching
   that at the emitter turns a silent no-op into one warning at the site
   that got it wrong, which is the whole point of routing through here. */
function floorEmit(kind, detail) {
  const name = FLOOR_EVENT[kind];
  if (!name) throw new Error('unknown floor event: ' + kind);
  const d = detail || {};
  if (!d.agentId && !d.id) {
    if (typeof console !== 'undefined' && console.warn) {
      console.warn(`[floor] ${kind} dropped — no agentId; the office cannot place it`);
    }
    return false;
  }
  if (typeof window === 'undefined' || !window.dispatchEvent) return false;
  try { window.dispatchEvent(new CustomEvent(name, { detail: d })); return true; }
  catch (_e) { return false; }
}

/* Subscribe; returns the unsubscribe so effects can just return it. */
function floorOn(kind, handler) {
  const name = FLOOR_EVENT[kind];
  if (!name) throw new Error('unknown floor event: ' + kind);
  if (typeof window === 'undefined' || !window.addEventListener) return () => {};
  window.addEventListener(name, handler);
  return () => window.removeEventListener(name, handler);
}

/* One shape for a tool line filed into the activity feed, so the call sites
   can't drift on tense the way they did — both wrote the PAST tense from the
   `start` phase, which put "saved report.md" in the feed before the save had
   been attempted, and left it there unchanged when the save failed.

   Call this on `done` only: the tense is chosen from the outcome, and the
   outcome does not exist yet at `start`. */
/* The row the activity feed files when a coworker's turn ends. */
/* `empty` is the third state, and it exists because the other two both say
   "finished". A run that produced no deliverable at all — nothing survived
   cleaning, nothing was filed, nothing was journalled — was filed on the
   feed as `finished "…" — but not all of it landed`, which reads as a
   mostly-successful turn with a rough edge. None of it landed. The office
   already knew: two lines away it declines to file and declines to journal
   on exactly this test. */
/* The two ways a run comes back without a delivery, in one place.

   They are different facts and the office had one word for both. "With
   nothing" is true of the run above; it is false of a coworker who spent
   the whole tool budget mid-chain, because that one comes back with real
   paragraphs — they are simply not the answer, since the office stopped
   handing out turns before the answer got written.

   One function, because three surfaces say this about one run: the desk
   line, the feed row and the spoken announcement. Three copies of a
   sentence is how they start giving three accounts of one afternoon. */
function shortfallLine(kind, subject) {
  const s = String(subject || '').replace(/\s+/g, ' ').trim().slice(0, 40);
  if (kind === 'ranout') {
    return s ? `stopped part-way through "${s}"` : 'stopped part-way through';
  }
  if (kind === 'cut') {
    return s ? `was cut off part-way through "${s}"` : 'was cut off part-way through';
  }
  /* A driver that would not start is not the same shortfall as a coworker who
     came back empty, and saying "came back with nothing" over an "⚠ Codex
     exited 127" banner blames the coworker for the machine. The distinction
     is the boss's next move: one of these is retried, the other is repaired. */
  if (kind === 'error') {
    return s ? `could not start work on "${s}"` : 'could not start work';
  }
  return s ? `came back from "${s}" with nothing` : 'came back with nothing';
}

function doneLine(subject, missed, shortfall) {
  const s = String(subject || '').replace(/\s+/g, ' ').trim().slice(0, 40);
  /* `shortfall` was a boolean meaning empty, and the row it chose said
     "with nothing". `true` still means empty, so a caller that has only
     ever had one kind of shortfall reads exactly as it did. */
  if (shortfall) return shortfallLine(shortfall === true ? 'empty' : shortfall, subject);
  const ok = !missed;
  if (!s) return ok ? 'finished and reported back ✓' : 'finished, but not all of it landed';
  return ok ? `finished "${s}" ✓` : `finished "${s}" — but not all of it landed`;
}

/* Why a workflow step is still sitting in the inbox, and what frees it. */
function chainHoldLine(blockedTitles, auto) {
  const names = (blockedTitles || [])
    .map(t => String(t || '').replace(/\s+/g, ' ').trim())
    .filter(Boolean)
    .map(t => `"${t.slice(0, 40)}"`);
  const what = names.length === 0 ? 'an earlier step'
    : names.length === 1 ? names[0]
    : names.length === 2 ? `${names[0]} and ${names[1]}`
    : `${names.slice(0, -1).join(', ')} and ${names[names.length - 1]}`;
  const one = names.length <= 1;
  return `waiting on ${what} — ${one ? 'that step has' : 'those steps have'} not `
    + `delivered yet, so this one has nothing to work from. Finish ${one ? 'it' : 'them'} and `
    + (auto ? 'this starts on its own.' : 'the office will ask you before starting this.');
}

/* The receipt for a handful of files, composed from what the server said. */
function uploadReceipt(res, opts) {
  const verb = (opts && opts.verb) || 'Filed';
  const where = (opts && opts.where) || '';
  const saved = (res && res.uploaded) || [];
  const failed = (res && res.failed) || [];
  const count = (res && typeof res.count === 'number') ? res.count : saved.length;
  if (!count && !failed.length) return null;
  /* No default conjugation: guessing the bare verb off the past one works
     for these two rooms and quietly mangles the third. A caller that gives
     no verb gets a phrasing that needs none. */
  const tried = (opts && opts.tried) || '';
  const plural = n => (n === 1 ? '' : 's');
  const parts = [];
  if (count) parts.push(`${verb} ${count} file${plural(count)}${where ? ' ' + where : ''}.`);
  if (failed.length) {
    /* Grouped by reason, not listed by file. Three refused names with no
       reason attached is a complete account of what happened and no way
       forward (§7); one reason stamped across all three is worse than none,
       because "hidden files are not accepted" over a file that failed on a
       full disk sends the boss to rename something that was never wrong. */
    const groups = [];
    failed.forEach(f => {
      const why = (f && f.error) || '';
      let g = groups.find(x => x.why === why);
      if (!g) groups.push(g = { why, names: [] });
      g.names.push((f && f.path) || '(unnamed)');
    });
    const list = (g) => g.names.slice(0, 3).join(', ')
      + (g.names.length > 3 ? ` and ${g.names.length - 3} more` : '');
    if (failed.length === 1) {
      const only = groups[0];
      const because = only.why ? ' — ' + only.why : '';
      parts.push(tried ? `Couldn't ${tried} "${only.names[0]}"${because}.`
        : `"${only.names[0]}" didn't make it${because}.`);
    } else {
      const head = tried ? `Couldn't ${tried} ${failed.length}`
        : `${failed.length} didn't make it`;
      const shown = groups.slice(0, 2)
        .map(g => (g.why ? g.why + ': ' : '') + list(g)).join('; ');
      const spare = groups.slice(2).reduce((n, g) => n + g.names.length, 0);
      parts.push(`${head} — ${shown}${spare ? '; and ' + spare + ' more' : ''}.`);
    }
  }
  /* A rename is not a failure — the file is filed, and it is filed under a
     name the boss did not type. Saying nothing means they go looking for
     "Ana's notes.md" in a Library that holds "Ana_s notes.md". */
  const renamed = saved.filter(f => f && f.renamedFrom);
  if (renamed.length === 1) {
    const r = renamed[0];
    const as = String(r.name || r.path || '').split(/[\/\\]/).pop();
    parts.push(`"${r.renamedFrom}" was filed as "${as}".`);
  } else if (renamed.length > 1) {
    parts.push(`${renamed.length} were filed under changed names — `
      + `the office can't use every character in a filename.`);
  }
  return { tone: failed.length ? 'warn' : 'success', text: parts.join(' ') };
}

function toolActivity(agent, ev, extra) {
  const tense = visitTense(ev);
  const line = visitLine(ev.name, ev.arg, tense, 40) || visitPlace(ev.name, tense);
  return {
    agentId: agent && agent.id, agentName: agent && agent.name,
    color: agent && agent.color, action: 'tool',
    text: String(line || '').toLowerCase(),
    ...(extra || {}),
  };
}

export { attachVisit, chainHoldLine, CHAT_CUT_NOTE, CHAT_GONE_NOTE, cleanCause, deskKit, doneLine, FLOOR_EVENT, floorEmit, floorOn, keyCause, keyOpener, PROP_PLACARD, obsidianCause, officeCause, repoCause, serverWords, shortfallLine, snagCause, snagOpener, snagSentence, stripOfficeVoice, toolActivity, toolProp, toVisit, uploadReceipt, visitLine, visitPlace, visitSubject, visitTense, visitWhere, visitWords };
