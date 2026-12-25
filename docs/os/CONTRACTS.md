# CafresoHQ OS: contracts between the pieces

Read `docs/os/VISION.md` first. This file is what lets ten people build at once. If you need something that is not here, ask the lead; do not reach into another piece's files.

## The layout

| Where | What |
|---|---|
| `cos/__init__.py` | Kernel: routes under `/cos/`, loads pieces, `Problem`, `Stream`, `Raw` |
| `cos/bus.py` | Event bus and audit trail |
| `cos/doors.py` | Asking the person |
| `cos/<piece>.py` (or `cos/<piece>/`) | One piece each, with `mount(kernel)` |
| `cos_ui/kernel/` | `api.js` (get, post, del, follow), `apps.js` (registerApp), `os.jsx` (useOS, useLoad, useAction) |
| `cos_ui/design/` | `tokens.css`, `base.css`, `ui.jsx`: the only colours, sizes and building blocks |
| `cos_ui/shell/` | The desktop itself |
| `cos_ui/apps/<app>.jsx` | One app each, calls `registerApp` once |
| `cos_ui/demo/<piece>.js` | Preview answers for that piece's routes |
| `cos.html`, `dist-ui/cos-shell.{js,css}` | The page and its bundle (`npm run build`) |
| `scripts/test_*.py` | Tests, hand-rolled style: `check(name, cond)`, print `N FAILED` or `all passed`, exit 1 on failure |

The new desktop is at `/os` (or `/cos.html`), and `/` goes there unless the person chose the old office (`GET`/`POST /cos/front`) or the office is hosted. `/hq.html` is always the old office; add `?demo` for the clickable preview with no office behind it.

## Who owns what

Only the owner edits a file. Everyone may read everything.

| # | Piece | Backend | App(s) | Other |
|---|---|---|---|---|
| 1 | Design | none | `apps/gallery.jsx` | `cos_ui/design/*`, `docs/os/DESIGN.md` |
| 2 | Shell | none | `apps/home.jsx`, `apps/classic.jsx` | `cos_ui/shell/*`, `cos.html` |
| 3 | Runtime | `cos/runtime.py` | `apps/work.jsx` | `demo/work.js` |
| 4 | Rooms | `cos/rooms.py`, `cos/rooms_*.py` | `apps/rooms.jsx` | `demo/rooms.js` |
| 5 | Watch | `cos/watch.py` | `apps/watch.jsx` | `demo/watch.js`; obsidian-computer `vm/obsidian-screen` |
| 6 | Cafreso Linux | `cos/machine.py` | `apps/computer.jsx` | `demo/machine.js`; obsidian-computer `vm/cafreso-rooms/` (new) and image files |
| 7 | Brains | `cos/brains.py` | `apps/brains.jsx` | `demo/brains.js` |
| 8 | Library | `cos/kit.py` | `apps/library.jsx` | `demo/kit.js` |
| 9 | Internet Computer | `cos/chain.py` | `apps/online.jsx`, `apps/wallets.jsx` | `demo/chain.js`; obsidian-computer `canisters/coworker_wallet/` (new) |
| 10 | Trust | `cos/trust.py` | `apps/trust.jsx` | `demo/trust.js`, `docs/os/SECURITY.md` |
| lead | Kernel | `cos/__init__.py`, `cos/bus.py`, `cos/doors.py` | none | `cos_ui/kernel/*`, `cos_ui/demo/index.js`, `demo/kernel.js`, `cos_ui/apps/index.js`, `serve.py`, `scripts/build_ui_bundle.mjs`, packaging lists, this file |

**Do not edit** `serve.py`, `workbench.py`, `crew.py`, `runs.py`, `job_state.py`, `os_tools.py`, `drivers/*`, `app.jsx`, `views/*`, `hq-runtime.jsx` or any other file of the old office. Fourteen open pull requests and ten test threads are changing them right now. If you truly need a change there, write down the smallest possible one in your report and the lead will make it. Use what exists through `kernel.office` (below) and feature-detect anything that is not on master yet (`try: import coworker_kit` and so on).

