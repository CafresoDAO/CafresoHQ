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
/* Ordered: the VERB patterns run before the NOUN ones, because the table
   used to key on the noun alone and so described every write as a read.
   MEMORY_WRITE and FILE_WRITE both came out "Opened notes/x.md" — the
   coworker saved something and the floor said they looked at it — and
   EXPORT_PPTX fell through to the default as "Checked deck.pptx" for work
   that produced a file.

   The default's reasoning is right and stays: an unknown tool gets a modest
   verb rather than a confident wrong one. But "Opened" for a write is not
   claiming less, it is claiming something else, and it costs the boss the
   one bit that matters — whether anything changed. */
/* `fail` is the third tense, and it is not decoration. A tool can fail
   WITHOUT raising — a missing file, a path that isn't a directory, a
   command that exits non-zero all answer normally, with the explanation as
   the result, because the coworker needs that text to try something else.
   Every surface here used to read "there is a result" as "it worked", and
   caption it in the past tense. Watched live 2026-08-13: a DIR_LIST of a
   path that did not exist rendered as

     📁 Opened ./site
     Not a directory: ./site

   — the office asserting success in its own voice, one line above its own
   evidence to the contrary. The boss scanning headers (which is what
   headers are FOR) reads that as a directory that was opened. */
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
  /* Money leaving the wallet. WALLET_SEND matched nothing above and fell
     to VISIT_DEFAULT, so the one tool in the registry that moves the boss's
     funds was captioned by the office as

       🗒 Checked ICP 0.05 aaaaa-bbbbb-ccccc-ddddd-cai : tip for the review

     on the desk bubble, in the activity feed and in the delivery note. Its
     own doc used to say it "settles automatically" under the agent's spend cap —
     no stamp, no card, nothing else on screen (since 2026-11-20 every send waits for approval, but the caption rule below still stands) — so "Checked" is the only
     account the boss ever gets of a transfer that already happened, and
     the feed is the surface that outlives the chat.

     The default's reasoning does not cover this. A modest verb is the right
     answer for a tool whose effect is unknown; a send's effect is known and
     irreversible, and "Checked" is not claiming less than "Sent", it is
     claiming the opposite — that nobody was paid. Same argument the WRITE
     row was added for, one category worse.

     `fail` matters as much as `past` here: a send that was refused must not
     read as a send that went through. Ahead of the noun rows so a future
     FILE_SEND is a send first; nothing else in the registry contains any of
     these words (WALLET_BALANCE stays an honest "Checked").

     `refused` and `pending` are this row's own two extra tenses, and they
     exist because "not sent" is three different facts to whoever has to
     decide what to do next. A send the boss DECLINED is finished business —
     sending it again means overruling them. A send waiting on their stamp
     is live and must not be re-issued, or the payee gets paid twice when
     the stamp lands. A send that broke on the ledger may be worth another
     attempt. Collapsing all three into "Couldn't send" is honest about the
     money and useless about the next move; only WALLET_SEND can currently
     tell them apart, so only WALLET_SEND spells them out. */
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

/* A relative path names a file. It does not name WHOSE.

   Three different destinations reach this function as bare relative paths,
   and until this table they all rendered the same sentence:

     MEMORY_WRITE  work/preferences.md   → the coworker's own private notes
     VAULT_NEW     work/preferences.md   → the boss's filing cabinet
     FILE_WRITE    work/preferences.md   → the boss's project on disk

   "Saved work/preferences.md" is true of all three and useful for none.
   The office already learned this the expensive way: a coworker asked to
   build a file "in the Site Check project folder" filed it into its own
   notes instead, said so in words that sounded like the project, and the
   floor repeated the ambiguous path back in the office's own voice — the
   one voice the boss is entitled to trust. The rename that fixed the
   PROMPT is in hq-runtime.jsx; this is the reporting half.

   Deliberately the same three words the rest of the product uses for these
   places (their notes / the cabinet / the project), not new nouns. Read
   tools get it too: "Opened budget.md in the cabinet" tells the boss which
   budget.md was read, which is the same question. */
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

