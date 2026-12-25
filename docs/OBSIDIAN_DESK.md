# Obsidian.Computer and this office

[Obsidian.Computer](https://obsidian.computer) is a desktop in the browser. When this office runs on
the same computer, the desktop can use the office's AI, so nobody has to give a web page a key, and
can save an app made there as a project folder here. It can do nothing else.

## Connecting

Press Connect on the desktop. It shows a code. The same code appears in the office's approvals: say
yes there. Take it away again in Settings > Account > Desktops, or from the desktop.

## The routes (`desk.py`)

| Call | Does |
|---|---|
| `GET /desk/hello` | `{ office, name, version, desk: 1, paired }` |
| `POST /desk/pair {code}` | puts the question in the approvals; `{ id }` |
| `GET /desk/pair?id=` | `{ state: waiting, yes, no or gone, key? }`; the key is given once |
| `DELETE /desk/pair?id=` | the desktop stopped waiting |
| `DELETE /desk/pair` | forgets this desktop |
| `GET /desk/brains` | the AIs that are set up and answering, their models, and `where`: `computer` or `cloud` |
| `POST /desk/chat {brain, model, messages}` | a stream of `text`, then `end` with `cut`, or `error` |
| `POST /desk/apps {name, about, code, can}` | a new folder in the work folder; `{ folder }` |
| `GET /desk/apps/status?folder=` | how a sent app is doing: `{ state: saved, building, waiting, live or failed, url?, canister?, message? }` |

The last five need the key, in `X-Obsidian-Desk`.

## What keeps it small

- **Its own door.** The desktop's addresses are in `desk.ORIGINS`, not in `_app_origins`: an address
  there may open a terminal. Every other route refuses the desktop, with or without its key.
- **This computer only.** The caller must be on loopback, name `localhost`, and not come through a
  proxy. A hosted office has no such door. Neither does one in Docker, whose callers are not on loopback.
- **A person says yes**, once per browser, to one question at a time. Only a hash of the key is kept
  (`desks.json`), and the key works only from the address it was given to.
- **Words only.** A chat has no tools, no folder and no files. At most three run at once, and one stops
  when the page goes away.
- **It cannot put anything online.** It may ask how an app it sent is doing. Building, spending and
  deploying start in the office and are agreed to there ([ICP_APPS.md](ICP_APPS.md)).
- An app never replaces a folder, and its name becomes letters, digits and dashes.

## Which AIs are lent

The ones reached over HTTP (Ollama, LM Studio, Claude, OpenAI, Gemini, Groq, OpenRouter, another
address), which are offered no tools; and Claude Code, started with `talkOnly`: no tools, no MCP, none
of the person's settings or memory. It reports what it loaded, and is stopped unless that is nothing.

Codex, the Gemini command line and Hermes are left out. Codex does not report what it loaded, so the
promise could not be checked. Gemini's command line edits files and cannot be told not to. Hermes is an
agent with tools of its own.

## Settings

- `CAFRESOHQ_DESK=0` turns it off.
- `CAFRESOHQ_DESK_ORIGINS=http://127.0.0.1:4183` adds addresses, for development.

## Not done yet

A saved app is a folder, not yet a project in the Projects view: that list belongs to the open office
page, which writes the whole of it back. Add the folder there, or pick it on Home with Choose a folder.
