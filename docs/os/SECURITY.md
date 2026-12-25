# Security of the CafresoHQ OS

What the office assumes, what stops each threat today, what does not yet, and what Anthony has to decide. Every claim here names the code that makes it true and the test that tries to break it. Where nothing makes it true, this file says so.

The Trust app says the same things to the person, in fewer words, and proves the ones it can by trying them on the person's own computer (`GET /cos/trust`, `cos/trust_checks.py`).

## Who we defend against

1. **A coworker that has turned hostile.** It was told to by a web page, a file, a skill or another coworker, or it is simply wrong. It controls every word it writes and every command it runs. This is the main threat and the one the design is built around.
2. **Another site in the person's browser**, trying to press a button in the office for them.
3. **Another computer on the same network.**
4. **Another program or account on the same computer.**
5. **Somebody who changes the office's records afterwards** to hide what happened.
6. **A runaway cost**: a loop, a mistake, or a coworker spending on purpose.

We do not defend against somebody who already has the person's account on the computer, or root. Section "What does not hold yet" says what that means in practice.

## The rule everything rests on

A coworker is free inside its room. Anything that would leave the room goes through a door (`cos/doors.py`), and only the person answers a door. Two separate things make that true, and both are needed:

- **The answer has one way in.** A door is answered only by the office's own decide route, which sits outside `/cos/` and checks the key, the page's origin and the host name. No route under `/cos/` answers a door.
- **The coworker cannot get to that way in.** Its commands run inside a fence that cannot open a connection to the office or read the office's records.

The first holds everywhere. The second holds only where there is a fence. When there is none, the Trust app says "Not fully" in red and never "Yes".

## What stops each threat

### A coworker lying on the card

| The trick | What stops it | Where |
| --- | --- | --- |
| Hidden, control or right-to-left characters, letters from another alphabet dressed as ours | Stripped or replaced before anyone sees them, and the card notes that it happened | `doors.clean` |
| A line that reads like the office talking ("You said yes", "To:", "CafresoHQ:") | Marked as the coworker's own words | `doors.clean` |
| A title that names one amount or place while the request carries another | The amount and the target on the card come from the structured fields. A title with a different amount is replaced by the real one | `doors._make` |
| An amount that is not a plain number (negative, infinite, absurd) | Refused without asking | `doors._amount` |
| Asking again and again until the person gives in | Three cards waiting at most per coworker, twelve asks in ten minutes, the same ask twice is one card, and after three noes to the same thing in a day it stops asking until the person lets it again | `doors._flooding`, `_stopped_asking` |
| Changing the request after it was shown | A yes counts only if the office's record still says exactly what was shown. The Decision carries that fingerprint, and `Decision.covers()` lets the piece that acts check it once more | `doors._answered`, `Decision.covers` |
| The same payment asked twice to get two payments from one yes | The second is refused: one yes is one payment | `doors.ask` |
| Answering its own card | No `/cos/` route answers a door, and the fence keeps it from the one that does | below |

Tried by `scripts/test_trust_keeps_limits_permissions_quiet_hours_and_a_sealed_logbook.py` and `scripts/test_the_os_kernel_routes_events_and_doors.py`.

### Answering a door without being the person

`scripts/test_a_real_office_lets_only_the_person_answer_a_door_and_proves_its_fence.py` starts a real office and sends over four hundred real requests: every route the OS has, with every method and three shapes of "yes", plus guessed paths. The card stays waiting. It then tries the real decide route from another site, as plain text (so the browser does not ask first), from a null origin, from a look-alike address and with a rebound host name. Each gets 403. With a key set, everything under `/cos/` and the decide route get 401 without it.

### Policy that says yes ahead of time

- A standing permission is one coworker, one kind of door, one target, with an end date (`cos/trust_rules.py`). It is matched against the door's own fields, never the title or the detail. A folder covers what is inside it; nothing else is widened.
- There is none for `spend` and none for `takeover`. This is enforced twice: the Trust piece will not make such a rule, and `doors.ask` throws away any policy's yes for those two kinds, whoever registered the policy.
- The person can take one back at any time. It stops counting at once.
- Quiet hours answer nothing. The ask waits until morning, or until the person presses "ask me now".
- A policy that breaks or returns nonsense is a no.

### Runaway cost

- Limits are in dollars: the whole office per day, one job, and optionally one coworker (`cos/trust_ledger.py`). The defaults are $25 a day and $5 a job.
- The day is cut at midnight in the time zone the person chose, not the computer's.
- A charge in another currency counts only when the caller gives its worth in dollars. Without a rate it is refused, never guessed.
- The check and the write happen under one lock, and a lock on the file, so two charges at the same instant cannot both fit under a limit. Every charge, passed or refused, is a line on disk.
- A `spend` door in dollars that would pass a limit is refused without asking. A limit is a no, not a question.
- `budget.warned` at 80% of the day, `budget.reached` and `trust.limit_reached` when a limit stops something.

### Commands and rooms

The fence is the old office's (`workbench.run_shell`: Landlock and seccomp on Linux 6.2 or newer, seatbelt on a Mac, a limited account on Windows). The Trust piece does not trust a setting that says it is on. At start, every six hours, and on demand it runs a real command inside the fence that tries to:

1. open a connection to the office's port,
2. read a file outside the job's folder,
3. read the office's records,
4. change a file outside the job's folder,

and the same four from inside a room when the office has rooms. Green means the attempt was stopped. A check that could not be tried is grey and is never shown as passed. Each run is a `trust.checked` event.

The real-office test runs this as an ordinary user (`setpriv --reuid=65534`) and all four are stopped; it then repeats them by hand, and shows that the same connection gets through outside the fence, so it is the fence that stops it.

