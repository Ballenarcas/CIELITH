# 0002. v1.0 is one end-to-end loop

- **Status:** accepted, 2026-12-16
- **Delivered in:** v0.1.0 to v1.0.0
- **Amended by:** [0013](0013-installable-app.md) (an installable web app on the phone is in scope; native apps are not), [0020](0020-app-for-windows-and-android.md) (apps for Windows and Android that show the web app are), [0018](0018-voice-in-the-chat.md) (urgent items escalate to a notification, not to a call), [0022](0022-work-ahead-and-problems.md) (webhooks wait until after v1.0)

## Context

A personal agent invites endless integrations. Many half-finished ones prove less than one that is safe, durable and measured.

## Decision

v1.0 delivers one loop:

1. An email arrives and is deduplicated.
2. Rules, then a cheap model, decide whether it matters.
3. The agent proposes a reply or an action.
4. The owner approves the exact action.
5. It is executed at most once and audited.
6. Urgent items escalate to a notification or a voice call, respecting quiet hours.

Calendar events, timers and webhooks feed the same loop. Tasks and memory are the local data it works with.

**Out of scope:** chat-platform integrations, web browsing, a plugin system, multiple agents, mobile apps and Kubernetes.

**Retired:** projects and notes leave the product. Removed in v0.1.0 (migration `0010`), after the owner confirmed there was no data to keep.

## Positioning

The project competes on agentic security, verifiable approvals, auditability and cost control, not on the number of integrations.

## Trade-offs

Email is the hardest source to secure and the most useful one to demonstrate. Choosing it means the security layer (v0.3.0) must ship before the connector (v0.4.0).
