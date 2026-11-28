-- Othello schema, version 1.
-- All times are UTC ISO 8601 strings ("2026-11-28T12:00:00Z"), which sort correctly as text.
-- Body text of articles is never stored: only headline, metadata and link (plan, Stage 2).

-- ---------------------------------------------------------------- people and settings
CREATE TABLE users (
    id                INTEGER PRIMARY KEY,
    username          TEXT NOT NULL UNIQUE COLLATE NOCASE,
    display_name      TEXT NOT NULL,
    password_hash     TEXT NOT NULL,
    role              TEXT NOT NULL DEFAULT 'editor' CHECK (role IN ('admin', 'editor')),
    active_profile_id INTEGER REFERENCES profiles(id) ON DELETE SET NULL,
    disabled          INTEGER NOT NULL DEFAULT 0,
    created_at        TEXT NOT NULL
);

-- A profile is a saved set of pipeline settings. Built-in presets have no owner
-- and cannot be edited; users copy them into their own profiles (answer C2).
CREATE TABLE profiles (
    id            INTEGER PRIMARY KEY,
    owner_user_id INTEGER REFERENCES users(id) ON DELETE CASCADE,
    preset_key    TEXT UNIQUE,
    name          TEXT NOT NULL,
    description   TEXT NOT NULL DEFAULT '',
    is_builtin    INTEGER NOT NULL DEFAULT 0,
    settings_json TEXT NOT NULL,
    created_at    TEXT NOT NULL,
    updated_at    TEXT NOT NULL
);

CREATE TABLE sessions (
    token_hash  TEXT PRIMARY KEY,
    user_id     INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    csrf_token  TEXT NOT NULL,
    created_at  TEXT NOT NULL,
    expires_at  TEXT NOT NULL
);

CREATE TABLE app_settings (
    key        TEXT PRIMARY KEY,
    value_json TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    updated_by INTEGER REFERENCES users(id) ON DELETE SET NULL
);

-- ---------------------------------------------------------------- Stage 1: collection
CREATE TABLE sources (
    id          INTEGER PRIMARY KEY,
    kind        TEXT NOT NULL CHECK (kind IN ('rss', 'gdelt', 'article_import', 'social_import')),
    name        TEXT NOT NULL,
    url         TEXT,
    language    TEXT,
    region      TEXT,
    owner_group TEXT,
    enabled     INTEGER NOT NULL DEFAULT 1,
    config_json TEXT NOT NULL DEFAULT '{}',
    last_run_at TEXT,
    last_status TEXT,
    created_at  TEXT NOT NULL,
    created_by  INTEGER REFERENCES users(id) ON DELETE SET NULL
);

-- An outlet is a publishing website. Owner group and wire flag feed the
-- independence rules used for verification labels (plan item M3).
CREATE TABLE outlets (
    id          INTEGER PRIMARY KEY,
    domain      TEXT NOT NULL UNIQUE,
    name        TEXT,
    owner_group TEXT,
    country     TEXT,
    is_wire     INTEGER NOT NULL DEFAULT 0,
    created_at  TEXT NOT NULL
);

CREATE TABLE runs (
    id          INTEGER PRIMARY KEY,
    kind        TEXT NOT NULL,
    trigger     TEXT NOT NULL,
    user_id     INTEGER REFERENCES users(id) ON DELETE SET NULL,
    profile_id  INTEGER REFERENCES profiles(id) ON DELETE SET NULL,
    job_id      INTEGER,
    status      TEXT NOT NULL DEFAULT 'running',
    started_at  TEXT NOT NULL,
    finished_at TEXT,
    stats_json  TEXT NOT NULL DEFAULT '{}',
    errors_json TEXT NOT NULL DEFAULT '[]'
);
CREATE INDEX idx_runs_started ON runs(started_at);

CREATE TABLE run_sources (
    run_id      INTEGER NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
    source_id   INTEGER NOT NULL REFERENCES sources(id) ON DELETE CASCADE,
    started_at  TEXT,
    finished_at TEXT,
    fetched     INTEGER NOT NULL DEFAULT 0,
    new_items   INTEGER NOT NULL DEFAULT 0,
    duplicates  INTEGER NOT NULL DEFAULT 0,
    rejected    INTEGER NOT NULL DEFAULT 0,
    error       TEXT,
    PRIMARY KEY (run_id, source_id)
);