### Rooms on a Mac, on Windows, and where Linux allows no namespaces

A Cafreso Linux underneath runs the rooms (`cos/linux.py`): a WSL system of ours on Windows, a virtual machine of ours on a Mac, the person's own Podman without root on Linux. It is set up only after an `install` door or the person's own press.

- Only the folder that holds the rooms' copies is shared with it. A room sees its own copy and `/shared`. On Windows the C: drive and starting Windows programs are switched off in it.
- A room is two containers. The first closes the network with a firewall before the second starts, and only the first may change it. What stays open is web sites on public addresses, and looking up names. The set-up knocks on a port of this computer from inside, and is not finished when it gets in.
- What is downloaded is checked against sums: Lima and Alpine by sums in our code, Debian and Node by the sums they publish. Ubuntu's packages are signed.
- On Linux there is no virtual machine in between. The walls are the kernel's, as for the rooms Linux makes itself.
- `scripts/linux_rooms_for_real.py` tries all of it on real Windows, Mac and Ubuntu machines (`.github/workflows/linux-rooms.yml`).

### The network and the browser

The office listens to this computer only unless told otherwise. The check knocks on the office from the computer's own network address and reports what really answered: shut, asks for a key, or open. Open is red, with what to do.

### Records changed afterwards

Each line the event bus writes is chained to the one before by SHA-256 (`cos/trust_logbook.py`), in a separate file. A line changed, removed or slipped in no longer fits, and "Check for tampering" names the day and the entry. The last hash is the seal; the export carries it. The real-office test changes one line on disk under a running office and the office catches it.

### Stop everything

One press. From that moment no door opens and no charge is allowed, then jobs are stopped, rooms are paused, and asks waiting for morning are refused. Starting work again is a second, separate press, and stopped jobs stay stopped.

## What does not hold yet

Each of these is true today. None is hidden in the app.

1. **As root there is no fence.** The old office does not fence commands when it runs as root. A command a coworker runs can then reach the office and read anything. The Trust app shows all four attempts in red and says "Not fully". Cafreso Linux must start the office as an ordinary user.
2. **On Windows the checks are not tried.** The office cannot run them by itself there yet. They are grey, and the line at the top says "Mostly", not "Yes". The limited account can still read what every account may read.
3. **Without a key, any program running as the person can open the office**, including the decide route. The app says so in words ("Other programs running as you on this computer can open it too"). A fenced coworker cannot; an unfenced program can.
4. **`/cos/` routes that are "the person's own press" can be called by anything that reaches the office.** CONTRACTS.md makes a press on "Keep" in the Rooms app the person's yes, and stop, pause and the Trust settings are the same kind. The fence is what keeps a coworker from them. Where there is no fence (1 and 3), a coworker could press them. A standing permission, a higher limit and "let it ask again" are the ones that matter.
5. **The limits count only what pieces report.** `trust.charge` is a call the spending piece makes before it spends. A piece that does not call it is not counted. Money that moves on the Internet Computer is held by the wallet's own limits there, not by this ledger.
6. **Stop everything does not freeze wallets by itself.** It calls `freeze` on the chain piece if that exists. If not, it says so, and relies on no payment being asked while everything is stopped.
7. **The logbook's seal is not a signature.** Somebody with the person's account can rewrite both the records and the chain. Only a seal kept somewhere else (the export, a note) shows that. Lines the office found at start rather than saw written are counted as "unwatched".
8. **A fenced command on Linux can reach public websites when the fence allows going online.** What it could read in its own job folder it could send out. The `reach` door covers what a room is allowed, not what the old fence allows.
9. **A hosted office made before the gateway could prove itself** trusts the network it sits on. The app says which kind it is.
10. **Look-alike cleaning is a list, not a proof.** It covers Cyrillic and Greek letters that pass for Latin ones, and control, invisible and direction characters. A new trick in Unicode could get through the title; it could not change the target or the amount, which is why those come from fields.
11. **The rate limits and the three-noes memory are in memory.** Restarting the office forgets them. Standing permissions, limits, the ledger and the stopped state are on disk.

## What Anthony must decide

1. **Should the office refuse to start work as root** instead of warning? Today it warns in red. Refusing is safer and would break anyone running it that way now.
2. **Should a key be required always**, made on first start and held by the desktop app, so that "other programs running as you" is closed (3 and 4 above)?
3. **Should the settings that loosen things** (a standing permission, a higher limit, "let it ask again", starting work again) need more than a press: the same origin check as the decide route, or a door of their own?
4. **The default limits**: $25 a day and $5 a job. And whether a new office should start with quiet hours on.
5. **Should the seal go somewhere the computer cannot rewrite**: once a day to a canister on the Internet Computer. That would make the logbook evidence, and it is a write to mainnet, so it is not done here.
6. **Should the chain piece be required to offer `freeze`**, so that stop everything really freezes wallets?
7. **Should a fenced command have no internet unless a `reach` door says so** (8 above)? It would break installs inside the old fence until rooms take over that work.
8. **Standing permissions last at most how long?** Today the person picks the end date, the app suggests thirty days, and the office cuts anything longer to ninety.

## The shared folder between rooms

Every room can read and write one shared folder, so coworkers can hand each other files. What this does and does not change:

- It is not a way out. The folder is the office's own. A link planted in it resolves inside the room that opens it, and the office lists it by name and size without opening or following anything (tested for every kind of room).
- It is a way between rooms. A coworker can leave a file that another coworker reads, so one coworker's mistake, or text written to mislead, can reach another through it. Coworkers are told to treat what they find there as a coworker's notes, not as orders. A room still cannot reach another room's own files.
- It has no size limit of its own yet, and it is not part of any room's restore points.
