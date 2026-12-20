# CafresoHQ for Apple Watch

Your coworkers, as small creatures on your wrist. Each one's mood is the truth about its work: it bounces with a `!` when it needs your yes, taps away while a job runs, sparkles when it finishes, droops when it gets stuck, and sleeps when nothing was asked today.

| Needs you | Working | A coworker's page |
|---|---|---|
| ![](docs/needs-you.png) | ![](docs/working.png) | ![](docs/detail.png) |

## What you can do

- Turn the crown to go through your coworkers. Whoever needs you comes first.
- Tap one to say **yes** or **no** to what it is waiting on, **stop** its job, or **give it a job** by voice or scribble.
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