/* Some tools take no argument at all — MEMORY_LIST is "show me everything
   on the shelf". `visitLine` returns null for those (a filed-note line
   reading "Opened" with no target is useless), and the live surfaces used
   to fall back to "checked something", which was measured on a real run
   and says nothing.

   But the office DOES know something: which prop they walked to. So the
   fallback is the placard the floor already shows above their empty desk —
   the same words, in the same voice, for the same trip. */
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

/* ── The office's voice is not the coworker's to borrow ───────────────────
   Caught live, and it is the worst thing found on this floor so far. Asked
   a local model to check its memory, the chat came back:

     📡 MEMORY_READ("facts/france.md") →
     Found note on French capitals in memory!
     [Vault path: Research/capitals-of-europe.md]

     📁 Opened facts/france.md
     (no memory at "facts/france.md")

   The second block is the office reporting what really happened. The FIRST
   is the model writing a tool visit that never occurred, in the office's
   own format, complete with an invented result and an invented vault path.
   To the boss the two are the same kind of line, and one of them is a
   fabricated fact attributed to their own filing cabinet.

   It learned the format from us: every past visit is stored in the chat
   message text, and that text goes straight back as conversation history.
   So the fix is at the source — the office's report of its own actions
   never re-enters the model's context as something the model said.

   Only the HEAD line goes. The result body underneath stays: it is real
   information the model legitimately needs, and stripping it would make
   the next turn dumber to no purpose. What's removed is the TEMPLATE.

   The legacy `📡 NAME("arg") →` shape is matched too, because histories
   written before the office changed its wording still carry it — and it is
   the exact shape the forgery above imitated. */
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

/* What the office says in a coworker's bubble about a reply the page did
   not outlive (#348's read-scrub, app/storage.jsx `chatOnLoad`). Written
   HERE, next to the visit templates, because they are the same kind of
   sentence: the office narrating, inside someone else's speech bubble.

   #348 baked these straight into `text`, which is right for the screen —
   a bubble that came back from a reload with nothing in it is the defect
   that ticket fixed — and wrong one file over. `chatToMessages` is "the
   single choke point where stored chat becomes prompt", and a message's
   `text` is what it sends as that speaker's own `assistant` turn. Measured
   under node on the real `persistableChat → chatOnLoad → chatToMessages`
   chain, an interrupted reply that used to contribute NOTHING to the
   envelope (`if (text)` dropped the empty placeholder) now contributes:

     { role: 'assistant',
       content: '_(nothing came back — this reply stopped when the page
                 reloaded. Ask again when you want it.)_' }

   — a turn the coworker never spoke, in the grammatical slot every chat
   API defines as "you said this", telling the model to tell the boss to
   ask again. Exactly the forgery `stripOfficeVoice` exists to stop, from
   the office's own pen this time.

   So they are office voice, and they leave at the same door. The empty
   case then strips to '' and the turn is dropped whole, which is the
   pre-#348 envelope exactly; the partial case keeps the tokens that
   really arrived and drops only the narration, which is this function's
   standing rule — "Result bodies survive; only the template goes." */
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

