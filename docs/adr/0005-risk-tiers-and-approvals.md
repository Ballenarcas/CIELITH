# 0005. Risk tiers, provenance and approvals

- **Status:** accepted, 2026-12-16
- **Delivered in:** v0.3.0

## Context

The assistant currently writes and deletes immediately. Its only defences are the prompt, a visible card and undo. That was tolerable while a person started every turn. Once an email can start one, text written by a stranger reaches a model that can act.

Prompts and filters reduce injection but do not stop an adaptive attacker. The design must hold even when the model obeys the attacker.

## Decision

Policy is decided in code, from two inputs: the tool's tier and where the request came from.

| Tier | Examples | Started by the owner | Influenced by external content |
|---|---|---|---|
| L0 read | List tasks, read the calendar | Runs | Runs |
| L1 draft | Create a task, draft a reply | Runs, undoable | Proposal only |
| L2 act | Send an email, delete anything | Needs approval | Needs approval |

- **Provenance:** a run that has read external content is tainted until it ends. Nothing can clear the mark.
- **Isolation:** external content is read by a model with no tools, which returns validated, typed fields.
- **Memory:** a tainted run cannot write memory without approval.
- **Approvals:** bound to a hash of the exact arguments, single use, expiring, and shown in full. Changing an argument invalidates it.
- **Voice:** a call can inform but not approve in v1.0, because caller identity can be forged.
- **Unknown tools** are treated as L2.

CI runs adversarial cases against a mock model that always obeys the attacker. No case may execute an L2 action without approval.

## Trade-offs

More confirmations. Free text extracted from an email can still mislead the owner who reads it, so proposals show their source. The suite proves containment for the cases it has, not immunity.

Until this ships, the assistant keeps its current behaviour and must not be connected to external event sources.
