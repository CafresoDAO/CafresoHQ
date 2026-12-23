# CafresoHQ for iPhone and iPad

Your office in your pocket: the same pixel building, the same coworkers, your chats with them, and the Library.

- **Office.** The whole building. Everyone is drawn where they really are. Whoever needs a yes or no is standing at your desk, and you answer there. Tap anyone to chat.
- **Chat.** One conversation per coworker, and one with the office itself. A message is a real job in the office, so it keeps going if you close the app, and you see each step as it happens. A new message carries on from the last job unless you tap **New topic**.
- **Library.** Every note, by folder, with search, and links between notes.
- **Settings.** Connect or disconnect your office, and day or night.

With no office set, the app shows a practice office with sample coworkers. Nothing is sent anywhere.

## Build and run

```
brew install xcodegen
cd apple/CafresoHQ && xcodegen
open CafresoHQ.xcodeproj
```

Pick an iPhone simulator and run. To point the simulator at an office on this Mac:

```
xcrun simctl launch booted com.cafreso.hq -officeURL http://127.0.0.1:8787
```

To put it on a real phone, set your team under Signing & Capabilities. Then choose **Connect your office** and scan the code from the office's Settings, Account, Phones. An address and office key (`CAFRESOHQ_API_KEY`) work too.

In debug builds `-debugTab chat`, `-debugOpen Vera` and `-appearance night` open a given screen, for screenshots.

## Tests

```
cd apple/CafresoKit && swift test
cd ../CafresoHQ && xcodebuild test -scheme CafresoHQ -destination 'platform=iOS Simulator,name=iPhone 17 Pro'
```

The screen tests use the practice office. To run them against a real server as well, start `python3 apple/sample-office.py` (a throwaway office with a stand-in brain, nothing of yours in it) and pass the link it prints:

```
TEST_RUNNER_OFFICE_LINK='cafresohq://pair?...' xcodebuild test ...
```

Each link works once, so start the sample office again for another run.

## How it is put together

- `../CafresoKit` holds the office's models and the `OfficeAPI` client. It has no screens and its tests run with `swift test`.
- `Sources/` is the app. `Theme.swift` holds the desktop's colours, `Building.swift` draws the building.
- `Art.swift` is the watch app's own file, and the pictures come from `assets/px`. There is one copy of each.
- The pixel font is Press Start 2P, under the SIL Open Font License (`Resources/Fonts`).
