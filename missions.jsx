import { Sprite } from './sprites.jsx';
import { HQ } from './hq-runtime.jsx';
import { CafresoHQChain, CafresoHQClient } from './claude-client.jsx';
import { CafresoHQModals } from './modals.jsx';
import { snagCause, snagSentence, toolActivity } from './app/floor.jsx';
/* ==========================================================================
   CafresoHQ — research missions

   A "mission" is a long-running, scheduled loop that hands an agent a
   research prompt every N minutes for up to D hours. Each iteration uses
   the agent's normal tool stack ([SEARCH:], [VAULT_NEW:], [VAULT_READ:])
   so over time a corpus of focused notes accumulates in the configured
   vault folder.

   The mission state is persisted to localStorage so a reload picks up
   in-progress missions; the loop itself is a chain of setTimeouts owned
   by the running browser tab. If the tab closes, the loop pauses; on
   reopen the user can resume.
   ========================================================================== */

const { useState: useSM, useEffect: useEMission, useRef: useRMission } = React;

/* Keep a picked agent valid as the roster loads and changes.

   Both mission forms seeded `agentId` with a lazy useState initialiser —
   which runs ONCE, at mount. These modals mount with the app (their
   `if (!open) return null` sits below the hooks), and the roster arrives
   asynchronously from storage, so at that moment `agents` is `[]` and the
   seed resolved to `''` and never recovered.

   The failure was invisible and total: `<select value="">` with no matching
   option still SHOWS a coworker, so the form read as complete while START
   stayed disabled — the headline "start a research mission" action was dead
   on a fresh page load, with nothing on screen saying why. You could only
   escape by re-picking the coworker the form already appeared to have.

   Seeding on every roster change also covers the case that made this
   dangerous rather than merely broken: an agent who is let go while
   selected. `prefer` runs first, then any hire, then '' when the roster is
   genuinely empty — so the state always names someone who exists, and the
   select can never display a choice the app doesn't hold. */
/* Module-level so they're referentially stable — a predicate rebuilt each
   render would re-run the effect every render. */
const RESEARCH_PREFERRED = (a) =>
  !!a && (a.tools || []).includes('web') && (a.tools || []).includes('vault');
const NIGHT_SHIFT_PREFERRED = (a) => !!a && (a.tools || []).includes('vault');

function useValidAgentId(agents, agentId, setAgentId, prefer) {
  useEMission(() => {
    const roster = Array.isArray(agents) ? agents : [];
    if (agentId && roster.some(a => a && a.id === agentId)) return;
    const next = (roster.find(prefer) || roster[0] || {}).id || '';
    if (next !== agentId) setAgentId(next);
  }, [agents, agentId, setAgentId, prefer]);
}
/* Why neither mission form can start anything yet, in office words — or ''
   when there is a roster and the forms are live.

   A mission is one coworker working alone for hours, so an office with
   nobody hired cannot have one. Both forms in this file said so only by
   going quiet: the COWORKER row rendered `agents.map(...)` into a `<select>`
   with ZERO options, which paints as an empty box with a dropdown arrow —
   indistinguishable from a picker that failed to load. Around that box the
   research half then costed a run that could not happen ("24 rounds × ~3
   brain calls each") over a START button disabled with no reason given,
   and the night-shift half left 🌙 SCHEDULE and ▶ RUN NOW fully enabled,
   answering a click with `topic + agent required` — developer shorthand
   naming a field ("agent") that has no label on this screen.

   §7: a block states the reason AND the route. Kept module-level and
   import-free so scripts/test_a_mission_form_with_nobody_hired_says_so.py
   runs it verbatim under node. */
function noCrewNote(agents) {
  const roster = Array.isArray(agents) ? agents : [];
  if (roster.length) return '';
  return 'No coworkers yet — a mission is one coworker working on their own for '
    + 'hours, so there has to be somebody to give it to. Close this and click an '
    + 'empty desk in the Office to hire your first.';
}

const { Modal: OcModalM } = CafresoHQModals;

const MIN = 60_000;
const HOUR = 60 * MIN;

const DURATION_PRESETS = [
  { label: '15 min',  ms: 15 * MIN },
  { label: '30 min',  ms: 30 * MIN },
  { label: '1 hour',  ms: 1 * HOUR },
  { label: '2 hours', ms: 2 * HOUR },
  { label: '4 hours', ms: 4 * HOUR },
];

const INTERVAL_PRESETS = [
  { label: 'every 1 min',  ms: 1 * MIN },
  { label: 'every 3 min',  ms: 3 * MIN },
  { label: 'every 5 min',  ms: 5 * MIN },
  { label: 'every 10 min', ms: 10 * MIN },
  { label: 'every 20 min', ms: 20 * MIN },
];

/* Slugify a topic into a vault-friendly folder name.

   Same class, same twin as `slugify` in app/artifacts.jsx and `filePath` in
   modals/starter.jsx (`#279`): `[^a-z0-9]` deletes every non-Latin script
   wholesale, so every mission a non-English office ever ran was pointed at
   the one folder `Research/untitled` — where its notes sit on top of the
   previous mission's, VAULT_NEW being an overwrite. `\p{L}\p{N}` under /u
   still turns `.` and `/` into `-`, so a topic still cannot walk out of the
   vault, and the cap counts code points rather than UTF-16 units. */
function topicSlug(topic) {
  const cleaned = String(topic || '').trim().toLowerCase()
    .replace(/[^\p{L}\p{N}]+/gu, '-')
    .replace(/^-+|-+$/g, '');
  return Array.from(cleaned).slice(0, 60).join('')
    .replace(/^-+|-+$/g, '') || 'untitled';
}

/* Build the per-iteration prompt for a project-study mission. The agent
   reads project files, understands architecture, and writes structured
   notes about how the project works into the Obsidian vault. */
function buildProjectStudyPrompt(mission, agent, notesIndex, fileTree) {
  const elapsedMin = Math.round((Date.now() - mission.startedAt) / MIN);
  const remainingMin = Math.max(0, Math.round((mission.startedAt + mission.durationMs - Date.now()) / MIN));
  const folder = mission.vaultFolder;
  const totalIters = Math.max(1, Math.round(mission.durationMs / mission.intervalMs));
  const notesList = (notesIndex && notesIndex.length)
    ? notesIndex.slice(0, 20).map(n => `  - ${n.path}${n.title ? ` (${n.title})` : ''}`).join('\n')
    : '  (none yet)';
  const treeList = (fileTree && fileTree.length)
    ? fileTree.slice(0, 80).map(f => `  ${f.isDir ? '📁' : '  '} ${f.name}${f.size ? ` (${f.size})` : ''}`).join('\n')
    : '  (could not list files)';

  const lines = [
    `You are studying a software project to build comprehensive documentation in Obsidian.`,
    ``,
    `PROJECT: ${mission.projectName}`,
    `PATH: ${mission.projectPath}`,
    `ROUND: ${mission.iterations + 1} of ~${totalIters} planned`,
    `TIME: ${elapsedMin}m elapsed · ${remainingMin}m remaining`,
    `LIBRARY FOLDER: ${folder}/`,
    ``,
    `Project file tree (top-level):`,
    treeList,
    ``,
    `Notes already written under ${folder}/:`,
    notesList,
    ``,
    `=== YOUR JOB THIS ITERATION ===`,
    `Study ONE specific aspect of this project. Read 1-3 files to understand how something works, then write a focused note about it.`,
    ``,
    `Suggested note topics (pick whichever hasn't been covered yet):`,
    `  • Project overview — what it is, what it does, tech stack`,
    `  • Architecture — how the codebase is organized, key directories`,
    `  • Entry points — main files, how the app starts/runs`,
    `  • Key components — major modules, classes, or functions and what they do`,
    `  • Data flow — how data moves through the system`,
    `  • Configuration — env vars, config files, settings`,
    `  • Dependencies — key libraries/frameworks and why they're used`,
    `  • API / endpoints — routes, handlers, request/response shapes`,
    `  • State management — how state is stored, updated, persisted`,
    `  • Build & deploy — how to build, test, run, deploy`,
    `  • Patterns & conventions — code style, naming, recurring patterns`,
    `  • Edge cases & gotchas — tricky parts, workarounds, known issues`,
    ``,
    `Available actions:`,
    `  • [FILE_READ: <file path>] — read a project file to understand it`,
    `  • [VAULT_READ: <path>] — review what you've already written`,
    `  • [VAULT_NEW: ${folder}/<descriptive-slug>.md]\\n# <title>\\n\\n<focused note>\\n[/VAULT_NEW] — write a new note`,
    `  • [VAULT_APPEND: <path>]\\n<content>\\n[/VAULT_APPEND] — add to an existing note`,
    ``,
    `Rules:`,
    `  - Read 1-3 project files, then write ONE focused note. Don't try to document everything at once.`,
    /* The third site of the same twin (`#279`, `#285`). This one names a
       TAG rather than a path, so it survived both earlier passes — but the
       collapse is identical and lands one level down: every non-Latin
       project name reduced to the bare string `-`, so `tags: [project-study,
       -]` went on EVERY note of EVERY project a non-English office studied.
       The tag index is how those notes are found again; one shared tag for
       all of them is the same as no tag at all. `topicSlug` is already the
       function that answers this question correctly — ask it. */
    `  - Use frontmatter: ---\\ntags: [project-study, ${topicSlug(mission.projectName)}]\\n---`,
    `  - Wikilink to other notes you've written ([[other-note]]) to build a connected knowledge graph.`,
    `  - Include code snippets with \`\`\` fences when they clarify how something works.`,
    `  - Focus on the WHY and HOW, not just listing what exists. Explain design decisions if apparent.`,
    `  - End your reply with: "Documented X. Next round could explore Y."`,
  ];

  if (mission.allowSelfComplete) {
    lines.push(
      `  - ONLY if you've thoroughly documented ALL major aspects AND completed at least ${Math.floor(totalIters * 0.6)} rounds, write a final ${folder}/_index.md (table of contents linking all notes) and emit [MISSION_COMPLETE].`
    );
  } else {
    lines.push(
      `  - Do NOT try to "complete" early. Go DEEPER: add code examples, edge cases, sequence diagrams (mermaid), comparison tables, configuration reference, or troubleshooting guides.`
    );
  }
  return lines.join('\n');
}

