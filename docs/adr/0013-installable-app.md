# 0013. One installable web app for desktop and phone, with notifications

- **Status:** accepted, 2026-12-22
- **Delivered in:** v0.7.0
- **Amends:** [0002](0002-v1-scope.md), [0009](0009-voice-adapter.md)
- **Amended by:** [0016](0016-homelab-deployment.md) (private access and deployment arrive in v0.5.1), [0020](0020-app-for-windows-and-android.md) (apps for Windows and Android), [0022](0022-work-ahead-and-problems.md) (events about to start and problems also notify)

## Context

ADR 0002 leaves mobile apps out of v1.0. But a proactive agent has to reach its owner, and today a notice only appears in the bell while the page is open. The owner wants CIELITH as an app on the computer and on the phone, with notifications.

## Options

1. Make the current web app installable (PWA), with Web Push.
2. Wrap it in native shells, for example Tauri on the desktop and Capacitor on phones.
3. Write native apps.

## Decision

Option 1, in v0.7.0: one code base for Windows, macOS, Linux, Android and iOS.

- **Notifications** arrive with the app closed: reminders, email that needs a reply, briefings and approvals that wait. They come from the same jobs as the bell and respect quiet hours. They are off until the owner turns them on, on each device.
- **Content:** a notification says what kind of thing waits, never a sender, a subject or a text. It is read on a locked screen and travels, encrypted, through the push service of the browser's maker.
- **Approvals:** touching a notification opens the app. Nothing can be approved from the notification itself: [0005](0005-risk-tiers-and-approvals.md) needs the exact action on screen and the owner's session.
- **Push addresses** come from the browser, so they are untrusted input: the server only sends to known push services over HTTPS. Signing out removes the address of that device.
- **Offline:** only the application's own files are stored on the device, never email, tasks or conversations.
- **Access from the phone** needs HTTPS and a route to the server. A documented private one moves from v0.9.0 to v0.7.0; the server is not opened to the internet for this. The rest of production stays in v0.9.0.
- **Voice in the browser** moves from v0.7.0 to v0.8.0, with telephony, to make room.

Native apps stay out of v1.0.

## Trade-offs

- No app stores, signing or second code base. In exchange, less integration with the system than a native app.
- On iPhone and iPad, notifications only work after adding the app to the home screen (iOS 16.4 or later).
- Nothing arrives while the server is off, for example on a laptop that sleeps.
- Delivery depends on third-party push services and is not guaranteed. The bell keeps every notice.