## Backend

```python
# cos/rooms.py
import cos
def mount(kernel):
    kernel.route('GET',  '/cos/rooms',              list_rooms)      # fn(req) -> dict, or (status, dict)
    kernel.route('POST', '/cos/rooms/<id>/rewind',  rewind)          # req.params['id'], req.body, req.query
def shutdown(kernel): ...                                            # optional
```

- A route returns a dict (sent as JSON with `ok: true`), `(status, dict)`, `cos.Stream(generator)` for live events, `cos.Raw(status, content_type, bytes)`, or `cos.HANDLED` after answering on `req.handler` itself (a WebSocket).
- To refuse, `raise cos.Problem('That room has gone.', 404)`. The sentence is shown to the person as is. No ids, paths to source, ports or exception text.
- `kernel.folder('rooms')` is your state folder. `kernel.emit(kind, text, coworker=, job=, room=, **data)` tells the bus. `kernel.piece('doors')` gets another piece or `None`: every piece must work when another is missing.
- `kernel.office` lends what the old office has: `bench` (workbench.Bench), `crew` (crew.Crew), `runs`, `drivers`, `new_approval`, `drop_approval`, `tell(kind, name, run_id)`, `allowed_dirs()`, `within_allowed(path)`, `os_tools()`, `port()`, `root`. Any may be `None` in a test.
- Standard library only, Python 3.9+, and it must import on Windows, Mac and Linux (guard anything Linux-only inside functions). No new pip dependency.
- Background threads are daemons, start in `mount`, and stop in `shutdown`.
- All `/cos/` routes are for the person only. They are behind the office's key and its cross-site checks already.

### Events (`cos/bus.py`)

`{id, at, kind, text, coworker, job, room, data}`. `kind` is `<piece>.<what happened>` in the past tense. `text` is one sentence a person can read. Put `notify: True` (and optionally `app`, `tone`) in data to raise a toast. Never put a key, token or password in an event; the bus drops fields with such names anyway.

| Piece | Kinds it emits |
|---|---|
| doors | `door.asked`, `door.allowed`, `door.refused` |
| runtime | `job.queued`, `job.started`, `job.step`, `job.needs_you`, `job.handed_over`, `job.done`, `job.failed`, `job.stopped`, `job.recovered`, `budget.warned`, `budget.reached` |
| rooms | `room.made`, `room.saved` (restore point), `room.rewound`, `room.kept`, `room.thrown_away`, `room.asleep`, `room.woke` |
| watch | `watch.started`, `watch.ended`, `watch.took_over`, `watch.handed_back`, `watch.recorded` |
| brains | `brain.tested`, `brain.down`, `brain.back`, `brain.fell_back` |
| kit | `kit.remembered`, `kit.skill_added`, `kit.connector_added`, `kit.shared` |
| chain | `app.put_online`, `app.not_online`, `app.cycles_low`, `wallet.made`, `wallet.paid`, `wallet.waiting` (over a limit, waits for the owner), `wallet.limit_changed`, `wallet.refused`, `wallet.frozen`, `wallet.unfrozen` |
| trust | `trust.rule_changed`, `trust.limit_reached`, `trust.checked` |
| machine | `machine.checked`, `machine.low` (memory, disk), `machine.gpu` |

### Doors (`cos/doors.py`)

```python
d = kernel.piece('doors').ask(kernel, 'keep', 'Keep 6 changed files in Website',
        detail='pricing.html, pricing.css, ...', coworker='Mara', job=job_id, room=room_id,
        target='~/Projects/Website', stop=job_stop_event)
if not d.allowed: ...   # d.reason is a sentence
```

Kinds: `keep`, `publish`, `send`, `spend` (with `amount`, `currency`), `install`, `reach`, `share`, `takeover`. `ask` blocks; call it from a job's thread, never from a route (a route starts the work and returns). Anything that leaves a room, costs money or changes the real computer goes through a door. There is no other path. Only the trust piece calls `doors.set_policy`.