/* Build the per-iteration research prompt. The agent sees what it's
   already written + what time/iteration we're on, and is asked to do
   ONE focused action this turn — emphasis on ONE so the work spreads
   across the full duration of the mission rather than getting crammed
   into iteration 1. */
function buildResearchPrompt(mission, agent, notesIndex) {
  const elapsedMin = Math.round((Date.now() - mission.startedAt) / MIN);
  const remainingMin = Math.max(0, Math.round((mission.startedAt + mission.durationMs - Date.now()) / MIN));
  const folder = mission.vaultFolder;
  const totalIters = Math.max(1, Math.round(mission.durationMs / mission.intervalMs));
  const notesList = (notesIndex && notesIndex.length)
    ? notesIndex.slice(0, 20).map(n => `  - ${n.path}${n.title ? ` (${n.title})` : ''}`).join('\n')
    : '  (none yet)';

  const lines = [
    `You are on a long-running research mission. The host runs you on a fixed schedule; pacing matters.`,
    ``,
    `TOPIC: ${mission.topic}`,
    `ROUND: ${mission.iterations + 1} of ~${totalIters} planned`,
    `TIME: ${elapsedMin}m elapsed · ${remainingMin}m remaining`,
    `LIBRARY FOLDER: ${folder}/`,
    ``,
    `Notes already written under ${folder}/:`,
    notesList,
    ``,
    `=== YOUR JOB THIS ITERATION ===`,
    `Do EXACTLY ONE new search-and-write cycle. Pick a single angle you haven't covered yet, search for it, and write a focused note. Do not try to cover the whole topic — there are ~${totalIters} rounds planned, so leave plenty for future runs.`,
    ``,
    `Available actions (use ONE, max two):`,
    `  • [SEARCH: <specific query>] — query the web for a NEW angle. Be specific.`,
    `  • [VAULT_READ: <path>] — review what you've already written.`,
    `  • [VAULT_NEW: ${folder}/<descriptive-slug>.md]\\n# <title>\\n\\n<focused note>\\n[/VAULT_NEW] — write a new focused note`,
    `  • [VAULT_APPEND: <path>]\\n<content>\\n[/VAULT_APPEND] — extend an existing note`,
    ``,
    `Rules:`,
    `  - ONE search → ONE note. Don't chain multiple searches in a single round.`,
    `  - Don't repeat searches you've already run. Don't re-write notes you've already written.`,
    `  - Use frontmatter (---\\ntags: [research]\\n---) on new notes so they integrate with Obsidian.`,
    `  - Wikilink to other notes you've written ([[other-note]]) to build the graph.`,
    `  - End your reply with a plain-text status line: "Wrote X. Next round could explore Y."`,
  ];

  if (mission.allowSelfComplete) {
    lines.push(
      `  - ONLY if you've genuinely exhausted ALL new angles AND completed at least ${Math.floor(totalIters * 0.6)} rounds, write a final ${folder}/_index.md and emit [MISSION_COMPLETE]. Otherwise keep going.`
    );
  } else {
    lines.push(
      `  - Do NOT try to "complete" the mission early. The boss has set a fixed schedule; the time budget is the only stop condition. If you feel you've covered the obvious angles, dig DEEPER on the existing ones (case studies, code examples, edge cases, common pitfalls, comparison tables, monitoring/operations) instead of declaring done.`
    );
  }
  return lines.join('\n');
}

/* Match an iteration's response for a self-declared completion signal.
   Only honored when the mission was started with allowSelfComplete=true.
   Belt-and-suspenders against the agent emitting the marker even when
   we asked it not to. */
function isMissionComplete(text) {
  return /\[\s*MISSION_COMPLETE\s*\]/i.test(String(text || ''));
}

/* ==========================================================================
   Mission runner

   Single-iteration: build prompt, stream agent, read returned tool events,
   note new files written, advance state. Errors don't kill the mission;
   3 in a row triggers an auto-pause.
   ========================================================================== */
