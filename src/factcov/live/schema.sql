-- Everything that happens to a team is one numbered log, in the order it was saved.
CREATE TABLE IF NOT EXISTS teams (
    team  text PRIMARY KEY,
    seq   bigint NOT NULL DEFAULT 0,  -- number of the newest log entry
    facts bigint NOT NULL DEFAULT 0   -- number of the newest entry that changed a fact
);

CREATE TABLE IF NOT EXISTS log (
    team     text NOT NULL REFERENCES teams,
    seq      bigint NOT NULL,
    at       timestamptz NOT NULL DEFAULT now(),
    kind     text NOT NULL CHECK (kind IN ('fact', 'report', 'result')),
    event_id text,                    -- chosen by the sender, so a fact sent twice counts once
    body     jsonb NOT NULL,
    PRIMARY KEY (team, seq),
    UNIQUE (team, event_id)
);

-- What is known now: the log's facts, added up.
CREATE TABLE IF NOT EXISTS facts (
    team     text NOT NULL REFERENCES teams,
    incident text NOT NULL,           -- "inc-42"
    name     text NOT NULL,           -- "INC-42"
    field    text NOT NULL,
    value    text NOT NULL,
    refs     text[] NOT NULL,         -- ids of the services or the change in the value
    PRIMARY KEY (team, incident, field)
);

-- A report is its own job: it is due while it was checked at an older revision or older facts.
-- So no change can be saved without its check, and ten quick changes need one check.
CREATE TABLE IF NOT EXISTS reports (
    team             text NOT NULL REFERENCES teams,
    id               text NOT NULL,
    title            text NOT NULL,
    text             text NOT NULL,
    revision         bigint NOT NULL,
    result           jsonb,
    pieces           jsonb NOT NULL DEFAULT '{}',  -- result of each paragraph, see recheck.py
    checked_revision bigint NOT NULL DEFAULT 0,
    checked_facts    bigint NOT NULL DEFAULT 0,
    attempts         int NOT NULL DEFAULT 0,
    due_at           timestamptz NOT NULL DEFAULT now(),  -- a worker that takes it moves this on
    PRIMARY KEY (team, id)
);
