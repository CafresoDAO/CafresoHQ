# CafresoHQ for Apple Watch

Your HQ on your wrist. Every coworker is a small pixel business person at their desk, and what they are doing is the truth about their work: waving with a `!` when they need your yes, typing on a laptop while a job runs, cheering when it finishes, sweating when they get stuck, holding a coffee between jobs, asleep when nothing was asked today.

| What needs you | The team | A coworker | Every mood |
|---|---|---|---|
| ![](docs/hq-asks.png) | ![](docs/hq-team.png) | ![](docs/detail.png) | ![](docs/moods.png) |

## What you can do

- **Answer from the first screen.** Anything waiting for your yes or no sits at the top of the HQ with both buttons.
- **See the whole team at once**, then tap anyone to give orders: **Report in**, **Carry on**, a new job by voice, or **Stop**.
- **Stop all jobs** in one tap when more than one is running.
- The watch taps your wrist when someone newly needs you (while the app is open; alerts with the app closed come later).

With no office set, the app shows three sample coworkers marked "practice". Nothing is sent anywhere.

## How it talks to the office

One call, `GET /wrist`, answers with every coworker's mood and one line saying why (see `wrist.py`). Actions use the office's ordinary calls: `POST /runs`, `POST /runs/<id>/cancel` and `POST /approvals/external/decide`. The office key, if the office has one, is kept in the watch's keychain.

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
