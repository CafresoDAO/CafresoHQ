# CafresoHQ for Apple Watch

The whole CafresoHQ building on your wrist, the same tower as on the desktop. Turn the crown to ride from the rooftop to the street. Everyone is a small pixel business person, drawn where they really are.

| Rooftop and penthouse | The rooms | Library and lobby | A coworker | Every mood |
|---|---|---|---|---|
| ![](docs/penthouse.png) | ![](docs/rooms.png) | ![](docs/lobby.png) | ![](docs/detail.png) | ![](docs/moods.png) |

## The building

- **Rooftop.** The sign, and a LIVE lamp that is lit only while someone is really working.
- **Penthouse.** Your office. Whoever needs a yes or no has come up to your desk, and you answer with **YES** or **NO** right there.
- **Rooms.** One per coworker, two to a storey, numbered in the order you hired them. In their room they type on a laptop while a job runs, cheer when it finishes, sweat when stuck, and sleep with the lights off when nothing was asked today. If they are elsewhere, the room says where.
- **Library.** How many notes the team filed today, and the newest one.
- **Lobby.** The front doors and the water cooler, with whoever is between jobs holding a coffee.

## What you can do

- **Answer from the penthouse**, without opening anyone.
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