async function runMissionIteration(ctx) {
  const { mission, agent, setMissions, setChat, appendJournal, onUpdateAgent, pulseGraph,
          logActivity, recordToolReceipt, signal } = ctx;
  const startedThisRun = Date.now();

  /* Read the current vault index for this folder so the agent knows
     what's already there. Cheap call (just file list). */
  let notesIndex = [];
  try {
    const all = await CafresoHQClient.vaultList();
    const prefix = mission.vaultFolder + '/';
    notesIndex = all
      .filter(f => f.path.startsWith(prefix))
      .sort((a, b) => (b.mtime || 0) - (a.mtime || 0))
      .map(f => ({ path: f.path, title: f.title }));
  } catch (_e) {}

  /* For project-study missions, also fetch the project file tree so the
     agent knows what files are available to read.

     Through CafresoHQClient.toolExec, NOT a bare fetch('/tools/exec'). The
     API does not live at the page root: _API_BASE is '/u/<slug>' when Caddy
     serves the office behind the gateway, and a whole other ORIGIN when the
     UI is on the canister and the shell injects `?api=…`. Every other tool
     call in the office already goes through the client for exactly that
     reason (hq-runtime's DIR_LIST/FILE_READ/BASH all do). This one hard-coded
     the path, so on every hosted deployment the POST landed on the wrong
     origin/prefix, `data.ok` was never true, and the prompt handed the agent
     `(could not list files)` — for a study mission, whose entire brief is
     "read 1-3 files", every round for the whole night.

     `meta.failed` for the second half of the same defect: DIR_LIST soft-fails
     with ok:true and `Not a directory: <path>` AS the result (serve.py), which
     the old `if (data.ok)` accepted and listed to the agent as a filename. */
  let fileTree = [];
  if (mission.type === 'project-study' && mission.projectPath) {
    try {
      const meta = {};
      const listing = await CafresoHQClient.toolExec('DIR_LIST', mission.projectPath, { meta });
      if (!meta.failed) {
        fileTree = String(listing || '').split('\n').filter(Boolean).map(line => {
          const isDir = line.endsWith('/') || line.endsWith('\\');
          const name = line.replace(/[\\/]+$/, '');
          return { name, isDir };
        });
      }
    } catch (_e) {}
  }

  const prompt = mission.type === 'project-study'
    ? buildProjectStudyPrompt(mission, agent, notesIndex, fileTree)
    : buildResearchPrompt(mission, agent, notesIndex);

  /* Insert a marker message into chat (Research thread) so the user can
     scroll the mission timeline separately from team chatter and direct
     chat. Each mission iteration is its own message; they all share the
     'research' thread so the user can read the whole research feed. */
  const msgId = HQ.uid('m');
  setChat(prev => [...prev, {
    id: msgId,
    from: 'agent',
    /* §6: this byline is KEPT — it rides the chat record, not just a
       hover — so "iter 3" would outlive the session in a stored surface.
       Same word as the Night Shift card, for the same reason. */
    name: `${agent.name} · round ${mission.iterations + 1} · ${mission.topic.slice(0, 40)}${mission.topic.length > 40 ? '…' : ''}`,
    text: '', streaming: true,
    thread: 'research',
    missionId: mission.id,
  }]);

  const flush = HQ.throttleTokens(setChat, msgId);
  let buf = '';
  let usedTokens = 0;
  let writesThisIter = [];

  try {
    await HQ.agentStream(agent, prompt, tok => { buf += tok; flush(tok); }, {
      onUsage: u => { usedTokens = u.total || 0; },
      onHint: flush.note,
      onTool: ev => {
        if (ev.phase === 'done') {
          /* Only actual writes. FILE_READ used to land in here too, which
             (a) inflated the "writes" stat shown in the missions modal and
             (b) grew the persisted blob by one record per read for the whole
             mission — hours of iterations bloated every localStorage +
             server PUT. */
          /* And only writes that LANDED. A vault write can come back with
             an explanation instead of a file (see serve.py's soft
             failures); counting those inflates the "N notes" the mission
             card and the calendar both report as the night's output, and
             files a path the user can go looking for and not find. */
          if (!ev.failed && (ev.name === 'VAULT_NEW' || ev.name === 'VAULT_APPEND')) {
            writesThisIter.push({ name: ev.name, path: String(ev.arg || '').trim(), at: Date.now() });
          }
          /* Missions are a fourth tool-dispatch path (chat/DM, delegate, and
             task are the other three) and, unlike those, never told the
             ticker, the Team inbox, or Receipts anything — the office's own
             onboarding promises "every real action streams into the ticker
             and the Team inbox" and elevated agents' banner promises "every
             tool call is logged to Receipts." A coworker could run a whole
             research mission, really search and write vault notes, desk lit
             up the entire time, and none of it would show up anywhere but
             the mission's own chat thread. Same two calls the other three
             streams already make on `done`. */
          logActivity && logActivity(toolActivity(agent, ev));
          pulseGraph && pulseGraph(ev, agent);
          recordToolReceipt && recordToolReceipt(agent, ev);
        } else if (ev.phase === 'start') {
          pulseGraph && pulseGraph(ev, agent);
        }
      },
      // No peers — missions are solo work, no DM noise.
      peers: [],
      // Per-iteration budget: 4 hops + 2048 max_tokens. 4 hops fits one
      // SEARCH + one VAULT_NEW with room for a follow-up search if needed,
      // but stops a single iteration from devouring the whole topic in one
      // go (which used to leave nothing for the remaining iterations).
      maxTokens: 2048,
      maxToolHops: 4,
      signal,
    });
    flush.flushNow();
  } catch (err) {
    const aborted = err && err.name === 'AbortError';
    flush.cancel();
    if (aborted) {
      // Stop / pause / unmount path. Don't count this against the error
      // streak — the user (or app shutdown) deliberately killed it.
      setChat(prev => prev.map(m => m.id === msgId
        ? { ...m, text: ((m.text || '') + ' …(stopped)'), streaming: false }
        : m));
      return { ok: false, aborted: true };
    }
    /* §7: the same raw-dump bug fixed across every other run-failure surface
       this session. `lastError` also feeds two more UI reads below (the
       receipts row and the mission card) — both already prefix their own
       "⚠", so it's stored as the bare CLAUSE (snagCause), not the full
       "hit a snag — …" sentence, matching the snagCause/snagSentence split
       used everywhere else a surface brings its own icon or subject. */
    const cause = snagCause(err && err.message || String(err));
    setChat(prev => prev.map(m => m.id === msgId
      ? { ...m, text: `⚠ That round of the mission failed — ${cause}`, error: true, streaming: false }
      : m));
    setMissions(prev => prev.map(x => x.id === mission.id
      ? { ...x, errors: (x.errors || 0) + 1, lastError: cause }
      : x));
    return { ok: false };
  }

  setChat(prev => prev.map(m => m.id === msgId ? { ...m, streaming: false } : m));

  /* The fourth reply path, and it was the only one still handing the boss
     raw text. `cleaned` below has always existed here, but it fed
     isMissionComplete() and nothing else — the MESSAGE kept whatever the
     throttled stream last wrote, markers and all.

     Same defect the three dispatch paths had, found the same way: not by a
     test, which stays green because visibleReply is correct, but by asking
     which paths had never been watched end to end. A night shift runs while
     the boss is asleep, so its transcript is read the morning after in the
     Gazette — the surface least likely to have anyone watching when it goes
     wrong, and the one that most needs to read like a report.

     cancel() first for the reason the other three needed it: flush() clears
     its own `scheduled` flag but leaves the queued frame, which would
     repaint raw text over this one frame later. */
  const cleaned = HQ.cleanHarmony(HQ.visibleReply(buf, agent && agent.name));
  /* [MISSION_COMPLETE] deliberately survives visibleReply — it is not a tool
     call, it is the coworker saying the research is finished, and
     isMissionComplete() below reads it from `cleaned`. But it is still
     machine syntax, and writing `cleaned` straight to the message would have
     put it on the boss's morning transcript: a marker I would have shipped
     to the screen while fixing markers on the screen. Detection keeps it;
     the display does not. */
  const shown = cleaned.replace(/\[\s*MISSION_COMPLETE\s*\]/gi, '')
    .replace(/\n{3,}/g, '\n\n').trim();
  flush.cancel();
  setChat(prev => prev.map(m => m.id === msgId ? { ...m, text: shown } : m));
  /* Self-completion is OFF by default. When a mission has it enabled, we
     also require the agent to have actually run a meaningful number of
     iterations — at least 60% of the planned schedule — before honoring
     the marker. Otherwise an over-eager model can collapse a 1-hour
     research session into iteration 1. */
  const totalPlanned = Math.max(1, Math.round(mission.durationMs / mission.intervalMs));
  const minBeforeComplete = Math.floor(totalPlanned * 0.6);
  const completed = mission.allowSelfComplete
    && isMissionComplete(cleaned)
    && (mission.iterations + 1) >= minBeforeComplete;

  /* Update agent stats + journal so the mission's work shows up in the
     usual surfaces too. */
  onUpdateAgent(agent.id, {
    status: 'active', mood: 'done',
    recent: cleaned.slice(0, 140) || `mission iter ${mission.iterations + 1}`,
    tokens: (agent.tokens || 0) + usedTokens,
    task: 'on mission',
  });
  if (cleaned.trim()) {
    appendJournal(agent.id, cleaned, `mission · ${mission.topic.slice(0, 40)}`);
  }

  setMissions(prev => prev.map(x => x.id === mission.id ? {
    ...x,
    iterations: x.iterations + 1,
    lastIterationAt: startedThisRun,
    lastAction: cleaned.slice(0, 160),
    // Keep the recent tail only — this array persists on every iteration.
    notesWritten: [...(x.notesWritten || []), ...writesThisIter].slice(-200),
    tokensUsed: (x.tokensUsed || 0) + usedTokens,
    errors: 0, // streak reset on success
    status: completed ? 'done' : x.status,
    // When it ENDED, not when it was due to. See CalendarView.
    endedAt: completed ? Date.now() : x.endedAt,
  } : x));

  /* A mission that finished its run is one completed night shift on the
     record (OFFICE_AS_INTERFACE §5) — one job for the whole mission, not
     one per iteration. xpRecord's per-taskId guard keeps this from double
     counting against the deadline sweeps below. */
  if (completed && ctx.recordXp) {
    ctx.recordXp({ agentId: agent.id, kind: 'mission', outcome: 'done',
                   taskId: mission.id, title: mission.topic });
  }
  /* Same event, the notification bell's own "🔬 Missions" filter (declared
     in ui/onboarding.jsx, never populated before this) — see the other
     three recordXp sites below for the sibling completion paths. */
  if (completed && ctx.logActivity) {
    ctx.logActivity({ agentId: agent.id, agentName: agent.name, color: agent.color,
                       action: 'mission', text: `finished the mission "${mission.topic.slice(0, 60)}"` });
  }

  return { ok: true, completed };
}

/* ==========================================================================
   Live mission loop. One per running mission. Owned by the host App.

   The loop is a chain of setTimeouts, so iterations never overlap and the
   user can stop cleanly via clearTimeout. We hold the timer id in a ref
   keyed by mission id.
   ========================================================================== */
/* Single-runner lease: mission state persists to localStorage AND the server
   file, so two open tabs both saw status:'running' and BOTH fired iterations
   — duplicate vault notes, double token burn, and racing PUTs. A cheap
   localStorage heartbeat elects one runner tab; the others idle until the
   lease goes stale (leader closed) and then take over within LEASE_TTL. */
const MISSION_LEASE_KEY = 'cafresohq_mission_leader_v1';
const MISSION_LEASE_TTL = 15000;
/* The lease must be renewed on a timer, NOT only when an iteration is
   scheduled or fired. A single iteration streams for a minute or more, which
   is far longer than the TTL — so with only fire-time renewal the leader's
   stamp goes stale mid-run, a follower tab decides the leader is gone, and
   both tabs run the same mission. That is precisely the duplicate this lease
   exists to prevent. Beat at a third of the TTL so two dropped beats still
   don't trigger a spurious takeover. */
const MISSION_LEASE_HEARTBEAT = 5000;
const _missionTabId = 't' + Math.random().toString(36).slice(2) + Date.now().toString(36);
/* Refresh our stamp only if we still hold the lease. Never steals: if another
   tab took over (we were suspended, throttled in a background tab, …) this is
   a no-op and we stay a follower. */
function _renewMissionLease() {
  try {
    const cur = JSON.parse(localStorage.getItem(MISSION_LEASE_KEY) || 'null');
    if (cur && cur.tab === _missionTabId) {
      localStorage.setItem(MISSION_LEASE_KEY, JSON.stringify({ tab: _missionTabId, ts: Date.now() }));
      return true;
    }
    return false;
  } catch (_e) { return false; }
}
function _haveMissionLease() {
  try {
    let cur = null;
    try { cur = JSON.parse(localStorage.getItem(MISSION_LEASE_KEY) || 'null'); } catch (_e) {}
    const now = Date.now();
    if (!cur || !cur.ts || (now - cur.ts) > MISSION_LEASE_TTL || cur.tab === _missionTabId) {
      localStorage.setItem(MISSION_LEASE_KEY, JSON.stringify({ tab: _missionTabId, ts: now }));
      return true;
    }
    return false;
  } catch (_e) { return true; }   // no localStorage → can't have a second tab racing us anyway
}
function _releaseMissionLease() {
  try {
    const cur = JSON.parse(localStorage.getItem(MISSION_LEASE_KEY) || 'null');
    if (cur && cur.tab === _missionTabId) localStorage.removeItem(MISSION_LEASE_KEY);
  } catch (_e) {}
}

