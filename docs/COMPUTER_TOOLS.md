# Computer tools

What a coworker may do on the machine the office runs on: files, commands,
programs, packages and desktop settings. Built for Cafreso Linux, for every brain.

| File | What it is |
|---|---|
| `os_tools.py` | The tools, the rules, the record |
| `os_sandbox.py` | The cage each command and file operation runs in |
| `os_root.py` | Full control: runs root commands on a Cafreso Linux desktop |
| `os_views.py` | What the person can open on the Computer page |
| `os_chain.py` | Looking things up on public blockchains |
| `os_mcp.py` | The same tools over MCP, for brains that speak it |
| `scripts/test_a_coworker_uses_the_computer_inside_the_lines.py` | Real attempts to get out |

## The rules

| Does it now | Asks the person first | Never |
|---|---|---|
| Look at files in the folders the owner opened | Change, move or create files outside its working folder | Open hidden folders in the home folder: sign-ins, keys, browser profiles, start-up files |
| Create, edit and move files in its working folder | Move anything to the Trash | Delete for good |
| Run commands there, with no network | Run a command online, or one that plainly deletes | Reach the office, the home network or the desktop's own sockets, even when online |
| List programs, describe the machine | Quit a program, install a package, change a setting, open something on the desktop | Run as root, except with full control (below) |

The card shows the real command, text or list of files. What runs is what was
shown, and only while the coworker is still waiting. "Obvious deletes" is a
courtesy pattern and easy to dodge; the cage is the real limit.

The working folder is the project the coworker was given, or `~/Workspace`.

A command in a Home job (`workbench.py`) runs in the same cage, after its yes,
and may reach public websites. On a Mac it runs in macOS's own sandbox, under
the same limits. On Windows it runs as a limited account of its own
(`os_sandbox_win.py`) once the person has turned that on, which takes an
administrator's yes. Without that, or on an older Linux kernel or in an office running as root,
there is no cage, and the question says the command has the person's own access.

## Switching it on

On by default where `/etc/cafreso-release` exists. `CAFRESOHQ_OS_TOOLS=1` or `0`
decides anywhere else. It needs Linux with Landlock version 3 (kernel 6.2), and
version 4 (6.7) for online commands. It refuses to run as root. If the machine
cannot hold the cage, the tools stay off and `GET /os/tools` says why.

When on, the older `FILE_*` tools keep to the same private-folder rule, and the
older `BASH` tool is closed.

To tighten it, write `os-policy.json` in the office's state folder. Each group
(`files`, `commands`, `programs`, `packages`, `settings`) can be `"ask"` or
`"off"`. Nothing in it can loosen a rule. Every call is recorded beside it in
`os-audit.jsonl`.

## Switching access off

Computer access is a switch for each coworker, in Settings. The page stops offering the tools, and the office
refuses too: it reads the saved roster on every call, so a page that is out of date, or a request answered after the
switch, changes nothing. Full control is taken back and what the coworker left running stops. The roster is saved a
moment after the switch is pressed, so the office looks again for five seconds before it refuses. A caller whose name
is not on the roster, such as your own MCP program, is not judged by it, and neither is a job you start on Home.

## Full control

On a Cafreso Linux desktop a coworker can also have root: `run_as_root`, system packages with `apt`, and
programs that keep running, such as the server for an app it is building. The person says yes once for each
coworker. That lasts until they press "Take it back" on the Computer page, which also stops whatever that
coworker left running. `"root": "ask"` in `os-policy.json` asks every time, and `"off"` removes it.

The office never runs as root. `os_root.py` does, on the desktop, and the office reaches it at
`~/.cafresohq/root.sock`. A Studio office sits in its own container and shares only the home folder, so this
is also how it changes the desktop the person sees. The helper answers one account, which on Cafreso Linux can
already use `sudo` without a password. Cafreso Linux starts it with the desktop:

    sudo -n python3 -I os_root.py --serve --for "$(id -u)"

Nothing starts it anywhere else, so a coworker on a Mac, Windows or ordinary Linux computer has no root.

