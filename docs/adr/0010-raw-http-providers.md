# 0010. Replace provider SDKs with raw HTTP

- **Status:** accepted, 2026-12-16
- **Delivered in:** v0.5.0

## Context

The OpenAI and Anthropic SDKs add about 55 MB of the backend's 128 MB ([how it was measured](0003-keep-python.md)). The application uses two endpoints of each: streaming generation and token counting. `app/ai/providers/base.py` already hides the SDKs from everything else.

## Options

1. Keep both SDKs.
2. Import only the configured provider's SDK. Small change, saves only the unused one.
3. Call the HTTP APIs with `httpx` and parse the event stream.

## Decision

Option 3, in v0.5.0, together with caching and routing, which change the same adapters. `ChatProvider` does not change, so nothing above it does either.

The new adapters must keep what the SDKs do today:

- connection, read and total timeouts, and bounded retries only before the first event;
- the same normalized error kinds, without provider response bodies in messages or logs;
- event parsing that handles chunks split anywhere, multi-line data, pings and unknown events;
- unmodified continuation items, including encrypted reasoning, across tool rounds;
- token counting built from the same parameters as generation.

## Verification

Contract tests run recorded, synthetic streams through `httpx.MockTransport`. One provider is replaced at a time, and `verify-provider` checks it live before its SDK is removed. Memory is measured again before and after.

## Trade-offs

Provider API changes become our work. The surface is small, and the dependency tree and memory shrink.
