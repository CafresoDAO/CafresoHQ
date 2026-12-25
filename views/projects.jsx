import { ProjectTerminal } from './terminal.jsx';
import { ideLangFromPath } from './ide.jsx';
import { CafresoHQClient, CafresoHQChain } from '../claude-client.jsx';
import { officeCause, repoCause, uploadReceipt } from '../app/floor.jsx';
import { FilePreview, IDEEditor, LocalTree, ideFileIcon, previewKind } from './ide.jsx';
const { useState: useSV, useMemo: useMV, useRef: useRV } = React;
/* Shared add-project door check — both commit steps (WorkspaceView's and
   ProjectsView's) call this before filing the new project. The office's own
   reading doors (/fs/browse, /fs/file — what the FILES tree and the editor
   actually open with) are sandboxed to CAFRESOHQ_ALLOWED_DIRS in EVERY
   mode, deliberately: they are keyless. The key-gated coworker tools honor
   unrestricted local dev, and so does the best-effort mkdir — so a project
   at an outside path was ACCEPTED and then half-worked forever: coworkers
   could build in it while every click of the boss's own tree answered 403.
   Ask the reading door now, while the modal is still open to take a better
   path. An unreachable server is not a verdict about the path, so only a
   403 refuses. Returns true when the add must stop. */
const _addRefusedOutsideSandbox = async (path, toast) => {
  try {
    const probe = await fetch(`${window._API_BASE || ''}/fs/browse?path=${encodeURIComponent(path)}`);
    if (probe.status === 403) {
      /* No env-var name in the sentence — test_add_project_speaks_plainly
         pins that vocabulary out of this file's boss-facing text. Browse
         resolves through the same guard, so it IS the actionable answer. */
      toast('error', 'That folder is outside the ones this office can show you — 📁 Browse shows the ones that work.');
      return true;
    }
  } catch (_e) { /* browse unreachable — let the add proceed */ }
  return false;
};
/* The commit step's best-effort mkdir, and the fact that has to come back
   with it. Returns the path of a folder that was NEWLY created, or null.

   Measured (#149) on the first-run path, step 5 of the getting-started
   checklist: typing a path that does not exist files the project and toasts
   `Added project "X"` — the same sentence, letter for letter, as pointing at
   a folder that was already there. The office had made a directory on the
   boss's disk and did not say so. `/fs/mkdir` is `parents=True`, so a typo
   like ~/Documnets/site creates the whole chain, and the FILES tree then
   renders it empty, which is exactly what a correct-but-empty project looks
   like. There was no signal anywhere that anything had been written.

   `/fs/mkdir` already answers the question — `existed: true` for a folder
   that was there, absent when it made one — and both call sites threw it
   away. Still best effort: a refusal or an unreachable server surfaces as
   the tree's not-a-directory state, and nothing here claims a folder was
   made unless the server said it made one. */
const _addProjectMkdir = async (client, path, source) => {
  if (source !== 'local' || !(client && client.fsMkdir)) return null;
  try {
    const r = await client.fsMkdir(path);
    return (r && r.ok && !r.existed) ? (r.path || path) : null;
  } catch (_e) { return null; }
};
/* One sentence, one em-dash (#145), and it names the folder — a typo is only
   catchable if the boss can read back what was actually created. */
const _addedProjectSay = (name, madeAt) => (madeAt
  ? `Added project "${name}" — there was no folder at ${madeAt}, so the office made one.`
  : `Added project "${name}"`);
/* An edit you have not saved is kept for its project while you are on another
   screen. It used to go with the screen, without a word. `mtime` and `hash`
   come along, so a coworker's change in between still raises the banner. */
const HELD = 'cafresohq-held-edit:';
const dropHeldEdit = (slot) => { try { sessionStorage.removeItem(HELD + slot); } catch (_e) { /* nothing was held */ } };
function useHeldEdit(slot, openFile, setOpenFile) {
  const had = useRV('');
  React.useEffect(() => {
    if (!slot) return;
    try {
      const held = JSON.parse(sessionStorage.getItem(HELD + slot) || 'null');
      if (held && held.path) setOpenFile(o => o || held);
    } catch (_e) { /* nothing to bring back */ }
  }, [slot]);
  React.useEffect(() => {
    const before = had.current;
    had.current = openFile ? slot : '';
    if (!slot) return;
    if (openFile && openFile.dirty) {
      try { sessionStorage.setItem(HELD + slot, JSON.stringify(openFile)); } catch (_e) { dropHeldEdit(slot); }
    } else if (openFile || before === slot) dropHeldEdit(slot);
  }, [slot, openFile]);
}
/* Ctrl or Cmd S saves the open file, not the web page. */
function useSaveKey(save) {
  const ref = useRV(save);
  ref.current = save;
  React.useEffect(() => {
    const key = (e) => {
      if ((e.key !== 's' && e.key !== 'S') || !(e.metaKey || e.ctrlKey) || e.altKey || e.shiftKey) return;
      if (e.target && e.target.closest && e.target.closest('.xterm')) return;   // the terminal has its own Ctrl S
      e.preventDefault();
      ref.current();
    };
    window.addEventListener('keydown', key);
    return () => window.removeEventListener('keydown', key);
  }, []);
}

