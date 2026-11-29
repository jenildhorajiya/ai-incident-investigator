CREATE TABLE IF NOT EXISTS investigations (
    id uuid PRIMARY KEY,
    revision integer NOT NULL CHECK (revision >= 0),
    snapshot jsonb NOT NULL,
    updated_at timestamptz NOT NULL DEFAULT clock_timestamp()
);

CREATE TABLE IF NOT EXISTS investigation_progress (
    investigation_id uuid NOT NULL REFERENCES investigations(id) ON DELETE CASCADE,
    sequence integer NOT NULL CHECK (sequence >= 0),
    event jsonb NOT NULL,
    recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (investigation_id, sequence)
);
