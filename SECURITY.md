# Security

CafresoHQ runs AI coworkers on your own computer, so a hole in it matters.
Thank you for telling us about one.

## Report a problem

Please report it privately, not in a public issue:
**[Report a vulnerability](https://github.com/CafresoDAO/CafresoHQ/security/advisories/new)**
(the Security tab of this repository, then "Report a vulnerability").

Tell us what someone could do with it, the steps to see it happen, and your
version and system. Never include real keys, passwords or wallet phrases.

We will confirm we have it, tell you what we found, and say when a fix is out.
We are happy to credit you. Please give us a fair chance to fix it before you
write about it in public, and test only on computers and accounts of your own.

## Which versions get fixes

The newest release. The desktop app offers it when it is out.

## What CafresoHQ promises

- **Only your computer can open your office.** It listens to the computer it runs
  on. A phone gets in through its own encrypted door, after you pair it.
- **A website you visit cannot use your office**, read from it or start a job.
- **A Home job stays in the folder you gave it.** The coworker cannot open or
  change files anywhere else with its file tools.
- **"Ask me first" asks.** Nothing changes and no command runs before your yes,
  and you see the real command or change, not a description of it.
- **Your keys stay put.** They are never sent back to a page, and the office takes
  them out of what a command can see.

Anything that breaks one of these is a security problem we want to hear about.

## What it does not promise

- **Commands on Windows have a sandbox only once you turn it on**, in the question or
  in Settings. Windows asks for an administrator's yes, once. Until then a command you
  say yes to can open and change anything you can, and the question says so. With it
  on, a command can still read what every account on the computer may read, such as
  another drive, and the folders of earlier jobs. Windows' own secure
  connections (its curl, https in PowerShell, .NET, cargo) do not work in it; Node, npm,
  Python and git do. On a Mac, and on Linux 6.2 or later,
  the sandbox is always on. An office running as root has none.
- **Codex on Windows** can read files outside your home folder, such as on another drive.
- **A coworker's work is not checked for you.** It can leave a script or a setting in
  the job folder that does something when you run it later.
- **Full control on Cafreso Linux is a guard rail, not a wall.** A coworker you give it
  to can change anything on that desktop.
- **What you give an AI goes to its maker**, unless the AI runs on your own computer.
- **Other programs on your computer, running as you**, can reach your office unless
  you set `CAFRESOHQ_API_KEY`.

More detail: [docs/COMPUTER_TOOLS.md](docs/COMPUTER_TOOLS.md).