-- ---------------------------------------------------------------- Stage 2: processing
-- One row per unique link (exact dedup on the hash of the cleaned URL).
-- Social posts are items too (kind = 'social'), so they pass through Stage 2.
CREATE TABLE items (
    id                  INTEGER PRIMARY KEY,
    kind                TEXT NOT NULL CHECK (kind IN ('article', 'social')),
    source_id           INTEGER REFERENCES sources(id) ON DELETE SET NULL,
    outlet_id           INTEGER REFERENCES outlets(id) ON DELETE SET NULL,
    url                 TEXT NOT NULL,
    url_clean           TEXT NOT NULL,
    url_hash            TEXT NOT NULL UNIQUE,
    headline            TEXT NOT NULL,
    language            TEXT,
    country             TEXT,
    headline_translated TEXT,
    translation_lang    TEXT,
    translation_status  TEXT NOT NULL DEFAULT 'pending'
                        CHECK (translation_status IN ('pending', 'not_needed', 'done', 'failed', 'skipped')),
    translation_method  TEXT,
    published_at        TEXT,
    published_at_approx INTEGER NOT NULL DEFAULT 0,
    time_source         TEXT NOT NULL DEFAULT 'feed',
    fetched_at          TEXT NOT NULL,
    author              TEXT,
    fingerprint         TEXT NOT NULL,
    minhash             BLOB,
    near_dup_status     TEXT NOT NULL DEFAULT 'pending'
                        CHECK (near_dup_status IN ('pending', 'unique', 'suggested', 'duplicate')),
    duplicate_of        INTEGER REFERENCES items(id) ON DELETE SET NULL,
    entities_status     TEXT NOT NULL DEFAULT 'pending'
                        CHECK (entities_status IN ('pending', 'done', 'failed')),
    entities_method     TEXT,
    platform            TEXT,
    account_handle      TEXT,
    caption             TEXT,
    transcript          TEXT,
    account_is_public   INTEGER,
    created_at          TEXT NOT NULL
);
CREATE INDEX idx_items_published ON items(published_at);
CREATE INDEX idx_items_kind_time ON items(kind, published_at);
CREATE INDEX idx_items_fingerprint ON items(fingerprint);
CREATE INDEX idx_items_translation ON items(translation_status);
CREATE INDEX idx_items_entities ON items(entities_status);
CREATE INDEX idx_items_neardup ON items(near_dup_status);

-- Raw data as received (metadata only), so items can be processed again.
CREATE TABLE raw_items (
    id           INTEGER PRIMARY KEY,
    run_id       INTEGER REFERENCES runs(id) ON DELETE SET NULL,
    source_id    INTEGER REFERENCES sources(id) ON DELETE SET NULL,
    fetched_at   TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    item_id      INTEGER REFERENCES items(id) ON DELETE SET NULL,
    outcome      TEXT NOT NULL CHECK (outcome IN ('new', 'exact_duplicate', 'rejected')),
    reason       TEXT
);
CREATE INDEX idx_raw_items_item ON raw_items(item_id);

CREATE TABLE near_duplicates (
    item_id     INTEGER NOT NULL REFERENCES items(id) ON DELETE CASCADE,
    original_id INTEGER NOT NULL REFERENCES items(id) ON DELETE CASCADE,
    score       REAL NOT NULL,
    method      TEXT NOT NULL,
    status      TEXT NOT NULL DEFAULT 'suggested' CHECK (status IN ('suggested', 'confirmed', 'rejected')),
    decided_by  INTEGER REFERENCES users(id) ON DELETE SET NULL,
    decided_at  TEXT,
    created_at  TEXT NOT NULL,
    PRIMARY KEY (item_id, original_id)
);

CREATE TABLE entities (
    id   INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    type TEXT NOT NULL DEFAULT 'other' CHECK (type IN ('person', 'place', 'org', 'other')),
    norm TEXT NOT NULL,
    UNIQUE (type, norm)
);
CREATE INDEX idx_entities_norm ON entities(norm);

CREATE TABLE item_entities (
    item_id    INTEGER NOT NULL REFERENCES items(id) ON DELETE CASCADE,
    entity_id  INTEGER NOT NULL REFERENCES entities(id) ON DELETE CASCADE,
    method     TEXT NOT NULL,
    model      TEXT,
    user_id    INTEGER REFERENCES users(id) ON DELETE SET NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (item_id, entity_id)
);
CREATE INDEX idx_item_entities_entity ON item_entities(entity_id);

CREATE TABLE embeddings (
    item_id    INTEGER NOT NULL REFERENCES items(id) ON DELETE CASCADE,
    model      TEXT NOT NULL,
    dim        INTEGER NOT NULL,
    vector     BLOB NOT NULL,
    text_hash  TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (item_id, model)
);

