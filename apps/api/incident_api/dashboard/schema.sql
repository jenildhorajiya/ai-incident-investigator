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

CREATE TABLE IF NOT EXISTS dashboard_hosted_sessions (
    token_hash text PRIMARY KEY,
    github_id bigint NOT NULL,
    login text NOT NULL,
    expires_at timestamptz NOT NULL
);
CREATE INDEX IF NOT EXISTS dashboard_hosted_sessions_expiry
ON dashboard_hosted_sessions (expires_at);

CREATE TABLE IF NOT EXISTS dashboard_daily_cost (
    day date PRIMARY KEY,
    reserved_nanos bigint NOT NULL CHECK (reserved_nanos >= 0)
);
