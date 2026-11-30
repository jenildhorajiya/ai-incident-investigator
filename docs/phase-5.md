# Phase 5 · Runbook retrieval and citations

Phase 5 stores operational runbooks in PostgreSQL and exposes bounded keyword and hybrid search. The repository includes four versioned runbooks with 12 anchored sections covering checkout. Search results carry a citation that identifies the runbook, version, section, chunk, and text hash. Retrieval can resolve the original text after the runbook gets a newer active version.

## Ingestion and retrieval

- A Markdown runbook starts with TOML metadata between `+++` delimiters. The metadata fields are `slug`, integer `version`, `title`, `service`, and `tags`. Each H2 needs a stable anchor, such as `## Database pool contention {#database-pool}`.
- Sections are split into chunks of up to 1,200 characters. The title, heading, service, and tags travel with each chunk as search context. Embeddings are cached by model and the SHA-256 hash of the exact text sent to the embedder.
- Reingesting the same file and model uses the existing version. An edit requires a higher version. Publishing switches the active version atomically. The historical chunks remain available for citation resolution.
- Keyword search uses a weighted English `tsvector` with a GIN index. Vector search uses 1,536-dimensional pgvector cosine distance with an HNSW index and bounded iterative scanning. Both lanes filter by active version, service if supplied, and all supplied tags. Reciprocal rank fusion uses `k=60` and up to 20 candidates per lane. PostgreSQL can choose an exact scan for a small corpus.
- Each search returns at most 10 passages and has a 12-second deadline. The OpenAI adapter defaults to `text-embedding-3-small`, batches at most 16 ingestion inputs, and disables SDK retries. Treat the score as a ranking signal.

## Start PostgreSQL with pgvector

From the repository root, start a development database. This example uses a separate Compose project and port 15433 so it can run alongside the existing Phase 4 database. Reuse the same password when restarting an existing volume.

```sh
export POSTGRES_PASSWORD="$(openssl rand -hex 24)"
export POSTGRES_PORT=15433
export POSTGRES_IMAGE=pgvector/pgvector:0.8.2-pg17-bookworm
export DATABASE_URL="postgresql://incident:$POSTGRES_PASSWORD@127.0.0.1:15433/incident"
docker compose -p incident-runbooks -f compose.investigation.yaml up -d --wait
cd apps/api
uv sync --locked
uv run --locked python -m incident_api.runbooks migrate
```

You can also use a configured PostgreSQL database that has pgvector 0.8 or later and allows the migration. The original Phase 4 Compose defaults still work for Phase 4.

## Search and cite runbooks

Use the terminal that has `OPENAI_API_KEY` set to ingest with OpenAI embeddings and run a hybrid search. `RUNBOOK_EMBEDDING_MODEL` optionally overrides the model and must support 1,536 dimensions. To reindex a runbook with a different embedding model, publish a new runbook version.

```sh
uv run --locked python -m incident_api.runbooks ingest ../../runbooks/*.md
uv run --locked python -m incident_api.runbooks search 'cache fallback' --service inventory-service
```

Add `--keyword-only` to search existing runbooks without an embedding call. To resolve a source, pass its citation object as JSON to `python -m incident_api.runbooks resolve`. Resolution works without the API key and checks the edition, section, chunk, and text hash.

The private investigation CLI also accepts `--runbooks`. It uses keyword lookup on the same `DATABASE_URL`. This gives the investigator access to cited guidance without adding embedding calls to replay investigations. Use `python -m incident_api.investigation migrate` before running an investigation on a fresh database. Runbook guidance can support a finding, while a causal conclusion still requires at least two telemetry signal types. The search tool is also callable from Python as `RunbookRetriever.search(SearchQuery(...))`. Phase 5 adds no public endpoint.

## Retrieval evaluation

The [judged query set](../evals/runbooks/judged_queries.json) maps eight questions to relevant versioned sections. Recall@K is the fraction of judged sections represented among the top K returned passages, averaged equally over the eight queries. Multiple chunks from one section count once.

The [offline results](../evals/runbooks/recall-offline.json) came from PostgreSQL 17 with pgvector 0.8.2. The offline hybrid fixture uses deterministic hashed word counts. The [live OpenAI results](../evals/runbooks/recall-openai.json) use `text-embedding-3-small` at 1,536 dimensions on the same judged set and v1 runbook corpus.

| Retrieval configuration | Recall@1 | Recall@3 | Recall@5 |
| --- | ---: | ---: | ---: |
| PostgreSQL keyword only | 50.0% | 50.0% | 50.0% |
| Hybrid with fixture token hashes | 93.75% | 100.0% | 100.0% |
| Hybrid with OpenAI `text-embedding-3-small` | 93.75% | 100.0% | 100.0% |

The two hybrid runs achieved the same aggregate recall on these eight queries. This small judged set measures retrieval coverage for the bundled runbooks.

Run both configurations again on a fresh development database without an OpenAI key:

```sh
cd apps/api
export RUNBOOK_DATABASE_URL="$DATABASE_URL"
PYTHONPATH=. uv run --locked python tests/runbook_fixture.py
uv run --locked pytest -q -m runbooks_postgres
```

To measure OpenAI hybrid retrieval, ingest the bundled v1 runbooks into a separate clean pgvector database with your key and run:

```sh
uv run --locked python -m incident_api.runbooks evaluate ../../evals/runbooks/judged_queries.json
```

This evaluation sends one query embedding request per judged question. See [ADR 0006](adr/0006-versioned-runbook-retrieval.md) for the design trade-offs.

## Local verification

- All 50 API tests passed with PostgreSQL, live telemetry, and replay integration enabled. Ruff checks passed, as did all 11 checkout demo tests and both frontend browser tests. Frontend lint, type checking, and the production build passed.
- PostgreSQL checks verified idempotent ingestion, reuse after an interrupted embedding batch, active-version updates, metadata filters, and historical source resolution. The fixture reproduced the saved Recall@K artifact byte for byte.
- The investigation tests verified that opt-in replay can cite versioned runbook guidance while causal conclusions still require telemetry. The original stored Phase 4 report remained readable.
- An HTTP mock verified the OpenAI embeddings request. A separate live run with `text-embedding-3-small` completed all eight judged queries. The saved rankings were checked against the judgment file and bundled runbook sections. Hosted CI awaits its first run.

See the [OpenAI embeddings guide](https://developers.openai.com/api/docs/guides/embeddings), [pgvector indexing documentation](https://github.com/pgvector/pgvector), and [PostgreSQL full-text search documentation](https://www.postgresql.org/docs/17/textsearch.html).
