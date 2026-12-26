# 0003. Keep Python for the backend

- **Status:** accepted, 2026-12-16
- **Delivered in:** v0.1.0
- **Amended by:** [0021](0021-production-hardening.md) (the limits, measured in CI)

## Context

The agent will run around the clock on a modest home server. Go and Rust were considered for the whole backend or for a 24/7 core.

Measured on Windows, at import time only, not under load and not in a container: the backend uses 128 MB of private memory. Of that, the Anthropic SDK accounts for about 39 MB and the OpenAI SDK for about 16 MB. Go and Rust were not measured.

## Options

| | Python | Go | Rust |
|---|---|---|---|
| Idle memory | Highest | Low | Lowest |
| One user's persistent connections | Enough with `asyncio` | Excellent | Excellent |
| Types at tool boundaries | mypy strict plus runtime validation | Good | Strongest |
| Cost to adopt | None | Rewrite | Larger rewrite |

A hybrid adds a second toolchain and pipeline for one maintainer.

## Decision

Keep Python. The load is one user and mostly waiting on the network. A rewrite would discard a tested code base without reducing the main risk, which is security. Memory is reduced by dropping the SDKs ([0010](0010-raw-http-providers.md)).

## When to revisit

In the v0.8.0 benchmarks, in Docker on Linux:

- the voice relay adds more than 50 ms at p95, or
- the backend exceeds 250 MB of resident memory.

Then only the voice gateway moves to Go, behind the interface in [0009](0009-voice-adapter.md).