function useMissionRunner(missions, setMissions, ctx) {
  const timersRef = useRMission({});    // { missionId: timeoutId }
  const runningRef = useRMission({});   // { missionId: true } guards against double-fires
  const abortersRef = useRMission({});  // { missionId: AbortController } — lets stop/pause kill in-flight fetches
  /* Ticks the scheduling effect periodically so a follower tab notices a
     stale lease (leader tab closed) and takes over the running missions. */
  const [leaseTick, setLeaseTick] = useSM(0);
  useEMission(() => {
    const iv = setInterval(() => setLeaseTick(t => t + 1), MISSION_LEASE_TTL);
    return () => clearInterval(iv);
  }, []);
  /* Keep the leader's stamp fresh for the whole length of an iteration, and
     release it on unload so a closed tab hands over immediately instead of
     making the next tab wait out the TTL. */
  useEMission(() => {
    const hb = setInterval(_renewMissionLease, MISSION_LEASE_HEARTBEAT);
    window.addEventListener('pagehide', _releaseMissionLease);
    return () => {
      clearInterval(hb);
      window.removeEventListener('pagehide', _releaseMissionLease);
      _releaseMissionLease();
    };
  }, []);

  /* Inject setMissions into the ctx so runMissionIteration (and the runner's
     own status updates) can see it. Earlier this wasn't threaded through and
     iterations failed to record their results — leaving mission state
     frozen and no follow-up iteration ever scheduled. */
  const ctxWithSetters = { ...ctx, setMissions };

  /* Send a coworker back to their desk when their mission stops.

     A finished iteration leaves them `status: 'active' · task: 'on mission'`
     (see runMissionIteration), which is honest WHILE the mission is running.
     None of the four stop paths below — time budget spent, auto-paused on
     repeated errors, self-declared complete, agent removed — cleared it, so
     the mission ended and the coworker went on standing at their desk
     captioned "on mission", counted in the header's N WORKING and lit on
     the rooftop. Same invariant as the assign-path fix: an idle coworker's
     bubble must not claim a job that isn't happening.

     `persistableAgents` strips runtime state, so this never survived a
     reload — the damage was bounded to the session. Bounded is not the
     same as harmless: the boss watching the floor is watching it live. */
  const standDown = (agentId) => {
    if (!agentId || !ctx.onUpdateAgent) return;
    ctx.onUpdateAgent(agentId, { status: 'idle', mood: 'idle', task: 'standing by' });
  };

  useEMission(() => {
    /* Cancel timers + abort in-flight streams for missions that have left
       running state (paused, done, or removed). Without the abort, hitting
       STOP mid-iteration only stops the NEXT iteration from being scheduled
       — the current fetch keeps draining tokens until the model finishes. */
    for (const id of Object.keys(timersRef.current)) {
      const m = missions.find(x => x.id === id);
      if (!m || m.status !== 'running') {
        clearTimeout(timersRef.current[id]);
        delete timersRef.current[id];
      }
    }
    for (const id of Object.keys(abortersRef.current)) {
      const m = missions.find(x => x.id === id);
      if (!m || m.status !== 'running') {
        try { abortersRef.current[id].abort(); } catch (_e) {}
        delete abortersRef.current[id];
      }
    }

    /* Schedule each running mission. Don't reschedule if a timer is
       already pending for it. Only the lease-holding tab schedules at all. */
    for (const m of missions) {
      if (m.status !== 'running') continue;
      if (timersRef.current[m.id]) continue;
      if (!_haveMissionLease()) continue;

      /* Time-budget check: stop if we've blown past the duration. */
      const deadline = m.startedAt + m.durationMs;
      if (Date.now() >= deadline) {
        setMissions(prev => prev.map(x => x.id === m.id ? { ...x, status: 'done', endedAt: Date.now() } : x));
        standDown(m.agentId);
        // Ran its schedule → one night shift on the record — but only if it
        // actually worked at least once (§5; the per-taskId guard dedupes).
        if (m.iterations > 0 && ctx.recordXp) {
          ctx.recordXp({ agentId: m.agentId, kind: 'mission', outcome: 'done',
                         taskId: m.id, title: m.topic });
        }
        if (m.iterations > 0 && ctx.logActivity) {
          const a = ctxWithSetters.agentsRef.current.find(x => x.id === m.agentId);
          ctx.logActivity({ agentId: m.agentId, agentName: a && a.name, color: a && a.color,
                             action: 'mission', text: `finished the mission "${m.topic.slice(0, 60)}"` });
        }
        continue;
      }

      /* Three errors in a row → auto-pause so we don't burn cycles on
         a busted backend. This is the mission side of the same distinction
         the task path draws (§5 in app.jsx): `lastError`, not `pauseNote`,
         is what's stamped here, so it's a real failure, not a boss-stop —
         and a failed run is a snag on the record (recordXp below). The
         `errors >= 3` guard already proves at least one iteration was
         attempted, so no `iterations > 0` gate is needed the way `done`
         needs one below. */
      if ((m.errors || 0) >= 3) {
        setMissions(prev => prev.map(x => x.id === m.id ? { ...x, status: 'paused', endedAt: Date.now(), lastError: x.lastError || 'too many errors' } : x));
        standDown(m.agentId);
        if (ctx.recordXp) {
          ctx.recordXp({ agentId: m.agentId, kind: 'mission', outcome: 'snag', taskId: m.id, title: m.topic });
        }
        if (ctx.logActivity) {
          const a = ctxWithSetters.agentsRef.current.find(x => x.id === m.agentId);
          ctx.logActivity({ agentId: m.agentId, agentName: a && a.name, color: a && a.color,
                             action: 'mission', priority: 'attention',
                             text: `hit a snag and paused the mission "${m.topic.slice(0, 60)}"` });
        }
        continue;
      }

      /* First iteration runs ~1s after start so the modal can render
         and the user sees activity. Subsequent iterations honor interval. */
      const fireIn = m.iterations === 0 ? 1000 : m.intervalMs;

      /* Named so it can re-arm itself: the old anonymous callback RETURNED
         when it fired while the previous iteration was still unwinding —
         and since a stalled mission never touches `missions` state, the
         scheduling effect never re-ran and the mission sat 'running'
         forever with no timer. Now it retries shortly instead of dropping. */
      const fire = async () => {
        delete timersRef.current[m.id];
        if (runningRef.current[m.id]) {
          timersRef.current[m.id] = setTimeout(fire, 1500);
          return;
        }
        runningRef.current[m.id] = true;
        const controller = new AbortController();
        abortersRef.current[m.id] = controller;
        try {
          /* Re-read the latest mission state in case user paused while we
             were waiting. */
          const latest = (ctxWithSetters.missionsRef && ctxWithSetters.missionsRef.current
            ? ctxWithSetters.missionsRef.current
            : missions).find(x => x.id === m.id);
          if (!latest || latest.status !== 'running') return;
          /* Deadline re-check at FIRE time — the timer scheduled just before
             the budget ran out used to run one full extra iteration. */
          if (Date.now() >= (latest.startedAt + latest.durationMs)) {
            setMissions(prev => prev.map(x => x.id === m.id ? { ...x, status: 'done', endedAt: Date.now() } : x));
            standDown(m.agentId);
            if (latest.iterations > 0 && ctx.recordXp) {
              ctx.recordXp({ agentId: latest.agentId, kind: 'mission', outcome: 'done',
                             taskId: latest.id, title: latest.topic });
            }
            if (latest.iterations > 0 && ctx.logActivity) {
              const a = ctxWithSetters.agentsRef.current.find(x => x.id === latest.agentId);
              ctx.logActivity({ agentId: latest.agentId, agentName: a && a.name, color: a && a.color,
                                 action: 'mission', text: `finished the mission "${latest.topic.slice(0, 60)}"` });
            }
            return;
          }
          /* Fire-time lease check. The `!_haveMissionLease()` gate up in the
             scheduling loop only stops NEW timers from being armed — a tab
             that loses the lease AFTER arming one (heartbeat starved by
             background-tab timer throttling, a laptop suspend, the pagehide
             handover) still holds that timer, and this call's result used to
             be discarded. Its next fire then ran a full iteration
             concurrently with the new leader tab's: duplicate vault notes,
             double token burn, racing PUTs — the exact failure the lease
             block above says it exists to prevent. When we still hold (or
             can reclaim a stale) lease this same call renews the heartbeat,
             as before; when another tab verifiably owns it, stand down and
             let the leader do the work. */
          if (!_haveMissionLease()) return;
          const agent = ctxWithSetters.agentsRef.current.find(a => a.id === latest.agentId);
          if (!agent) {
            setMissions(prev => prev.map(x => x.id === m.id ? { ...x, status: 'error', endedAt: Date.now(), lastError: 'agent removed' } : x));
            standDown(m.agentId);
            return;
          }
          const result = await runMissionIteration({ ...ctxWithSetters, mission: latest, agent, signal: controller.signal });
          /* The self-declared-complete stop (allowSelfComplete + the
             [MISSION_COMPLETE] marker) is a FIFTH way a mission stops
             running, alongside the four standDown() call sites above — but
             it's decided INSIDE runMissionIteration, not here, and its
             return value used to be discarded entirely. The agent came back
             `{ completed: true }` while still standing at their desk
             captioned "on mission", the same invariant the comment above
             standDown() claims is fixed for all four OTHER stop reasons. */
          if (result && result.completed) {
            standDown(m.agentId);
          }
        } catch (err) {
          /* Bug-of-bugs: anything thrown by runMissionIteration after the
             agentStream try/catch (e.g., a missing dependency) used to
             vanish into an unhandled rejection and freeze the mission.
             Now we surface it explicitly. AbortError is intentional and
             shouldn't count against the error streak. */
          if (err && err.name === 'AbortError') return;
          console.error('[mission] iteration error:', err);
          setMissions(prev => prev.map(x => x.id === m.id ? { ...x,
            errors: (x.errors || 0) + 1,
            lastError: snagCause(err && err.message || String(err)),
          } : x));
        } finally {
          runningRef.current[m.id] = false;
          if (abortersRef.current[m.id] === controller) delete abortersRef.current[m.id];
        }
      };
      timersRef.current[m.id] = setTimeout(fire, fireIn);
    }
  }, [missions, leaseTick]);

  /* Unmount: clear all timers + abort all in-flight fetches so a tab
     navigation doesn't leak streams that keep draining the API quota. */
  useEMission(() => () => {
    for (const id of Object.keys(timersRef.current)) clearTimeout(timersRef.current[id]);
    for (const id of Object.keys(abortersRef.current)) {
      try { abortersRef.current[id].abort(); } catch (_e) {}
    }
    timersRef.current = {};
    abortersRef.current = {};
    _releaseMissionLease();   // let another open tab take over promptly
  }, []);
}

