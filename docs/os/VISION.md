# CafresoHQ OS: the vision on one page

**CafresoHQ is the place where one person runs a whole team of AI coworkers, safely, on a computer that is theirs.**

Other tools give you one agent in a chat box, or a cloud sandbox you rent by the minute. CafresoHQ gives you an office: coworkers with names, memory and skills, each working in a room of its own on a Cafreso Linux computer, with a wallet of its own on the Internet Computer, and with you as the only one who can let anything out.

## Three ideas carry everything

1. **Rooms.** Every job gets its own throwaway Cafreso Linux computer, with a copy of your project inside. The coworker is root in there and can install, build, break and retry without asking. A room saves a restore point before each job, so the whole computer can be rewound, not just the files.
2. **Doors.** You are asked only when something would leave a room: keeping changes in your real files, putting something online, sending a message, spending money, changing your real computer. Eight kinds of door, one card, the same words everywhere, on desktop and phone. No coworker and no part of the software can answer a door. Money is always asked.
3. **One desktop.** HQ opens as a desktop, not a web page: a Home that shows who is working and what needs you, apps in windows, a dock with five places (Home, Work, Library, Build, Settings), one bar to ask for anything (Ctrl or Cmd K), and one list of everything that happened. On Cafreso Linux it is the home screen. On a phone the same apps open one at a time.

## What you can do that you cannot do elsewhere

- **Run many coworkers at once**, on any AI: your own GPU through LM Studio or Ollama, the Cafreso GPU, Claude Code, Codex, Gemini, OpenRouter. Each AI tests itself, and a job hands over to the next one when its AI goes down.
- **Watch and take the wheel.** See any coworker's screen live. Press Take over to pause it and drive, then hand back. Watching never lets you type by accident.
- **Keep or Throw away.** A finished job shows what changed, its test results and a short recording. One press keeps it, one throws the room away.
- **Give a coworker a wallet, with limits you set.** Its own canister on the Internet Computer holds its keys by threshold signing, so no key ever sits on a disk. Limits per trade and per day are enforced on chain, not by trusting the app. Crypto first; stock tokens only where the law allows.
- **Put an app online in one yes.** What a coworker builds in its room goes to the Internet Computer through the Online app, and shows up on your Obsidian.Computer desktop and in BankingBrave where it belongs.
- **One Library, and you can see inside it.** Every fact says who wrote it, in which job, and which jobs were told it. Change it, forget it, give it to someone else, or put back what a coworker changed. Any AI can write in it, and what is known stays when you switch AI.
- **Build.** One place for a project: its files, how it looks, who works on it, what coworkers know about it, and putting it online.

## What we will not do

- Handle a member's keys, sign-ins or money.
- Let a coworker approve itself, or reach the office from inside its room.
- Show an id, a port number or a stack trace on screen. Plain words, and "coworkers", never "agents".

## How it looks and feels: Daylight

Warm paper and dark ink, one orange accent for the thing to press. Colour means state and nothing else: green is working, amber needs your yes, red stopped, violet is on the Internet Computer. Rounded, calm, quick: nothing moves for longer than a blink unless a coworker is alive behind it, and then it breathes. Lights down at night. The pixel office that people know stays, as an app on the new desktop.

## How it is built

A small kernel (`cos/`) with an event bus, doors and a route table; ten pieces that plug into it and never into each other's insides; one shell (`cos_ui/`) where each piece is an app. The new desktop opens first on your own computer. The old office keeps working unchanged beside it, under Settings, and a switch there makes it open first instead; a hosted office still opens the old one. Old pages go only after the new desktop has been tried on a real machine. Contracts: `docs/os/CONTRACTS.md`.
