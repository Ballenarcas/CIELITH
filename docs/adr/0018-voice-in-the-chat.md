# 0018. Voice in the chat, without a realtime relay

- **Status:** accepted, 2026-12-26
- **Delivered in:** v0.8.0
- **Amends:** [0002](0002-v1-scope.md), [0009](0009-voice-adapter.md)
- **Amended by:** [0019](0019-voice-on-the-server.md) (the server reads the answer, not the device)

## Context

[0009](0009-voice-adapter.md) plans one adapter that relays audio in both directions, for the browser and for the telephone. Three things changed since then, checked on 2026-12-26 in the documentation of OpenAI and Twilio:

- The OpenAI models that only read text aloud (`tts-1`, `gpt-4o-mini-tts`) are switched off on 2027-01-06. Their replacement is a realtime model.
- A phone conversation needs a WebSocket server that Twilio can reach from the internet. Since [0016](0016-homelab-deployment.md) the server is private on purpose.
- Since v0.7.0 the phone of the owner gets notifications with the app closed.

A realtime model also brings its own way of calling tools. The risk tiers, the mark of external content and the budget would have to hold in two places instead of one.

## Options

For the browser:

1. **Relay to a realtime model**, as in 0009. The most natural conversation. A second path for tools, approvals and cost, and only OpenAI models can answer.
2. **Turn speech into text, use the chat, read the answer aloud.** One path for everything and any model of the catalog can answer. A pause of some seconds before each answer.

For the telephone:

1. **Leave it out of v1.0.** Notifications already reach the phone.
2. **A call that only gives notice:** "Something urgent waits in CIELITH". The server starts it and nothing has to reach the server.
3. **A conversation by phone.** Opens the server to the internet.

## Decision

Option 2 in the browser and option 1 for the telephone.

**Dictate**

- A microphone next to the send button. What was said appears in the box, and the owner reads it and sends it. From then on it is a message like any other.
- `gpt-transcribe` from OpenAI turns it into text, whatever model answers. It costs $0.0045 a minute; one recording lasts 2 minutes at most, so less than one cent. The price is in the catalog and counts in the monthly budget.
- It is **off until the owner turns it on** in Settings, because the audio goes to OpenAI. It needs `OPENAI_API_KEY`.
- The audio is not stored or logged.

**Talk**

- A mode without hands: a silence ends the sentence, it is sent, and the answer is read aloud as it arrives. Speaking or touching the screen stops the voice at once.
- The voice is one installed on the device, so the answer is not sent anywhere to be read.
- Nobody read the text before it was sent, and the microphone also hears other people and the television. So the turn is marked as external content from its start ([0005](0005-risk-tiers-and-approvals.md)): looking things up works, and creating or changing something waits for the owner on the screen.
- Nothing can be approved by voice.

**What is left of 0009:** every use has a maximum duration and cost, checked before it starts; a transcript is external content; and a voice cannot approve. The adapter with audio in both directions is not built.

## Delivery

1. The list of models and effort next to the send button, and the newest models in the catalog. Independent of the rest.
2. Dictate.
3. Talk.
4. The release.

## Trade-offs

- Slower than a realtime model: transcribing, thinking and starting to speak are done one after another.
- The voice depends on the device, and some sound like a machine.
- Without an OpenAI key there is no voice. The transcription built into browsers is not used: it does not work in all of them, and some send the audio to their maker.
- "Urgent" stays a notification. If one day that is not enough, the call that only gives notice is the next step: it needs a Twilio account, a daily maximum, because a stranger can write an email that looks urgent, and never a second try when the result is unknown.
