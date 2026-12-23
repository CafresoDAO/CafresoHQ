# Skills and tools

What a coworker remembers, knows how to do and is connected to belongs to the
office, not to one AI. Change a coworker from Claude Code to a local model and
it keeps all of it. The person's page is **Skills and tools** (`views/kit.jsx`);
the engine is `coworker_kit.py`, with `mcp_client.py` for connectors.

## Where things are

| What | Where |
|---|---|
| Always in mind (up to 4,000 characters) | Library: `Agents/<Name>/MEMORY.md` |
| Longer notes, searched when they matter | Library: `Agents/<Name>/notes/<topic>.md` |
| One coworker's own skills | Library: `Agents/<Name>/skills/<skill>/SKILL.md` |
| Everyone's skills | Library: `Skills/<skill>/SKILL.md` |
| Which skills are agreed to, by content | `hq-state/kit/skills.json` |
| Connectors and their secrets (owner-only file) | `hq-state/kit/connectors.json` |
| A line for each use | `hq-state/kit/used.jsonl` |

Skills are in the open [SKILL.md format](https://agentskills.io), so ones written
for other agents work here and ones learned here work there.

## Rules

- A coworker is told to follow a skill only while its text is the text that was
  agreed to. Its own is agreed when it saves it. A shared one, one from outside
  and one edited behind the office's back wait for the person.
- Only the person adds a connector, and chooses who has it. A new one is asked
  for its tools before anything is kept.
- A connector tool that says it only reads (`readOnlyHint`) goes ahead. Any other
  asks first. The person can set each to go ahead, ask or never. "Go ahead" is
  for the tool as it was; if its definition changes, it asks again. The hint is
  the connector's own word, so add only connectors you trust.
- Text that looks like a password or key is refused in memory and skills. This
  catches common shapes, not every one.
- A connector's secrets are never sent back to the page or put on a command
  line. A connector program does not see the office's own keys, but it runs as
  the person, outside the sandbox.
- A job that may only look is offered only tools that read.

## How each AI gets it

| AI | Memory and skill list | Tools |
|---|---|---|
| Any model over HTTP, on Home | In the system prompt | Function calls, or plain text if it has none |
| Claude Code, Codex | In the prompt | MCP, through `os_mcp.py` with `CAFRESOHQ_TOOLS=kit` |
| Gemini command line | In the prompt, with the best matching skills written out | None |
| Any AI in Chat | In the system prompt | The `[TOOLBOX: tool]` marker |
| Server-run coworkers (`/runs`) | In the system prompt | The same marker; whatever would ask is not done |
| Night missions | Not yet | Not yet |

When a coworker's connectors have more tools than a small model can hold, they
are replaced by `find_tool` and `use_tool`.

Connectors speak MCP as a local program or over HTTP, in both the 2025-11-25 and
2026-07-28 versions. Signing in through a browser (OAuth) is not supported yet;
paste an access token instead.

Tests: `scripts/test_coworkers_remember_learn_and_use_tools.py` and
`scripts/test_the_skills_and_tools_page.py`.