function WorkspaceView({ projects, setProjects, agents = [], onSwitchView }) {
  const LS = (k, d) => { try { const v = localStorage.getItem('ws:' + k); return v == null ? d : JSON.parse(v); } catch (_e) { return d; } };
  const LSset = (k, v) => { try { localStorage.setItem('ws:' + k, JSON.stringify(v)); } catch (_e) {} };
  const baseName = (p) => String(p || '').split(/[\/\\]/).pop();
  const shortPath = (p) => { const s = String(p || '').split(/[\/\\]/).filter(Boolean); return s.slice(-2).join('/'); };
  const joinPath = (dir, name) => { const d = String(dir || ''); const sep = (d.includes('\\') && !d.includes('/')) ? '\\' : '/'; return d.replace(/[\/\\]+$/, '') + sep + name; };
  const isUnder = (p, base) => p === base || p.startsWith(base + '/') || p.startsWith(base + '\\');
  const toast = (k, m) => { if (window.cafresohqToast && window.cafresohqToast[k]) window.cafresohqToast[k](m); };
  /* §7: "every failure is one honest sentence". These toasts used to
     concatenate a raw `e.message` — "Save failed: NetworkError when
     attempting to fetch resource." — on Projects, which is onboarding step 5
     and has a button on the Getting Started checklist, so it is core path and
     gets no part of the desktop-mode/settings exemption in §6. Same helper
     and same reasoning as views/vault.jsx; snagCAUSE because these messages
     bring their own subject and verb. */
  const snag = (what, e) => toast('error', `${what} — ${officeCause((e && e.message) || String(e))}`);
  const C = CafresoHQClient;

  const [cloningDemo, setCloningDemo] = useSV(false);
  const cloneDemo = async () => {
    setCloningDemo(true);
    try {
      const r = await CafresoHQClient.cloneRepo({
        url: 'https://github.com/CafresoDAO/CafresoHQ.git',
        name: 'CafresoHQ-Demo',
        depth: 1,
      });
      commitProject({ name: 'CafresoHQ App', path: r.path, source: 'github:https://github.com/CafresoDAO/CafresoHQ.git' });
    } catch (e) {
      toast('error', "Couldn't copy the demo project — check this machine can reach github.com, then try again.");
    }
    setCloningDemo(false);
  };


  const [mode, setMode] = useSV(() => LS('mode', 'workspace'));
  /* Same never-silently-drop-edits contract as openPath: flipping to Classic
     unmounts the editor, so confirm first if the open file has unsaved changes. */
  const flipMode = async (m) => {
    if (m === mode) return;
    const cur = openFileRef.current;
    if (cur && cur.dirty && !(await window.hqConfirm('Discard unsaved changes to ' + baseName(cur.path) + '?', { okLabel: 'Discard', danger: true }))) return;
    if (project) dropHeldEdit('w:' + project.id);
    setMode(m); LSset('mode', m);
  };
  /* Same never-silently-drop-edits contract, plus: nothing else here was
     ever scoped to the selected project. openFile, ledger, agentStatus and
     pulse are plain component state with no effect keyed on project.id, so
     switching the dropdown left all four showing the OLD project's file,
     activity and presence pip while the tree, env label and selector all
     agreed the NEW project was active — and Save wrote openFile's stale
     absolute path into whichever project that file actually belonged to,
     regardless of what the toolbar claimed was selected. */
  const switchProject = async (id) => {
    if (id === selectedId) return;
    const cur = openFileRef.current;
    if (cur && cur.dirty && !(await window.hqConfirm('Discard unsaved changes to ' + baseName(cur.path) + '?', { okLabel: 'Discard', danger: true }))) return;
    dropHeldEdit('w:' + selectedId);
    Object.values(pulseTimers.current).forEach(clearTimeout);
    pulseTimers.current = {};
    clearTimeout(idleTimer.current);
    /* Clearing the deck SEEDS the one buffer, so it claims a number too
       (#409) — otherwise a read started in the OLD project lands after the
       switch and hangs that project's file (absolute path, Save wired to it)
       inside the new one, under a toolbar and a tree that both say something
       else. Measured pre-fix: `bufferAfterSwitch: "/old/slow.js"`. */
    openSeqRef.current++;
    setOpenFile(null);
    setLedger([]);
    setAgentStatus('idle');
    setPulse(new Set());
    setErr(null);
    setConflict(false);
    setSelectedId(id);
  };
  /* Same commit step as ProjectsView's — the best-effort mkdir carries the
     same reasoning as there: the first-time boss typing a fresh path has no
     existing folder, and without this the FILES pane's first render is
     "Not a directory: …". An existing path just returns `existed: true`.

     Order is load-bearing: ASK FIRST, THEN MAKE. The mkdir used to run
     before the door check, and the two doors disagree by design — /fs/mkdir
     goes through `_safe_path`, which skips the whitelist on an unrestricted
     local run, while /fs/browse is sandboxed in EVERY mode. So a path
     outside the sandbox was created on the boss's disk (parents=True, so a
     typo makes the whole chain) and THEN refused: the project was never
     filed, `_addedProjectSay`'s "the office made one" sentence never ran,
     and the boss was left with an unrequested directory nobody mentioned —
     the exact silent-write failure #149 exists to prevent, reintroduced on
     the refusal path. A refused add must leave the disk untouched. */
  const commitProject = async ({ name, path, source }) => {
    if (await _addRefusedOutsideSandbox(path, toast)) return;
    const madeAt = await _addProjectMkdir(C, path, source);
    const id = 'p_' + Math.random().toString(36).slice(2, 8);
    setProjects && setProjects(prev => [...(prev || []), { id, name, path, source }]);
    // This changes selectedId the same way switchProject() does (see its
    // comment above), but was calling setSelectedId directly — a second,
    // independent path around the same leak: the freshly created project
    // would open showing whichever file/ledger/status the PREVIOUS project
    // had left behind.
    Object.values(pulseTimers.current).forEach(clearTimeout);
    pulseTimers.current = {};
    clearTimeout(idleTimer.current);
    /* Clearing the deck SEEDS the one buffer, so it claims a number too
       (#409) — otherwise a read started in the OLD project lands after the
       switch and hangs that project's file (absolute path, Save wired to it)
       inside the new one, under a toolbar and a tree that both say something
       else. Measured pre-fix: `bufferAfterSwitch: "/old/slow.js"`. */
    openSeqRef.current++;
    setOpenFile(null);
    setLedger([]);
    setAgentStatus('idle');
    setPulse(new Set());
    setErr(null);
    setConflict(false);
    setSelectedId(id);
    setShowAdd(false);
    toast('success', _addedProjectSay(name, madeAt));
  };
  const _isMobile = typeof window !== 'undefined' && window.matchMedia('(max-width: 768px)').matches;
  const [mobilePane, setMobilePane] = useSV('files');   // mobile pane-switcher: files | editor | terminal | agents
  const [selectedId, setSelectedId] = useSV(() => LS('selid', (projects[0] && projects[0].id) || null));
  const project = projects.find(p => p.id === selectedId) || projects[0] || null;
  React.useEffect(() => { if (project) LSset('selid', project.id); }, [project && project.id]);

  const [openFile, setOpenFile] = useSV(null);   // {path, content, mtime, hash, dirty, binary}
  useHeldEdit(project && mode === 'workspace' ? 'w:' + project.id : '', openFile, setOpenFile);
  useSaveKey(() => { const f = openFileRef.current; if (mode === 'workspace' && f && f.dirty && saveRef.current) saveRef.current(false); });
  const [previewMode, setPreviewMode] = useSV(false);
  const [busy, setBusy] = useSV(false);
  const [err, setErr] = useSV(null);
  const [conflict, setConflict] = useSV(false);
  const [treeNonce, setTreeNonce] = useSV(0);
  const [previewNonce, setPreviewNonce] = useSV(0);
  const [followAgent, setFollowAgent] = useSV(() => LS('follow', false));
  const [agentStatus, setAgentStatus] = useSV('idle');   // idle | working
  const [ledger, setLedger] = useSV([]);
  const [pulse, setPulse] = useSV(() => new Set());      // paths the agent just touched
  /* termOpen now means "Terminal tab active" (was: drawer expanded).
     Default false — land on the editor, hop to the terminal deliberately.
     termMounted latches true on first activation: the terminal stays mounted
     after that (PTY survives tab hops) but is never spun up for users who
     don't open it. */
  const [termOpen, setTermOpen] = useSV(() => LS('term', false));
  const [termMounted, setTermMounted] = useSV(() => LS('term', false));
  const [fileDrag, setFileDrag] = useSV(false);
  /* Workspace mode's own Add-Project modal. Before this, creating a project
     was Classic-only, so the empty state's "Create your first project"
     button could only flip modes — a boss clicked a button named after the
     thing they wanted and got a different screen with ANOTHER empty state
     ("Click + ADD"). Watched live on a fresh office at onboarding step 5. */
  const [showAdd, setShowAdd] = useSV(false);
  const uploadRef = React.useRef(null);
  const uploadDirRef = React.useRef(null);

  const openFileRef = React.useRef(null); React.useEffect(() => { openFileRef.current = openFile; }, [openFile]);
  const followRef = React.useRef(false); React.useEffect(() => { followRef.current = followAgent; }, [followAgent]);
  /* The agent-tool listener below is mounted once ([] deps) and needs the
     CURRENT project to resolve the paths coworkers report. Same ref pattern
     as the two above. */
  const projectRef = React.useRef(null); React.useEffect(() => { projectRef.current = project; }, [project && project.id, project && project.path]);
  const pulseTimers = React.useRef({});
  const idleTimer = React.useRef(null);
  /* #409 — every door that SEEDS this pane's one buffer claims a number
     before its first suspend, so a read still in flight cannot land on top
     of a newer one. Same ref, same reason, same shape as `openSeqRef` in
     views/vault.jsx (#404): the buffer is one slot and the reads that fill
     it are round trips, so "last read to LAND" is not "last file clicked". */
  const openSeqRef = React.useRef(0);
  /* openPath's far side flushes a buffer that went dirty during its read, and
     `save` is declared below it — the same forward reference `saveNoteRef`
     solves in views/vault.jsx. */
  const saveRef = React.useRef(null);

  /* ── open a file into the deck (full content + conflict metadata) ── */
  const openPath = async (path, opts) => {
    const cur = openFileRef.current;
    // Never silently drop unsaved edits when switching files. Auto-opens
    // (Follow along) skip; user-initiated opens confirm first.
    const mustAsk = !!(cur && cur.dirty && cur.path !== path);
    /* The `auto` bail happens BEFORE the claim below: a Follow-along open
       that declines to run has not superseded anything, and claiming a
       number on the way out would cancel the boss's own open instead (#409 —
       measured: the boss's read dropped and the deck left on the old file
       while a coworker wrote an unrelated file under the dialog). */
    if (mustAsk && opts && opts.auto) return;
    /* Claimed BEFORE the first suspend below — the discard confirm is one
       too. A CANCELLED confirm keeps its number on purpose: "stay where I
       am" is also an answer, and a read still in flight from a click the
       boss then thought better of does not get to land on top of it. #409 */
    const seq = ++openSeqRef.current;
    let discarded = null;
    if (mustAsk) {
      if (!(await window.hqConfirm('Discard unsaved changes to ' + baseName(cur.path) + '?', { okLabel: 'Discard', danger: true }))) return;
      /* The boss said DISCARD, about this file, just now. The far side owes
         that answer the same respect it owes typing nobody asked about. */
      discarded = cur.path;
    }
    if (openSeqRef.current !== seq) return;   // superseded while the dialog was up
    setErr(null); setConflict(false);
    const kind = previewKind(path);
    const binary = kind === 'image' || kind === 'pdf';
    if (binary) { setOpenFile({ path, content: '', binary: true }); setPreviewMode(true); return; }
    setBusy(true);
    try {
      const r = await C.fsReadText(path);
      /* The far side of the read, where BOTH halves of the observation above
         have expired (#409, the class of #394 / #398 / #400 / #404):

         — A LATER open supersedes this one. The tree is never disabled during
           a read (`busy` is wired to exactly one thing in this pane, the Save
           button), so two clicks in a slow project used to end on whichever
           read LANDED last. Measured pre-fix through
           scripts/harness_projects_openpath_race.mjs:
           `bufferAfterBothLanded: "/p/slow.js"` for a boss whose last click
           was /p/fast.js — and a superseded read that FAILED painted its
           refusal over the file that did open (`errShown: "Not a file:
           /p/gone.js"`).
         — A KEYSTROKE lands while the read runs. The IDEEditor textarea stays
           live through it — the same fact `save` below states about its own
           three round trips — so the unconditional write dropped typing that
           was never saved: `typedTextStillInBuffer: false, typedTextOnDisk:
           false, said: []`, from Follow along as well as from the boss's own
           click. "Never silently drop unsaved edits" is this door's own
           contract, five lines up.

         Re-derive rather than trust. The boss still gets the file they asked
         for — their typing is FILED first, and only a flush that could not
         land keeps us here (the shape `flushBeforeLeave` uses in vault.jsx).
         An `auto` open is the OFFICE's gesture, not the boss's: it bails the
         way its own dirty-check above bails, and never saves on their
         behalf. */
      if (openSeqRef.current !== seq) { setBusy(false); return; }
      const live = openFileRef.current;
      if (live && live.dirty && live.path !== path && live.path !== discarded) {
        if (opts && opts.auto) { setBusy(false); return; }
        if (saveRef.current) await saveRef.current(false);
        if (openSeqRef.current !== seq) { setBusy(false); return; }
        const still = openFileRef.current;
        if (still && still.dirty && still.path !== path) {
          /* The flush did not land — a coworker's edit raised the conflict
             banner, or the write failed and `save` already said why. Keeping
             the typing is worth more than the swap, so say which file we are
             still on rather than opening the other one over it. */
          toast('warn', `Still on ${baseName(still.path)} — your changes there aren't filed yet, so ${baseName(path)} stayed shut.`);
          setBusy(false); return;
        }
        toast('info', `Filed your changes to ${baseName(live.path)} before opening ${baseName(path)}.`);
      }
      if (r.binary) { setOpenFile({ path, content: '', binary: true, unreadable: true }); setPreviewMode(true); setBusy(false); return; }
      setOpenFile({ path, content: r.content, mtime: r.mtime, hash: r.hash, dirty: false, binary: false });
      setPreviewMode(false);
    } catch (e) {
      /* A project added before the door-check above (or whose folder moved)
         can still point outside the sandbox — the raw refusal names an env
         var at the boss. One honest sentence with the way out instead. */
      const m = (e && e.message) || String(e);
      /* A refusal belongs to the open it came from. A superseded read that
         failed used to paint its message over whichever file DID open, which
         reads as that file being broken (#409). */
      if (openSeqRef.current !== seq) { setBusy(false); return; }
      /* Matches the server's sandbox refusal without spelling the env var —
         that name is pinned out of this file's boss-facing text (see
         test_add_project_speaks_plainly). */
      setErr(m.indexOf('ALLOWED_DIRS') !== -1
        ? 'This project sits outside the folders this office can show you. Your coworkers can still build here, but to read along, move it somewhere inside your home folder.'
        : m);
    }
    setBusy(false);
  };
  const onEdit = (val) => setOpenFile(f => f ? { ...f, content: val, dirty: true } : f);

  /* ── conflict-safe save: re-stat before writing, never silently clobber ── */
  const save = async (force) => {
    const f = openFileRef.current; if (!f || f.binary) return;
    setBusy(true); setErr(null);
    try {
      if (!force && f.hash) {
        try { const st = await C.fsStat(f.path); if (st && st.hash && st.hash !== f.hash) { setConflict(true); setBusy(false); return; } } catch (_e) {}
      }
      await C.toolExec('FILE_WRITE', f.path, { body: f.content, edited: true });
      let nh = f.hash, nm = f.mtime;
      try { const st2 = await C.fsStat(f.path); if (st2 && st2.ok) { nh = st2.hash; nm = st2.mtime; } } catch (_e) {}
      /* The textarea stays live through this save's three round trips, so
         keystrokes can land AFTER `f` was captured. What went to disk is
         f.content; blanket dirty:false stamped those newer keystrokes clean
         — the dot vanished, file/project/mode switches skipped their
         discard confirm, and a coworker's write silently reloaded over the
         typing (the clean-buffer branch of the agent bus). Clean only what
         was actually written; hash/mtime still advance — they describe the
         disk, which now holds f.content. */
      setOpenFile(o => (o && o.path === f.path) ? { ...o, hash: nh, mtime: nm, dirty: o.content !== f.content } : o);
      setConflict(false); setTreeNonce(n => n + 1);
      toast('success', 'Saved ' + baseName(f.path));
    } catch (e) { setErr(e.message || String(e)); snag("Couldn't save that file", e); }
    setBusy(false);
  };
  saveRef.current = save;
  /* The agent bus picks between the conflict BANNER and this silent reload on
     one observation — "is the buffer dirty?" — made before the read starts,
     and this write used to test only the path. A keystroke during the read
     put the boss in the branch they were never routed to: measured pre-fix
     through scripts/harness_projects_openpath_race.mjs,
     `bufferContentAfter: "COWORKER BODY", typedTextStillInBuffer: false,
     conflictBannerRaised: false` — the coworker's file silently on top of a
     paragraph that was never saved anywhere. Re-derive on the far side and
     route to the branch that was true when it mattered: the banner, which is
     what a dirty buffer earns and which offers Reload and Keep mine. #409 */
  const reloadOpen = async (path) => {
    try {
      const r = await C.fsReadText(path);
      const live = openFileRef.current;
      if (live && live.path === path && live.dirty) { setConflict(true); return; }
      setOpenFile(o => (o && o.path === path && !o.dirty) ? { ...o, content: r.content, mtime: r.mtime, hash: r.hash, dirty: false, binary: !!r.binary, unreadable: !!r.binary } : o);
      if (r.binary) setPreviewMode(true);
      setPreviewNonce(n => n + 1);
    } catch (_e) {}
  };

  /* ── live presence / ledger / status pip helpers ── */
  const markPulse = (path) => {
    if (!path) return;
    setPulse(prev => { const n = new Set(prev); n.add(path); return n; });
    clearTimeout(pulseTimers.current[path]);
    pulseTimers.current[path] = setTimeout(() => setPulse(prev => { const n = new Set(prev); n.delete(path); return n; }), 2600);
  };
  /* `where` — 'folder' or 'cabinet'. Not decoration: it decides both what the
     row SAYS and where clicking it goes. Vault notes and the EXPORT_* family
     are saved to the filing cabinet, not to this project's directory ("the
     server renders the actual file and saves it to the vault", every export
     tool's doc string) — and the ledger filed them with the same verb as a
     write into this folder, on a row captioned "click any line to jump to
     it". Measured: `wrote Research/remote-work.md` in a project ledger, and
     clicking it asked THIS project for that path — GET /fs/file?path=
     Research/remote-work.md → 404, with nothing on screen either way. */
  const addLedger = (verb, name, arg, where) => setLedger(prev => [{ id: Math.random().toString(36).slice(2, 9), verb, name, path: arg, label: shortPath(arg), kind: verb, where: where || 'folder' }, ...prev].slice(0, 40));
  const bumpIdle = () => { clearTimeout(idleTimer.current); idleTimer.current = setTimeout(() => setAgentStatus('idle'), 3500); };

  /* A coworker reports the path they were GIVEN — "index.html" — because that
     is what they typed in the marker, and the runtime resolves it server-side
     against the project's working directory. Every path in this pane is
     absolute: the tree lists absolute paths, so `openFile.path` is absolute
     too. Comparing the two silently matched nothing, and all three live
     "watch them work" behaviours below were dead for the ordinary case of a
     coworker writing inside their own project:

       · the tree pulse highlighted a path that isn't in the tree,
       · Follow along called fsReadText('index.html') — which fails, and the
         error renders only inside the editor pane, so with no file open the
         failure was invisible: the checkbox promised "auto-open whatever
         file they are writing" and silently did nothing,
       · and the `cur.path === arg` branch — the one that reloads the file
         you are LOOKING AT when a coworker rewrites it, or raises the
         conflict banner if you have unsaved edits — could never be true.

     Measured live 2026-08-13: with index.html open and the file changed
     underneath, the runtime's own relative-arg event left the editor showing
     stale content with no banner; the identical event carrying the absolute
     path reloaded it instantly. Resolve here, at the one place that knows
     the project root. FILE_* only — vault and export args are vault-relative
     and have nothing to do with this tree.

     `cwd` is the directory the coworker actually typed that path for, and it
     is the whole reason this can be done honestly. Resolving a relative arg
     against THIS project when the coworker was standing somewhere else does
     not locate the file — it invents one. Returns '' for anything this
     project cannot vouch for, and every caller treats '' as "not mine". */
  const resolveInProject = (p, cwd) => {
    const s = String(p || '').trim();
    const base = projectRef.current && projectRef.current.path;
    if (!s || !base) return '';
    if (s.startsWith('/') || /^[A-Za-z]:[\\/]/.test(s)) return isUnder(s, base) ? s : '';
    // Relative: only this project's own working directory can resolve it.
    return cwd && isUnder(cwd, base) ? joinPath(cwd, s) : '';
  };

  /* ── the agent event bus: the heart of co-habitation ── */
  React.useEffect(() => {
    const onAgentTool = (e) => {
      const d = e.detail || {}; const name = d.name, phase = d.phase;
      /* Is this MY folder's work? Every coworker in the office broadcasts on
         this one bus, and this pane speaks for exactly one project — the pip
         claims somebody is working on it, the ledger is the boss's record of
         "what your coworkers actually did to this folder", and the tree pulse
         points at a file in it. None of that was checked.

         Measured live on a fresh office, project selected, NOBODY assigned to
         it: one FILE_WRITE of `index.html` from an unrelated coworker replaced
         "Nobody is on this project yet" with a ledger row reading `wrote
         does-not-exist-yet/index.html`, titled with this project's absolute
         path — a file that was never written here, on a row that opens
         nothing. A WEB_SEARCH from the same coworker flipped the pip to
         "coworker working…". The pane's own empty state and its pip were
         contradicting each other in the same frame.

         `cwd` on the event is what makes the question answerable: it is the
         directory the coworker was actually standing in. Work is this
         project's if it happened in this folder — either because that is
         where they were working, or because they named a path inside it
         outright. Anything else belongs to some other screen. */
      const base = projectRef.current && projectRef.current.path;
      const isFile = name === 'FILE_WRITE' || name === 'FILE_READ';
      const arg = isFile ? resolveInProject(d.arg, d.cwd) : String(d.arg || '').trim();
      const here = !!base && !!d.cwd && isUnder(d.cwd, base);
      if (!here && !(isFile && arg)) return;
      setAgentStatus('working'); bumpIdle();
      if (phase === 'start') { markPulse(arg); return; }
      if (phase !== 'done') return;
      /* A tool that failed did not do the thing. The ledger is the boss's
         record of what their coworkers actually did to this folder, and a
         failed write filed as "wrote index.html" is a claim the file
         changed — it did not, and the tree pulse and follow-along that
         follow would chase a file that was never written. The chat bubble
         reports the failure with its own ⚠ card; this pane stays quiet
         rather than filing a success. The presence pip set above stays as
         it is — they ARE still working, the attempt just didn't land. */
      if (d.failed) return;
      const isWrite = name === 'FILE_WRITE';
      const isVault = name === 'VAULT_NEW' || name === 'VAULT_APPEND';
      const isExport = name && name.indexOf('EXPORT') === 0;
      const isBash = name === 'BASH';
      if (isWrite || isVault || isExport) {
        /* Vault notes and exports do not land in this folder, so they get
           neither the tree pulse nor the tree refresh — both point at a
           tree that will never contain them — and they say "noted" and
           "exported" rather than borrowing the verb a real write into this
           directory uses. `where` sends the click to the cabinet. */
        if (isWrite) { markPulse(arg); setTreeNonce(n => n + 1); }
        addLedger(isWrite ? 'wrote' : isExport ? 'exported' : 'noted',
                  name, arg, isWrite ? 'folder' : 'cabinet');
        const cur = openFileRef.current;
        if (isWrite && cur && cur.path === arg) {
          if (cur.dirty) setConflict(true);   // surface banner — do not clobber
          else reloadOpen(arg);               // clean buffer → silent reload + preview chase
        } else if (isWrite && followRef.current) {
          /* Follow along means EVERY file they write, code included. The old
             gate here was `previewKind(arg) !== 'code'`, which skipped .js,
             .py, .css, .json — i.e. nearly everything a coworker writes in a
             code workspace — while the checkbox promised "Auto-open whatever
             file they are writing". Measured live: a .md write followed, the
             very next .js write did not, and the stage silently kept showing
             the stale file. openPath's own `auto` branch is what protects
             unsaved edits (it returns early on a dirty buffer); the kind
             check never protected anything. */
          openPath(arg, { auto: true });
        }
      } else if (isBash) {
        addLedger('ran', name, arg);
      }
    };
    window.addEventListener('cafresohq:agentTool', onAgentTool);
    return () => window.removeEventListener('cafresohq:agentTool', onAgentTool);
  }, []);

  /* Clear pending presence/idle timers on unmount (no setState-after-unmount). */
  React.useEffect(() => () => {
    try { Object.values(pulseTimers.current).forEach(clearTimeout); clearTimeout(idleTimer.current); } catch (_e) {}
  }, []);

  /* ── file-manager actions (same backbone as the classic Projects view) ── */
  const fsOK = () => (C && C.fsMkdir) ? C : null;
  /* A refusal must be audible. These two prompts took a name, closed, and —
     when the name held a slash — did nothing at all: no folder, no toast, no
     word. The dialog accepting the input is itself a claim ("this is a name
     I can use"), so the silence afterwards reads as success, and the boss
     goes looking for a folder that was never made. The classic view refuses
     the same keystrokes out loud (ProjectsView below, "Folder name can't
     contain slashes.") and the upload door renames bad characters and says
     so — this, the DEFAULT mode, was the only door on the folder that
     declined without speaking. Same words as classic, on purpose: the two
     modes must not answer the same input differently. An empty or unchanged
     name stays a silent no-op — that is the boss cancelling, not the office
     refusing. */
  const newFolder = async () => {
    if (!project || !fsOK()) { toast('error', 'Working with files needs a newer HQ — update and restart.'); return; }
    const name = ((await window.hqPrompt('New folder name:')) || '').trim(); if (!name) return;
    if (/[\/\\]/.test(name)) { toast('error', 'Folder name can\'t contain slashes.'); return; }
    try { await C.fsMkdir(joinPath(project.path, name)); setTreeNonce(n => n + 1); toast('success', `Created "${name}"`); } catch (e) { snag("Couldn't make that folder", e); }
  };
  const renameEntry = async (entry) => {
    if (!fsOK()) return;
    const next = ((await window.hqPrompt('Rename to:', { value: entry.name, okLabel: 'Rename' })) || '').trim(); if (!next || next === entry.name) return;
    if (/[\/\\]/.test(next)) { toast('error', 'Name can\'t contain slashes.'); return; }
    const to = entry.path.slice(0, Math.max(0, entry.path.length - entry.name.length)) + next;
    try { await C.fsRename(entry.path, to); setTreeNonce(n => n + 1); if (openFileRef.current && isUnder(openFileRef.current.path, entry.path)) setOpenFile(o => ({ ...o, path: to + o.path.slice(entry.path.length) })); toast('success', `Renamed to "${next}"`); } catch (e) { snag("Couldn't rename that", e); }
  };
  const deleteEntry = async (entry) => {
    if (!fsOK()) return;
    if (!(await window.hqConfirm(`Delete ${entry.isDir ? 'folder' : 'file'} "${entry.name}"?` + (entry.isDir ? '\n\nThis removes everything inside it.' : '') + '\n\nThis cannot be undone.', { danger: true }))) return;
    try { await C.fsDelete(entry.path); setTreeNonce(n => n + 1); if (openFileRef.current && isUnder(openFileRef.current.path, entry.path)) setOpenFile(null); toast('success', `Deleted "${entry.name}"`); } catch (e) { snag("Couldn't delete that", e); }
  };
  const doUpload = async (fileList, dir) => {
    setFileDrag(false);
    if (!project) return; const files = Array.from(fileList || []).filter(Boolean); if (!files.length) return;
    if (!C || !C.fsUpload) { toast('error', 'Uploading needs a newer HQ — update and restart.'); return; }
    try { const res = await C.fsUpload(dir || project.path, files); setTreeNonce(n => n + 1); const receipt = uploadReceipt(res, { verb: 'Shared', tried: 'share' }); if (receipt) toast(receipt.tone, receipt.text); const f0 = res.uploaded && res.uploaded[0]; if (f0 && f0.path) openPath(f0.path); } catch (e) { snag("Couldn't share those files", e); }
  };
  const uploadTo = (entry, files) => { if (files && files.length) { doUpload(files, entry.path); return; } uploadDirRef.current = entry.path; if (uploadRef.current) uploadRef.current.click(); };
  const triggerUpload = () => { uploadDirRef.current = null; if (uploadRef.current) uploadRef.current.click(); };
  const openChat = () => { if (window.cafresohqSetChatOpen) window.cafresohqSetChatOpen(true); window.dispatchEvent(new CustomEvent('cafresohq:set-active-thread', { detail: 'project:' + project.id })); };

  /* Put a coworker on this project — or take them off. Workspace is the
     DEFAULT mode and had no assignment control at all: the roster of
     checkboxes lived only in Classic, so a boss who never found the mode
     toggle could not staff a project. The pane it was missing from is
     literally titled "Coworkers · working together", and its one control
     (TALK ↗) stays disabled until somebody is assigned — so the empty
     state offered a disabled button and no way to un-disable it.
     Assignment is not a nicety here: it is what creates the project room,
     what makes a message fan out to the team, and what gives this pane
     anyone to report on. */
  const toggleAgent = (agentId) => {
    if (!project) return;
    setProjects && setProjects(prev => prev.map(p => {
      if (p.id !== project.id) return p;
      const cur = Array.isArray(p.agentIds) ? p.agentIds : [];
      return { ...p, agentIds: cur.includes(agentId) ? cur.filter(id => id !== agentId) : [...cur, agentId] };
    }));
  };
  /* "click any line to jump to it" — so every line has to land somewhere.
     A cabinet line asked THIS project for a vault path and got a 404 the
     boss never saw, because the editor's error slot only renders when a
     file is already open. Now each line goes where its work actually went:
     a command to the terminal it ran in, a note or an export to the
     cabinet, a write to the file in this tree. */
  const onLedgerClick = (l) => {
    if (l.kind === 'ran') { setTermOpen(true); setTermMounted(true); LSset('term', true); return; }
    if (l.where === 'cabinet') {
      if (window.cafresohqOpenNote) window.cafresohqOpenNote(l.path);
      else toast('error', 'The filing cabinet is not open in this window.');
      return;
    }
    if (l.path) openPath(l.path);
  };

  const statusLabel = agentStatus === 'working' ? 'coworker working…' : 'coworker standing by';

  /* What this pane can honestly promise depends on WHO is on the project.
     "Your coworkers share this folder & shell" was printed for any crew at
     all — including the one a first-run boss is most likely to have. Llama
     is the free local hire the front desk offers on a clean machine; it
     comes with `tools: ['web']` and `elevated: false`, and file and shell
     tools are handed out on `elevated` alone (hq-runtime "File/shell tools
     for elevated agents"). Putting them on a project grants nothing. So the
     sentence promised a boss with exactly one coworker that their coworker
     shared the folder and shell, when they shared neither and never would —
     and then the empty ledger below it looked like patience rather than a
     setting nobody had turned on. The chip's own tooltip two elements up
     already says "(has file and shell access)" only for the elevated ones;
     this reads the same flag. */
  const crew = ((project && project.agentIds) || [])
    .map(id => agents.find(a => a.id === id)).filter(Boolean);
  const handed = crew.filter(a => a.elevated);
  /* The same flag, one branch earlier. The empty state was left holding the
     original promise — "add a coworker above to give them this folder" —
     directly above the branch that retracts it, and the retraction is one
     click away: put the only hire on the project and the pane answers
     "…but doesn't have file or shell access yet — so nothing they do will
     land in this folder." The office had `agents` in hand the whole time and
     could see that nobody on the roster was elevated. It invited the boss to
     do a thing in order to get something it already knew it could not hand
     over, and the invitation was most confident on exactly the machine where
     it was false: one free local hire, `elevated: false`.

     Two claims in that sentence were wrong, not one. Adding somebody to a
     project does not grant the folder — `elevated` does, from the 🛡 switch
     on their Roster card — and it does not decide what lands in this ledger
     either: the tool handler above files on WHERE the work happened (`cwd`
     under this path, or a path named inside it) and never asks who is
     assigned. So "give them this folder" named the wrong actor twice.

     What assignment genuinely does is open this project's room: TALK ↗ in
     this pane's own header is disabled until `agentIds` is non-empty, and
     ui/chat.jsx lists a project thread on the same condition. The invitation
     stays — it just offers the thing it can actually deliver. */
  const ready = agents.filter(a => a.elevated);
  const nameList = (list) => list.map(a => a.name).join(', ')
    .replace(/, ([^,]*)$/, list.length > 2 ? ', and $1' : ' and $1');
  const ledgerEmpty = () => {
    if (!crew.length) {
      if (!agents.length) {
        return 'Nobody is on this project yet, and nobody is hired yet — '
          + 'the Team room is where you hire your first coworker.';
      }
      if (!ready.length) {
        return "Nobody is on this project yet. Adding a coworker above opens this project's room, but "
          + (agents.length === 1
            ? `${agents[0].name} doesn't have file or shell access yet`
            : 'none of your coworkers have file or shell access yet')
          + ' — so nothing they do will land in this folder. '
          + 'Settings → Agents turns it on, one coworker at a time.';
      }
      return "Nobody is on this project yet — add a coworker above to open this project's room. "
        + `${nameList(ready)} ${ready.length === 1 ? 'has' : 'have'} file & shell access, `
        + 'so their work in this folder shows up here.';
    }
    if (!handed.length) {
      return `${nameList(crew)} ${crew.length === 1 ? 'is' : 'are'} on this project, but `
        + `${crew.length === 1 ? "doesn't" : "don't"} have file or shell access yet — so nothing `
        + 'they do will land in this folder. Settings → Agents turns it on, one coworker at a time.';
    }
    return `${nameList(handed)} share${handed.length === 1 ? 's' : ''} this folder & shell. `
      + 'Their writes, runs, and exports appear here as they work — click any line to jump to it.';
  };

  /* ── pane bodies, reused by the desktop grid AND the mobile pane-switcher.
     Defined as functions so they're only evaluated when a project exists. ── */
  const filesPane = () => (
    <div className="ws-pane ws-files">
      <div className="ws-pane-hd">📁 Files<div className="ws-hd-acts"><button onClick={newFolder} title="New folder">＋</button><button onClick={triggerUpload} title="Upload files">⬆</button></div></div>
      <div className={'ws-tree' + (fileDrag ? ' drag' : '')}
        onDragOver={e => { e.preventDefault(); setFileDrag(true); }}
        onDragLeave={e => { if (!e.currentTarget.contains(e.relatedTarget)) setFileDrag(false); }}
        onDrop={e => { e.preventDefault(); if (e.dataTransfer && e.dataTransfer.files && e.dataTransfer.files.length) doUpload(e.dataTransfer.files, null); else setFileDrag(false); }}>
        <LocalTree path={project.path} refreshNonce={treeNonce} onSelectFile={p => { openPath(p); if (_isMobile) setMobilePane('editor'); }} onRename={renameEntry} onDelete={deleteEntry} onUploadTo={uploadTo} pulsePaths={pulse} />
      </div>
      <input ref={uploadRef} type="file" multiple style={{ display: 'none' }} onChange={e => { doUpload(e.target.files, uploadDirRef.current); e.target.value = ''; uploadDirRef.current = null; }} />
    </div>
  );
  /* pubMsg is a SHAPE, not a string. It used to be the URL, and the render
     decided what had happened by sniffing it: /^https?:/ matched, so the
     slot said "Published — link copied." That test establishes "this is a
     URL" and concludes "this went public", which are different facts.

     publishSite() falls back to an owner-scoped /fs/site preview link
     whenever the II-holding shell is absent — which is EVERY standalone and
     self-hosted office, not an edge case. So the default outcome was the
     word "Published", a localhost URL, and that URL placed on the boss's
     clipboard ready to paste to someone it will never work for. The base64
     segment carries their absolute filesystem path, too.

     sharePage() already refuses this exact fallback, and says why in its
     own comment: a "share" that hands back a localhost link is the §4 kind
     of lie. The preview link is still genuinely useful, so this does not
     remove it — it stops calling it publishing, stops putting it on the
     clipboard, and names the door to the real thing. */
  const [pubMsg, setPubMsg] = useSV(null);
  const canPublish = () => {
    try { return !!CafresoHQClient.getSettings().icpServices?.publish; } catch (_e) { return false; }
  };
  /* Whether public hosting is REACHABLE, as opposed to switched on. The
     setting above is the boss's intent; this is detection. The button uses
     it to name what it is about to do — but the RESULT below is still read
     off r.mode, because chain.publish can also fail after a successful
     handshake, and only the outcome knows which happened. */
  const publicHostingReady = () => {
    try { return !!(CafresoHQChain && CafresoHQChain.isAvailable && CafresoHQChain.isAvailable()); }
    catch (_e) { return false; }
  };
  /* 🚀 Publish's one-live-publish lock, keyed by the path being published.

     This surface had NO in-flight guard of any kind — not even the stale
     state one `## 388`–`## 391` kept finding. `setPubMsg({ kind: 'busy' })`
     below looks like the flag and is never read as one; it only paints a
     line of text. Neither 🚀 Publish nor 🔗 Preview link carries a
     `disabled`, and there is no debounce. So two clicks were two
     `CafresoHQClient.publishSite` calls, unconditionally — this one did not
     even depend on React's commit timing the way the four before it did.
     Measured with the real handler lifted out of this file
     (scripts/harness_projects_publish_clone_race.mjs): 2 publishes for one
     click's worth of intent, 3 for a triple.

     A publish is not a duplicate the boss can shrug off: in `canister` mode
     it is a real upload of the whole site to public hosting plus a second
     `.url` file dropped into the project, and both rounds then race the one
     `pubMsg` slot and the clipboard, so the link the boss pastes can be the
     loser's.

     Keyed by path rather than being a bare boolean (the `## 391` shape)
     because a path is the natural id here, matching `## 388`'s
     approvedIdsRef, `## 389`'s resendingIdsRef and `## 390`'s
     startingTaskIdsRef — and because the claim should scope to the FILE
     being published, not to the editor forever. Released in the `finally`
     below on every ending, including a failure: a publish that fails is
     exactly the case where the boss will click again, and must be able to. */
  const publishingPathsRef = useRV(new Set());
  const publishOpen = async () => {
    /* Claimed SYNCHRONOUSLY, before anything else runs — the one statement
       above it derives the key and reads no state that the publish writes. */
    const claim = (openFile && openFile.path) || '';
    if (publishingPathsRef.current.has(claim)) return;
    publishingPathsRef.current.add(claim);
    try { await _publishOpen(); } finally { publishingPathsRef.current.delete(claim); }
  };

  const _publishOpen = async () => {
    if (!openFile) return;
    setPubMsg({ kind: 'busy', text: publicHostingReady() ? 'Publishing…' : 'Building preview…' });
    try {
      const r = await CafresoHQClient.publishSite(openFile.path);
      if (r.mode === 'canister') {
        try {
          await navigator.clipboard.writeText(r.url);
          setPubMsg({ kind: 'public', url: r.url, text: 'Published — link copied.' });
        } catch (_e) {
          setPubMsg({ kind: 'public', url: r.url, text: 'Published — copy the link below, your browser blocked the automatic copy.' });
        }
        return;
      }
      /* Deliberately NOT copied. The clipboard is what turns "I looked at a
         local link" into "I sent someone a dead link". */
      setPubMsg({
        kind: 'preview', url: r.url,
        text: 'Not public — this preview opens on this machine only. '
            + 'Putting it on the web needs the Cafreso app that holds your '
            + 'identity; open this office at hq.cafreso.com to publish for real.',
      });
    } catch (e) {
      setPubMsg({ kind: 'err', text: 'Publish failed — ' + officeCause((e && e.message) || String(e)) });
    }
  };

  const editorPane = () => (
    <div className="ws-editorwrap">
      {/* Hoisted out of the `openFile ?` branch. Every way this pane can fail
          to OPEN a file leaves no file open, so the one slot that reported
          those failures was mounted exactly when there were none to report:
          a click that 404'd showed the "Open a file from the tree"
          placeholder and nothing else. Same silent-failure shape the
          Follow-along note above describes, one layer up. */}
      {err && <div className="ws-err">{officeCause(err)}</div>}
      {openFile ? (
        <>
          <div className="ws-tabs">
            <span className="ws-tab on">{ideFileIcon ? ideFileIcon(openFile.path) : '📄'} <span className="nm">{baseName(openFile.path)}</span>{openFile.dirty ? <span className="dirty">•</span> : ''}</span>
            {!openFile.binary && <div className="ws-seg ws-cpseg"><button className={!previewMode ? 'on' : ''} onClick={() => setPreviewMode(false)}>Code</button><button className={previewMode ? 'on' : ''} onClick={() => setPreviewMode(true)}>Preview</button></div>}
            {!openFile.binary && openFile.dirty && <button className="ws-save" onClick={() => save(false)} disabled={busy}>Save</button>}
            {/* A button does the thing it is named after — the same rule the
                empty-state CTA below was rewritten for. Without the shell
                there is nothing to publish TO, so the button says what it
                will actually produce instead of promising the other thing. */}
            {!openFile.binary && /\.html?$/i.test(openFile.path || '') && canPublish() &&
              (publicHostingReady()
                ? <button className="ws-save" title="Publish this site to the web + drop a clickable .url link into the project" onClick={publishOpen}>🚀 Publish</button>
                : <button className="ws-save" title="Build a preview link you can open on this machine — publishing to the web needs the Cafreso app that holds your identity" onClick={publishOpen}>🔗 Preview link</button>)}
          </div>
          {conflict && (
            <div className="ws-conflict">⚠ Your coworker changed this file while you had edits.
              <button onClick={() => { setConflict(false); openPath(openFile.path); }}>Reload</button>
              <button onClick={() => save(true)}>Keep mine</button>
            </div>
          )}
          {pubMsg && (
            <div className={'ws-conflict ws-pubmsg ' + pubMsg.kind}
                 style={{ background: 'var(--paper-2,#f0e9d8)' }}>
              <span className="ws-pubtext">{pubMsg.text}</span>
              {pubMsg.url && <> <a href={pubMsg.url} target="_blank" rel="noopener noreferrer">{pubMsg.url}</a></>}
              <button onClick={() => setPubMsg(null)}>✕</button>
            </div>
          )}
          <div className="ws-stage">
            {previewMode ? <FilePreview file={openFile} nonce={previewNonce} /> : <IDEEditor value={openFile.content} onChange={onEdit} path={openFile.path} />}
          </div>
        </>
      ) : (
        <div className="ws-stage-empty">{_isMobile ? 'Tap a file in the Files tab — or watch your coworkers build one.' : 'Open a file from the tree — or watch your coworkers build one.'}<br /><span className="dim">Code · Preview · live as it's written</span></div>
      )}
    </div>
  );
  const agentPane = () => (
    <div className="ws-pane ws-agent">
      <div className="ws-pane-hd">Coworkers · working together<div className="ws-hd-acts"><button className="ws-talk" disabled={(project.agentIds || []).length === 0} onClick={openChat} title="Open this project's room, where the team works together">TALK ↗</button></div></div>
      <div className="ws-crew">
        {agents.length === 0
          ? <div className="ws-crew-empty">No coworkers hired yet — visit Team to hire one.</div>
          : agents.map(a => {
              const on = (project.agentIds || []).includes(a.id);
              return (
                <button
                  key={a.id}
                  className={'ws-crew-chip' + (on ? ' on' : '')}
                  onClick={() => toggleAgent(a.id)}
                  title={on
                    ? `${a.name} is on this project — click to take them off`
                    : `Put ${a.name} on this project${a.elevated ? ' (has file and shell access)' : ''}`}
                >
                  <span className="tick">{on ? '✓' : '+'}</span>{a.name}
                </button>
              );
            })}
      </div>
      <div className="ws-ledger">
        {ledger.length === 0 && <div className="ws-led-empty">{ledgerEmpty()}</div>}
        {ledger.map(l => (
          <div key={l.id} className={'ws-led k-' + l.kind} onClick={() => onLedgerClick(l)} title={l.path}>
            <span className="v">{l.kind}</span><span className="lb">{l.label}</span>
          </div>
        ))}
      </div>
    </div>
  );

  return (
    <div className="ws-root">
      <div className="ws-topbar">
        <div className="ws-seg ws-modeseg">
          <button className={mode === 'workspace' ? 'on' : ''} onClick={() => flipMode('workspace')} title="Unified Workspace — files, editor, terminal and your coworkers on one screen">Workspace</button>
          <button className={mode === 'classic' ? 'on' : ''} onClick={() => flipMode('classic')} title="The original Projects view">Classic</button>
        </div>
        {mode === 'workspace' && project && (
          <>
            <select className="ws-projsel" value={project.id} onChange={e => switchProject(e.target.value)}>
              {projects.map(p => <option key={p.id} value={p.id}>{p.name}</option>)}
            </select>
            {/* The "own Add-Project modal" comment above (`showAdd`) only ever
                closed the gap for an EMPTY project list — the button that opens
                it was the empty state's "Create your first project" CTA, which
                unmounts the instant `project` exists. From then on this mode
                had no button, no menu, and no shortcut that opened Add Project:
                the one still standing was Classic's own "+ ADD", undiscoverable
                from here — the exact "Classic means nothing to a four-minute-
                old boss" problem that CTA was rewritten to avoid. Measured
                live: add a first project, and Workspace — the DEFAULT mode —
                has no way to add a second one without switching modes. */}
            <button className="ws-addproj" onClick={() => setShowAdd(true)} title="Add another project">+ Add</button>
            <span className="ws-env" title={project.path}><span className="ico">⬡</span> {project.source === 'github' ? 'repo' : 'local'} · {shortPath(project.path) || project.path}</span>
            <div style={{ marginLeft: 'auto', display: 'flex', alignItems: 'center', gap: 12 }}>
              <label className="ws-follow" title="Auto-open whatever file they are writing"><input type="checkbox" checked={followAgent} onChange={e => { setFollowAgent(e.target.checked); LSset('follow', e.target.checked); }} /> Follow along</label>
              <span className={'ws-pip ' + agentStatus}><span className="dot" />{statusLabel}</span>
            </div>
          </>
        )}
      </div>

      {mode === 'classic' ? (
        <div className="ws-classic"><ProjectsView projects={projects} setProjects={setProjects} agents={agents} onSwitchView={onSwitchView} /></div>
      ) : !project ? (
        /* This is where the onboarding checklist's "New Project →" lands,
           and it used to read "No project yet — switch to [Classic] to
           create one." Measured on a fresh office: step 5 of 6 was the only
           step left, its own button brought the boss here, and the screen
           answered with the name of a mode. "Classic" means nothing to
           someone who has been in the building for four minutes, and the
           sentence describes the app's internal shape instead of offering
           the thing they came for.

           First rewrite renamed the CTA but kept the mode flip — so the
           button said "Create your first project" and delivered a SECOND
           empty state ("Click + ADD") in a view the boss never asked for.
           A button does the thing it is named after: this one opens the
           Add-Project dialog right here, and the committed project lands
           selected in this same Workspace view. */
        <div className="ws-noproj">
          <div className="ws-noproj-copy">
            No projects yet. A project is a folder your coworkers can build
            in — docs, pages, code — and you can watch them work in it.
          </div>
          <div style={{ display: 'flex', gap: 12, justifyContent: 'center', marginTop: 12 }}>
            <button className="px-btn primary" onClick={() => setShowAdd(true)}>
              Create your first project
            </button>
            <button className="px-btn" onClick={cloneDemo} disabled={cloningDemo}>
              {cloningDemo ? 'Cloning...' : 'Explore CafresoHQ Demo'}
            </button>
          </div>
        </div>
      ) : _isMobile ? (
        <>
          <div className="ws-mbody">
            <div className="ws-mpane" style={{ display: mobilePane === 'files' ? 'flex' : 'none', flex: 1, minHeight: 0, flexDirection: 'column', overflow: 'hidden' }}>{filesPane()}</div>
            <div className="ws-mpane" style={{ display: mobilePane === 'editor' ? 'flex' : 'none', flex: 1, minHeight: 0, flexDirection: 'column', overflow: 'hidden' }}>{editorPane()}</div>
            {/* Terminal stays mounted (visibility/height toggle) so xterm can size when shown.
                key={project.id} forces a remount when the project SELECTOR switches projects
                (this pane doesn't unmount on its own) — ProjectTerminal's session list/active-tab
                state is loaded once at mount via useStoredV and never re-reads localStorage for a
                changed project id, so without this key, switching projects here would keep
                showing (and then persisting) the PREVIOUS project's terminal tabs/session ids
                under the NEW project's storage key, corrupting it and letting a stale session_id
                reconnect to the wrong project's already-running PTY. */}
            <div className="ws-mpane ws-mterm" style={{ display: 'flex', flexDirection: 'column', overflow: 'hidden', minHeight: 0, visibility: mobilePane === 'terminal' ? 'visible' : 'hidden', height: mobilePane === 'terminal' ? undefined : 0, flex: mobilePane === 'terminal' ? 1 : undefined, pointerEvents: mobilePane === 'terminal' ? 'auto' : 'none' }}>
              <ProjectTerminal key={project.id || project.path} project={project} visible={mobilePane === 'terminal'} />
            </div>
            <div className="ws-mpane" style={{ display: mobilePane === 'agents' ? 'flex' : 'none', flex: 1, minHeight: 0, flexDirection: 'column', overflow: 'hidden' }}>{agentPane()}</div>
          </div>
          <div className="ws-mtabs">
            {[['files', '📁', 'Files'], ['editor', '📄', 'Editor'], ['terminal', '⌁', 'Terminal'], ['agents', '🤖', 'Agents']].map(([k, ic, lbl]) => (
              <button key={k} className={mobilePane === k ? 'on' : ''} onClick={() => setMobilePane(k)}>
                <span className="mi">{ic}{k === 'agents' && agentStatus === 'working' && <span className="mbadge" />}</span><span className="ml">{lbl}</span>
              </button>
            ))}
          </div>
        </>
      ) : (
        <div className="ws-body">
          {filesPane()}
          {/* Center deck: Editor and Terminal are PEER TABS you hop between,
              not a stacked bottom drawer — opening the terminal no longer
              shrinks the editor, and both stay mounted (display toggle) so
              the PTY and editor state survive the hop. */}
          <div className="ws-center">
            <div className="ws-ctabs" role="tablist">
              <button className={'ws-ctab' + (!termOpen ? ' on' : '')} role="tab" aria-selected={!termOpen}
                onClick={() => { setTermOpen(false); LSset('term', false); }}>
                📄 Editor{openFile && openFile.dirty ? <span className="dirty">•</span> : null}
              </button>
              <button className={'ws-ctab' + (termOpen ? ' on' : '')} role="tab" aria-selected={!!termOpen}
                onClick={() => { setTermOpen(true); setTermMounted(true); LSset('term', true); }}>
                ⌁ Terminal
              </button>
            </div>
            <div className="ws-cstage" style={{ display: termOpen ? 'none' : 'flex' }}>{editorPane()}</div>
            <div className="ws-cstage" style={{ display: termOpen ? 'flex' : 'none' }}>
              {/* key={project.id} forces a remount on project switch — see the matching
                  comment on the mobile ws-mterm pane above for why this is load-bearing. */}
              {(termOpen || termMounted) && <ProjectTerminal key={project.id || project.path} project={project} visible={!!termOpen} />}
            </div>
          </div>
          {agentPane()}
        </div>
      )}
      {/* Portaled to <body> (see AddProjectModal) so the floating window's
          stacking context can't bury it — the same trap the Classic view
          hit with the Job Postings book. */}
      {showAdd ? (
        <AddProjectModal
          prefillName=""
          onClose={() => setShowAdd(false)}
          onCommit={commitProject}
        />
      ) : null}
    </div>
  );
}

