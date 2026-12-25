# Internet Computer apps

An app is a folder in the office. It is made here, or designed in
[Obsidian.Computer](OBSIDIAN_DESK.md) and sent over. Any AI can work on it as an ordinary job. When it is
ready, the office puts it online in a canister of the person's own, after they say yes.

## Setting up, once

The office uses `icp`, the Internet Computer's command line tool, with the identity the person chose:

1. `npm install -g @icp-sdk/icp-cli`
2. `icp identity new me`, then `icp identity default me`, in their own terminal.
3. Add cycles to that identity. A new canister gets up to 2 trillion (`CYCLES_EACH`).

The office never makes, reads, or asks for a key. An identity that needs a password typed each time
cannot be used from the office, because nobody is at that prompt.

## The folder

- `web/` holds finished pages. All of it goes online.
- `backend/` is optional and holds a Motoko program. `README.md` in each new folder says how to build it.
- An app from Obsidian.Computer is one `index.html` in the folder itself. Only that page goes online.

## The routes (`icp_apps.py`)

| Call | Does |
|---|---|
| `GET /icp/ready` | `{ ok, why, network, identity?, principal? }`: can this computer put apps online |
| `GET /icp/apps` | every app, newest first |
| `POST /icp/apps {name, files?, prompt?, driver?, model?, access?}` | a new app, and a job on it if there is a `prompt` |
| `GET /icp/apps/<id>` | `{ state, error, url, canisters, folder, jobId, … }` |
| `POST /icp/apps/<id>/build {prompt, driver, model?, access?}` | another job on it |
| `POST /icp/apps/<id>/deploy` | checks it, then asks; poll the app to follow it |
| `POST /icp/apps/<id>/stop` | takes back a request nobody answered yet |

`state` is `draft`, `building`, `checking`, `waiting`, `deploying`, `live` or `failed`.

A job in an app's folder also gets a `put_online` tool, in every access but Look only. It asks the same
question. Claude Code, Codex and Gemini have it on Ask me first only. On Edit files they run their own loop
without it: press Put online instead.

## What a yes covers

- **What was shown is what runs.** The app is copied to the office's own folder first, and the copy goes online.
- **No script of the app's runs beside the person's identity.** The office writes the project file and
  runs `icp deploy --untrusted`, which allows only finished programs.
- **An app cannot aim at another canister.** Which canister is whose is kept in the office's records.
  A list in the app's folder is ignored.
- **Spending is capped and shown**, with the balance. An update costs nothing from the balance.
- **Nothing is wiped.** It never reinstalls, and a backend change that would break its callers is refused.
- Hidden files, files that look like keys, and links are refused, because everything in `web/` becomes public.
- One yes is for one deploy.

## Trying it without spending

Start a test network with `icp network start -d`, then run the office with `CAFRESOHQ_ICP_NETWORK_URL` and
`CAFRESOHQ_ICP_ROOT_KEY` from `icp network status --json`. The test in
`scripts/test_an_app_goes_online_only_after_a_yes_to_what_was_shown.py` does a real deploy when both are set.

## Not done yet

- A hosted office has no `icp` identity, so it can build apps but not put them online this way.
- An app from Obsidian.Computer is written for `window.obsidian`. At its own address the office adds a
  stand-in: saved data (`store`, kept in that browser), notes and the theme work. The AI, the blockchain, the
  account and paying do not, and say so when used. The question names the ones the app asked for.
- The web host is fetched from GitHub the first time, and checked against a fixed hash.
