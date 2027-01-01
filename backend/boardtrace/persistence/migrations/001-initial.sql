CREATE TABLE sessions (
    session_id TEXT PRIMARY KEY,
    user_request TEXT NOT NULL,
    data_mode TEXT NOT NULL CHECK (data_mode IN ('mock','real')),
    revision INTEGER NOT NULL DEFAULT 0,
    phase TEXT NOT NULL DEFAULT 'INTAKE',
    run_state TEXT NOT NULL DEFAULT 'PLANNING',
    finish_reason TEXT,
    project_revision TEXT,
    snapshot_id TEXT REFERENCES project_snapshots(snapshot_id),
    current_plan INTEGER,
    last_plan INTEGER NOT NULL DEFAULT 0,
    advice TEXT,
    instruments TEXT NOT NULL DEFAULT '[]',
    created REAL NOT NULL
);

CREATE TABLE project_snapshots (
    snapshot_id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL REFERENCES sessions(session_id),
    project_revision TEXT NOT NULL,
    payload TEXT NOT NULL,
    UNIQUE(session_id, project_revision)
);

CREATE TABLE stage_plans (
    session_id TEXT NOT NULL REFERENCES sessions(session_id),
    plan_version INTEGER NOT NULL,
    stage_id TEXT NOT NULL,
    project_revision TEXT,
    payload TEXT NOT NULL,
    PRIMARY KEY (session_id, plan_version)
);

CREATE TABLE task_identity (
    session_id TEXT NOT NULL REFERENCES sessions(session_id),
    task_id TEXT NOT NULL,
    signature TEXT NOT NULL,
    PRIMARY KEY(session_id, task_id)
);

CREATE TABLE task_drafts (
    session_id TEXT NOT NULL,
    plan_version INTEGER NOT NULL,
    revision INTEGER NOT NULL,
    payload TEXT NOT NULL,
    PRIMARY KEY(session_id, plan_version),
    FOREIGN KEY(session_id, plan_version) REFERENCES stage_plans(session_id, plan_version)
);

CREATE TABLE feedback_events (
    sequence INTEGER PRIMARY KEY AUTOINCREMENT,
    event_id TEXT NOT NULL UNIQUE,
    session_id TEXT NOT NULL REFERENCES sessions(session_id),
    submission_id TEXT NOT NULL,
    event_type TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('QUEUED','CLAIMED','PROCESSING','DONE','CANCELLED')),
    payload TEXT NOT NULL,
    receipt TEXT NOT NULL,
    created REAL NOT NULL,
    UNIQUE(session_id, submission_id),
    UNIQUE(session_id, event_id)
);
CREATE INDEX feedback_scope ON feedback_events(session_id, status, sequence);
CREATE UNIQUE INDEX one_active_feedback ON feedback_events(session_id)
WHERE status IN ('QUEUED','CLAIMED','PROCESSING');

CREATE TABLE evidence_snapshots (
    evidence_id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL,
    event_id TEXT NOT NULL UNIQUE,
    payload TEXT NOT NULL,
    FOREIGN KEY(session_id, event_id) REFERENCES feedback_events(session_id, event_id)
);

CREATE TABLE claims (
    claim_id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL,
    event_id TEXT NOT NULL,
    owner_instance TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('CLAIMED','PROCESSING','COMMITTED','EXPIRED','RELEASED','CANCELLED')),
    lease_revision INTEGER NOT NULL DEFAULT 1,
    claimed REAL NOT NULL,
    expires REAL NOT NULL,
    begun REAL,
    begin_receipt TEXT,
    FOREIGN KEY(session_id, event_id) REFERENCES feedback_events(session_id, event_id)
);
CREATE UNIQUE INDEX one_active_claim ON claims(session_id) WHERE status IN ('CLAIMED','PROCESSING');

CREATE TABLE waits (
    wait_id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL REFERENCES sessions(session_id),
    request TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('active','timeout','cancelled','event','manual_required')),
    started REAL NOT NULL,
    deadline REAL,
    budget REAL NOT NULL,
    source TEXT NOT NULL,
    result TEXT
);
CREATE INDEX waits_scope ON waits(session_id, started);
CREATE UNIQUE INDEX one_active_wait ON waits(session_id) WHERE status='active';

CREATE TABLE analyses (
    analysis_id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL,
    event_id TEXT NOT NULL UNIQUE,
    claim_id TEXT NOT NULL REFERENCES claims(claim_id),
    payload TEXT NOT NULL,
    receipt TEXT NOT NULL,
    FOREIGN KEY(session_id, event_id) REFERENCES feedback_events(session_id, event_id)
);

CREATE TABLE candidates (
    session_id TEXT NOT NULL REFERENCES sessions(session_id),
    candidate_id TEXT NOT NULL,
    payload TEXT NOT NULL,
    PRIMARY KEY(session_id, candidate_id)
);

-- Storing bytes with metadata keeps save, deduplication and report publication atomic.
CREATE TABLE artifacts (
    artifact_id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL REFERENCES sessions(session_id),
    payload TEXT NOT NULL,
    content BLOB NOT NULL
);

CREATE TABLE session_revisions (
    session_id TEXT NOT NULL REFERENCES sessions(session_id),
    revision INTEGER NOT NULL,
    payload TEXT NOT NULL,
    PRIMARY KEY(session_id, revision)
);
CREATE TABLE history_entries (
    sequence INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL REFERENCES sessions(session_id),
    revision INTEGER NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN ('plan','event','evidence','analysis','artifact')),
    payload TEXT NOT NULL,
    FOREIGN KEY(session_id, revision) REFERENCES session_revisions(session_id, revision)
        DEFERRABLE INITIALLY DEFERRED
);
CREATE INDEX history_scope ON history_entries(session_id, sequence);

CREATE TABLE notifications (
    sequence INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL,
    revision INTEGER NOT NULL,
    UNIQUE(session_id, revision),
    FOREIGN KEY(session_id, revision) REFERENCES session_revisions(session_id, revision)
);
CREATE INDEX notices_scope ON notifications(session_id, sequence);

CREATE TABLE report_versions (
    report_id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL,
    revision INTEGER NOT NULL,
    markdown_artifact_id TEXT NOT NULL REFERENCES artifacts(artifact_id),
    json_artifact_id TEXT NOT NULL REFERENCES artifacts(artifact_id),
    payload TEXT NOT NULL,
    UNIQUE(session_id, revision),
    FOREIGN KEY(session_id, revision) REFERENCES session_revisions(session_id, revision)
);

CREATE TABLE idempotency (
    scope TEXT NOT NULL,
    subject TEXT NOT NULL,
    request_id TEXT NOT NULL,
    request TEXT NOT NULL,
    result TEXT NOT NULL,
    PRIMARY KEY(scope, subject, request_id)
);
CREATE TABLE browser_access (
    access_id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL REFERENCES sessions(session_id),
    ticket_digest TEXT NOT NULL UNIQUE,
    ticket_expires REAL NOT NULL,
    cookie_digest TEXT UNIQUE,
    csrf TEXT,
    expires REAL
);
CREATE INDEX browser_access_scope ON browser_access(session_id, cookie_digest);

CREATE TABLE user_reviews (
    review_id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL REFERENCES sessions(session_id),
    event_id TEXT NOT NULL REFERENCES feedback_events(event_id),
    kind TEXT NOT NULL CHECK(kind IN ('safety','finish')),
    payload TEXT NOT NULL,
    browser_subject TEXT NOT NULL,
    claim_id TEXT REFERENCES claims(claim_id),
    used INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX review_scope ON user_reviews(session_id, event_id, kind, used);