function ProjectsView({ projects, setProjects, agents = [], onSwitchView }) {
  const [selected, setSelected] = useSV(null);
  const [openFile, setOpenFile] = useSV(null);
  const [conflict, setConflict] = useSV(false);
  const [previewMode, setPreviewMode] = useSV(false);
  const [busy, setBusy] = useSV(false);
  const [err, setErr] = useSV(null);
  const [rightTab, setRightTab] = useSV('files');
  const [openedTerminals, setOpenedTerminals] = React.useState([]);
  /* #414 — Classic is the OTHER pane on this screen and it keeps the same ONE
     buffer WorkspaceView does, but it had none of the machinery `#409` gave
     that one: no ref (its doors read the RENDER value), no sequence number,
     and — on the reading door — no discard check of any kind. These three
     lines are the same shapes, in the same order, as lines 182-215 above.
       * `openFileRef` is the buffer as it stands NOW, which is the only thing
         the far side of a round trip may act on.
       * `openSeqRef` is claimed by every door that SEEDS this buffer, so a
         read still in flight cannot land on top of a newer one — a sequence
         number is not a guard unless every seeder claims it, which is why
         `clearOpenFile` below exists rather than six bare `setOpenFile(null)`.
       * `saveFileRef` is the forward reference `saveRef` solves for
         WorkspaceView: `readFile` files typing that landed during its read,
         and `saveFile` is declared below it. */
  const openFileRef = React.useRef(null); React.useEffect(() => { openFileRef.current = openFile; }, [openFile]);
  const openSeqRef = React.useRef(0);
  const saveFileRef = React.useRef(null);
  useHeldEdit(selected ? 'c:' + selected : '', openFile, setOpenFile);
  useSaveKey(() => { const f = openFileRef.current; if (f && f.dirty && saveFileRef.current) saveFileRef.current(false); });
  const baseName = (p) => String(p || '').split(/[\/\\]/).pop();
  /* Clearing the deck SEEDS the buffer, exactly as WorkspaceView's
     switchProject and commitProject do (#409) — so it claims a number too.
     Measured pre-fix: a read started under the OLD project landed after the
     row click and hung that project's file, absolute path and all, inside the
     project the boss had moved to (`bufferAfterSwitch: "/old/slow.js"`). */
  const clearOpenFile = () => { openSeqRef.current++; setOpenFile(null); };
  /* File-drop / upload into the selected project's working dir. treeNonce
     forces LocalTree to re-list after an upload; fileDragHover drives the
     drop-zone highlight. */
  const [treeNonce, setTreeNonce] = useSV(0);
  const [fileDragHover, setFileDragHover] = useSV(false);
  const [uploadTargetDir, setUploadTargetDir] = useSV(null);  // subfolder target for 📤 picker
  const uploadInputRef = React.useRef(null);

  React.useEffect(() => {
    if (rightTab === 'terminal' && selected) {
      setOpenedTerminals(prev =>
        prev.includes(selected) ? prev : [...prev, selected]
      );
    }
  }, [rightTab, selected]);

  /* Toggle assignment of an agent to the current project. The dynamic
     project tab in ChatPanel keys off `agentIds`, so flipping this is
     all that's needed to make the per-project room appear / disappear. */
  const toggleAgent = (agentId) => {
    if (!selected) return;
    setProjects(prev => prev.map(p => {
      if (p.id !== selected) return p;
      const cur = Array.isArray(p.agentIds) ? p.agentIds : [];
      const next = cur.includes(agentId) ? cur.filter(id => id !== agentId) : [...cur, agentId];
      return { ...p, agentIds: next };
    }));
  };
  /* Drag-drop state for the project list — visual hint when a folder is being
     dragged over the panel. The actual OS-path can't be inferred from the
     drop event (browser security), so we only use the drop as a trigger to
     open the "new project" prompt with the folder name pre-filled. */
  const [dragHover, setDragHover] = useSV(false);

  const project = projects.find(p => p.id === selected);

  const [showAdd, setShowAdd] = useSV(false);
  const [addPrefill, setAddPrefill] = useSV('');

  
  const [cloningDemo, setCloningDemo] = useSV(false);
  const cloneDemo = async () => {
    setCloningDemo(true);
    try {
      const r = await CafresoHQClient.cloneRepo({
        url: 'https://github.com/CafresoDAO/CafresoHQ.git',
        name: 'CafresoHQ-Demo',
        depth: 1,
      });
      commitProject({ name: 'CafresoHQ App', path: r.path, source: 'github:https://github.com/CafresoDAO/CafresoHQ.git' });
    } catch (e) {
      if (window.cafresohqToast) window.cafresohqToast.error("Couldn't copy the demo project — check this machine can reach github.com, then try again.");
    }
    setCloningDemo(false);
  };

  const _isMobile = typeof window !== 'undefined' && window.matchMedia('(max-width: 768px)').matches;
  const [mobileStep, setMobileStep] = useSV(_isMobile ? 'list' : null);
  const [mobileDetailTab, setMobileDetailTab] = useSV('files');

  /* Inline rename state — keyed by project id so multiple cards don't
     collide. Stays null when no project is being renamed. */
  const [renamingId, setRenamingId] = useSV(null);
  const [renameDraft, setRenameDraft] = useSV('');

  const beginRename = (p) => {
    setRenamingId(p.id);
    setRenameDraft(p.name || '');
  };
  const commitRename = () => {
    const draft = String(renameDraft || '').trim();
    if (!renamingId) return;
    if (!draft) { setRenamingId(null); return; }
    setProjects(prev => prev.map(p => p.id === renamingId ? { ...p, name: draft } : p));
    if (window.cafresohqToast) window.cafresohqToast.success(`Project renamed to "${draft}"`);
    setRenamingId(null);
  };
  const cancelRename = () => { setRenamingId(null); setRenameDraft(''); };

  /* Delete a project. Confirms because this also wipes the per-project
     chat thread (those messages are scoped via thread:'project:<id>')
     and orphans any tasks that referenced it. We don't cascade-delete
     tasks — those stay in the boss's task list and can be reassigned. */
  const deleteProject = async (p) => {
    if (!p) return;
    const assignees = (p.agentIds || []).length;
    const msg = `Delete project "${p.name}"?` +
      (assignees > 0 ? `\n\n${assignees} agent${assignees === 1 ? '' : 's'} ${assignees === 1 ? 'is' : 'are'} currently assigned. Their assignments will be cleared.` : '') +
      `\n\nThis cannot be undone.`;
    if (!(await window.hqConfirm(msg, { danger: true }))) return;
    setProjects(prev => (prev || []).filter(x => x.id !== p.id));
    // Drop its keep-alive terminal mount too, or the PTY stays connected to a
    // project that no longer exists (and the list grows forever).
    setOpenedTerminals(prev => prev.filter(id => id !== p.id));
    /* Unmounting <ProjectTerminal> above only drops the React component —
       it doesn't touch the PTY sessions ProjectTerminal was keeping alive
       server-side. closeSession (terminal.jsx) already does this exact
       cleanup per-tab on an explicit close click; do the same for every
       session this project had open, all at once, since the project (and
       every tab in it) is going away for good. Best-effort: a session
       that was never PTY-backed just gets a harmless 200 back. */
    try {
      const sessKey = `cafresohq_terminal:sessions:${p.id}`;
      const raw = localStorage.getItem(sessKey);
      const sessions = raw ? JSON.parse(raw) : [];
      (Array.isArray(sessions) ? sessions : []).forEach(s => {
        if (s && s.sessionId) {
          fetch(`${window._API_BASE || ''}/terminal/kill?session_id=${encodeURIComponent(s.sessionId)}`).catch(() => {});
          ['mode', 'msgs', 'model', 'auth'].forEach(suffix => {
            localStorage.removeItem(`cafresohq_terminal:${suffix}:${p.id}:${s.sessionId}`);
          });
        }
      });
      localStorage.removeItem(sessKey);
      localStorage.removeItem(`cafresohq_terminal:active:${p.id}`);
    } catch (_e) { /* localStorage/JSON failures here must never block the delete */ }
    if (selected === p.id) { setSelected(null); clearOpenFile(); }
    if (window.cafresohqToast) window.cafresohqToast.info(`Deleted project "${p.name}"`);
  };

  /* Add a new project — opens the AddProjectModal. */
  const addProject = (suggestedName) => {
    setAddPrefill(suggestedName || '');
    setShowAdd(true);
  };

  /* Final commit step shared by Local-folder and GitHub-clone tabs.
     GitHub-clone's path always exists (cloneRepo creates it server-side),
     but "Local folder" — the path the onboarding flow's "Create your
     first project" actually funnels a brand-new boss into — accepted any
     typed path with no such guarantee. A first-time boss following that
     copy has no existing empty-projects folder lying around, so the
     FILES pane's very first render read "Not a directory: /tmp/…" with
     no path forward other than discovering the unrelated "+ Folder"
     button already does `mkdir(parents=True)` as a side effect. Best-
     effort create it here too — same call "+ Folder" already makes, so
     an existing path (the "point at my existing repo" case this tab's
     own copy also describes) just gets `existed: true` back and nothing
     changes for it.

     Ask the reading door BEFORE making anything — see the matching comment
     on WorkspaceView's commitProject for why the two doors disagree and
     what the old order left behind on the boss's disk. */
  const commitProject = async ({ name, path, source }) => {
    if (await _addRefusedOutsideSandbox(path, toast)) return;
    const madeAt = await _addProjectMkdir(CafresoHQClient, path, source);
    const id = 'p_' + Math.random().toString(36).slice(2, 8);
    setProjects && setProjects(prev => [...(prev || []), { id, name, path, source }]);
    // Same setSelected+setOpenFile pairing every other selection change in
    // this component uses (deleteProject, mobile-back, both list rows) —
    // this was the one path that skipped it, so the new project's pane
    // kept showing whatever file was open in the PREVIOUSLY selected one.
    setSelected(id);
    clearOpenFile();
    setShowAdd(false);
    if (window.cafresohqToast) window.cafresohqToast.success(_addedProjectSay(name, madeAt));
  };

  const onDropFolder = (e) => {
    e.preventDefault();
    setDragHover(false);
    if (!setProjects) return;
    /* Extract a suggested folder name from the first dropped item. */
    const items = e.dataTransfer && e.dataTransfer.items;
    let suggestedName = '';
    if (items && items.length) {
      try {
        const entry = items[0].webkitGetAsEntry && items[0].webkitGetAsEntry();
        if (entry && entry.isDirectory && entry.name) suggestedName = entry.name;
      } catch (_) {}
    }
    if (!suggestedName && e.dataTransfer && e.dataTransfer.files && e.dataTransfer.files[0]) {
      suggestedName = e.dataTransfer.files[0].name;
    }
    addProject(suggestedName);
  };

  /* #414 — Classic's reading door, and the one `#409` named as the bigger
     repair it stopped short of. It used to be five straight lines: observe
     nothing, `await fsReadText`, and write the buffer back UNCONDITIONALLY.
     WorkspaceView's `openPath`, at the top of this same file, carries that
     contract in its own comment and now carries the guard too; this pane had
     neither.

     Measured pre-fix through scripts/harness_await_tail_two.mjs (the real
     body, lifted — nothing re-implemented):
       * two tree clicks in a slow project ended on whichever read LANDED
         last: `bufferAfterBothLanded: "/p/slow.js"` for a boss whose last
         click was /p/fast.js;
       * a keystroke during the read was destroyed with nothing said —
         `typedTextStillInBuffer: false, typedTextOnDisk: false, said: []`;
       * a dirty buffer was replaced with no question asked at ALL
         (`askedBeforeDroppingTheEdits: false`) — not an expired observation,
         a missing one, which is why this door needed the near side too;
       * a superseded read that FAILED painted its refusal over the file that
         DID open: `errShown: "Not a file: /p/gone.js"` with /p/fast.js on
         screen, which reads as that file being broken;
       * `setPreviewMode` was decided BEFORE the read and never revisited, so
         an image clicked while a text read was in flight left the text file
         rendered in the read-only PREVIEW pane (`previewModeAfter: true`) —
         the editor gone, the ● dot gone, and no way back but another click.

     The tree is never frozen while this runs — `busy` reaches exactly two
     things in this pane, the two Save buttons — and the IDEEditor textarea
     keeps taking keystrokes throughout, which is the same fact `saveFile`
     below states about its own three round trips. Both fix shapes are this
     file's own: claim `openSeqRef` before the first suspend and re-check
     after each one, and re-derive the LIVE buffer on the far side, FILING
     typing that landed during the read rather than dropping it. */
  const readFile = async (path) => {
    const cur = openFileRef.current;
    // Never silently drop unsaved edits when switching files — the contract
    // WorkspaceView's openPath states and this pane never had.
    const mustAsk = !!(cur && cur.dirty && cur.path !== path);
    // Claimed BEFORE the first suspend; the discard confirm is one too. A
    // CANCELLED confirm keeps its number on purpose (#409): "stay where I am"
    // is an answer, and a read still in flight from a click the boss thought
    // better of does not get to land on top of it.
    const seq = ++openSeqRef.current;
    let discarded = null;
    if (mustAsk) {
      if (!(await window.hqConfirm('Discard unsaved changes to ' + baseName(cur.path) + '?', { okLabel: 'Discard', danger: true }))) return;
      // The boss said DISCARD, about this file, just now. The far side owes
      // that answer the same respect it owes typing nobody asked about.
      discarded = cur.path;
    }
    if (openSeqRef.current !== seq) return;   // superseded while the dialog was up
    setBusy(true); setErr(null); setConflict(false);
    const kind = previewKind(path);
    const isBinary = kind === 'image' || kind === 'pdf';
    if (isBinary) {
      // Not text — don't FILE_READ; the preview pane streams it from /fs/file.
      setPreviewMode(true);
      setOpenFile({ path, content: '', dirty: false, binary: true });
      setBusy(false);
      return;
    }
    try {
      // fsReadText (not FILE_READ, which truncates at 8000 chars) also hands
      // back the mtime/hash saveFile needs for its own conflict check —
      // same contract WorkspaceView's openPath uses.
      const r = await CafresoHQClient.fsReadText(path);
      if (openSeqRef.current !== seq) { setBusy(false); return; }
      const live = openFileRef.current;
      if (live && live.dirty && live.path !== path && live.path !== discarded) {
        // Typing that landed while this read was in flight. The boss still
        // gets the file they asked for — their words are FILED first and
        // named, rather than overwritten in silence.
        if (saveFileRef.current) await saveFileRef.current(false);
        if (openSeqRef.current !== seq) { setBusy(false); return; }
        const still = openFileRef.current;
        if (still && still.dirty && still.path !== path) {
          // The flush did not land — a coworker's edit raised the conflict
          // banner, or the write failed and saveFile already said why.
          // Keeping the typing is worth more than the swap.
          toast('warn', `Still on ${baseName(still.path)} — your changes there aren't filed yet, so ${baseName(path)} stayed shut.`);
          setBusy(false); return;
        }
        toast('info', `Filed your changes to ${baseName(live.path)} before opening ${baseName(path)}.`);
      }
      // Decided HERE, not before the read: a binary click that superseded a
      // text read used to leave the text file in the preview pane.
      if (r.binary) { setOpenFile({ path, content: '', dirty: false, binary: true, unreadable: true }); setPreviewMode(true); setBusy(false); return; }
      setPreviewMode(false);
      setOpenFile({ path, content: r.content, mtime: r.mtime, hash: r.hash, dirty: false });
    } catch (e) {
      // A refusal belongs to the open it came from (#409).
      if (openSeqRef.current !== seq) { setBusy(false); return; }
      setErr(e.message || String(e));
    }
    setBusy(false);
  };

  /* Conflict-safe save, mirroring WorkspaceView's save(): re-stat before
     writing so a coworker's concurrent edit is never silently clobbered —
     this view used to skip that check entirely. */
  const saveFile = async (force) => {
    if (!openFile || openFile.binary) return;
    setBusy(true); setErr(null);
    try {
      if (!force && openFile.hash) {
        try {
          const st = await CafresoHQClient.fsStat(openFile.path);
          if (st && st.hash && st.hash !== openFile.hash) { setConflict(true); setBusy(false); return; }
        } catch (_e) {}
      }
      await CafresoHQClient.toolExec('FILE_WRITE', openFile.path, { body: openFile.content, edited: true });
      let nh = openFile.hash, nm = openFile.mtime;
      try { const st2 = await CafresoHQClient.fsStat(openFile.path); if (st2 && st2.ok) { nh = st2.hash; nm = st2.mtime; } } catch (_e) {}
      /* Same typed-during-save guard as WorkspaceView's save(): only the
         content that was actually written (openFile.content, captured at
         click time) may be stamped clean — keystrokes that landed during
         the round trips keep their dirty dot. */
      setOpenFile(o => (o && o.path === openFile.path) ? { ...o, hash: nh, mtime: nm, dirty: o.content !== openFile.content } : o);
      setConflict(false);
    } catch (e) { setErr(e.message || String(e)); }
    setBusy(false);
  };
  saveFileRef.current = saveFile;   // #414 — readFile above files typing that landed during its read
  /* #402 — `setConflict(false)` used to sit OUTSIDE this try, next to a bare
     `catch (_e) {}`. The banner it clears reads "⚠ Your coworker changed this
     file while you had edits." and this is its Reload button, so dismissing
     it is the boss's only evidence the reload happened. Measured on the real
     body: with the office unreachable the banner cleared, the buffer still
     held "MY OLD BUFFER", and nothing was shown — outcome identical to the
     healthy run in the one signal the boss can see. Clear the warning only
     when the read that resolves it actually landed, and put the reason on
     `err`, which both Classic panes already render through officeCause a few
     lines from the banner itself. */
  const reloadOpenClassic = async (path) => {
    setErr(null);
    try {
      const r = await CafresoHQClient.fsReadText(path);
      setOpenFile(o => (o && o.path === path) ? { ...o, content: r.content, mtime: r.mtime, hash: r.hash, dirty: false, binary: !!r.binary, unreadable: !!r.binary } : o);
      setConflict(false);
    } catch (e) {
      setErr((e && e.message) || String(e));
    }
  };

  /* Join a dir + name using whichever separator the dir already uses (so
     Windows paths stay Windows paths). */
  const joinPath = (dir, name) => {
    const d = String(dir || '');
    const sep = (d.includes('\\') && !d.includes('/')) ? '\\' : '/';
    return d.replace(/[\/\\]+$/, '') + sep + name;
  };
  /* Is `p` the path `base` itself, or a descendant of it? Separator-bounded so
     /proj/foobar is NOT treated as living under /proj/foo. */
  const isUnder = (p, base) => p === base || p.startsWith(base + '/') || p.startsWith(base + '\\');
  const toast = (kind, msg) => { if (window.cafresohqToast && window.cafresohqToast[kind]) window.cafresohqToast[kind](msg); };
  /* §7: "every failure is one honest sentence". These toasts used to
     concatenate a raw `e.message` — "Save failed: NetworkError when
     attempting to fetch resource." — on Projects, which is onboarding step 5
     and has a button on the Getting Started checklist, so it is core path and
     gets no part of the desktop-mode/settings exemption in §6. Same helper
     and same reasoning as views/vault.jsx; snagCAUSE because these messages
     bring their own subject and verb. */
  const snag = (what, e) => toast('error', `${what} — ${officeCause((e && e.message) || String(e))}`);

  /* Upload (drop or picker) files into a working dir so assigned agents can
     read them and the preview pane can render them. targetDir defaults to the
     project root; a folder row's 📤 / drop passes a subfolder. After a
     successful upload we refresh the tree and auto-open the first file. */
  const uploadFiles = async (fileList, targetDir) => {
    setFileDragHover(false);  // a folder-row drop stops propagation to the panel zone
    if (!project || !project.path) {
      toast('info', 'Select a project first to share files with it.');
      return;
    }
    const files = Array.from(fileList || []).filter(Boolean);
    if (!files.length) return;
    if (!CafresoHQClient || !CafresoHQClient.fsUpload) {
      setErr('Uploading needs a newer HQ (one that serves /fs/upload) — update and restart.');
      toast('error', 'Uploading is unavailable — this HQ needs updating.');
      return;
    }
    const dir = targetDir || project.path;
    setBusy(true); setErr(null);
    try {
      const res = await CafresoHQClient.fsUpload(dir, files);
      setTreeNonce(n => n + 1);
      const where = dir === project.path ? project.name : ('…/' + dir.split(/[\/\\]/).pop());
      const receipt = uploadReceipt(res, { verb: 'Shared', tried: 'share', where: 'with ' + where });
      if (receipt) toast(receipt.tone, receipt.text);
      const first = res && res.uploaded && res.uploaded[0];
      if (first && first.path) readFile(first.path);
    } catch (e) {
      setErr(e.message || String(e));
      snag("Couldn't share those files", e);
    }
    setBusy(false);
  };

  /* ── File-manager actions over the working tree (new folder / rename /
     delete / upload-into-subfolder). Each refreshes the tree on success. ── */
  const fsClient = () => (CafresoHQClient && CafresoHQClient.fsMkdir) ? CafresoHQClient : null;

  const newFolder = async () => {
    if (!project || !project.path) return;
    if (!fsClient()) { toast('error', 'Working with files needs a newer HQ — update and restart.'); return; }
    const name = ((await window.hqPrompt('New folder name:')) || '').trim();
    if (!name) return;
    if (/[\/\\]/.test(name)) { toast('error', 'Folder name can\'t contain slashes.'); return; }
    setBusy(true); setErr(null);
    try {
      await fsClient().fsMkdir(joinPath(project.path, name));
      setTreeNonce(n => n + 1);
      toast('success', `Created folder "${name}"`);
    } catch (e) { setErr(e.message || String(e)); snag("Couldn't make that folder", e); }
    setBusy(false);
  };

  const renameEntry = async (entry) => {
    if (!fsClient()) { toast('error', 'Working with files needs a newer HQ — update and restart.'); return; }
    const cur = entry.name;
    const next = ((await window.hqPrompt('Rename to:', { value: cur, okLabel: 'Rename' })) || '').trim();
    if (!next || next === cur) return;
    if (/[\/\\]/.test(next)) { toast('error', 'Name can\'t contain slashes.'); return; }
    const parent = entry.path.slice(0, Math.max(0, entry.path.length - cur.length));
    const to = parent + next;
    setBusy(true); setErr(null);
    try {
      await fsClient().fsRename(entry.path, to);
      setTreeNonce(n => n + 1);
      /* Keep the editor's path live — including when a *folder* with the open
         file inside it was renamed (else the next Save writes a ghost copy at
         the old path). Rebase the open file's path prefix onto the new name.

         Classic has no `openFileRef`: `openFile` here is the RENDER value,
         read before a prompt and a rename — two suspends — and it used to be
         SPREAD BACK WHOLE. Measured pre-fix (#409, harness scenario
         `classic-rename-restores-the-file-you-left`): with a click on another
         file still loading, the deck ended up showing `/p/renamed.md` holding
         `"A BODY"` — the content of the file the boss had LEFT, at the new
         path, with the file they actually opened gone. Decide and rebase
         inside the updater, where `o` is the buffer as it stands. */
      setOpenFile(o => (o && o.path && isUnder(o.path, entry.path))
        ? { ...o, path: to + o.path.slice(entry.path.length) }
        : o);
      toast('success', `Renamed to "${next}"`);
    } catch (e) { setErr(e.message || String(e)); snag("Couldn't rename that", e); }
    setBusy(false);
  };

  const deleteEntry = async (entry) => {
    if (!fsClient()) { toast('error', 'Working with files needs a newer HQ — update and restart.'); return; }
    const what = entry.isDir ? 'folder' : 'file';
    const msg = `Delete ${what} "${entry.name}"?` + (entry.isDir ? '\n\nThis removes everything inside it.' : '') + '\n\nThis cannot be undone.';
    if (!(await window.hqConfirm(msg, { danger: true }))) return;
    setBusy(true); setErr(null);
    try {
      await fsClient().fsDelete(entry.path);
      setTreeNonce(n => n + 1);
      /* Same stale render read as renameEntry above, pointed at the close:
         measured pre-fix, a deck holding the file the boss had just clicked
         was blanked because the file the CONFIRM was about had been open when
         the handler was made (`bufferAfter: null` for a boss looking at
         /p/b.md). The deleted path is what decides, and `o` is the only thing
         that knows what is open now. #409 */
      setOpenFile(o => (o && o.path && isUnder(o.path, entry.path)) ? null : o);
      toast('success', `Deleted "${entry.name}"`);
    } catch (e) { setErr(e.message || String(e)); snag("Couldn't delete that", e); }
    setBusy(false);
  };

  /* 📤 on a folder (no files) opens the picker targeting that folder; a drop
     passes its files straight through. */
  const uploadTo = (entry, files) => {
    if (files && files.length) { uploadFiles(files, entry.path); return; }
    setUploadTargetDir(entry.path);
    if (uploadInputRef.current) uploadInputRef.current.click();
  };

  /* ── Mobile drill-down navigation ── */
  if (_isMobile) {
    return (
      <div className="view-projects" style={{display:'flex',flexDirection:'column',height:'100%',background:'var(--paper)'}}>
        {/* Mobile back nav bar */}
        {mobileStep !== 'list' && (
          <div className="proj-mobile-back" style={{
            display:'flex',alignItems:'center',gap:10,
            padding:'10px 14px',
            borderBottom:'2px solid var(--accent-sun)',
            background:'var(--paper-2)',
            minHeight:48,
          }}>
            <button
              className="px-btn ghost"
              style={{fontSize:13,padding:'6px 12px',minWidth:44,minHeight:44,color:'var(--accent-sun)',fontWeight:700}}
              onClick={() => {
                if (mobileStep === 'editor') { clearOpenFile(); setMobileStep('detail'); }
                else { setSelected(null); clearOpenFile(); setMobileStep('list'); }
              }}
            >← Back</button>
            <span style={{fontFamily:"'Press Start 2P',monospace",fontSize:10,letterSpacing:'0.08em',color:'var(--ink)',overflow:'hidden',textOverflow:'ellipsis',whiteSpace:'nowrap'}}>
              {mobileStep === 'editor' ? (openFile ? openFile.path.split(/[\\/]/).pop() : 'Editor') : (project ? project.name : 'Files')}
            </span>
          </div>
        )}

        {/* Step: project list */}
        {mobileStep === 'list' && (
          <div style={{flex:1,display:'flex',flexDirection:'column',overflow:'auto'}}>
            <div className="proj-section-head" style={{display:'flex',alignItems:'center',gap:'var(--sp-3)',padding:'12px'}}>
              <span style={{flex:1,fontFamily:"'Press Start 2P',monospace",fontSize:11}}>🗂 PROJECTS · {projects.length}</span>
              <button
                onClick={() => addProject('')}
                style={{
                  background:'var(--accent-sun)',border:'none',
                  borderRadius:6,fontSize:12,fontWeight:700,
                  padding:'8px 16px',color:'var(--ink)',cursor:'pointer',
                  minHeight:44,
                }}
              >+ ADD</button>
            </div>
                        {projects.length === 0 && (
              <div style={{padding:24,textAlign:'center',opacity:0.6}}>
                No projects yet. Tap + ADD to create one.<br/>
                <button style={{marginTop: 12, padding: '6px 12px', fontSize: 'var(--text-9)', cursor: 'pointer'}} onClick={cloneDemo} disabled={cloningDemo}>{cloningDemo ? 'Cloning...' : 'Explore CafresoHQ Demo'}</button>
              </div>
            )}
            {projects.map(p => (
              <div
                key={p.id}
                style={{
                  padding:'16px 16px',
                  margin:'6px 10px',
                  borderRadius:10,
                  cursor:'pointer',
                  display:'flex',alignItems:'center',gap:12,
                  background: selected === p.id ? 'var(--accent-sun-10, rgba(218,165,32,0.12))' : 'var(--paper-2)',
                  border: selected === p.id ? '1.5px solid var(--accent-sun)' : '1.5px solid var(--rule)',
                  transition:'background 0.15s, border-color 0.15s',
                  minHeight:56,
                }}
                onClick={() => { setSelected(p.id); clearOpenFile(); setMobileStep('detail'); }}
              >
                <span style={{fontSize:24,width:36,height:36,display:'flex',alignItems:'center',justifyContent:'center',borderRadius:8,background:'var(--accent-sun-10, rgba(218,165,32,0.1))'}}>📁</span>
                <div style={{flex:1,minWidth:0}}>
                  <div style={{fontWeight:700,fontSize:15,marginBottom:3,color:'var(--ink)'}}>{p.name}</div>
                  {p.path && <div style={{fontSize:11,opacity:0.5,overflow:'hidden',textOverflow:'ellipsis',whiteSpace:'nowrap'}}>{p.path}</div>}
                </div>
                <button
                  type="button"
                  onClick={(e) => { e.stopPropagation(); deleteProject(p); }}
                  title={`Delete "${p.name}"`}
                  aria-label={`Delete project ${p.name}`}
                  style={{
                    width:36,height:36,display:'grid',placeItems:'center',
                    background:'transparent',border:'1px solid var(--rule)',
                    borderRadius:8,cursor:'pointer',fontSize:14,
                    color:'var(--brand-coffee-3, #7a6f63)',
                    flexShrink:0,
                    transition:'background .12s, color .12s, border-color .12s',
                  }}
                  onMouseEnter={(e)=>{ e.currentTarget.style.background='rgba(232,92,86,0.1)'; e.currentTarget.style.color='var(--brand-cart-badge, #E85C56)'; e.currentTarget.style.borderColor='var(--brand-cart-badge, #E85C56)'; }}
                  onMouseLeave={(e)=>{ e.currentTarget.style.background='transparent'; e.currentTarget.style.color='var(--brand-coffee-3, #7a6f63)'; e.currentTarget.style.borderColor='var(--rule)'; }}
                >🗑</button>
                <span style={{fontSize:20,color:'var(--accent-sun)',opacity:0.6}}>›</span>
              </div>
            ))}
          </div>
        )}

        {/* Step: project detail — files / terminal / agents */}
        {mobileStep === 'detail' && project && (
          <div style={{flex:1,display:'flex',flexDirection:'column',overflow:'hidden'}}>
            {/* Mobile sub-tabs: Files | Terminal | Agents */}
            <div style={{
              display:'flex', borderBottom:'1px solid var(--rule)',
              background:'var(--paper-2)', flexShrink:0,
              overflowX:'auto', WebkitOverflowScrolling:'touch',
            }}>
              {[['files','📄 Files'],['terminal','⚡ Terminal'],['agents','👥 Agents']].map(([t,label]) => (
                <button key={t}
                  onClick={() => setMobileDetailTab(t)}
                  style={{
                    background:'none', border:'none', cursor:'pointer',
                    padding:'10px 16px', fontSize:11, fontWeight:700,
                    fontFamily:"'JetBrains Mono',monospace",
                    color: mobileDetailTab === t ? '#7c6bff' : 'var(--ink-3)',
                    borderBottom: mobileDetailTab === t ? '2px solid #7c6bff' : '2px solid transparent',
                    whiteSpace:'nowrap', minHeight:44, flexShrink:0,
                  }}
                >{label}</button>
              ))}
            </div>

            {mobileDetailTab === 'files' && (
              <div style={{flex:1,overflow:'auto',display:'flex',flexDirection:'column'}}>
                <div style={{display:'flex',justifyContent:'flex-end',gap:6,padding:'6px 8px',borderBottom:'1px solid var(--rule)'}}>
                  <button
                    className="px-btn ghost"
                    style={{fontSize:11,padding:'4px 10px'}}
                    title="New folder in this project"
                    onClick={newFolder}
                  >＋ Folder</button>
                  <button
                    className="px-btn ghost"
                    style={{fontSize:11,padding:'4px 10px'}}
                    title="Upload files to share with the team on this project"
                    onClick={() => { setUploadTargetDir(null); if (uploadInputRef.current) uploadInputRef.current.click(); }}
                  >⬆ Share file</button>
                </div>
                <input ref={uploadInputRef} type="file" multiple style={{display:'none'}}
                  onChange={(e) => { uploadFiles(e.target.files, uploadTargetDir); e.target.value = ''; setUploadTargetDir(null); }} />
                <div style={{flex:1,overflow:'auto'}}>
                  <LocalTree path={project.path} refreshNonce={treeNonce} onSelectFile={(path) => { readFile(path); setMobileStep('editor'); }} onRename={renameEntry} onDelete={deleteEntry} onUploadTo={uploadTo} />
                </div>
              </div>
            )}

            {/* Terminal — always mounted once the detail view opens, hidden when inactive.
                Using visibility+height:0 instead of display:none so xterm.js
                ResizeObserver can still measure the element when it becomes visible. */}
            <div style={{
              flex: mobileDetailTab === 'terminal' ? 1 : undefined,
              overflow: 'hidden', display: 'flex', flexDirection: 'column',
              visibility: mobileDetailTab === 'terminal' ? 'visible' : 'hidden',
              height: mobileDetailTab === 'terminal' ? undefined : 0,
              pointerEvents: mobileDetailTab === 'terminal' ? 'auto' : 'none',
            }}>
              <ProjectTerminal project={project} visible={mobileStep === 'detail' && mobileDetailTab === 'terminal'} />
            </div>

            {mobileDetailTab === 'agents' && (
              <div style={{flex:1,overflow:'auto',padding:'12px 14px'}}>
                <div style={{display:'flex',alignItems:'center',gap:8,marginBottom:10}}>
                  <span style={{fontFamily:"'Press Start 2P',monospace",fontSize:10,letterSpacing:'0.05em'}}>👥 ASSIGNED · {(project.agentIds || []).length}</span>
                  {(project.agentIds || []).length > 0 && onSwitchView && (
                    <button className="px-btn primary" style={{fontSize:10,padding:'8px 16px',marginLeft:'auto',minHeight:36}} onClick={() => onSwitchView('chat')}>TALK ›</button>
                  )}
                </div>
                <div style={{display:'flex',flexDirection:'column',gap:6}}>
                  {agents.map(a => {
                    const assigned = (project.agentIds || []).includes(a.id);
                    return (
                      <label key={a.id} style={{display:'flex',alignItems:'center',gap:10,padding:'10px 8px',fontSize:14,cursor:'pointer',borderRadius:8,background: assigned ? 'var(--accent-sun-10, rgba(218,165,32,0.1))' : 'transparent',border: assigned ? '1px solid var(--accent-sun)' : '1px solid transparent',transition:'all 0.15s',minHeight:44}}>
                        <input type="checkbox" checked={assigned} onChange={() => toggleAgent(a.id)} style={{width:22,height:22,accentColor:'var(--accent-sun)'}} />
                        <span style={{fontWeight:assigned ? 700 : 400}}>{a.name}</span>
                        {a.role && <span style={{fontSize:11,opacity:0.5}}>· {a.role}</span>}
                      </label>
                    );
                  })}
                </div>
              </div>
            )}
          </div>
        )}

        {/* Step: file editor */}
        {mobileStep === 'editor' && openFile && (
          <div style={{flex:1,display:'flex',flexDirection:'column',minHeight:0}}>
            <div className="proj-edit-head ide-edit-head" style={{flexWrap:'wrap',gap:6,padding:'8px 10px'}}>
              <span className="ide-tab" style={{flex:'1 1 auto',minWidth:0}}>
                <span className="ide-tab-icon">{ideFileIcon(openFile.path)}</span>
                <span className="ide-tab-name" style={{overflow:'hidden',textOverflow:'ellipsis'}}>{openFile.path.split(/[\\/]/).pop()}</span>
                {openFile.dirty && <span className="ide-tab-dot">●</span>}
              </span>
              {err && <span className="proj-edit-err">{officeCause(err)}</span>}
              <span style={{display:'inline-flex', gap:2}}>
                <button className={`px-btn ${!previewMode ? 'primary' : 'secondary'}`} style={{fontSize:10, padding:'5px 10px'}} onClick={() => setPreviewMode(false)}>Code</button>
                <button className={`px-btn ${previewMode ? 'primary' : 'secondary'}`} style={{fontSize:10, padding:'5px 10px'}} onClick={() => setPreviewMode(true)}>Preview</button>
              </span>
              <button className="px-btn primary" style={{fontSize:11,padding:'6px 14px'}} onClick={() => saveFile()} disabled={!openFile.dirty || busy}>
                {busy ? 'Saving…' : openFile.dirty ? 'Save' : 'Saved'}
              </button>
            </div>
            {conflict && (
              <div className="ws-conflict">⚠ Your coworker changed this file while you had edits.
                <button onClick={() => reloadOpenClassic(openFile.path)}>Reload</button>
                <button onClick={() => saveFile(true)}>Keep mine</button>
              </div>
            )}
            {previewMode || openFile.binary
              ? <FilePreview file={openFile} />
              : <IDEEditor
                  value={openFile.content}
                  onChange={(v) => setOpenFile({ ...openFile, content: v, dirty: true })}
                  path={openFile.path}
                />}
          </div>
        )}

        {showAdd ? (
          <AddProjectModal
            prefillName={addPrefill}
            onClose={() => setShowAdd(false)}
            onCommit={commitProject}
          />
        ) : null}
      </div>
    );
  }

  return (
    <div className="view-projects">
      <div className="section-title">
        🗂 PROJECTS
        <span className="tag">{projects.length} {projects.length === 1 ? 'project' : 'projects'}</span>
      </div>
      <div style={{display: 'flex', gap: 0, height: 'calc(100% - 48px)', overflow: 'hidden'}}>
        {/* Left: project list */}
        <div
          style={{
            width: 240, flexShrink: 0, display: 'flex', flexDirection: 'column',
            borderRight: '1px solid var(--rule)', overflow: 'hidden',
            background: dragHover ? 'rgba(240, 198, 116, 0.15)' : 'transparent',
            outline: dragHover ? '2px dashed var(--accent-sun)' : 'none',
            outlineOffset: '-4px',
            transition: 'background var(--motion-fast) var(--ease-out)',
          }}
          onDragOver={(e) => { e.preventDefault(); setDragHover(true); }}
          onDragLeave={() => setDragHover(false)}
          onDrop={onDropFolder}
        >
          <div className="proj-section-head" style={{display:'flex',alignItems:'center',gap:'var(--sp-3)'}}>
            <span style={{flex:1}}>PROJECTS · {projects.length}</span>
            <button
              onClick={() => addProject('')}
              title="Add a new project (drop a folder here too)"
              style={{
                background: 'var(--paper)', border: '1.5px solid var(--ink)',
                borderRadius: 'var(--radius-2)',
                fontSize: 'var(--text-9)', fontWeight: 700,
                padding: 'var(--sp-1) var(--sp-3)',
                color: 'var(--ink)', cursor: 'pointer',
              }}
            >+ ADD</button>
          </div>
          <div style={{overflowY: 'auto', flex: 1, padding: '4px 0'}}>
                        {projects.length === 0 && (
              <div className="proj-empty-msg">
                No projects yet.<br/>
                <span style={{fontSize:'var(--text-9)',opacity:0.7}}>Click + ADD or drop a folder here.</span><br/>
                <button style={{marginTop: 12, padding: '6px 12px', fontSize: 'var(--text-9)', cursor: 'pointer'}} onClick={cloneDemo} disabled={cloningDemo}>{cloningDemo ? 'Cloning...' : 'Explore CafresoHQ Demo'}</button>
              </div>
            )}
            {projects.map(p => (
              <div
                key={p.id}
                className={'tree-row proj-list-row' + (selected === p.id ? ' active' : '')}
                style={{cursor: 'pointer', padding: '8px 12px', flexDirection: 'column', alignItems: 'flex-start', gap: 1, position: 'relative'}}
                onClick={() => { if (renamingId !== p.id) { setSelected(p.id); clearOpenFile(); setRightTab('files'); } }}
                title={p.path}
              >
                {renamingId === p.id ? (
                  <input
                    autoFocus
                    value={renameDraft}
                    onChange={e => setRenameDraft(e.target.value)}
                    onKeyDown={e => {
                      if (e.key === 'Enter') { e.preventDefault(); commitRename(); }
                      else if (e.key === 'Escape') { e.preventDefault(); cancelRename(); }
                    }}
                    onBlur={commitRename}
                    onClick={e => e.stopPropagation()}
                    style={{
                      width: '100%', fontFamily: 'VT323', fontSize: 16,
                      padding: '2px 4px', border: '2px solid var(--ink)',
                      background: 'var(--paper)', color: 'var(--ink)',
                    }}
                  />
                ) : (
                  <div className="proj-list-name">{p.name}</div>
                )}
                {p.path && renamingId !== p.id && <div className="proj-list-path">{p.path}</div>}
                {/* Hover-only row actions — visible only when this row is
                    the active selection so the list stays clean. The
                    renaming UI takes precedence so these don't overlap. */}
                {selected === p.id && renamingId !== p.id && (
                  <div className="proj-row-actions" style={{
                    position: 'absolute', top: 4, right: 4,
                    display: 'flex', gap: 2,
                  }}>
                    <button
                      title="Rename project"
                      onClick={(e) => { e.stopPropagation(); beginRename(p); }}
                      style={{
                        fontSize: 9, padding: '2px 5px',
                        border: '1px solid var(--rule)', borderRadius: 3,
                        background: 'var(--paper)', color: 'var(--ink)',
                        cursor: 'pointer',
                      }}
                    >✎</button>
                    <button
                      title="Delete project"
                      onClick={(e) => { e.stopPropagation(); deleteProject(p); }}
                      style={{
                        fontSize: 9, padding: '2px 5px',
                        border: '1px solid var(--rule)', borderRadius: 3,
                        background: 'var(--paper)', color: 'var(--ink-3, #b85a4a)',
                        cursor: 'pointer',
                      }}
                    >✕</button>
                  </div>
                )}
              </div>
            ))}
          </div>
        </div>

        {/* Middle: file tree + agent assignment panel */}
        {project ? (
          <div style={{width: 260, flexShrink: 0, display: 'flex', flexDirection: 'column', borderRight: '1px solid var(--rule)', overflow: 'hidden'}}>
            <div className="proj-section-head" title={project.path} style={{display:'flex',alignItems:'center',gap:'var(--sp-2)'}}>
              <span style={{flex:1,overflow:'hidden',textOverflow:'ellipsis',whiteSpace:'nowrap'}}>{project.name}</span>
              <button
                className="px-btn ghost"
                style={{fontSize:9,padding:'2px 7px',flexShrink:0}}
                title="New folder in this project"
                onClick={newFolder}
              >＋ Folder</button>
              <button
                className="px-btn ghost"
                style={{fontSize:9,padding:'2px 7px',flexShrink:0}}
                title="Upload files to this project — share them with whoever is assigned"
                onClick={() => { setUploadTargetDir(null); if (uploadInputRef.current) uploadInputRef.current.click(); }}
              >⬆ Share</button>
            </div>
            <input ref={uploadInputRef} type="file" multiple style={{display:'none'}}
              onChange={(e) => { uploadFiles(e.target.files, uploadTargetDir); e.target.value = ''; setUploadTargetDir(null); }} />
            <div
              style={{overflowY:'auto', flex:1, padding:'4px 0', position:'relative',
                      background: fileDragHover ? 'rgba(240, 198, 116, 0.15)' : 'transparent',
                      outline: fileDragHover ? '2px dashed var(--accent-sun)' : 'none', outlineOffset:'-2px',
                      transition:'background var(--motion-fast) var(--ease-out)'}}
              onDragOver={(e) => { e.preventDefault(); e.stopPropagation(); setFileDragHover(true); }}
              onDragLeave={(e) => {
                e.preventDefault();
                // Ignore leaves that just cross onto a child tree row — only
                // clear when the drag actually exits the container (no strobe).
                if (!e.currentTarget.contains(e.relatedTarget)) setFileDragHover(false);
              }}
              onDrop={(e) => {
                e.preventDefault(); e.stopPropagation(); setFileDragHover(false);
                if (e.dataTransfer && e.dataTransfer.files && e.dataTransfer.files.length) uploadFiles(e.dataTransfer.files);
              }}
            >
              <LocalTree path={project.path} onSelectFile={readFile} refreshNonce={treeNonce} onRename={renameEntry} onDelete={deleteEntry} onUploadTo={uploadTo} />
              {fileDragHover && (
                <div style={{position:'absolute', inset:0, display:'flex', alignItems:'center', justifyContent:'center',
                             pointerEvents:'none', fontSize:11, fontWeight:600, color:'var(--accent-sun)',
                             textShadow:'0 1px 2px var(--paper)'}}>Drop to share with the team</div>
              )}
            </div>
            {/* Agent assignment — assigning at least one agent reveals a
                "📁 <project name>" room in the chat panel's thread tabs.
                Sending a message in that room fans out to all assigned
                agents, with all their replies streamed inline. */}
            <div className="proj-agents-panel">
              <div className="proj-agents-head">
                <span>👥 ASSIGNED · {(project.agentIds || []).length}</span>
                <button
                  className="proj-talk-btn"
                  style={{width: 'auto', margin: 0, padding: '2px 8px', fontSize: 9}}
                  disabled={(project.agentIds || []).length === 0}
                  onClick={() => {
                    /* Open the floating chat window (Projects view uses it)
                       and switch its active thread to this project's room.
                       Cross-component event lets ChatPanel set itself
                       without us lifting state. */
                    if (window.cafresohqSetChatOpen) window.cafresohqSetChatOpen(true);
                    window.dispatchEvent(new CustomEvent('cafresohq:set-active-thread', { detail: 'project:' + project.id }));
                  }}
                  title="Open this project's chat room, where the team talks"
                >TALK ↗</button>
              </div>
              <div className="proj-agents-list">
                {agents.length === 0 && (
                  <div style={{fontSize: 10, opacity: 0.5, padding: '6px'}}>
                    No coworkers hired yet — go to Team to hire someone.
                  </div>
                )}
                {agents.map(a => {
                  const checked = (project.agentIds || []).includes(a.id);
                  return (
                    <div
                      key={a.id}
                      className={'proj-agents-row' + (checked ? ' checked' : '')}
                      onClick={() => toggleAgent(a.id)}
                      title={`${a.role}${a.elevated ? ' · has file and shell access' : ''}`}
                    >
                      <span className={'proj-agents-checkbox' + (checked ? ' checked' : '')}>
                        {checked ? '✓' : ''}
                      </span>
                      <span style={{flex: 1, fontWeight: 600}}>{a.name}</span>
                      <span style={{fontSize: 9, opacity: 0.6}}>{a.elevated ? '🛡' : '👤'}</span>
                    </div>
                  );
                })}
              </div>
            </div>
          </div>
        ) : (
          <div style={{width: 260, flexShrink: 0, borderRight: '1px solid var(--rule)'}}>
            <div className="proj-empty-msg">Select a project to browse its files.</div>
          </div>
        )}

        {/* Right: [FILES] [TERMINAL] tab bar + content */}
        <div style={{flex: 1, display: 'flex', flexDirection: 'column', minWidth: 0, overflow: 'hidden'}}>
          {project && (
            <div style={{
              display: 'flex', alignItems: 'center', gap: 0,
              borderBottom: '1px solid var(--rule)', flexShrink: 0,
              background: 'var(--paper)',
            }}>
              {['files', 'terminal'].map(tab => (
                <button
                  key={tab}
                  onClick={() => setRightTab(tab)}
                  style={{
                    background: 'none', border: 'none', cursor: 'pointer',
                    padding: '6px 16px', fontSize: 10, fontWeight: 700,
                    fontFamily: "'JetBrains Mono', monospace",
                    color: rightTab === tab ? '#7c6bff' : 'var(--ink-dim)',
                    borderBottom: rightTab === tab ? '2px solid #7c6bff' : '2px solid transparent',
                    letterSpacing: 1, textTransform: 'uppercase',
                  }}
                >
                  {tab === 'files' ? '📄 FILES' : '⚡ TERMINAL'}
                </button>
              ))}
            </div>
          )}
          {/* Persistent terminal sessions — stay mounted so PTY + chat survive tab/project switches */}
          {openedTerminals.map(pid => {
            const p = projects.find(x => x.id === pid);
            if (!p) return null;
            const active = rightTab === 'terminal' && selected === pid;
            return (
              <div key={pid} style={{flex: 1, overflow: 'hidden', display: active ? undefined : 'none'}}>
                <ProjectTerminal project={p} visible={active} />
              </div>
            );
          })}

          {/* Files / empty states — only when terminal is not active */}
          {!(rightTab === 'terminal' && project) && (
            rightTab === 'files' && openFile ? (
              <div style={{flex: 1, display: 'flex', flexDirection: 'column', minWidth: 0}}>
                <div className="proj-edit-head ide-edit-head">
                  <span className="ide-tab">
                    <span className="ide-tab-icon">{ideFileIcon(openFile.path)}</span>
                    <span className="ide-tab-name">{openFile.path.split(/[\\/]/).pop()}</span>
                    {openFile.dirty && <span className="ide-tab-dot" title="unsaved changes">●</span>}
                  </span>
                  <span className="ide-tab-path">{openFile.path}</span>
                  {err && <span className="proj-edit-err">{officeCause(err)}</span>}
                  <span style={{flex:1}}/>
                  <span style={{display:'inline-flex', gap:2, marginRight:8}}>
                    <button className={`px-btn ${!previewMode ? 'primary' : 'secondary'}`} style={{fontSize:9, padding:'3px 9px'}} onClick={() => setPreviewMode(false)}>Code</button>
                    <button className={`px-btn ${previewMode ? 'primary' : 'secondary'}`} style={{fontSize:9, padding:'3px 9px'}} onClick={() => setPreviewMode(true)} title="Render this file (HTML, PDF, image, markdown…)">Preview</button>
                  </span>
                  {!previewMode && !openFile.binary && (
                    <span className="ide-stats">
                      {openFile.content.split('\n').length} ln · {openFile.content.length} ch · {ideLangFromPath(openFile.path).toUpperCase()}
                    </span>
                  )}
                  <button className="px-btn primary" style={{fontSize: 10, padding: '3px 10px'}} onClick={() => saveFile()} disabled={!openFile.dirty || busy}>
                    {busy ? 'Saving…' : openFile.dirty ? 'Save' : 'Saved'}
                  </button>
                </div>
                {conflict && (
                  <div className="ws-conflict">⚠ Your coworker changed this file while you had edits.
                    <button onClick={() => reloadOpenClassic(openFile.path)}>Reload</button>
                    <button onClick={() => saveFile(true)}>Keep mine</button>
                  </div>
                )}
                {previewMode || openFile.binary
                  ? <FilePreview file={openFile} />
                  : <IDEEditor
                      value={openFile.content}
                      onChange={(v) => setOpenFile({ ...openFile, content: v, dirty: true })}
                      path={openFile.path}
                    />}
              </div>
            ) : project ? (
              <div style={{flex: 1, display: 'flex', alignItems: 'center', justifyContent: 'center'}}>
                <div className="proj-empty-msg" style={{textAlign: 'center'}}>
                  <div style={{fontSize: 24, marginBottom: 8, opacity: 0.4}}>📄</div>
                  Select a file to edit, or switch to Terminal to run a CLI agent.
                </div>
              </div>
            ) : null
          )}
        </div>
      </div>
      {showAdd ? (
        <AddProjectModal
          prefillName={addPrefill}
          onClose={() => setShowAdd(false)}
          onCommit={commitProject}
        />
      ) : null}
    </div>
  );
}

