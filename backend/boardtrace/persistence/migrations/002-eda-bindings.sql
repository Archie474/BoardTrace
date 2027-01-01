CREATE TABLE eda_bindings (
    session_id TEXT PRIMARY KEY REFERENCES sessions(session_id),
    authorization_id TEXT NOT NULL,
    live_board TEXT,
    live_project TEXT
);
