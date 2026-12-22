# Getting CafresoHQ for iPhone through App Store review

What Apple will ask, what the app does about it, and what only the account
owner can do. Rules read on 2026-12-22 from
[App Review Guidelines](https://developer.apple.com/app-store/review/guidelines/)
and [upcoming requirements](https://developer.apple.com/news/upcoming-requirements/).

## Only the account owner can do these

- [ ] Join the Apple Developer Program **as an organization**. Rule 3.1.5 allows
      wallet apps only from organizations. This app has no wallet, but the
      Cafreso name is tied to one, so an organization account avoids the question.
- [ ] Register the app `com.cafreso.hq` with Push Notifications switched on, and set the
      team in Xcode.
- [ ] Make a push key (`.p8`) and place it on the gateway: `oci-fleet/DEPLOY_AUTH.md`
      in cafreso-fleet, "Phones".
- [ ] Publish a privacy policy and a support page, and enter both addresses.
- [ ] Answer the age rating questions, including the ones about AI chat.
- [ ] Build with Xcode 26 or newer. Apple has required the iOS 26 SDK since 2026-04-28.

## Rule by rule

| Rule | What it asks | Where the app stands |
| --- | --- | --- |
| 2.1(a) | A way for the reviewer to use everything | The practice office opens with no account and sends nothing. Apple must agree to a demo mode beforehand, so also give the reviewer a hosted demo office. |
| 4.2 | More than a repackaged website | Every screen is native SwiftUI. No web view. |
| 4.2.7(e) | No thin clients for cloud apps | The app does not show a remote screen. It is a chat, approvals and notes app with its own interface that syncs with a server. |
| 3.1.1 | Digital goods are sold through Apple | The app sells nothing and must not mention or link to plans. |
| 3.1.5 | Limits on crypto | No wallet, coins or trading in the app. Keep them out. |
| 4.7 / 1.2 | Chatbots need a filter, and a way to report and block | **To do in the app:** "Report this reply" on a coworker's message. The brain is the one the member chose; its maker filters it. |
| 4.8 | Another sign-in beside a social one | Not needed. The only sign-in is Cafreso's own page. |
| 5.1.1(v) | Delete the account from inside the app | **To do in the app:** the button in Settings. It opens `ai.cafreso.com/hq/phone?do=delete`, which erases the hosted office, its files and the saved copies (`HostedSignIn.deleteAccount`). |
| 5.1.2(i) | Ask before sending personal data to outside AI | The app asks before the first message, and says where messages go. |
| 4.5.4 | Alerts are optional and carry nothing private | **To do in the app:** the switch in Settings, off to begin with. An alert holds a coworker's name and one of three fixed sentences, never what was said. |

## Privacy answers

These match `CafresoHQ/PrivacyInfo.xcprivacy`. Change both together. Nothing is used for tracking.

| Data | When | Linked to the person | Why |
| --- | --- | --- | --- |
| User ID | Hosted office only | Yes | The app works |
| Device ID (the push address) | Only with alerts on | Yes | The app works |
| Other user content (messages, notes) | Hosted office only | Yes | The app works |

With an office on the member's own computer, messages go from the phone to that
computer and nowhere else of ours. The brain the member chose there may be an outside one.

## Notes for the reviewer

> CafresoHQ is the phone side of an office of AI coworkers. Members run the
> office on their own computer or in our hosted service, and use the app to chat with
> coworkers, answer their questions and read the notes they file.
>
> You can try all of it without an account: choose the practice office on the first screen.
> For a live one, use the demo sign-in below. [sign-in details]
>
> To delete an account: Settings, Delete my account.
>
> The app has no purchases, wallet, coins or trading. It asks for the local network
> so that it can reach an office on the member's own computer, and for the camera to scan
> the code that connects it.

## Before each submission

- The hosted sign-in, on a real phone: the sign-in sheet opens Internet Identity,
  comes back to the app, and the office opens.
- Deleting a throwaway account, on a real phone.
- Connecting to an office on a computer, and refusal when its certificate changes.
- An alert arrives for each of the three kinds, and tapping it opens that job.