### Shared ids and shapes

- Coworker: its name as shown (`'Mara'`). Job: the run id the workbench gave it (`rid`). Room: `room_<12 hex>`.
- A job as the runtime lists it (`GET /cos/work`): `{id, title, coworker, brain, state, room, started, ended, cost, steps, needs}` with `state` one of `waiting, working, asks, done, failed, stopped, interrupted, paused`.
- A room (`GET /cos/rooms`): `{id, name, job, coworker, state, kind, project, made, size, restore_points: [{id, at, label}], changes: {files, added, removed}, screen: bool}` with `state` one of `ready, working, asleep, kept, thrown_away` and `kind` one of `container, linux, sandbox, folder` (strongest the machine can do, said plainly on screen).
- Money: `{amount: number, currency: 'USD' | 'ICP' | 'ckUSDC' | 'cycles' | ...}`.

### Calls between pieces (stable; ask the lead before changing)

```python
rooms.make(kernel, project, job='', coworker='', name='', own=False) -> room dict   # copies the project in; own=True only for a folder the office made itself
rooms.run(kernel, room_id, command, timeout=600, stop=None, root=False) -> {'code', 'out'}
rooms.path(kernel, room_id) -> folder of the room's copy of the project (for a job's cwd)
rooms.save(kernel, room_id, label) -> restore point dict
rooms.rewind(kernel, room_id, point_id)
rooms.changes(kernel, room_id) -> {'files': [{'path', 'kind'}], 'diff': str}
rooms.could(kernel, room_id) -> bool                      # a copy of a project now, that can still get a Linux computer
rooms.give_linux(kernel, room_id, stop=None) -> '' or why not   # asks the `install` door the first time, then sets it up
rooms.keep(kernel, room_id, stop=None) -> Decision        # asks the `keep` door itself
rooms.throw_away(kernel, room_id)
rooms.screen(kernel, room_id) -> {'kind': 'vnc'|'none', 'host', 'port'} or None
rooms.pause(kernel, room_id); rooms.resume(kernel, room_id)     # freeze and thaw everything running in it
rooms.get(kernel, room_id) -> room dict or None; rooms.all(kernel) -> [room dict]

brains.pick(kernel, coworker='', want=None) -> {'driver', 'model', 'label'}  # first healthy in the person's order
brains.next_after(kernel, brain, coworker='', job='', stop=None, why='') -> the fallback, or None (asks the `spend` door before free -> paid)
brains.report(kernel, brain, ok, why='')      # a job says its AI failed or recovered mid-work
brains.healthy(kernel) -> [brain dict]

trust.limits(kernel, coworker='') -> {'day': money, 'job': money, 'spent_today': money}
trust.charge(kernel, coworker, job, amount, currency, what) -> bool            # False when a limit stops it
trust.can(kernel, coworker, what) -> bool                                      # standing permissions

kit.brief(kernel, coworker, job='', about='', project='', budget=...) -> str   # what a job is told; with a job id, that is written down
kit.remember(kernel, coworker, note, shared=False, topic='', project='', job='')   # shared=True asks the person first
kit.write_note(kernel, coworker, title, text, shared=False, project='', job='', add=False)   # a whole note with [[links]]; shared=True asks first
kit.heard(kernel, coworker, said, job='') -> int          # keeps the "Remember:" lines and the "Note: … End of note" blocks of any AI's answer
kit.tools_for(kernel, coworker, job='', project='') -> {name: (tool, run)}         # for AIs that can use tools

watch.record(kernel, room_id, seconds=20) -> path of a short recording, or None
machine.capacity(kernel) -> {'rooms_max': int, 'memory_free_mb': int, 'cpus': int, 'gpu': bool, 'kind': str}
```

### Routes other pieces' apps call

