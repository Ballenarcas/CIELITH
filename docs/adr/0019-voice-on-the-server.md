# 0019. A voice that runs on the server

- **Status:** accepted, 2026-12-26
- **Delivered in:** v0.8.0
- **Amends:** [0018](0018-voice-in-the-chat.md)

## Context

[0018](0018-voice-in-the-chat.md) reads the answers with a voice installed on the device, so that they are not sent anywhere. The ones of Windows sound like a machine, each device has different ones, and none can be told how to say a word in another language.

The server is a small computer at home, without a graphics card ([0016](0016-homelab-deployment.md)).

## Options

The owner heard the same Spanish text, with some Japanese words, in each of them.

1. **A paid voice** (ElevenLabs, Gemini). Natural. Every answer leaves the house, and answers carry email, calendar and tasks.
2. **Pocket TTS.** Free and the first to start speaking. It knows no Japanese, and it needs PyTorch, several hundred megabytes.
3. **ZONOS3-Mini.** Free. Without a graphics card it takes 2.5 times as long as what it says, on a computer faster than the server.
4. **Supertonic 3**, through `sherpa-onnx`. Free, 31 languages with the same voice, Japanese among them, and about 0.4 seconds of work for each second of voice, measured on the server at home. Its makers no longer maintain it.

## Decision

Option 4, with its voice number 0.

- The backend makes the sound, sentence by sentence, while the answer is being written. The text is not sent anywhere, stored or logged, and neither is the sound.
- It replaces the voices of the device: one way of reading, the same on every device.
- **Pronunciation:** the owner writes in Settings how a word sounds (`word = sound`). What is written in Japanese is said in Japanese. Only the voice receives it: the written answer does not change.
- `sherpa-onnx` is a new dependency (Apache-2.0). The model goes inside the image, fixed by its checksum, with its license (OpenRAIL-M), which asks to pass on its limits of use with every copy.
- Without the model, or if it fails, the answer is only written and the page says so. No other voice takes its place.

## Trade-offs

- The image grows by about 165 MB and the backend uses about 280 MB more memory once it has spoken.
- While it speaks it uses the processor of the server. A slow server makes a pause before each sentence.
- Nobody maintains the model. It is a file that does not change, and `sherpa-onnx` runs others: changing it touches `app/ai/speech.py` and the Dockerfile.
- Very short words are not always said the same way.
