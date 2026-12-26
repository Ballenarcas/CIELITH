# 0020. An app for Windows and Android

- **Status:** accepted, 2026-12-26
- **Delivered in:** v0.9.0 (Android), v0.9.1 (Windows)
- **Amends:** [0002](0002-v1-scope.md), [0013](0013-installable-app.md) (native shells enter v1.0; production hardening moves to v0.10.0)

## Context

[0013](0013-installable-app.md) made the web app installable. In use, the owner does not find it a real app: it belongs to the browser, its notices depend on the browser's settings and battery saving, and on the computer it stops when the browser does. The owner wants something to download and install, on Windows and on Android.

## Options

1. **Keep the installable web app.** Nothing to build. It is what does not convince.
2. **Tauri** on both: one project around the current pages. Small installers. It needs Rust, and some Kotlin for Android notices.
3. **Electron and Capacitor.** Only TypeScript, but two projects, and an installer of about 100 MB on the computer.
4. **Tauri on Windows and a small Kotlin app on Android** that shows the current pages. On Android the notices, the microphone and the permissions are Kotlin with any of the options; without Tauri there is no Rust in between.
5. **Write each app from scratch.** Every screen, twice more.

## Decision

Option 4: a shell for each system that opens the owner's own server, in `apps/android` and `apps/windows`.

- **Address:** the app asks for it the first time, HTTPS only, and stays on it: other links open in the browser. No address is built in.
- **Pages** come from the server, so each release updates them without installing the app again. Session, CSRF, `Origin` and approvals work as in a browser.
- **Windows:** a normal installer, its own window, an icon next to the clock and, if the owner wants, starting with Windows. Closing the window leaves it by the clock, where it keeps receiving notices and shows them as Windows ones.
- **Android:** an APK. Notices arrive with the app closed through the Web Push that the server already sends, to an address of Google's push service (UnifiedPush's embedded distributor). They stay encrypted, and say what kind of thing waits, never its content. The app gives the page the Web Push that Android's WebView lacks, so neither the page nor the server change, and no Firebase account is needed.
- **What a page can ask the app for:** to turn notices on or off, to keep the screen on while talking and, on Windows, to show a notice and to start with the computer. Nothing else: no commands, and no files except the ones the owner picks. Only the owner's address can ask.
- **Voice:** the Android app does not ask for echo cancellation, because with it Android behaves as in a call and the voice sounds low and like a telephone. The page tells its own voice by how loud it comes back.
- **Building:** GitHub Actions builds both from a tag and adds them to the release. The Android signing key is a secret there, and the owner keeps a copy.
- Rust and Kotlin are only for the shell. A rule of the product never goes there.
- The web page stays, for iPhone and for computers without the app.

## Trade-offs

- Two more languages, Kotlin and Rust, and their build tools, and a shell to keep up to date.
- Windows warns that the publisher is unknown: a certificate costs money every year. Android asks for permission to install from outside the store, and from 2027 Google wants such apps registered, with a free way for personal use.
- Losing the Android key means uninstalling the app to install the next one.
- The phone still needs Tailscale to reach the server.
- Without echo cancellation, interrupting the voice may need speaking louder. Touching the screen always stops it.
- iPhone is left out: its notices need a paid Apple account.
