# 0017. Memory by meaning, without a database extension

- **Status:** accepted, 2026-12-25
- **Delivered in:** v0.6.0
- **Amends:** [0008](0008-hybrid-memory.md)

## Context

Every pinned memory goes in every message, up to 6,000 characters. Past that, the oldest are left out without notice. The rest are only found if the assistant looks for the exact text.

[0008](0008-hybrid-memory.md) solves it with `pgvector`, which needs another database image. Since [0016](0016-homelab-deployment.md) the server updates itself, and an image swap over existing data can break its text indexes. 0008 also asks for a local model and for merging memories at night.

One owner has hundreds of memories, not millions. Comparing one message with 2,000 vectors of 512 numbers takes 18 ms in plain Python, measured on a desktop computer.

## Options

1. `pgvector`, as in 0008, with a new database image and a dump and restore.
2. `pgvector` compiled into our own Alpine image, to maintain with each PostgreSQL release.
3. Vectors in a normal table, compared exactly in Python.

## Decision

Option 3. The database image and its data stay as they are, and there is no new dependency.

**What reaches the model**

- Pinned memories, always. "Pinned" now means that and nothing else: what the assistant saves is no longer pinned by default. Memories that exist keep their pin until the owner removes it.
- Up to 8 more that are related to the owner's message, within the same 6,000 characters. They go next to that message, not in the system prompt, so the prompt cache still works.
- Only the owner's message is used to search. Text from email, the calendar or a tool never is.

**How they are found**

- By words, with PostgreSQL full-text search in Spanish and English. It always works and sends nothing outside.
- By meaning, with `text-embedding-3-small` from OpenAI. Both rankings are merged by position.
- Search by meaning is **off until the owner turns it on** in Settings, because it sends each memory and each chat message to OpenAI, even when the chat uses Anthropic, which has no such model. 0008 had it on by default.
- One request per message covers the message and the memories without a vector, at most 100. Changing a memory's text drops its vector, and deleting it deletes the vector.
- The price is in the catalog and counts in the worst case of the turn and in the monthly budget. If the request fails or takes more than 3 seconds, the turn goes on with the search by words and Settings says so.

**Measure before keeping it**

A set of invented memories and questions, in Spanish and English, compares today's search, words alone and both together: how often the right memory is among the first 5, and how often something is brought when nothing fits. If both together do not find at least 10 points more than words alone, the search by meaning is not released, as 0008 says. The owner runs the paid part once; its vectors are stored with the set, so the tests are free and repeatable.

**Left for later**

- A local model. It needs a large dependency, and whoever does not want to send text has the search by words.
- Merging memories at night. The assistant already looks for an existing one before it saves. It would be new autonomous work with its own cost, so it needs its own decision if duplicates become a problem.

## Delivery

1. The set, the search by words and what reaches the model. Useful on its own.
2. The measurement, and the search by meaning only if it passes.
3. The setting, the documentation and the release.

## Trade-offs

- The time grows with the number of memories. Past 10,000 (90 ms on the same computer) this should be decided again.
- A related memory that is not found is not there: the owner pins what must never be missing.
- Tests run on SQLite, without full-text search. That part is tested in the PostgreSQL job.
- OpenAI says it does not train on this text, and that it can keep it up to 30 days to detect abuse.