/* ==========================================================================
   Night Shift (Sprint 4 MVP-1) — server-side scheduled missions.

   Unlike the browser loop above, these run inside serve.py (night_runner.py)
   on a restricted tool subset (vault/read/search/fetch — no wallet, publish,
   or shell), so they keep working after the tab closes. This section is the
   scheduling UI: create schedules, list them, show the run history the
   Gazette also ingests.
   ========================================================================== */
const nsBase = () => {
  try { return CafresoHQClient.backendBase() || ''; } catch (_e) { return ''; }
};
const nsFetch = (path, opts) =>
  fetch(nsBase() + path, { credentials: 'include', ...(opts || {}) }).then(r => r.json().catch(() => {
    /* A non-JSON body (an HTML error page from a proxy in front of serve.py,
       an empty 502, a stray 404) used to reach every caller as a raw
       SyntaxError — "Unexpected token '<' ... is not valid JSON" — which
       schedule()'s catch then put on screen verbatim, exactly the raw dump
       §7 forbids. Still rejects, so load()'s "office offline" handling is
       unchanged; only the MESSAGE is cleaned, to one honest sentence naming
       the actual HTTP status instead of a parser's opinion of the body. */
    throw new Error(`the server's answer couldn't be read (HTTP ${r.status}${r.statusText ? ' ' + r.statusText : ''})`);
  }));