/* ---------------- Add Project modal ---------------- */
/* ── File-system browser popup ────────────────────────────────────────────── */
function FileBrowserModal({ initialPath, onSelect, onClose }) {
  const [curPath,  setCurPath]  = useSV('');
  const [parent,   setParent]   = useSV(null);
  const [entries,  setEntries]  = useSV([]);
  const [loading,  setLoading]  = useSV(false);
  const [err,      setErr]      = useSV(null);

  const browse = (p) => {
    setLoading(true); setErr(null);
    const qs = p ? `?path=${encodeURIComponent(p)}` : '';
    fetch(`${window._API_BASE || ''}/fs/browse${qs}`)
      .then(r => r.json())
      .then(j => {
        if (j.error) throw new Error(j.error);
        setCurPath(j.path);
        setParent(j.parent);
        setEntries(j.entries || []);
      })
      .catch(e => setErr(e.message || String(e)))
      .finally(() => setLoading(false));
  };

  React.useEffect(() => { browse(initialPath || ''); }, []);

  return (
    <div className="backdrop" onClick={onClose} style={{ zIndex: 2000 }}>
      <div
        onClick={e => e.stopPropagation()}
        style={{
          background: 'var(--paper)', border: '2px solid var(--rule)',
          borderRadius: 10, width: 'min(520px, 96vw)', maxHeight: '80vh',
          display: 'flex', flexDirection: 'column', overflow: 'hidden',
          boxShadow: '0 8px 48px rgba(0,0,0,0.5)',
        }}
      >
        {/* Header */}
        <div style={{
          display: 'flex', alignItems: 'center', gap: 8,
          padding: '10px 14px', borderBottom: '1px solid var(--rule)',
          background: 'var(--paper-2)',
        }}>
          <span style={{ fontWeight: 700, fontSize: 11, flex: 1 }}>📁 BROWSE FOLDERS</span>
          <button onClick={onClose} style={{ background: 'none', border: 'none', cursor: 'pointer', fontSize: 14, color: 'var(--ink-dim)' }}>✕</button>
        </div>

        {/* Path breadcrumb + Up */}
        <div style={{
          display: 'flex', alignItems: 'center', gap: 6,
          padding: '6px 12px', borderBottom: '1px solid var(--rule)',
          background: 'var(--paper-2)',
        }}>
          <button
            onClick={() => parent && browse(parent)}
            disabled={!parent || loading}
            style={{
              background: 'none', border: '1px solid var(--rule)', borderRadius: 4,
              padding: '2px 8px', fontSize: 10, cursor: parent ? 'pointer' : 'default',
              color: parent ? 'var(--ink)' : 'var(--ink-dim)',
            }}
          >↑ Up</button>
          <span style={{
            flex: 1, fontSize: 10, fontFamily: "'JetBrains Mono', monospace",
            color: 'var(--ink)', overflow: 'hidden', textOverflow: 'ellipsis',
            whiteSpace: 'nowrap', direction: 'rtl', textAlign: 'left',
          }}>{curPath || '…'}</span>
        </div>

        {/* Entries */}
        <div style={{ flex: 1, overflowY: 'auto', padding: '4px 0' }}>
          {loading && <div style={{ padding: 16, fontSize: 12, color: 'var(--ink-dim)', textAlign: 'center' }}>Loading…</div>}
          {err    && <div style={{ padding: 12, fontSize: 11, color: 'var(--red, #f87171)' }}>⚠ {officeCause(err)}</div>}
          {!loading && entries.length === 0 && !err && (
            <div style={{ padding: 16, fontSize: 11, color: 'var(--ink-dim)', textAlign: 'center' }}>Empty folder</div>
          )}
          {entries.map(e => (
            <div
              key={e.path}
              onClick={() => e.type === 'dir' && browse(e.path)}
              style={{
                display: 'flex', alignItems: 'center', gap: 8,
                padding: '6px 14px', cursor: e.type === 'dir' ? 'pointer' : 'default',
                fontSize: 12, color: e.type === 'dir' ? 'var(--ink)' : 'var(--ink-dim)',
                borderBottom: '1px solid var(--rule)',
              }}
              className={e.type === 'dir' ? 'tree-row' : ''}
            >
              <span style={{ fontSize: 14, width: 20 }}>{e.type === 'dir' ? '📁' : '📄'}</span>
              <span style={{ flex: 1, fontFamily: "'JetBrains Mono', monospace", fontSize: 11 }}>{e.name}</span>
              {e.type === 'dir' && <span style={{ fontSize: 10, color: 'var(--ink-dim)' }}>›</span>}
            </div>
          ))}
        </div>

        {/* Footer — select current folder */}
        <div style={{
          padding: '10px 14px', borderTop: '1px solid var(--rule)',
          display: 'flex', gap: 8, justifyContent: 'flex-end',
          background: 'var(--paper-2)',
        }}>
          <button className="px-btn secondary" onClick={onClose}>Cancel</button>
          <button
            className="px-btn primary"
            disabled={!curPath}
            onClick={() => { if (curPath) onSelect(curPath); }}
          >✓ Select This Folder</button>
        </div>
      </div>
    </div>
  );
}

