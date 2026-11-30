CREATE EXTENSION IF NOT EXISTS vector;

CREATE TABLE IF NOT EXISTS runbook_versions (
    slug text NOT NULL,
    version integer NOT NULL CHECK (version > 0),
    title text NOT NULL,
    service text NOT NULL,
    tags text[] NOT NULL,
    source_hash text NOT NULL,
    embedding_model text NOT NULL,

    active boolean NOT NULL,
    PRIMARY KEY (slug, version)
);
CREATE UNIQUE INDEX IF NOT EXISTS runbooks_one_active
    ON runbook_versions (slug) WHERE active;

CREATE TABLE IF NOT EXISTS runbook_embeddings (
    model text NOT NULL,
    input_hash text NOT NULL,
    embedding vector(1536) NOT NULL,
    PRIMARY KEY (model, input_hash)
);
CREATE INDEX IF NOT EXISTS runbooks_embedding_hnsw
    ON runbook_embeddings USING hnsw (embedding vector_cosine_ops);

CREATE TABLE IF NOT EXISTS runbook_chunks (
    slug text NOT NULL,
    version integer NOT NULL,
    section text NOT NULL,
    chunk integer NOT NULL CHECK (chunk > 0),
    section_title text NOT NULL,
    body text NOT NULL,
    body_hash text NOT NULL,
    search_context text NOT NULL,
    embedding_model text NOT NULL,
    embedding_hash text NOT NULL,
    search_document tsvector GENERATED ALWAYS AS (
        setweight(to_tsvector('english', search_context), 'A') ||
        setweight(to_tsvector('english', body), 'B')
    ) STORED,
    PRIMARY KEY (slug, version, section, chunk),
    FOREIGN KEY (slug, version) REFERENCES runbook_versions (slug, version),
    FOREIGN KEY (embedding_model, embedding_hash)
        REFERENCES runbook_embeddings (model, input_hash)
);
CREATE INDEX IF NOT EXISTS runbooks_search_gin
    ON runbook_chunks USING gin (search_document);
CREATE INDEX IF NOT EXISTS runbooks_chunks_embedding_fk
    ON runbook_chunks (embedding_model, embedding_hash);