Two things stay shut to a root command, by Landlock: hidden folders in the home folder (with the office's own
records), and the office's port, so a command cannot answer its own approval card. **This is a guard rail, not a
wall.** Root can change a program the person runs later, and that program runs outside the guard. Give full
control only to a coworker you would let use your keyboard.

Also worth knowing:

- Files root makes in the coworker's folder are handed to the person when the command ends.
- Plain `apt` commands (names and everyday flags) are run by the helper outside the guard, because `dpkg` has to
  change `/` itself. A local `.deb` or an unusual option stays inside it, and may fail.
- New things cannot be made directly in `/` or in the home folder itself. `/opt`, `/srv` and the working folder are fine.
- It needs Landlock version 4 (kernel 6.7).
- Installed packages last as long as the desktop's container. A new Cafreso Linux image starts clean, and only the
  home folder carries over.

## What a coworker is told about it

A coworker with access is told, before each job, what computer it has: Cafreso Linux and its version, what is
installed, what works without asking, whether it has full control or can ask for it, and the apps on the
desktop. `OsTools.about()` writes it from the machine as it is at that moment, so it never promises root or a
screen that is not there, or anything the owner switched off. `GET /os/tools?agent=<name>` returns it as
`about`; the office puts it in the coworker's brief, `os_mcp.py` sends it as the server's instructions, and a job
on Home gets a shorter form. A coworker without access is told that the computer exists and who has it.

`open_on_desktop` opens an app from the menu, a document, a folder or a web page on the person's screen. It
always asks. It opens no scripts, launchers or local web pages, and the app does not get the office's keys. It
is offered only where the office runs on the desktop itself. A Studio office has its own container and no screen,
so there `show_person` does this job.

## The Computer page

Every use of a tool leaves a record: who, what, and what came back. The Computer page follows the newest one,
and shows a file as it is now, a picture, a command's words or a link to a running app. "See it" beside a
coworker's message opens that record (`#computer/<record>`). `show_person` lets a coworker put something there
on purpose. A web page a coworker built (`.html`) opens there as a working page, with the files beside it, after a
click on "Show the page". It runs in a closed frame that cannot reach the office, and needs no server. The newest 300 are kept in `os-views` in the office's state folder.

## Blockchains

`blockchain_lookup` reads balances, transactions and canisters on the Internet Computer, Bitcoin, Ethereum, Base
and Arbitrum. It holds no keys and cannot send. It asks one public server for each network (`SERVERS` in
`os_chain.py`; `CAFRESOHQ_CHAIN_<NETWORK>` changes one), and does not check the answer against the chain's own proofs.
Payments still go through the HQ wallet, where the person approves each one. For building, Cafreso Linux ships `dfx`,
Foundry and Bitcoin Core, and `run_as_root` can run local chains with them.

## How a brain reaches it

- **Any brain:** the `[COMPUTER: tool]` marker, for coworkers with computer access.
- **Claude Code and Codex:** the office passes `os_mcp.py` and turns their own file and shell tools off.
- **Anything else with MCP:** run `python3 os_mcp.py` with `CAFRESOHQ_HQ_URL`, and `CAFRESOHQ_API_KEY` if there is one.
- **HTTP:** `POST /os/call {tool, args, agent, cwd}`, then `GET /os/result?id=` while it says `pending`.

## Limits worth knowing

- **Gemini still uses its own tools.** It edits files in its folder, has no shell, and does not go
  through these rules yet.
- A command can see that a path exists, change the mode or date of a file its account owns, and
  use processor, memory and disk until its time is up.
- Where the kernel refuses new namespaces and is older than 6.12, a command can stop other programs
  in the same account. It still cannot read them.
- Files a coworker writes can be run later by the person, outside the cage. Look before running them.
- No localhost inside the cage, so a local dev server or `dfx start` does not work there.
- npm and pip packages are for coworkers only. `apt` goes through full control on Cafreso Linux, and elsewhere
  through `pkexec` with the person's own password.