/* What a coworker says when a run fails (§4 error row, §7 "no raw error
   dumps — every failure is one honest sentence plus try again / ask
   differently / pick another coworker").

   Driving a real failed run through the floor showed this was still a log
   line wearing a speech bubble: it said

     "hit a snag — OpenRouter 503: error : openrouter: no API key configured"

   — an HTTP status, a doubled "error :", a provider name, and "API key",
   which §6 bans outright. The cause was recognisable and the fix was
   actionable, and the bubble said neither.

   SNAG_CAUSES maps only failures we can identify with confidence. Anything
   unrecognised falls through to the old cleaned first line: a wrong-but-
   confident diagnosis is worse than a vague honest one. */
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
  /* Every browser words a dead connection differently, and this pattern
     originally spoke only Chrome. `network error` (with a space) does NOT
     match Firefox's `NetworkError when attempting to fetch resource`, and
     nothing here matched Safari's terse `Load failed` — so on two of the
     three major engines a plain offline failure fell straight past the
     classifier into the raw-first-line fallback, on EVERY surface that uses
     it, not just one. Caught by unplugging the network under a real vault
     delete and reading the toast: "NetworkError when attempting to fetch
     resource." reached the boss verbatim, which is the §7 leak this table
     exists to stop. `networkerror` is written unspaced on purpose. */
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
  /* Model-not-installed. Caught live by pointing a coworker at
     `ollama:model-that-does-not-exist`: the raw line "Ollama 404: model …
     not found" fell through the table and put a vendor name and an HTTP
     code on the floor bubble, which is exactly the raw dump §7 forbids.

     It earns its own sentence rather than folding into the 404-ish
     network case, because the cure is completely different — nothing is
     offline and retrying will never help; the brain this coworker was
     hired with simply is not on the machine. That is also the single most
     likely failure for the audience §08 names: a non-guru picks a model
     they do not have. Placed AFTER the 5xx rule so a genuine server error
     still wins, and it does not match a bare "404" alone — "not found"
     or "no such model" has to be there too, or an unrelated 404 would be
     mis-diagnosed with confidence, which this table's own header warns
     is worse than a vague honest answer.

     The character budget between "model" and "not found" is 60, not the
     20 the first cut used: the real string is
     `Ollama 404: model "model-that-does-not-exist" not found`, and the
     quoted name alone is 28 characters. The regex read correctly and
     missed the only case it was written for — found by unit-testing the
     classifier against the VERBATIM error rather than a paraphrase. */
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
/* ── The same knowledge, worded for the OFFICE ────────────────────────────
   Splitting snagCause and cleanCause fixed the misattribution but threw away
   something useful: the patterns themselves are right, it is only the NOUN
   that was wrong. A vault delete that fails offline is not "couldn't reach
   that brain", but neither is it nothing — "the office isn't answering" is
   both true and actionable, and the office is what actually failed.

   Found by census after the settings probe: TWELVE call sites were passing
   non-brain failures through snagCause — every file operation and publish in
   views/projects.jsx, all three vault paths, app/storage.jsx, the delivery
   share. Some of that was mine, from earlier the same day: widening the
   connectivity pattern so an offline vault delete stopped leaking
   "NetworkError when attempting to fetch resource" verbatim ALSO made it
   claim a brain was offline. One fix, two subjects, and I only checked one.

   hq-runtime.jsx already had this lesson written down for BROWSER_FETCH —
   "a page is not a brain", snagCause applied and then taken back out. It was
   true there, true here, and nobody had generalised it.

   Three shapes now, one classifier: snagCause when a brain really is the
   subject, officeCause when the office is, cleanCause when nothing can be
   said with confidence. */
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
  /* 404 only — 403 belongs to the permission rule below. Both used to be
     matched here (`\b40[34]\b`), which put this "not found" rule ahead of
     the eacces/403 rule and swallowed every bare 403 before that rule ever
     ran: a permission-denied file op reported "the office couldn't find
     that — it may have been moved or renamed" (told the boss to go looking
     for a file that was there the whole time) instead of "the office isn't
     allowed to touch that file", and the dedicated 403 branch below was
     dead code except when the raw text also said "eacces" or "permission
     denied" in words. */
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