/* Next occurrence of 2:00 AM local — the canonical "tonight". */
function nextTwoAm() {
  const d = new Date();
  d.setHours(2, 0, 0, 0);
  if (d.getTime() <= Date.now()) d.setDate(d.getDate() + 1);
  return d;
}
const toLocalInput = (d) => {
  const p = (n) => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}T${p(d.getHours())}:${p(d.getMinutes())}`;
};

function NightShiftSection({ agents }) {
  const [schedules, setSchedules] = useSM([]);
  const [running, setRunning] = useSM([]);
  const [runs, setRuns] = useSM([]);
  const [reachable, setReachable] = useSM(true);
  const [topic, setTopic] = useSM('');
  const [agentId, setAgentId] = useSM('');
  useValidAgentId(agents, agentId, setAgentId, NIGHT_SHIFT_PREFERRED);
  const [folder, setFolder] = useSM('');
  const [startStr, setStartStr] = useSM(() => toLocalInput(nextTwoAm()));
  const [recurrence, setRecurrence] = useSM('once');
  const [duration, setDuration] = useSM(1 * HOUR);
  const [interval, setNsInterval] = useSM(10 * MIN);
  const [msg, setMsg] = useSM('');

  const load = async () => {
    try {
      const [s, r] = await Promise.all([nsFetch('/missions/scheduled'), nsFetch('/missions/runs')]);
      setSchedules(s.schedules || []); setRunning(s.running || []);
      setRuns((r.runs || []).slice(-5).reverse());
      setReachable(true);
    } catch (_e) { setReachable(false); }
  };
  useEMission(() => { load(); const iv = setInterval(load, 15000); return () => clearInterval(iv); }, []);

  /* Best-effort on-chain wake mirror (Sprint 4 MVP-2, ships dark): a row in
     cafresohq_state lets its timer WAKE a stopped fleet container in time for
     this schedule. serve.py stays the source of truth for what actually runs;
     mirror failures must never block or fail scheduling. */
  const chainMissions = () => {
    try {
      const c = CafresoHQChain;
      return c && c.isAvailable() ? c.missions : null;
    } catch (_e) { return null; }
  };
  const mirrorPut = (s) => {
    const cm = chainMissions();
    if (!cm || !s) return;
    cm.put({
      id: s.id, agentId: s.agentId, topic: s.topic, recurrence: s.recurrence,
      durationSecs: Math.round((s.durationMs || 0) / 1000),
      intervalSecs: Math.round((s.intervalMs || 0) / 1000),
      enabled: s.enabled !== false, nextRunAtMs: s.nextRunAt,
    }).catch(() => {});
  };
  const mirrorRemove = (id) => {
    const cm = chainMissions();
    if (cm) cm.remove(id).catch(() => {});
  };
  /* One-shot mirror hygiene per mount: drop chain rows whose schedule no
     longer exists locally (canceled elsewhere / completed once-runs). */
  useEMission(() => {
    const t = setTimeout(async () => {
      const cm = chainMissions();
      if (!cm) return;
      try {
        const [local, mirrored] = await Promise.all([nsFetch('/missions/scheduled'), cm.list()]);
        const ids = new Set((local.schedules || []).map(s => s.id));
        for (const m of mirrored) { if (!ids.has(m.id)) cm.remove(m.id).catch(() => {}); }
      } catch (_e) {}
    }, 3000);
    return () => clearTimeout(t);
  }, []);

  const schedule = async (startAtMs) => {
    const ag = agents.find(a => a.id === agentId);
    /* Two refusals, said apart. `topic + agent required` covered both and
       named neither honestly: with an empty roster it answered a filled-in
       topic with a sentence implying the topic was the problem, and "agent"
       is not a word this screen uses anywhere (the label says COWORKER). */
    if (!ag) { setMsg(noCrewNote(agents) || 'Pick the coworker who should take this shift.'); return; }
    if (!topic.trim()) { setMsg('Give them a topic first — what should get researched overnight?'); return; }
    setMsg('');
    try {
      const res = await nsFetch('/missions/schedule', {
        method: 'POST', headers: { 'content-type': 'application/json' },
        body: JSON.stringify({
          topic: topic.trim(), agentId: ag.id, agentName: ag.name,
          vaultFolder: folder.trim() || `Research/${topicSlug(topic)}`,
          startAt: startAtMs, recurrence, durationMs: duration, intervalMs: interval,
        }),
      });
      /* §7: label it in office words, but do NOT run it through snagCause —
         that classifier only knows brain failures and would report a
         scheduler error as "that brain isn't signed in yet". Attribute the
         cause instead of diagnosing it. */
      if (res.error) { setMsg(`Couldn't schedule that — ${res.error}`); return; }
      // Mirror future/recurring schedules only — a RUN NOW (startAt 0) proves
      // the container is already awake, so a chain wake would be wasted.
      if (recurrence === 'daily' || startAtMs > Date.now() + 60000) mirrorPut(res.schedule);
      setTopic('');
      /* The office checked whether tonight's notes have anywhere to land and
         said they don't. Still scheduled — a vault down now can be up by 1am,
         and night_runner asks again at the run door — but "Scheduled 🌙" on
         its own is a promise the office already knows it may not keep. The
         caveat rides the confirmation rather than replacing it, because both
         halves are true. */
      setMsg(res.vaultWarning
        ? `Scheduled 🌙 · ${res.vaultWarning}`
        : 'Scheduled 🌙 — runs even with this tab closed.');
      load();
      /* Same as above. Deliberately does not say "nothing was saved" — the
         request may have reached the server before this threw; the list
         below is the honest answer to that. */
    } catch (e) { setMsg(`Couldn't schedule that — ${String(e.message || e)}`); }
  };
  const cancel = async (id) => {
    try {
      await fetch(nsBase() + `/missions/scheduled/${id}`, { method: 'DELETE', credentials: 'include' });
      mirrorRemove(id);
      load();
    } catch (_e) {}
  };

  const fmtT = (ms) => ms ? new Date(ms).toLocaleString(undefined, { month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit' }) : '—';
  /* Live countdown to the next run — "next: Jul 6, 2:00 AM" alone forces the
     reader to do date math at midnight. 30s tick keeps it honest without
     re-rendering every second. */
  const [nowTick, setNowTick] = useSM(() => Date.now());
  useEMission(() => { const iv = setInterval(() => setNowTick(Date.now()), 30000); return () => clearInterval(iv); }, []);
  const fmtEta = (ms) => {
    if (!ms) return '';
    const d = ms - nowTick;
    if (d <= 0) return ' · any moment now';
    const mins = Math.round(d / MIN);
    if (mins < 60) return ` · in ${mins}m`;
    const h = Math.floor(mins / 60);
    if (h < 48) return ` · in ${h}h ${mins % 60}m`;
    return ` · in ${Math.round(h / 24)}d`;
  };
  if (!reachable) {
    return (
      <div style={{ marginTop: 14 }}>
        <div className="missions-section-title">🌙 NIGHT SHIFT</div>
        <div className="hint">Your office is offline — the night shift needs it running.</div>
      </div>
    );
  }
  return (
    <div style={{ marginTop: 14 }}>
      <div style={{ borderTop: '1px dashed var(--ink-3)', margin: '14px 0' }} />
      <div className="missions-section-title">🌙 NIGHT SHIFT · runs in your office — close the laptop, work continues</div>

      {schedules.length > 0 && (
        <div className="missions-list" style={{ marginTop: 8 }}>
          {schedules.map(s => (
            <div key={s.id} className="mission-card status-running">
              <div className="mc-head">
                <div className="mc-title">🌙 {s.topic}</div>
                {/* `enabled` is not an outcome. serve.py's `_night_scan`
                    flips a `once` schedule false at DISPATCH — correctly,
                    so it can never be picked up twice — which means a
                    disabled once-schedule says the night STARTED and
                    nothing about how it went. Read as DONE, it told the
                    boss a night the box rebooted through was finished
                    research, one line above a run row saying the office
                    restarted before that same night finished. The reconcile
                    marks the schedule now (`lastRunInterrupted`), so the
                    card can tell the two apart instead of guessing. */}
                <span className="mc-status">{running.includes(s.id) ? 'RUNNING NOW' : s.enabled ? 'SCHEDULED' : s.lastRunInterrupted ? 'CUT SHORT' : 'DONE'}</span>
              </div>
              <div className="mc-meta">
                <span><b>{s.agentName || s.agentId}</b> · {s.vaultFolder}/</span>
                <span>{s.recurrence === 'daily' ? 'daily' : 'once'} · {Math.round(s.durationMs / MIN)}m @ {Math.round(s.intervalMs / MIN)}m</span>
                <span>{s.enabled ? `next: ${fmtT(s.nextRunAt)}${running.includes(s.id) ? '' : fmtEta(s.nextRunAt)}` : s.lastRunInterrupted ? `cut short: ${fmtT(s.lastRunAt)}` : `last: ${fmtT(s.lastRunAt)}`}</span>
              </div>
              {/* The server's sentence, not a second one written here: the
                  run row beside this card already carries the office's
                  words for the same restart, and two authors on one fact is
                  how the boss ends up reading it twice, differently. */}
              {!s.enabled && s.lastRunInterrupted && (
                <div className="mc-err">{s.lastRunNote}</div>
              )}
              <div className="mc-actions">
                <button className="px-btn danger" style={{ fontSize: 9 }} onClick={() => cancel(s.id)}>✕ CANCEL</button>
              </div>
            </div>
          ))}
        </div>
      )}

      <div className="form-grid" style={{ marginTop: 8 }}>
        <div className="form-row full">
          <label>TOPIC</label>
          <input value={topic} onChange={e => setTopic(e.target.value)} placeholder="what should get researched overnight?" />
        </div>
        <div className="form-row">
          <label>COWORKER</label>
          {noCrewNote(agents)
            ? <span className="hint">{noCrewNote(agents)}</span>
            : <select value={agentId} onChange={e => setAgentId(e.target.value)}>
                {agents.map(a => <option key={a.id} value={a.id}>{a.name} · {a.role}</option>)}
              </select>}
          {/* Every other surface in the office ties a coworker to their OWN
              brain (the "powered by" chip, the model picker, the front-desk
              card) — this is the one picker that doesn't. night_runner.py's
              llm_call() -> resolve_backend(ctx.hermes_home) reads ONE shared,
              operator-configured backend, with no per-agent override; the
              schedule's agentName only feeds the persona line and the run's
              byline. Picking Kip over Vera changes whose name signs the
              notes, not whose brain writes them — confirmed live, and this
              was the one place that didn't say so. Tool restriction is
              already disclosed a few rows down ("night tools only");
              honesty about the brain deserved the same treatment. */}
          {/* Gated with the picker it explains: "writes under this name"
              describes a choice, and there is no choice to describe. */}
          {!noCrewNote(agents) && <span className="hint">writes under this name — all night shifts share one brain (each coworker's own model in Settings → Agents doesn't apply here)</span>}
        </div>
        <div className="form-row">
          <label>LIBRARY FOLDER</label>
          <input value={folder} onChange={e => setFolder(e.target.value)} placeholder={`Research/${topicSlug(topic) || '<topic>'}`} />
        </div>
        <div className="form-row">
          <label>STARTS</label>
          <input type="datetime-local" value={startStr} onChange={e => setStartStr(e.target.value)} />
          <span className="hint">defaults to tonight 2:00 AM</span>
        </div>
        <div className="form-row">
          <label>REPEAT</label>
          <select value={recurrence} onChange={e => setRecurrence(e.target.value)}>
            <option value="once">once</option>
            <option value="daily">every night</option>
          </select>
        </div>
        <div className="form-row">
          <label>DURATION</label>
          <select value={duration} onChange={e => setDuration(parseInt(e.target.value))}>
            {DURATION_PRESETS.filter(p => p.ms >= 30 * MIN).map(p => <option key={p.label} value={p.ms}>{p.label}</option>)}
          </select>
        </div>
        <div className="form-row">
          <label>INTERVAL</label>
          <select value={interval} onChange={e => setNsInterval(parseInt(e.target.value))}>
            {[5, 10, 20].map(m => <option key={m} value={m * MIN}>every {m} min</option>)}
          </select>
          <span className="hint">{Math.round(duration / interval)} rounds · night tools only (no wallet/publish/shell)</span>
        </div>
      </div>
      <div style={{ display: 'flex', gap: 8, marginTop: 8, alignItems: 'center' }}>
        {/* Both buttons go dark with an empty roster. A control that is
            live is a promise it can do the thing; these two took the click,
            reached `schedule()`, and bounced it. */}
        <button className="px-btn primary" style={{ fontSize: 9 }}
          disabled={!!noCrewNote(agents)}
          title={noCrewNote(agents) || undefined}
          onClick={() => {
            /* An unparseable/blank time must NOT silently become startAt=0
               (= run immediately). Kicking off an agent run is a real action;
               reject and tell the user instead. */
            const t = new Date(startStr).getTime();
            if (!Number.isFinite(t)) { setMsg('Pick a valid start time first (or use RUN NOW).'); return; }
            if (t <= Date.now()) { setMsg('That start time is in the past — pick a future time or use RUN NOW.'); return; }
            schedule(t);
          }}>🌙 SCHEDULE</button>
        <button className="px-btn secondary" style={{ fontSize: 9 }}
          disabled={!!noCrewNote(agents)}
          onClick={() => schedule(0)}
          title={noCrewNote(agents) || 'starts within ~30s on the next scheduler scan'}>▶ RUN NOW</button>
        {msg && <span className="hint">{msg}</span>}
      </div>

      {runs.length > 0 && (
        <div style={{ marginTop: 10 }}>
          <div className="missions-section-title">RECENT NIGHT RUNS</div>
          {/* finishedAt is 0 for the whole duration of a run — night_runner.py
              only sets a real timestamp after its iteration loop exits
              (same signal app.jsx's Gazette filter already trusts). Without
              this check a mission an hour into a 4-hour run showed a plain
              ✓ and its round/note count so far — identical to a finished,
              successful run, with nothing on screen saying 5 more rounds
              were still pending. */}
          {runs.map(r => {
            const inFlight = !r.finishedAt;
            return (
              <div key={r.id} className="hint" style={{ marginTop: 3 }}>
                {inFlight ? '▶' : (r.lastError ? '⚠' : '✓')} {fmtT(r.startedAt)} · <b>{r.agentName || r.agentId}</b> · {r.topic.slice(0, 40)} ·
                {' '}{r.iterations} round{r.iterations === 1 ? '' : 's'} · {(r.writes || []).length} note{(r.writes || []).length === 1 ? '' : 's'}
                {inFlight ? ' · still running' : (r.lastError ? ` · ${String(r.lastError).slice(0, 60)}` : '')}
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}

/* ==========================================================================
   UI: MissionsModal — start a mission + show live progress on active ones
   ========================================================================== */
function MissionsModal({ open, onClose, agents, missions, onStart, onStop, onResume, onClear, projects, onUpdateAgent }) {
  const [mode, setMode] = useSM('research'); // 'research' | 'project-study'
  const [topic, setTopic] = useSM('');
  const [projectId, setProjectId] = useSM('');
  const [agentId, setAgentId] = useSM('');
  useValidAgentId(agents, agentId, setAgentId, RESEARCH_PREFERRED);
  const [duration, setDuration] = useSM(2 * HOUR);
  const [interval, setInterval_] = useSM(5 * MIN);
  const [folder, setFolder] = useSM('');
  const [allowSelfComplete, setAllowSelfComplete] = useSM(false);
  // A project is studyable if it has a local filesystem path — that's true for
  // both folder-added projects (source 'local') and cloned GitHub repos
  // (source 'github:<url>'), since the agent reads files via the container's
  // DIR_LIST/FILE_READ on `projectPath`. NOTE: the old check `p.type === 'local'`
  // never matched — projects carry `source`, not `type`, so this list was always
  // empty and the STUDY PROJECT dropdown never populated.
  const localProjects = (projects || []).filter(p => p && p.path);
  const selectedProject = localProjects.find(p => p.id === projectId);
  /* Elevated agents are locked out of missions unless the operator explicitly
     authorizes unattended computer access. Resets whenever the picked agent
     changes so authorization can't silently carry over to a new pick. */
  const [elevatedAuth, setElevatedAuth] = useSM(false);
  useEMission(() => { setElevatedAuth(false); }, [agentId]);
  const selectedAgent = agents.find(a => a.id === agentId);
  const isElevated = !!(selectedAgent && selectedAgent.elevated);
  /* Tick once per second so the next-iteration countdown ticks live while
     this modal is open. We don't need the tick when closed. */
  const [, setTick] = useSM(0);
  useEMission(() => {
    if (!open) return;
    const id = setInterval(() => setTick(t => t + 1), 1000);
    return () => clearInterval(id);
  }, [open]);

  if (!open) return null;

  const fmtTime = (ms) => {
    if (ms < MIN) return Math.round(ms / 1000) + 's';
    if (ms < HOUR) return Math.round(ms / MIN) + 'm';
    return (ms / HOUR).toFixed(1).replace(/\.0$/, '') + 'h';
  };
  const fmtRemaining = (m) => {
    const left = m.startedAt + m.durationMs - Date.now();
    /* A missing or corrupt durationMs makes `left` NaN, and `NaN > 0` is
       false — so the card fell through to "time up" and stated, with total
       confidence, that a mission had expired when it simply had no end time
       recorded. Seen on a hand-built probe mission printing "time up" next
       to "next round in 59m": two claims on one card that cannot both hold.
       An unknown is not an expiry. Say which one it is. */
    if (!Number.isFinite(left)) return 'no end time set';
    return left > 0 ? fmtTime(left) + ' left' : 'time up';
  };
  const submit = () => {
    if (isElevated && !elevatedAuth) return;
    if (mode === 'project-study') {
      if (!projectId || !agentId) return;
      const proj = localProjects.find(p => p.id === projectId);
      if (!proj) return;
      const projSlug = topicSlug(proj.name);
      const folderClean = (folder.trim() || `Projects/${projSlug}`).replace(/^\/+|\/+$/g, '');
      onStart({
        id: 'msn_' + Math.random().toString(36).slice(2, 9),
        type: 'project-study',
        agentId,
        topic: `Study: ${proj.name}`,
        projectId: proj.id,
        projectName: proj.name,
        projectPath: proj.path,
        vaultFolder: folderClean,
        startedAt: Date.now(),
        durationMs: duration,
        intervalMs: interval,
        iterations: 0,
        status: 'running',
        lastAction: '',
        notesWritten: [],
        tokensUsed: 0,
        errors: 0,
        allowSelfComplete,
        elevatedAuthorized: isElevated ? true : false,
      });
      setProjectId('');
      setFolder('');
      setElevatedAuth(false);
    } else {
      if (!topic.trim() || !agentId) return;
      const folderClean = (folder.trim() || `Research/${topicSlug(topic)}`).replace(/^\/+|\/+$/g, '');
      onStart({
        id: 'msn_' + Math.random().toString(36).slice(2, 9),
        type: 'research',
        agentId,
        topic: topic.trim(),
        vaultFolder: folderClean,
        startedAt: Date.now(),
        durationMs: duration,
        intervalMs: interval,
        iterations: 0,
        status: 'running',
        lastAction: '',
        notesWritten: [],
        tokensUsed: 0,
        errors: 0,
        allowSelfComplete,
        elevatedAuthorized: isElevated ? true : false,
      });
      setTopic('');
      setElevatedAuth(false);
    }
  };

  /* One source of truth for "can this coworker do this mode", expressed as
     WHICH tools are missing rather than a boolean — because the surface
     below needs to name them and hand them over, and two predicates that
     each half-knew the answer could not. `canDoMode` is unchanged in
     behaviour: research needed web+vault, a project study needs vault. */
  const TOOL_LABEL = { web: 'Web Search', vault: 'Library' };
  const neededTools = () => (mode === 'project-study' ? ['vault'] : ['web', 'vault']);
  const missingTools = (a) => {
    const t = new Set((a && a.tools) || []);
    return neededTools().filter((x) => !t.has(x));
  };
  const canDoMode = (a) => missingTools(a).length === 0;

  return (
    <OcModalM
      open={open}
      onClose={onClose}
      title="🔬 RESEARCH"
      subtitle="long-running research or project study → filed to the Library"
      size="lg"
    >

          {/* --- Active missions list --- */}
          {missions.length > 0 && (
            <div className="missions-active">
              <div className="missions-section-title">ACTIVE RESEARCH · {missions.filter(m=>m.status==='running').length} running · {missions.length} total</div>
              <div className="missions-list">
                {missions.map(m => {
                  const ag = agents.find(a => a.id === m.agentId);
                  const writes = (m.notesWritten || []).length;
                  /* "next iteration in" countdown: anchored to the last
                     iteration's completion time + intervalMs. If we
                     haven't run any yet, anchor to startedAt. */
                  let nextLabel = '';
                  if (m.status === 'running') {
                    const anchor = m.lastIterationAt || m.startedAt;
                    const next = anchor + m.intervalMs;
                    const ago = m.lastIterationAt ? Math.max(0, Date.now() - m.lastIterationAt) : null;
                    const dt = next - Date.now();
                    if (m.iterations === 0) {
                      nextLabel = 'first round starting…';
                    } else if (dt <= 0) {
                      nextLabel = 'next round any moment now…';
                    } else {
                      nextLabel = `next round in ${fmtTime(dt)}` + (ago !== null ? ` · last ran ${fmtTime(ago)} ago` : '');
                    }
                  }
                  return (
                    <div key={m.id} className={`mission-card status-${m.status}`}>
                      <div className="mc-head">
                        {ag && <Sprite data={ag.color} scale={1.5}/>}
                        <div className="mc-title">
                          {m.type === 'project-study' && <span style={{fontSize:9,opacity:0.7,marginRight:4}}>📂</span>}
                          {m.topic}
                        </div>
                        <span className={`mc-status status-${m.status}`}>{m.status.toUpperCase()}</span>
                      </div>
                      <div className="mc-meta">
                        <span><b>{ag ? ag.name : '(unknown)'}</b> · {m.vaultFolder}/</span>
                        {/* §6, binding: "iter" and "tok" are machine units,
                            and the Night Shift board is ON the floor. What a
                            boss wants from a night shift is how many times it
                            went round and what it left behind; the effort it
                            burned doing so is detail, so it moves into the
                            tooltip rather than sitting on the card competing
                            with the notes count. */}
                        <span title={`Effort this run: ${(m.tokensUsed||0).toLocaleString()} — reading and writing, not notes saved.`}>
                          round {m.iterations} · {writes} note{writes===1?'':'s'} saved</span>
                        <span>
                          {m.status === 'running' ? fmtRemaining(m) :
                           m.status === 'paused' ? 'paused' :
                           m.status === 'done' ? 'completed' :
                           'error'}
                        </span>
                      </div>
                      {nextLabel && <div className="mc-next">⏳ {nextLabel}</div>}
                      {m.lastAction && <div className="mc-last">last: {m.lastAction.slice(0, 200)}{m.lastAction.length > 200 ? '…' : ''}</div>}
                      {/* `pauseNote` was written by two paths and read by
                          none — the reload scrub sets "paused on reload —
                          resume to continue", and STOP ALL sets its own, and
                          neither ever reached a screen. A pause the boss
                          caused deserves a plain line, not the ⚠ below it:
                          that row is for things that went wrong, and neither
                          of these did.

                          It then spent a round gated on `!m.lastError`, which
                          re-made the same mistake in a narrower place. That
                          gate was reasoning about the GLYPH — don't stamp a
                          boss-stop with a ⚠ — and quietly turned into
                          suppression, because `lastError` is never cleared
                          while a mission lives. One error in a mission's
                          whole life hid its pause note permanently.

                          What that cost, measured live on two paused
                          missions side by side: the one with an old error
                          showed "⚠ that brain is not signed in yet — add it
                          in Settings", and the one without showed "paused on
                          reload — resume to continue". Both were paused by
                          the same reload and both needed the same click. The
                          card that stayed silent about it was also the one
                          sending the boss off to fix a brain that was not
                          the reason it had stopped.

                          So: the pause note goes FIRST, because it is about
                          the mission's state right now and it carries the
                          way forward. */}
                      {m.pauseNote && (
                        <div className="mc-last" style={{opacity:0.8}}>{m.pauseNote.slice(0, 200)}</div>
                      )}
                      {/* ...and when a pause note is present it, not this, is
                          why the mission is stopped — so this one says when
                          it happened rather than presenting an old round's
                          snag as the current situation. Same idea as the
                          `last:` prefix on the row above. */}
                      {m.lastError && (
                        <div className="mc-err">⚠ {m.pauseNote ? 'earlier: ' : ''}{m.lastError.slice(0, 200)}</div>
                      )}
                      <div className="mc-actions">
                        {m.status === 'running' && <button className="px-btn danger" style={{fontSize:9}} onClick={()=>onStop(m.id)}>■ STOP</button>}
                        {m.status === 'paused' && <button className="px-btn primary" style={{fontSize:9}} onClick={()=>onResume(m.id)}>▶ RESUME</button>}
                        {(m.status === 'done' || m.status === 'paused' || m.status === 'error') && (
                          <button className="px-btn ghost" style={{fontSize:9}} onClick={()=>onClear(m.id)}>CLEAR</button>
                        )}
                      </div>
                    </div>
                  );
                })}
              </div>
              <div style={{borderTop:'1px dashed var(--ink-3)', margin:'14px 0'}}/>
            </div>
          )}

          {/* --- Start form --- */}
          <div className="missions-section-title">START A NEW MISSION</div>
          <div style={{display:'flex',gap:4,marginTop:8,marginBottom:12}}>
            <button className={`px-btn ${mode==='research'?'primary':'secondary'}`} style={{fontSize:8,flex:1}}
              onClick={()=>setMode('research')}>🔬 RESEARCH</button>
            <button className={`px-btn ${mode==='project-study'?'primary':'secondary'}`} style={{fontSize:8,flex:1}}
              onClick={()=>setMode('project-study')}>📂 STUDY PROJECT</button>
          </div>
          <div className="form-grid">
            {mode === 'research' ? (
              <div className="form-row full">
                <label>TOPIC</label>
                <input value={topic} onChange={e=>setTopic(e.target.value)}
                  placeholder="e.g. Internet Computer Protocol token economics" autoFocus/>
                <span className="hint">be specific — vague topics lead to vague notes</span>
              </div>
            ) : (
              <div className="form-row full">
                <label>PROJECT</label>
                <select value={projectId} onChange={e=>setProjectId(e.target.value)}>
                  <option value="">— select a local project —</option>
                  {localProjects.map(p => (
                    <option key={p.id} value={p.id}>{p.name} — {p.path}</option>
                  ))}
                </select>
                <span className="hint">
                  {localProjects.length === 0
                    ? 'no local projects added yet — add one in the Projects tab first'
                    : 'they will read project files and write structured notes about how it works'}
                </span>
              </div>
            )}
            <div className="form-row">
              <label>COWORKER</label>
              {/* The row names what THIS coworker is missing, not what the
                  mode requires. Measured on a zero-config office: Llama
                  holds ['web'], so it read "(needs Web + Vault tools)" while
                  the sentence directly under it correctly said only Vault
                  Notes — one dropdown disagreeing with itself about one
                  coworker. */}
              {noCrewNote(agents)
                ? <span className="hint">{noCrewNote(agents)}</span>
                : <select value={agentId} onChange={e=>setAgentId(e.target.value)}>
                    {agents.map(a => (
                      <option key={a.id} value={a.id} disabled={!canDoMode(a)}>
                        {a.elevated ? '🛡 ' : ''}{a.name} · {a.role}
                        {!canDoMode(a) ? ` (needs ${missingTools(a).map((t) => TOOL_LABEL[t]).join(' + ')})` : ''}
                      </option>
                    ))}
                  </select>}
              {/* §7: a failure is one honest sentence PLUS a way forward.
                  This line had two faults, and the first is the worse one.

                  It rendered UNCONDITIONALLY. Measured on the real office
                  with Vera selected — who holds web, email, cal AND vault,
                  is not disabled, and can start a mission right now — the
                  modal still read "NEEDS WEB SEARCH AND VAULT NOTES — TURN
                  THEM ON IN SETTINGS → ROSTER". The office telling a boss to
                  go fix something that is not broken is the same fault as a
                  verdict about a graph with no shape: a true-sounding
                  sentence attached to a case it does not describe. It now
                  appears only when the selected coworker actually lacks
                  something, and names WHICH.

                  Second, "turn them on in Settings → Agents" is a treasure
                  map, not a way forward — and the boss most likely to read
                  it is the §3 zero-config one, who has never opened
                  Settings and whose front-desk hire arrives with ['web'].
                  The north star is "no expertise required"; a route out
                  that requires knowing the app's furniture is not one.

                  So the tools are handed over here, on the spot. This grants
                  nothing the boss could not already grant in two clicks
                  elsewhere — it is the same `onUpdateAgent` the Roster
                  uses. What it changes is that the permission is asked for
                  at the moment it is needed, by name, with the consequence
                  said out loud, which is what a permissions decision should
                  look like. Whether a detected brain should ARRIVE with
                  Vault Notes on is still open and still the boss's call;
                  this deliberately does not answer it. */}
              {(() => {
                const miss = selectedAgent ? missingTools(selectedAgent) : [];
                if (!selectedAgent || miss.length === 0) return null;
                const names = miss.map((t) => TOOL_LABEL[t]).join(' and ');
                return (
                  <span className="hint" style={{display:'flex',flexWrap:'wrap',alignItems:'center',gap:'var(--sp-2)'}}>
                    {/* "they need", not "it needs" — §2 casts these as
                        coworkers, and the rest of the office calls them
                        people everywhere else. */}
                    <span>{selectedAgent.name} can't do this yet — they need {names}.</span>
                    {onUpdateAgent && (
                      <button className="px-btn" style={{fontSize:8,padding:'5px 8px'}}
                        onClick={()=>onUpdateAgent(selectedAgent.id,
                          { tools: [...(selectedAgent.tools || []), ...miss] })}>
                        ⊕ GIVE {selectedAgent.name.toUpperCase()} {miss.length > 1 ? 'THEM' : TOOL_LABEL[miss[0]].toUpperCase()}
                      </button>
                    )}
                    {miss.includes('vault') && (
                      <span style={{flexBasis:'100%'}}>Library lets them file their work into your cabinet.</span>
                    )}
                  </span>
                );
              })()}
            </div>
            <div className="form-row">
              <label>LIBRARY FOLDER</label>
              <input value={folder} onChange={e=>setFolder(e.target.value)}
                placeholder={mode === 'project-study'
                  ? `Projects/${selectedProject ? topicSlug(selectedProject.name) : '<project>'}`
                  : `Research/${topicSlug(topic) || '<topic>'}`}/>
              <span className="hint">all notes get written here; defaults to {mode === 'project-study' ? 'Projects' : 'Research'}/&lt;slug&gt;</span>
            </div>
            <div className="form-row">
              <label>DURATION</label>
              <select value={duration} onChange={e=>setDuration(parseInt(e.target.value))}>
                {DURATION_PRESETS.map(p => <option key={p.label} value={p.ms}>{p.label}</option>)}
              </select>
            </div>
            <div className="form-row">
              <label>INTERVAL</label>
              <select value={interval} onChange={e=>setInterval_(parseInt(e.target.value))}>
                {INTERVAL_PRESETS.map(p => <option key={p.label} value={p.ms}>{p.label}</option>)}
              </select>
              <span className="hint">{Math.round(duration / interval)} rounds total</span>
            </div>
            <div className="form-row full">
              <label>EARLY STOP</label>
              <label style={{display:'flex',alignItems:'center',gap:8,fontFamily:'VT323',fontSize:16,cursor:'pointer'}}>
                <input type="checkbox" checked={allowSelfComplete} onChange={e=>setAllowSelfComplete(e.target.checked)}/>
                Let them call the night shift finished before time is up
              </label>
              <span className="hint">
                {allowSelfComplete
                  ? `they may finish early, after about ${Math.floor((duration/interval) * 0.6)} rounds, if every angle feels covered`
                  : `agent runs until time elapses; deeper coverage instead of finishing early`}
              </span>
            </div>
            {isElevated && (
              <div className="form-row full elevated-opt on">
                <label style={{color:'#c44'}}>🛡 FILE &amp; SHELL</label>
                <label style={{display:'flex',alignItems:'flex-start',gap:8,fontFamily:'VT323',fontSize:16,cursor:'pointer',lineHeight:1.3}}>
                  <input type="checkbox" checked={elevatedAuth} onChange={e=>setElevatedAuth(e.target.checked)} style={{marginTop:3}}/>
                  <span>
                    <b style={{color:'#c44'}}>Authorize {selectedAgent.name} for unattended computer access</b><br/>
                    <span className="hint" style={{display:'block',marginTop:2}}>
                      This mission runs for {fmtTime(duration)} ({Math.round(duration/interval)} rounds). During that window
                      {' '}<b>{selectedAgent.name}</b> may read/write files and run shell commands on this computer without per-action approval.
                      Only check this if you trust the topic and the brief you gave them.
                    </span>
                  </span>
                </label>
              </div>
            )}
          </div>
          <div className="hint" style={{marginTop: 'var(--sp-5)'}}>
            ⚠ <strong>Keep this tab open</strong> — this mission runs in your browser. Closing the tab stops it.
            Stop your laptop from sleeping until it is done. Every round is real work you pay for, so give it to
            one of your stronger coworkers.
            For work that should continue with the tab CLOSED, schedule a 🌙 Night Shift below instead.
          </div>

          <NightShiftSection agents={agents} />
          {/* Footer is now rendered by the Modal shell — but in this design the
              start button + summary live near the form, so we keep them inline. */}
          <div style={{
            display:'flex',
            alignItems:'center',
            justifyContent:'flex-end',
            gap:'var(--sp-4)',
            marginTop:'var(--sp-5)',
            paddingTop:'var(--sp-4)',
            borderTop:'1px dashed var(--rule)',
          }}>
            {/* The blocker outranks the costing. This line quoted the size
                of a run ("24 rounds × ~3 brain calls each") next to a START
                button that was disabled for a reason it never mentioned —
                so the only sentence on the row described work the office
                had already decided it could not do. */}
            <div className="hint" style={{marginRight:'auto'}}>{
              noCrewNote(agents) ? noCrewNote(agents)
              : mode === 'project-study'
                ? (projectId ? `${Math.round(duration / interval)} rounds × file reads + Library writes${isElevated ? ' · 🛡 file and shell access' : ''}` : 'select a project to start')
                : (topic.trim() ? `${Math.round(duration / interval)} rounds × ~3 brain calls each${isElevated ? ' · 🛡 file & shell access' : ''}` : 'enter a topic to start')
            }</div>
            {/* canDoMode is in here because the dropdown alone does not hold
                the line. Disabling an <option> stops it being CHOSEN; it does
                not stop it being the value already there, and the default
                agent is picked by useValidAgentId without consulting tools.

                So a boss whose default hire lacks Vault Notes could type a
                topic, press START, and get a mission that ran its full
                duration and wrote nothing. Measured, not reasoned: a 15-minute
                research mission on Llama (tools: ['web']) reached round 4,
                reported "Wrote 1" in its own transcript, and left
                `writes: null`, `folder: null` and no Research/ directory
                anywhere. The Night Shift's whole promise is notes in the vault
                by morning; this spent the night and delivered none.

                The §7 route out already sits under the AGENT row — "turn them
                on in Settings → Agents" — so a blocked START now has a reason
                and somewhere to go. */}
            <button className="px-btn primary" onClick={submit}
              disabled={mode === 'project-study'
                ? (!projectId || !agentId || !canDoMode(selectedAgent) || (isElevated && !elevatedAuth))
                : (!topic.trim() || !agentId || !canDoMode(selectedAgent) || (isElevated && !elevatedAuth))}
              title={isElevated && !elevatedAuth ? 'Tick the file and shell access box first' : ''}>
              {mode === 'project-study' ? '▶ START STUDY' : '▶ START RESEARCH'}
            </button>
          </div>
    </OcModalM>
  );
}

const CafresoHQMissions = {
  MissionsModal, useMissionRunner, runMissionIteration, MIN, HOUR,
};

export { CafresoHQMissions };