```
GET  /cos/work                 -> { jobs: [job], coworkers: [{name, role, state, job, brain}], waiting: [job],
                                    plans: [plan], limits: {at_once, day: money, spent_today: money} }
POST /cos/work/jobs            { prompt, coworker?, brain?, project?, room?: bool (default true), after?: job id }
                               -> { job }
POST /cos/work/jobs/<id>/stop | /again | /hand-over { to }
GET  /cos/work/talk/<name>     -> { coworker, messages: [{by: you|them, text, suggests, ok, at, job}], typing, answering, projects }
POST /cos/work/talk/<name>     { text, project? }   a message is a job that may only look; /forget starts over
POST /cos/work/coworkers       { name, role, how, new? } | /<name>/remove
POST /cos/work/repeats         { id?, prompt, coworker?, project?, changes, every: day|weekdays|week|hour|once, at, day?, until?, tz? }
POST /cos/work/repeats/<id>/on | /off | /start | /remove      (listed as `repeats` in GET /cos/work)
POST /cos/work/stop-everything
GET  /cos/rooms                -> { rooms: [room], can: {kind, why} }
GET  /cos/rooms/<id>           -> { room, changes }
POST /cos/rooms/<id>/keep { seen } | /throw-away | /rewind { point } | /save { label }
      (a press in the app IS the person's yes for keep, for the changes whose `changes.seen` it sends back; rooms.keep() called from a job asks the door)
GET  /cos/watch/<room>         -> { screen: bool, mode: 'watching'|'driving', by, text: [recent lines] }
POST /cos/watch/<room>/take-over | /hand-back
GET  /cos/brains               -> { brains: [{id, label, kind, state, speed, why}], order: [id] }
GET  /cos/kit/facts?who=       -> { facts: [{id, text, who, by, job, job_title, at, always, topic, used, jobs}], total, core_max,
                                    pages: [{path, title, start, words, who, by, at}] }
GET  /cos/kit/map              -> { notes: [{path, title, subject, by, you, at, words, open, fact?}], links: [[a, b]],
                                    subjects: [{name, other}], near: [[a, b, how much]], total }   # a, b are places in the lists
POST /cos/kit/map/texts        { paths } -> { texts: {path: Markdown} }
POST /cos/kit/facts/change | forget | always | give       { who, id, ... }
GET  /cos/kit/changes          -> { changes, days };  POST /cos/kit/changes/<id>/undo
GET  /cos/kit/jobs/<id>        -> { title, told: {coworker, at, facts, left_out}, learned: [fact] }
GET  /cos/build                -> { projects };  POST /cos/build makes one;  GET /cos/build/<id>
GET  /cos/build/<id>/file?path= -> { path, text, hash };  POST the same with the hash you read, or it is refused
GET  /cos/trust                -> { limits, standing: [...], protection: {...}, checks: [...] }
GET  /cos/machine              -> { kind, name, memory, disk, cpus, gpu, rooms_max, checks: [...] }
```

### How the Library keeps a fact

The words are plain Markdown in the Library folder, and the person may edit them in any editor. `cos/kit_facts.py` reads facts out of those files: one line of `MEMORY.md` (told before every job), or one paragraph of a note (told when a job is about it). A fact's id is made from its place and its words. What Markdown cannot hold (who wrote it, in which job, which jobs were told it, and the log for putting things back) is kept beside the office's own state, never in the notes. Lose that record and every fact is still there; it only no longer says where it came from.

A note written whole (`cos/kit_notes.py`, in `notes/pages/`) is one thing, not a pile of facts: it is listed, moved, put back and drawn as one.

### The map

`cos/kit_map.py` sorts everything in the Library into subjects using words the notes themselves use, so no AI is asked and the names are always real. `cos_ui/apps/library_map_shape.js` turns that into a brain: a region for each subject, a fold for each note, as big as there is in the note. It is plain geometry with nothing random in it. `library_map_paint.js` draws it on a 2D canvas, because Cafreso Linux has no graphics card, and draws nothing while nothing changes. Colour says one thing: how lately a note was written.

