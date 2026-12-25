# CafresoHQ desktop app

One installer per system. Each one carries everything the office needs, so a
member installs nothing else first: no Node, no Python, no `npm install`.

| System | File | What is inside |
|---|---|---|
| Mac, Apple silicon | `CafresoHQ-<version>-mac-arm64.dmg` | the office, its own Python 3.12, the Hermes brain |
| Mac, Intel | `CafresoHQ-<version>-mac-x64.dmg` | same |
| Windows | `CafresoHQ-<version>-win-x64.exe` | the office, its own Python 3.12, the Windows terminal helper |
| Linux | `CafresoHQ-<version>-linux-x86_64.AppImage` | the office, its own Python 3.12, the Hermes brain |

## Installing

- **Mac:** open the .dmg and drag CafresoHQ into Applications (the window
  shows an arrow). If it is opened from somewhere else, the app offers once to
  move itself there.
- **Windows:** run the .exe. It installs for this user only (no admin
  password), adds Start menu and desktop shortcuts, and opens CafresoHQ.
- **Linux:** make the AppImage executable and open it. The welcome window
  offers to add CafresoHQ to the apps menu.

## What happens when a member opens it

The first time, one short welcome window (`welcome/`) opens once the office is
up. It asks where the office should run, on this computer or hosted by Cafreso
(which opens ai.cafreso.com in the browser), and has an optional "start when I
sign in" switch, off by default. Closing it counts as done; **Welcome window…** in the tray menu brings
it back. Opened at sign-in, the office starts in the tray with no window.

The office then guides the rest on Home (`ui/first-run.jsx`, `ui/connect.jsx`):
connect an AI (a Claude or ChatGPT plan, a free OpenRouter key, or a model on
this computer), then press one button for a first job. A work folder the
computer refuses is fixed there with one press (`first_run.py`). An AI counts as connected
only after it has answered a question.

1. It picks a port. An office that is already running (the start script, the
   Mac login agent) is reused. A port some other program holds is skipped:
   the first free one from 8787 to 8796, the ten ai.cafreso.com looks on. The
   tray menu shows the address.
2. It starts `serve.py` with its own Python, and starts the Hermes gateway
   alongside it. The office never waits for Hermes.
3. When Hermes cannot run, the office keeps going with the other brains it
   finds (Claude Code, Codex, Gemini, Ollama, LM Studio), and the tray menu
   says so in a sentence:
   - Windows: Hermes is unix-only, so it is not included.
   - Hermes stops: it is restarted up to three times, then reported as
     stopped, with **Restart Hermes** in the tray menu.
   - Another Hermes on its usual port, 8642, is left alone: the office's
     takes the next free port.
4. The office's records go in the app's own data folder
   (`~/Library/Application Support/CafresoHQ`, `%APPDATA%\CafresoHQ`,
   `~/.config/CafresoHQ`). The app's Hermes
   keeps its own folder there too (`hermes`), never `~/.hermes`, which belongs
   to a Hermes the member installed. An office that used `~/.hermes` has its
   saved connections copied over once. Logs are in the `logs` folder there; the tray menu
   opens it.

## While it is open

- **Splash to office.** One splash stays up until the page says it is drawn
  (`preload.js`), then the window appears finished. Typefaces are served by the
  office (`assets/fonts`), so no network is needed to paint.
- **Menu and shortcuts** (`menu.js`). New job is Ctrl/Cmd+N, rooms are
  Ctrl/Cmd+1 to 5, Chat is Ctrl/Cmd+J, Settings is Ctrl/Cmd+comma. On Windows
  and Linux the menu bar appears with Alt. Right click has cut, copy, paste,
  links and spelling.
- **Jobs** (`jobs.js`). A notification when a job ends or needs a yes, unless
  the office is in front. Clicking it opens that job. The computer does not
  fall asleep while a job works. Both have a switch in the menu.
- **Closing and quitting.** Closing the window keeps the office in the tray.
  Quitting with a job running asks first. Opened again within 10 minutes, the
  office takes the job up where it was.
- **Window** (`store.js`). Opens where it was, unless that screen is gone.
- **An office that stops** is started again behind the open window, up to three
  times in ten minutes; after that the app asks.

Notifications on a Mac need an app macOS can identify, so an unsigned build may
show none; the Dock icon bounces instead.

## Updates

`updater.js` looks at the published GitHub Releases when the app opens and
every six hours, and **Check for updates…** in the tray menu looks right away.

- **Windows, Linux AppImage, signed Mac:** the update downloads in the
  background, then the app asks once: **Restart now** or **Later** (installed
  on the next quit; the tray menu keeps **Restart to update**).
- **Mac without a Developer ID:** the app asks before downloading, checks the
  disk image against the release's sha512, then closes and opens it.
- **The .deb** does not update itself.

`scripts/smoke-update.mjs` updates a real installed app to the build in
`dist/`. The workflow runs it on every system.

## Building

Installers are built by `.github/workflows/desktop-installers.yml`, one job per
system, and attached to the run as artifacts. Run it from the Actions tab, or
push a `desktop-v*` tag. It also runs on pull requests that touch `electron/`.
A version tag (`v1.2.0`) also puts the installers on a draft GitHub Release;
see [docs/RELEASING.md](../docs/RELEASING.md).

On your own machine, for that machine's system:

```
cd electron
npm ci                # Node 22.12 or newer
npm run dist:mac      # or dist:win, dist:linux
```

`scripts/prepare.mjs` does the work before packaging: builds the UI, copies
the files listed in `app-files.json` into `app-files/`, downloads a
[python-build-standalone](https://github.com/astral-sh/python-build-standalone)
Python, checks it against that release's SHA256SUMS, and installs
`requirements-desktop.txt` into it. `scripts/smoke-office.mjs` then starts the
staged office with that Python and checks it answers. After packaging,
`scripts/smoke-app.mjs` opens the built app and checks its first window appears.

`npm start` runs the app from this checkout with the Python already on your
machine.

## Not done yet

- **Signing.** Off until the owner adds the certificates as repository
  secrets (list in [docs/RELEASING.md](../docs/RELEASING.md)); each system
  starts signing by itself once its secrets exist. Until then the Mac app is
  ad-hoc signed and the Windows installer is unsigned, so the first open
  shows the system's unknown-developer step (Mac: right-click the app and
  choose Open, or System Settings, Privacy & Security, Open Anyway; Windows:
  More info, Run anyway).
- **Updates on Mac by themselves** need a signed build; macOS refuses to
  replace an app that has no Developer ID. Until then the Mac app downloads
  the new disk image and the member drags it into Applications.
- **Linux.** AppImages need FUSE 2 (`libfuse2` on Ubuntu 22.04 and later).