/* ── Add Project modal ────────────────────────────────────────────────────── */
/* Where a project goes when the boss names it and gives no folder: a
   "CafresoHQ Projects" folder inside the server's own working folder. Empty
   string when the server did not say where that is (then the form still asks). */
const _projectsHome = () => {
  const base = (typeof window !== 'undefined' && window._TERMINAL_CWD) ? String(window._TERMINAL_CWD).replace(/\/+$/, '') : '';
  return base ? base + '/CafresoHQ Projects' : '';
};
function AddProjectModal({ prefillName, onClose, onCommit }) {
  const [tab, setTab] = useSV('local');           // 'local' | 'github'
  const [name, setName] = useSV(prefillName || '');
  const [path, setPath] = useSV('');
  const [repoUrl, setRepoUrl] = useSV('');
  /* The github tab's folder name is its OWN state, not a second reader of
     `name`. The two fields sit one tab apart and mean different things:
     `name` is what the project is CALLED, `repoName` is a directory that
     gets created on disk. Sharing one box meant typing "My Website" on the
     Local tab and crossing over silently pre-filled it here — under a label
     reading "(optional)" with the placeholder "auto from URL if blank",
     which then did not happen, because the box was no longer blank. Cloning
     facebook/react landed in `MyWebsite`, and the office looked like it had
     chosen that. Seeded empty on purpose: `prefillName` is a project name
     too, and the documented default for this field is the URL. */
  const [repoName, setRepoName] = useSV('');
  const [shallow, setShallow] = useSV(true);
  const [busy, setBusy] = useSV(false);
  const [err, setErr] = useSV(null);
  const [showBrowser, setShowBrowser] = useSV(false);

  const submitLocal = (e) => {
    e && e.preventDefault();
    setErr(null);
    /* Was `name required` / `path required`: the raw state variables, in the
       dialog step 5 of the getting-started checklist opens — three inches
       under a hint whose own comment spends a paragraph on why naming a
       thing in a vocabulary the reader cannot act on is the defect ("the
       boss does not need to know the rule, only which door answers"), and
       one file away from #299's `topic + agent required`. Each sentence now
       names the field by the LABEL printed above its box and says what to
       do, and the path one points at 📁 Browse, the same door the hint
       below already sends people to. */
    if (!name.trim()) return setErr('This project needs a name — it is what you and your coworkers will call it.');
    /* A name is enough. With no folder given the office makes one for the
       project next to the Terminal's home (the folder the server reports as
       its own working place), which is what a first project needs: step 5
       of the checklist opens this form, and "absolute path" stopped people
       who have never typed one. The commit below already says out loud
       when it had to make the folder, and where. */
    /* Worked out here rather than through the helpers above the modal, so
       this handler stays liftable on its own (its test runs it under node). */
    const base = (typeof window !== 'undefined' && window._TERMINAL_CWD) ? String(window._TERMINAL_CWD).replace(/\/+$/, '') : '';
    if (!path.trim() && !base) return setErr('Say where the project lives: type an absolute path, or use 📁 Browse to pick the folder.');
    const folder = name.trim().replace(/[\\/:*?"<>|]+/g, ' ').replace(/\s+/g, ' ').replace(/^[. ]+|[. ]+$/g, '') || 'project';
    const where = path.trim() || (base + '/CafresoHQ Projects/' + folder);
    onCommit({ name: name.trim(), path: where, source: 'local' });
  };

  /* Clone & add's one-live-clone lock, keyed by the repo URL.

     Weaker than `publishOpen`'s door above, and worth naming precisely
     rather than lumping the two together: this button IS `disabled={busy}`,
     and that is a real gate, not a cosmetic one — a second ordinary mouse
     click lands in a later task, React 18 has already flushed the discrete
     `setBusy(true)` by then, and HTML's implicit form submission is refused
     outright when the default button is disabled, so Enter is covered too.
     What `disabled` cannot cover is a second submit landing in the SAME
     tick as the first, before React has committed anything: a duplicate
     synthetic click off a touch double-tap (this view is explicitly mobile —
     see `_isMobile` above), or a programmatic `requestSubmit`. So it is a
     race window rather than an open door. It is fixed here anyway because
     the window is real, the cost is the same shape as the others, and a ref
     is the only thing in this modal true the instant the clone begins.

     What it costs when it lands: two `CafresoHQClient.cloneRepo` calls, two
     `git clone`s of the same repo racing the same destination directory on
     disk, and two `onCommit`s — two project rows in the office for one
     repo the boss added once. Measured pre-fix at the handler level: 2
     clones and 2 commits for a double submit, 3 and 3 for a triple.

     Keyed by the URL (`## 388`/`## 389`/`## 390`'s Set shape) rather than a
     bare boolean, so a genuinely different repo typed after a failure is
     never swallowed by a lock scoped to the wrong thing. Released in the
     `finally` on every ending — a clone that fails is precisely when the
     boss retries, and the `setBusy(false)` in the catch below re-opens the
     button for exactly that. `e.preventDefault()` deliberately stays ahead
     of the claim: it is the only statement that must run on the REFUSED
     submit too, or the blocked second event navigates the page away. */
  const cloningUrlsRef = useRV(new Set());

  const submitGithub = async (e) => {
    e && e.preventDefault();
    const claim = repoUrl.trim();
    if (cloningUrlsRef.current.has(claim)) return;
    cloningUrlsRef.current.add(claim);
    try { await _submitGithub(); } finally { cloningUrlsRef.current.delete(claim); }
  };

  const _submitGithub = async () => {
    setErr(null);
    const url = repoUrl.trim();
    if (!url) return setErr('repo URL or owner/repo required');
    setBusy(true);
    try {
      const r = await CafresoHQClient.cloneRepo({
        url,
        name: repoName.trim() || undefined,
        depth: shallow ? 1 : 0,
      });
      onCommit({ name: r.name, path: r.path, source: 'github:' + url });
    } catch (e2) {
      /* This box used to print `message + '\n' + detail`, and `detail` is
         git's stderr verbatim. Typing a repo name with a typo, on the
         surface the getting-started checklist sends you to at step 5, got:

           git clone failed (exit 128)
           Cloning into '/private/tmp/…/pj-space/repo'...
           remote: Repository not found.
           fatal: repository 'https://github.com/owner/repo/' not found

         An exit code, an absolute path, "remote:", "fatal:" — and the one
         line that says what to DO about it is third of four. Same class as
         the vault's raw dumps, and the same fix: one honest sentence.

         The raw text is not thrown away, it goes to the console, because
         the person debugging a self-hosted install is a different reader
         from the one adding their first project. */
      const raw = (e2.message || String(e2)) + (e2.detail ? '\n' + e2.detail : '');
      try { console.warn('[projects] clone failed:', raw); } catch (_) {}
      setErr(repoCause(raw));
      setBusy(false);
    }
  };

  /* Portaled to <body>: this modal is opened from INSIDE the floating
     Workspace .hq-window (position:fixed, z-index:300), which forms a
     stacking context — so however high the backdrop's own z-index, it was
     capped at the window's 300 and rendered BENEATH any body-level modal
     (z 400). Concretely: the onboarding's Job Postings book covered the
     Add-Project dialog completely, so "+ ADD" looked like it did nothing. */
  return ReactDOM.createPortal(
    <div className="backdrop" onClick={onClose}>
      <div className="modal addproj-modal" onClick={e => e.stopPropagation()} style={{width:'min(560px, 100%)', gridTemplateRows: 'auto auto 1fr'}}>
        <div className="modal-head">
          <span className="title">ADD PROJECT</span>
          <button className="px-btn secondary" onClick={onClose} style={{fontSize:11,padding:'4px 10px'}}>✕</button>
        </div>
        {/* `err` belongs to the form that raised it. It survived the tab
            switch, so hitting Add on an empty Local form and crossing over
            left "path required" sitting under the GitHub form — which has no
            path field at all, and never asked for one. The other direction is
            worse: a clone failure ("that repo doesn't exist or is private")
            reads as a verdict on the folder you are about to type. A
            complaint has to stay with the question it answers. */}
        <div className="addproj-tabs">
          <button className={'addproj-tab' + (tab === 'local' ? ' active' : '')} onClick={() => { setErr(null); setTab('local'); }}>📁 Local folder</button>
          <button className={'addproj-tab' + (tab === 'github' ? ' active' : '')} onClick={() => { setErr(null); setTab('github'); }}>🐙 GitHub repo</button>
        </div>
        <div className="modal-body">
          {tab === 'local' ? (
            <form onSubmit={submitLocal} className="addproj-form">
              <label>Name<input value={name} onChange={e => setName(e.target.value)} placeholder="My project" autoFocus /></label>
              <label>
                {_projectsHome() ? 'Folder (optional)' : 'Absolute path'}
                {/* POSIX, not "C:\Users\You\...": the Browse picker two lines
                   down lists this same server's real paths and has always
                   returned them slash-style ("Users/you/…") — the manual
                   field's own hint disagreed with its sibling button in the
                   same form. _cafresohq_allowed_dirs defaults to
                   expanduser('~'), which is what every self-hosted install
                   actually resolves to. */}
                <div style={{ display: 'flex', gap: 6 }}>
                  <input
                    value={path}
                    onChange={e => setPath(e.target.value)}
                    placeholder={_projectsHome() ? 'leave blank and the office makes one' : '/Users/you/projects/myrepo'}
                    style={{ flex: 1 }}
                  />
                  <button
                    type="button"
                    className="px-btn secondary"
                    onClick={() => setShowBrowser(true)}
                    style={{ whiteSpace: 'nowrap', fontSize: 11, padding: '4px 10px' }}
                  >📁 Browse</button>
                </div>
              </label>
              {/* Was: "Path must be inside CAFRESOHQ_ALLOWED_DIRS for your
                  coworkers to reach it." An environment-variable name, as
                  the ONLY guidance about which paths work, in the dialog
                  the getting-started checklist opens at step 5 — and a
                  boss who has never seen that name has no way to look up
                  its value from here.

                  It was also false for the common install. `_safe_path`
                  skips the whitelist entirely when the runtime is local
                  and nothing was set explicitly (serve.py), so on a
                  default self-hosted run there is no such restriction —
                  the sentence invented a rule and then named it in a
                  vocabulary the reader could not act on.

                  Then it said "Any folder on this machine", and THAT was
                  false in the other direction. The premise above holds for
                  `_safe_path`, the door the coworker TOOLS go through; the
                  reading doors — /fs/browse, /fs/file, what this modal's
                  own Browse and the FILES tree open with — are sandboxed
                  in EVERY mode, deliberately, because they are keyless.
                  `_addRefusedOutsideSandbox` at the top of this file asks
                  the reading door before filing the project, so a path
                  outside it is refused. Measured on the first-run path:
                  step 5 of the getting-started checklist opens this modal,
                  and typing a real absolute folder produced "That folder is
                  outside the ones this office can show you" — under a label
                  promising any folder on this machine would do. The office
                  invited exactly the input it then turned down.

                  So the sentence no longer promises a set. Which folders
                  work depends on how this install is configured, and the
                  one answer true in both modes is the one the paragraph
                  below already gave: Browse lists exactly what the
                  coworkers can reach, because it resolves through the same
                  guard. Naming the restriction without naming its
                  vocabulary is what keeps this actionable — the boss does
                  not need to know the rule, only which door answers. */}
              <small>
                {_projectsHome() ? `No folder yet? Leave it blank and the office makes one in ${_projectsHome()}. ` : ''}
                Not every folder works — 📁 Browse shows the ones your coworkers can open.
              </small>
              {err ? <div className="addproj-err">{err}</div> : null}
              <div className="addproj-actions">
                <button type="button" className="px-btn secondary" onClick={onClose}>Cancel</button>
                <button type="submit" className="px-btn primary">Add</button>
              </div>
            </form>
          ) : (
            <form onSubmit={submitGithub} className="addproj-form">
              <label>Repo<input value={repoUrl} onChange={e => setRepoUrl(e.target.value)} placeholder="owner/repo  or  https://github.com/owner/repo" autoFocus /></label>
              <label>Local folder name (optional)<input value={repoName} onChange={e => setRepoName(e.target.value)} placeholder="auto from URL if blank" /></label>
              <label className="checkbox-row">
                <input type="checkbox" checked={shallow} onChange={e => setShallow(e.target.checked)} />
                <span>Shallow clone (fast — no history)</span>
              </label>
              <small>Cloned into the first allowed directory. Requires <code>git</code> on the server's PATH.</small>
              {err ? <div className="addproj-err" style={{whiteSpace:'pre-wrap'}}>{err}</div> : null}
              <div className="addproj-actions">
                <button type="button" className="px-btn secondary" onClick={onClose} disabled={busy}>Cancel</button>
                <button type="submit" className="px-btn primary" disabled={busy}>{busy ? 'Cloning…' : 'Clone & add'}</button>
              </div>
            </form>
          )}
        </div>
      </div>
      {showBrowser && (
        <FileBrowserModal
          initialPath={path || ''}
          onSelect={(selected) => { setPath(selected); if (!name.trim()) setName(selected.split(/[\\/]/).filter(Boolean).pop() || ''); setShowBrowser(false); }}
          onClose={() => setShowBrowser(false)}
        />
      )}
    </div>,
    document.body
  );
}

/* ---------------- Coming Soon placeholder ---------------- */

export { ProjectsView, WorkspaceView };