## Frontend

```jsx
// cos_ui/apps/rooms.jsx
import { registerApp } from '../kernel/apps.js';
import { useLoad, useAction, api } from '../kernel/os.jsx';
import { Page, Card, Button, StatePill, Loaded, Empty } from '../design/ui.jsx';

function RoomsApp({ params, os }) {
  const load = useLoad('/cos/rooms', { on: 'room.' });       // reloads when a room.* event arrives
  const [run, busy] = useAction();
  return <Page title="Rooms" sub="..."><Loaded load={load}>...</Loaded></Page>;
}
registerApp({ id: 'rooms', name: 'Rooms', icon: RoomsIcon, order: 20, component: RoomsApp,
              summary: RoomsSummary, commands: (os) => [...], badge: (os) => 0 });
```

- `os` is described at the top of `cos_ui/kernel/os.jsx`: `open(app, place)`, `notify`, `events`, `doors`, `answer`, `has(piece)`, `phone`, `demo`, `theme`.
- Use only the building blocks in `cos_ui/design/ui.jsx` and the tokens in `tokens.css`. Need a new block or token? Ask the design owner (or add a class prefixed with your app's id in a CSS file beside your app, using tokens only: `apps/rooms.css` imported from `apps/rooms.jsx`).
- Every app must work on a phone (360 px wide, 44 px touch targets), in light and dark, with the keyboard alone, and when its piece is missing (`os.has('rooms')` false: say so in a sentence).
- Every app must be complete in the preview: fill `cos_ui/demo/<piece>.js` with answers shaped exactly like your real routes, lively enough to click through (state that changes when buttons are pressed, a few events over time through `start(emit)`). The preview cast is: **Mara** (web builder, Claude Code), **Otto** (looks after Internet Computer apps, Cafreso GPU), **Vera** (research and writing, LM Studio), **Kai** (tests and reviews, Codex). Projects: Website, ckBAT Pulse, Weekly note.
- The dock holds five places, listed in `PLACES` in `cos_ui/kernel/apps.js`: Home, Work, Library, Build and Settings. An app belongs to a place and shows as a tab in its window's title bar; `tab` is its short name there. An app no place lists gets a button of its own in the dock, so think before adding one.
- Give your app `summary` (a small card for Home), `commands` (for the command bar) and `icon` (24x24 svg, `stroke="currentColor"`, 1.8 wide, no fill).
- Links to a place inside an app: `os.open('rooms', roomId)`; your app receives it as `params`.

## Words on screen

Plain words, full sentences, no jargon. Say **coworker**, never agent, bot or assistant. Say **room**, not sandbox, container or VM. Say **your AIs** or the AI's own name, not model, provider or driver. Say **the Internet Computer**, and **cycles** only with what they are for. No ids, ports, paths to our code or error codes on screen. A button says what happens ("Throw this room away"), not "OK". Nothing says a thing worked unless it did.

## Before you report

1. Your tests pass: `python3 scripts/<your test>.py`, and `python3 scripts/test_the_os_kernel_routes_events_and_doors.py`.
2. `npm run build` passes, and you looked at your app at `/cos.html?demo#<app>` on a wide screen, a phone-sized one, and in dark (Playwright is installed: `require('playwright')`, `chromium.launch()`).
3. You tried the real thing as far as this machine allows, and you say exactly what you tried and what you could not.
4. You committed on your branch. Do not push, do not open pull requests, do not merge.

## The shared folder

One folder is shared by every room: `rooms.shared_files(kernel)` lists it (names, sizes and times only), and `GET /cos/rooms` carries the same under `shared`. Inside a room its path is in `$CAFRESO_SHARED` (`/shared` in a room with a computer of its own). It lives beside the rooms in the office's own folder, so putting a file there is not a door: nothing has left the office. Keeping a file in the person's real folders is still the `keep` door. Rewinding or throwing away a room does not touch it.
