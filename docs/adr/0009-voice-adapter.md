# 0009. Voice behind an adapter

- **Status:** accepted, 2026-12-16
- **Delivered in:** v0.7.0 (mock and browser), v0.8.0 (telephony)
- **Amended by:** [0013](0013-installable-app.md) (the mock and the browser arrive in v0.8.0), [0018](0018-voice-in-the-chat.md) (speech becomes text and uses the chat; no realtime relay and no telephone in v1.0)

## Context

Urgent items should reach the owner as a conversation. Realtime voice providers, telephony carriers and their prices change quickly.

## Decision

One `VoiceAdapter` interface: start, send audio, receive audio and events, interrupt, end. Three implementations: a mock for tests and the demo, the browser, and telephony.

- Voice activity detection and turn taking run at the provider. The server relays audio and reacts to interruptions.
- When the owner speaks, queued audio is dropped at once.
- Every call has a maximum duration and cost, checked before it starts.
- A transcript is external content under [0005](0005-risk-tiers-and-approvals.md), and a call cannot approve an action.

## Trade-offs

Audio leaves the server and depends on a provider. Local speech models would avoid that, but need more hardware than the target server has.
