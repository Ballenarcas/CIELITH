# 0008. Hybrid memory on PostgreSQL

- **Status:** accepted, 2026-12-16
- **Delivered in:** v0.6.0
- **Amended by:** [0017](0017-memory-by-meaning.md) (no `pgvector`, off by default, local model and nightly merges left for later)

## Context

Every pinned memory is sent on every turn and the rest are found by substring. That costs more as memories grow and misses paraphrases.

## Options

1. A dedicated vector database.
2. SQLite with full-text and vector extensions.
3. PostgreSQL full-text search plus `pgvector`.

## Decision

Option 3, merging both rankings. One database, one backup, one transaction. Consolidation runs at night, proposes merges and keeps the originals so it can be undone.

Embeddings come from a provider by default, with a local model as an option. The demo uses deterministic ones.

## Trade-offs

- The default sends memory text to the provider. The option is documented next to the setting.
- The current database image is Alpine-based and `pgvector`'s is Debian-based. Text ordering differs between them, so moving an existing volume needs a dump and restore, not an image swap.
- If hybrid search does not beat full-text alone on the benchmark, embeddings are dropped.