/* A fourth subject: the REPOSITORY the boss asked the office to fetch.
   Same argument as officeCause — the patterns are fine, the noun matters.
   Falling straight through to officeCause is not merely vague here, it is
   wrong: git's "Repository not found" hits that table's generic /not found/
   rule and answers "the office couldn't find that — it may have been moved
   or renamed", which describes a file on this machine, not a GitHub name
   that was mistyped or belongs to a private repo. So these run FIRST and
   the office table stays the fallback.

   Sentences name the fix, because every one of these has one the boss can
   act on — §7's "one honest sentence + a way forward". */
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
   through its Local REST API plugin. Same lesson as repoCause, found the
   same way — by running it. #123 restored open-in-Obsidian, then shut the
   plugin and clicked it, and the office said:

       Couldn't open that in Obsidian — the office isn't answering —
       check it's still running

   The office answered perfectly well; it returned a 502 saying Obsidian
   had refused the connection. But the plugin's ECONNREFUSED reached the
   OFFICE_CAUSES table, whose first rule owns that word for the office
   itself, so the one sentence the boss got named the wrong program and
   sent them to check the wrong thing. The patterns are right; the noun is
   wrong. That is verbatim the paragraph above OFFICE_CAUSES, one subject
   further out — and it is worth writing down that the census that found
   twelve of these could not have found this one: there was no call site
   to census until this ticket added it.

   Every sentence names the fix, because for this subject there always is
   one and it is never in this app — Obsidian is a window the boss can go
   and open. Falls through to officeCause, which stays the fallback. */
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

/* A sixth subject: the KEY the boss pastes on their FIRST run, and what
   the office said when asked to keep it.

   `hermesSetProvider` in claude-client.jsx has a documented contract — it
   never throws and never returns ok:false; a refusal comes back as
   `{serverStored: false, detail: 'server 400: {"error": "invalid
   OpenRouter key"}'}`. That detail is a DIAGNOSTIC, assembled for a caller
   to classify: an HTTP status code, a colon, and 120 bytes of whatever the
   office's response body happened to be. #297 taught the tour step to read
   `serverStored` correctly, which was the bug it was hunting, and then put
   that diagnostic on the screen verbatim, in brackets, under a lead
   sentence that names the tester's key as the cause whatever happened:

       ✕ Couldn't save — check the key and try again.
         (server 400: {"error": "invalid OpenRouter key"})
       ✕ Couldn't save — check the key and try again.
         (offline — saved locally)

   Two §7 failures in one line, on the FIRST wall a beta tester meets. The
   first reading is a JSON blob and a status code in a tour card — the same
   raw dump §7 forbids on the floor, here on the surface with the least
   experienced reader in the app in front of it. The second is worse than
   raw, it is WRONG: the office was never reached, the key is fine, and the
   sentence sends the tester back to re-copy a key that was never the
   problem — then contradicts itself two words later by saying the thing it
   just called a failure was "saved locally".

   So the same split as every subject above: the patterns are right, the
   NOUN is what changes. Here the subject is a save, and the honest answer
   turns on WHO refused it — the office's key check, the office's disk, or
   nothing at all because nobody answered. Every sentence names a way
   forward, because on this surface there always is one: re-copy the key,
   start the office, or look at the window the office is running in.

   Matched against the FULL detail, status code and all, because the status
   is the only thing that distinguishes an office that broke (5xx) from one
   that read the key and said no (400) when the body is empty or is HTML
   from a proxy. serverWords() is used for the FALLBACK only, where the
   office's own authored prose is the best thing left to repeat. */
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

/* The third shape: the clause standing alone as its own sentence, for
   surfaces where the speaker is already obvious because the bubble IS
   them — the coworker's error bubble and the CEO's.

   snagSentence is the INBOX shape. Those rows render "NAME + text", so
   "Kenji hit a snag — that brain isn't signed in yet" needs the verb to
   have a spine. Put the same string in a bubble the CEO is speaking and
   the subject vanishes: "⚠ hit a snag — couldn't reach that brain — it
   looks offline from here", a log line with two dashes in it, which is
   what the front door said until this was written down.

   It exists as a function for the reason the other two do: chatErrorText
   was already capitalising the clause by hand, and a second call site
   copying that expression is exactly how these three shapes drifted apart
   the first time. */
