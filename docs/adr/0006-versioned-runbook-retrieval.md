# ADR 0006 · Immutable runbooks and hybrid retrieval

**Status** Accepted

Keep runbooks, editions, chunks, and cached embeddings in PostgreSQL. Publish each edition and its active status in one transaction. Preserve prior editions so a citation resolves to the exact section and chunk even after a newer edition goes live. Cache completed embedding batches by model and input hash before publication. This lets a retry reuse completed work even when a later batch fails.

Apply metadata filters in both keyword and vector search. Use weighted full-text search and approximate cosine search with independently capped candidate lists. Fuse by rank because the two lanes use different score scales. The index is designed for larger corpora, and PostgreSQL may choose an exact scan on the small fixture. Grade the actual returned ranks against a small judged set.

Keep embedding calls explicit in ingestion and hybrid search. The private replay investigator can opt into keyword runbook retrieval with its existing tool budget. Cited runbook excerpts supply operational guidance. Incident conclusions remain grounded in telemetry.