-- ---------------------------------------------------------------- Stage 3: events
CREATE TABLE events (
    id             INTEGER PRIMARY KEY,
    title          TEXT NOT NULL,
    topic          TEXT,
    status         TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'merged', 'archived')),
    merged_into    INTEGER REFERENCES events(id) ON DELETE SET NULL,
    review_status  TEXT NOT NULL DEFAULT 'needs_review' CHECK (review_status IN ('needs_review', 'reviewed')),
    first_seen     TEXT NOT NULL,
    last_updated   TEXT NOT NULL,
    created_method TEXT NOT NULL,
    created_by     INTEGER REFERENCES users(id) ON DELETE SET NULL,
    created_at     TEXT NOT NULL
);
CREATE INDEX idx_events_updated ON events(status, last_updated);

CREATE TABLE event_items (
    event_id   INTEGER NOT NULL REFERENCES events(id) ON DELETE CASCADE,
    item_id    INTEGER NOT NULL REFERENCES items(id) ON DELETE CASCADE,
    status     TEXT NOT NULL DEFAULT 'candidate' CHECK (status IN ('candidate', 'accepted', 'rejected')),
    score      REAL,
    method     TEXT NOT NULL,
    decided_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
    decided_at TEXT,
    created_at TEXT NOT NULL,
    PRIMARY KEY (event_id, item_id)
);
CREATE INDEX idx_event_items_item ON event_items(item_id, status);

-- ---------------------------------------------------------------- Stage 4: social ranking
CREATE TABLE social_candidates (
    event_id       INTEGER NOT NULL REFERENCES events(id) ON DELETE CASCADE,
    item_id        INTEGER NOT NULL REFERENCES items(id) ON DELETE CASCADE,
    score          REAL NOT NULL,
    score_entities REAL NOT NULL DEFAULT 0,
    score_words    REAL NOT NULL DEFAULT 0,
    score_time     REAL NOT NULL DEFAULT 0,
    rank           INTEGER,
    status         TEXT NOT NULL DEFAULT 'candidate' CHECK (status IN ('candidate', 'accepted', 'rejected')),
    method         TEXT NOT NULL,
    decided_by     INTEGER REFERENCES users(id) ON DELETE SET NULL,
    decided_at     TEXT,
    created_at     TEXT NOT NULL,
    PRIMARY KEY (event_id, item_id)
);

-- ---------------------------------------------------------------- models
-- Every model call is recorded with the model name, version and full prompt (plan C6).
CREATE TABLE model_calls (
    id            INTEGER PRIMARY KEY,
    task          TEXT NOT NULL,
    provider      TEXT NOT NULL,
    model         TEXT NOT NULL,
    model_version TEXT,
    is_local      INTEGER NOT NULL,
    prompt_text   TEXT,
    params_json   TEXT NOT NULL DEFAULT '{}',
    response_text TEXT,
    input_tokens  INTEGER,
    output_tokens INTEGER,
    cost_usd      REAL,
    duration_ms   INTEGER,
    status        TEXT NOT NULL,
    error         TEXT,
    user_id       INTEGER REFERENCES users(id) ON DELETE SET NULL,
    run_id        INTEGER REFERENCES runs(id) ON DELETE SET NULL,
    created_at    TEXT NOT NULL
);
CREATE INDEX idx_model_calls_created ON model_calls(created_at);

-- ---------------------------------------------------------------- Stage 5: stories (drafts)
CREATE TABLE stories (
    id                 INTEGER PRIMARY KEY,
    event_id           INTEGER NOT NULL REFERENCES events(id),
    owner_user_id      INTEGER NOT NULL REFERENCES users(id),
    profile_id         INTEGER REFERENCES profiles(id) ON DELETE SET NULL,
    title              TEXT NOT NULL,
    angle_notes        TEXT NOT NULL DEFAULT '',
    angle_input        TEXT NOT NULL DEFAULT 'typed' CHECK (angle_input IN ('typed', 'dictated', 'mixed')),
    status             TEXT NOT NULL DEFAULT 'citations'
                       CHECK (status IN ('citations', 'drafting', 'needs_check', 'checked')),
    current_version_id INTEGER,
    created_method     TEXT NOT NULL DEFAULT 'manual',
    checked_by         INTEGER REFERENCES users(id) ON DELETE SET NULL,
    checked_at         TEXT,
    created_at         TEXT NOT NULL,
    updated_at         TEXT NOT NULL
);