function snagOpener(raw) {
  const c = snagCause(raw);
  return c.charAt(0).toUpperCase() + c.slice(1);
}

/* Which props stand in a coworker's room. Driven by `agent.tools` — the
   capability the boss ACTUALLY granted at hire — so a room furnishes to
   what its occupant can really do, and the §4 walk destinations exist in
   the room the walk happens in.

   Honesty note: this is capability, never achievement. A cabinet means
   "may open the vault", not "has filed a lot" — the papers pile and the
   out-tray are the earned counters, and they already read real numbers.
   An agent with no declared tools still gets a shelf: a bare office would
   read as broken, and a shelf claims nothing. Capped at two so the room
   stays legible at ×2 scale. */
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
/* The row the activity feed files when a coworker's turn ends.

   It used to be `finished "<subject>" ✓`, unconditionally, written from
   inside the run before the honesty guards had been consulted. So the run
   that emitted an unclosed [MEMORY_WRITE: …] — nothing saved, empty vault,
   and the office's own note in the chat bubble reading "nothing was saved
   to their memory … it is not there however it was described above" —
   was filed in the same breath as

     finished "Save a note in your own memory at work/p" ✓

   Two office surfaces, one turn, opposite claims. The feed is also the
   surface that OUTLIVES the chat: it is what the Gazette reads back the
   next morning and what the boss scrolls a day later, by which time the
   contradicting note is far up a thread nobody re-reads.

   `missed` is how many honesty notes fired (HQ.honestyNotes). The tick is
   the claim, so the tick is what goes. "not all of it landed" rather than
   a count, because the count is of NOTES, not of lost work, and the notes
   themselves — carried in the row's detail — are where the specifics
   belong. `finished` stays either way: the turn did end, and that part was
   never the lie. */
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

/* Why a workflow step is still sitting in the inbox, and what frees it.

   A chained step only runs when everything it depends on is `done`. That
   check has always been made and its answer has always been discarded:
   when it came back false the office dispatched nothing, raised nothing
   and said nothing, and the waiting card sat in the inbox looking exactly
   like a card nobody had got round to. Measured 2026-08-16 on office 9280
   — step one stopped part-way, step two's card read `Beta probe one three
   one · Assign… · MED`, and the word "workflow" appeared nowhere on the
   board.

   Split on `auto`, for the same reason #127's stop-note splits on `chat`:
   the two halves of this sentence are promises about different machinery.
   With auto-dispatch the office really does start the next step by
   itself; without it the office asks first, and telling a boss it will
   run on its own when a stamp is waiting for them is how a pipeline sits
   still while everyone believes it is moving. */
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

/* The receipt for a handful of files, composed from what the server said.

   Three surfaces report an upload — the Library's 📤, Projects' drop zone
   and the Projects tree's per-folder upload — and all three wrote their own
   sentence. Two of them read `res.count || files.length`, which is the boss's
   own count wearing the server's clothes: hand Projects three dotfiles, get
   back `{"uploaded": [], "count": 0}`, and read "Shared 3 files with
   acme-site" over an empty folder. The third said "Filed 1 file in the
   Library" for a pick of three and never mentioned the two that didn't make
   it. Same lesson as #136 — one question, one reader.

   `verb` is the room's word for what happened ('Filed', 'Shared') and
   `tried` is the same verb bare ('file', 'share'), because "Couldn't filed
   2" is what one lowercased word gets you; `where` finishes the clause ('in
   the Library', 'with acme-site'). Returns {tone, text}, or null when there
   is genuinely nothing to report — an empty pick is not news.

   A toast is not a log, so the failure clause names at most three and lets
   the count carry the rest, and it gives the reason only when one reason
   covers everything it is reporting. Anything more precise than that belongs
   on a surface that can hold it. */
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
