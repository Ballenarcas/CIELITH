# 0006. Append-only, hash-chained audit log

- **Status:** accepted, 2026-12-16
- **Delivered in:** v0.3.0

## Context

`assistant_actions` supports undo: it is updated when a change is undone and deleted with its conversation. It cannot show later what the agent did.

## Options

1. Extend `assistant_actions`.
2. Write to an external log service.
3. Add a separate append-only table.

## Decision

Option 3. `assistant_actions` stays for undo.

- The application's database role may only insert and read. A trigger also rejects updates and deletes.
- Each entry holds the hash of the previous one, and a command verifies the chain.
- Entries record who, what, tier, provenance, approval and outcome, plus a hash of the arguments. They never hold message content.
- The entry commits in the same transaction as the decision it records. An external action is logged before and after.

## Trade-offs

This makes tampering evident, not impossible: whoever administers the database can rebuild the chain. Exporting the latest hash elsewhere closes that gap and is optional. Keeping content out means an entry proves what was approved without explaining it by itself, and lets personal data be deleted without breaking the chain.
