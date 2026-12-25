# Your own office on this machine, reachable from the Cafreso sign-in

The shell at **https://ai.cafreso.com** is where you sign in (Internet
Identity) and where money moves. The office itself — `serve.py`, the pixel
floor, your coworkers' brains — can run anywhere the shell can reach. On
the fleet that is a container behind the gateway; on your own machine it
is a **Local machine** office the shell finds on `localhost`.

## One command

```
scripts/local_hq.sh install
```

That writes a per-user LaunchAgent (`~/Library/LaunchAgents/com.cafreso.hq.plist`)
that starts `serve.py` at login and restarts it if it dies, then waits for
`/health`. Nothing system-wide, no admin password. `uninstall` removes it;
`status`, `restart` (rebuilds the UI first) and `logs` do what they say.

- Port: the first free one from `8787` to `8796`, picked by the installer
  (Docker Desktop, for one, holds 8787 on some Macs). The shell looks on all
  ten. To choose the port yourself: `PORT=8789 scripts/local_hq.sh install`.
  Outside those ten, type it once in the shell's **custom port** field.
- Started by hand (`sh Start-CafresoHQ.sh` or `python3 serve.py`) with no
  `PORT`, the office does the same, goes back to the port it had last time, and
  a second start opens the office that is already running (`first_run.py`).
- State: `<repo>/hq-state` by default (`CAFRESOHQ_HQ_STATE_DIR` to move it).
  The roster, tasks and chat live in the browser's storage for the shell's
  origin, so the same office looks the same from ai.cafreso.com every time.
- The script probes `127.0.0.1`, not `localhost`: `localhost` resolves to
  `::1` first, and a Docker port forward on the IPv6 side answers nothing
  for a port it holds. Browsers fall back to IPv4 when `::1` refuses, so the
  shell still finds the office; a script has to ask the right address.

- PATH: launchd does not hand an agent your shell's PATH. The script
  builds the office's PATH from where `claude`, `codex`, `gemini`, `hermes`,
  `node` and `python3` are found at install time, `~/.local/bin`, and your
  login shell's PATH — the first install here gave the office only
  Homebrew and system dirs, and the front desk reported every CLI as not
  installed. Re-run `install` after moving a CLI.

- Port memory: after `PORT=8789 … install`, a bare `status`, `restart` or
  `logs` reads the port from the installed LaunchAgent.
- The office's default brain is Hermes's managed model through the
  gateway tunnel. If that host is down, the front desk itself goes quiet
  (the log says `gateway connect failed`): pick Claude Code or a local
  brain as the default in Settings until it is back.
- A Claude session that has expired reads *sign in again* on the front
  desk (the CLI's own `auth status` says so, whatever file is on disk);
  the card's button runs `claude auth login` for you.

## Connecting, once

1. Sign in at https://ai.cafreso.com → **HQ**.
2. Choose **💻 Local machine**. The shell probes for the office; on a custom
   port, type it in the field and press **Connect**.
3. Chrome, Brave and Edge (138+) ask once for **Local network access** for
   ai.cafreso.com → **Allow**, then **Re-check**. The shell says *Local HQ
   detected* and opens the floor.

The shell embeds `http://localhost:<port>/hq.html`; Chromium-family
browsers treat `localhost` as a secure origin even from an https page.
**Safari does not.** For Safari, install mkcert once (`brew install mkcert
&& mkcert -install` — yours to run, it adds a local CA to your keychain);
`serve.py` then issues a browser-trusted `https://localhost` cert on its
own at the next start, and the shell probes https first.

## Your phone

In the office, open **Settings → Account → Phones** and press the button to show
a code, then scan it with the CafresoHQ app. The phone and this computer must be
on the same network. The code works once and lasts five minutes.

- The phone does not use the office's normal port, which stays on `localhost`.
  It gets its own, `8790` (`CAFRESOHQ_PHONE_PORT` to move it), which is open only
  while a phone is connected or being connected, speaks only https, and answers
  only what the app needs: the floor, jobs, questions waiting for a yes, and
  reading the Library. It never reaches the terminal, tools or files.
- The code carries the fingerprint of the office's certificate, so the phone
  refuses any other computer that answers at that address.
- **Remove** in the same panel ends a phone's access at once.
- Your firewall may ask once whether Python may accept connections.

## What the office can reach from here

`serve.py` on your Mac sees your local brains directly: the Claude Code,
Codex and Gemini CLIs you are signed into, Ollama and LM Studio on this
machine, and the Hermes gateway through its tunnel. That is the one office
that can seat all of them at once (a cloud office cannot see LM Studio on
your desk). The hall (`AGENT_MARKETPLACE.md`) works from here as well: this
office's worker key is in `hq-state/market/worker-key.json`.

## Verified 2026-09-12

`scripts/local_hq.sh install` on this Mac (port 8789), `/health` answering
`status: ok` with `Access-Control-Allow-Origin: https://ai.cafreso.com` to
the shell's probe, the lit office rendering from the LaunchAgent's serve.py
in a headless browser, and `scripts/test_the_local_office_answers_at_the_door_the_shell_knocks_on.py`
pinning the LaunchAgent's shape, the port refusal, the loopback probe and
the uninstall. **Not verified by me:** the sign-in itself and the Connect
click at ai.cafreso.com — those need your Internet Identity.
