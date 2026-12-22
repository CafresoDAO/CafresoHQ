# Computer tools

What a coworker may do on the machine the office runs on: files, commands,
programs, packages and desktop settings. Built for Cafreso Linux, for every brain.

| File | What it is |
|---|---|
| `os_tools.py` | The 13 tools, the rules, the record |
| `os_sandbox.py` | The cage each command and file operation runs in |
| `os_mcp.py` | The same tools over MCP, for brains that speak it |
| `scripts/test_a_coworker_uses_the_computer_inside_the_lines.py` | Real attempts to get out |

## The rules

| Does it now | Asks the person first | Never |
|---|---|---|
| Look at files in the folders the owner opened | Change, move or create files outside its working folder | Open hidden folders in the home folder: sign-ins, keys, browser profiles, start-up files |
| Create, edit and move files in its working folder | Move anything to the Trash | Delete for good |
| Run commands there, with no network | Run a command online, or one that plainly deletes | Reach the office, the home network or the desktop's own sockets, even when online |
| List programs, describe the machine | Quit a program, install a package, change a setting | Run as root without the person's own password |

The card shows the real command, text or list of files. What runs is what was
shown, and only while the coworker is still waiting. "Obvious deletes" is a
courtesy pattern and easy to dodge; the cage is the real limit.

The working folder is the project the coworker was given, or `~/Workspace`.

A command in a Home job (`workbench.py`) runs in the same cage, after its yes,
and may reach public websites. On a Mac it runs in macOS's own sandbox, under
the same limits. On Windows, an older Linux kernel or an office running as root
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

## How a brain reaches it

- **Any brain:** the `[COMPUTER: tool]` marker, for coworkers with computer access.
- **Claude Code:** the office passes `os_mcp.py` and turns Claude's own file and shell tools off.
- **Anything else with MCP:** run `python3 os_mcp.py` with `CAFRESOHQ_HQ_URL`, and `CAFRESOHQ_API_KEY` if there is one.
- **HTTP:** `POST /os/call {tool, args, agent, cwd}`, then `GET /os/result?id=` while it says `pending`.

## Limits worth knowing

- **Codex and Gemini still use their own tools.** Codex has its own sandbox, which can read the
  whole home folder. Gemini runs with no sandbox. Neither goes through these rules yet.
- A command can see that a path exists, change the mode or date of a file its account owns, and
  use processor, memory and disk until its time is up.
- Where the kernel refuses new namespaces and is older than 6.12, a command can stop other programs
  in the same account. It still cannot read them.
- Files a coworker writes can be run later by the person, outside the cage. Look before running them.
- No localhost inside the cage, so a local dev server or `dfx start` does not work there.
- npm and pip packages are for coworkers only. `apt` needs `pkexec`, which a Cafreso Linux container
  does not allow, so it is refused there.
