# CafresoHQ for Apple Watch

The whole CafresoHQ building on your wrist, drawn with the desktop office's own pixel art (`assets/px`): the same sign, rooms, desks and people. Turn the crown to ride from the rooftop to the street. Everyone is drawn where they really are, as the character they are on the desktop.

| Rooftop and CEO floor | The rooms | Library and lobby | A coworker | Every mood |
|---|---|---|---|---|
| ![](docs/penthouse.png) | ![](docs/rooms.png) | ![](docs/lobby.png) | ![](docs/detail.png) | ![](docs/moods.png) |

## The building

- **Rooftop.** The sign, and a LIVE lamp that is lit only while someone is really working.
- **CEO floor.** The CEO at the big desk, with the corkboard, bookshelf and arcade machine. Whoever needs a yes or no is standing at the desk, and you answer with **YES** or **NO** right there.
- **Rooms.** One per coworker, two to a storey, numbered in the order you hired them. At their desk they face the monitor while a job runs, throw their arms up when it finishes, hang their head and sweat when stuck, and stand by with the lights down when nothing was asked today. A note on the wall says which. If they are elsewhere, the room says where.
- **Library.** How many notes the team filed today, and the newest one.
- **Lobby.** The brick front, the awning over the doors, the meeting room door and the water cooler, with whoever is between jobs holding a mug.

## What you can do

- **Answer from the CEO floor**, without opening anyone.
- **Tap anyone, anywhere in the building,** to give orders: **Report in**, **Carry on**, a new job by voice, or **Stop**.
- **Stop all jobs** in one tap when more than one is running.
- The watch taps your wrist when someone newly needs you (while the app is open; alerts with the app closed come later).

With no office set, the app shows three sample coworkers marked "practice". Nothing is sent anywhere.

## How it talks to the office

One call, `GET /wrist`, answers with every coworker's mood, room number and place in the building, one line saying why, and what was filed in the Library today (see `wrist.py`). Actions use the office's ordinary calls: `POST /runs`, `POST /runs/<id>/cancel` and `POST /approvals/external/decide`. The office key, if the office has one, is kept in the watch's keychain.

An office on this computer or your home network may be plain `http`. Anything else must be `https`.

## Build and run

```
brew install xcodegen
cd apple/CafresoWatch && xcodegen
open CafresoWatch.xcodeproj
```

Pick a watch simulator and run. To point the simulator at an office on this Mac without typing on the watch:

```
xcrun simctl launch booted com.cafreso.hq.watch -officeURL http://127.0.0.1:8787
```

To put it on a real watch, set your team under Signing & Capabilities.

## Not here yet

- Alerts when the app is closed, a watch face complication, and the Smart Stack widget.
- Pairing from the iPhone app, so you never type an address on the watch.
- An app icon.
- Hiring into a vacant room, and opening the Library, from the watch.