CREATE TABLE story_citations (
    id              INTEGER PRIMARY KEY,
    story_id        INTEGER NOT NULL REFERENCES stories(id) ON DELETE CASCADE,
    item_id         INTEGER NOT NULL REFERENCES items(id),
    number          INTEGER NOT NULL,
    label           TEXT NOT NULL CHECK (label IN ('two_plus_independent', 'single_source',
                                                   'social_unconfirmed', 'conflicting')),
    label_suggested TEXT,
    label_reason    TEXT,
    note            TEXT NOT NULL DEFAULT '',
    status          TEXT NOT NULL DEFAULT 'approved' CHECK (status IN ('approved', 'removed')),
    added_by        INTEGER REFERENCES users(id) ON DELETE SET NULL,
    added_method    TEXT NOT NULL DEFAULT 'manual',
    created_at      TEXT NOT NULL,
    UNIQUE (story_id, item_id),
    UNIQUE (story_id, number)
);

CREATE TABLE story_versions (
    id                  INTEGER PRIMARY KEY,
    story_id            INTEGER NOT NULL REFERENCES stories(id) ON DELETE CASCADE,
    version_no          INTEGER NOT NULL,
    body                TEXT NOT NULL,
    method              TEXT NOT NULL CHECK (method IN ('manual', 'ai', 'ai_edited')),
    model_call_id       INTEGER REFERENCES model_calls(id) ON DELETE SET NULL,
    citation_check_json TEXT,
    note                TEXT NOT NULL DEFAULT '',
    created_by          INTEGER REFERENCES users(id) ON DELETE SET NULL,
    created_at          TEXT NOT NULL,
    UNIQUE (story_id, version_no)
);

-- ---------------------------------------------------------------- audit record (answer A6)
-- Append only: triggers below refuse UPDATE and DELETE. Each row stores the hash
-- of the previous row, so any later tampering breaks the chain and is detectable.
CREATE TABLE audit_log (
    id           INTEGER PRIMARY KEY,
    ts           TEXT NOT NULL,
    user_id      INTEGER,
    actor        TEXT NOT NULL,
    stage        TEXT NOT NULL,
    action       TEXT NOT NULL,
    target_type  TEXT,
    target_id    TEXT,
    details_json TEXT NOT NULL DEFAULT '{}',
    prev_hash    TEXT NOT NULL,
    hash         TEXT NOT NULL
);
CREATE INDEX idx_audit_ts ON audit_log(ts);
CREATE INDEX idx_audit_target ON audit_log(target_type, target_id);

CREATE TRIGGER audit_log_no_update BEFORE UPDATE ON audit_log
BEGIN
    SELECT RAISE(ABORT, 'audit_log is append-only');
END;

CREATE TRIGGER audit_log_no_delete BEFORE DELETE ON audit_log
BEGIN
    SELECT RAISE(ABORT, 'audit_log is append-only');
END;

-- ---------------------------------------------------------------- jobs, schedules, backups
CREATE TABLE jobs (
    id               INTEGER PRIMARY KEY,
    kind             TEXT NOT NULL,
    status           TEXT NOT NULL DEFAULT 'queued'
                     CHECK (status IN ('queued', 'running', 'waiting_review', 'done', 'failed', 'cancelled')),
    user_id          INTEGER REFERENCES users(id) ON DELETE SET NULL,
    profile_id       INTEGER REFERENCES profiles(id) ON DELETE SET NULL,
    params_json      TEXT NOT NULL DEFAULT '{}',
    progress_json    TEXT NOT NULL DEFAULT '{}',
    current_stage    TEXT,
    message          TEXT,
    error            TEXT,
    cancel_requested INTEGER NOT NULL DEFAULT 0,
    created_at       TEXT NOT NULL,
    started_at       TEXT,
    finished_at      TEXT
);
CREATE INDEX idx_jobs_status ON jobs(status, id);

CREATE TABLE schedules (
    id               INTEGER PRIMARY KEY,
    name             TEXT NOT NULL,
    kind             TEXT NOT NULL CHECK (kind IN ('collect', 'pipeline')),
    user_id          INTEGER REFERENCES users(id) ON DELETE CASCADE,
    profile_id       INTEGER REFERENCES profiles(id) ON DELETE CASCADE,
    interval_minutes INTEGER NOT NULL CHECK (interval_minutes >= 15),
    next_run_at      TEXT NOT NULL,
    last_run_at      TEXT,
    enabled          INTEGER NOT NULL DEFAULT 1,
    created_at       TEXT NOT NULL
);

CREATE TABLE backups (
    id         INTEGER PRIMARY KEY,
    file_name  TEXT NOT NULL,
    size_bytes INTEGER NOT NULL,
    trigger    TEXT NOT NULL CHECK (trigger IN ('manual', 'schedule')),
    user_id    INTEGER REFERENCES users(id) ON DELETE SET NULL,
    created_at TEXT NOT NULL
);
