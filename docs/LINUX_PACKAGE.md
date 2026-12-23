# CafresoHQ as part of a Linux system

`packaging/linux/` makes a `.deb` for Cafreso Linux, Ubuntu and Debian. Once
it is installed, each person's office starts with the computer and runs as
that person. The AppImage (`electron/`) is the other way to have CafresoHQ on
Linux: a desktop app that runs while it is open.

## Install

```
sudo apt install ./cafresohq_1.0.0_all.deb
cafresohq open
```

The person who installs it gets an office that starts with the computer. Other
accounts get theirs when they sign in, or at start-up after
`sudo cafresohq enable NAME`. `cafresohq disable` turns your own off, and it
stays off through upgrades. Removing the package keeps everyone's files.

`cafresohq help` lists the rest: `status`, `start`, `stop`, `restart`, `logs`,
`port`.

## Where things are

| What | Where |
|---|---|
| The office's program, read-only | `/usr/lib/cafresohq` |
| The command | `/usr/bin/cafresohq` |
| The service, one per person | `/usr/lib/systemd/user/cafresohq.service` |
| Settings for everyone | `/etc/cafresohq/office.env` |
| One person's settings, which win | `~/.config/cafresohq/office.env` |
| The office's own files | `~/.cafresohq` |
| The Library | `~/Storage/Library` on Cafreso Linux, else `~/Documents/CafresoHQ` |
| The log | `cafresohq logs` (the system journal; `~/.cafresohq/office.log` without systemd) |

## Port

The office takes 8787, or the next free port up to 8806 when another account
or program has it, and goes back to the same one next time. ai.cafreso.com
finds 8787 and 8788 by itself; any other port is typed once in its custom port
field. `cafresohq port` prints the port. `CAFRESOHQ_PORT` in the settings
fixes it, and then the office waits for that port instead of moving.

## Who can reach it

The office listens on `127.0.0.1` and answers only the account it runs as
(`CAFRESOHQ_SAME_USER_ONLY`, set by the package). Without that second part,
every account on the computer could use everyone else's office, terminal
included. Under WSL it is off, because the Windows browser arrives as root.

The service never runs as root. It sets no `NoNewPrivileges` and no system
call or namespace limits, because agents act as the person, including through
`sudo` or `pkexec` when that person allows it, and the agents' sandbox makes
its own namespaces.

## Desktops without systemd

The member containers of Cafreso Linux have no systemd. There
`/etc/xdg/autostart/cafresohq-office.desktop` runs `cafresohq session` at
sign-in, which keeps the office running for that desktop. With systemd that
entry does nothing.

## Build

```
npm ci
python3 packaging/linux/build_deb.py            # dist/cafresohq_<version>_all.deb
```

It works on a Mac too, with no Debian tools. The files come from
`electron/app-files.json`, the same list the desktop installers use, so a new
Python module is added in one place. On a version tag the
**desktop installers** workflow puts the package on the draft release.

## Not included

- **Hermes.** The package does not install or start it. The office uses the
  AIs it finds: Claude Code, Codex, Gemini, Ollama, LM Studio, or a Hermes
  gateway already running.
- **Automatic updates.** Installing a newer `.deb` updates the office and
  restarts it. `apt upgrade` would need a Cafreso package repository.
- **An `.rpm`.** Cafreso Linux is Ubuntu, so there is none.
