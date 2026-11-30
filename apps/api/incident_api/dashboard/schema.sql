CREATE TABLE IF NOT EXISTS dashboard_runs (
    id uuid PRIMARY KEY REFERENCES investigations(id) ON DELETE CASCADE,
    owner text NOT NULL
);

CREATE TABLE IF NOT EXISTS dashboard_quota (
    owner text NOT NULL,
    day date NOT NULL,
    started integer NOT NULL CHECK (started > 0),
    PRIMARY KEY (owner, day)
);
