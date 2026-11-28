-- Readers for the processing stage: text, picture and video.
-- Files a person adds become items of kind 'document'. What any reader extracts
-- (from a file, or from an article page fetched on request) is stored in
-- `readings`. Files themselves are not kept: only what was read and a fingerprint.

-- SQLite cannot change a CHECK constraint in place, so `items` and `sources` are
-- rebuilt (the standard create, copy, drop, rename procedure). Foreign keys are
-- switched off by the migration runner while this happens.

CREATE TABLE items_new (
    id                  INTEGER PRIMARY KEY,
    kind                TEXT NOT NULL CHECK (kind IN ('article', 'social', 'document')),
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
INSERT INTO items_new (id, kind, source_id, outlet_id, url, url_clean, url_hash, headline, language, country,
    headline_translated, translation_lang, translation_status, translation_method, published_at, published_at_approx,
    time_source, fetched_at, author, fingerprint, minhash, near_dup_status, duplicate_of, entities_status,
    entities_method, platform, account_handle, caption, transcript, account_is_public, created_at)
SELECT id, kind, source_id, outlet_id, url, url_clean, url_hash, headline, language, country,
    headline_translated, translation_lang, translation_status, translation_method, published_at, published_at_approx,
    time_source, fetched_at, author, fingerprint, minhash, near_dup_status, duplicate_of, entities_status,
    entities_method, platform, account_handle, caption, transcript, account_is_public, created_at
FROM items;
DROP TABLE items;
ALTER TABLE items_new RENAME TO items;
CREATE INDEX idx_items_published ON items(published_at);
CREATE INDEX idx_items_kind_time ON items(kind, published_at);
CREATE INDEX idx_items_fingerprint ON items(fingerprint);
CREATE INDEX idx_items_translation ON items(translation_status);
CREATE INDEX idx_items_entities ON items(entities_status);
CREATE INDEX idx_items_neardup ON items(near_dup_status);

CREATE TABLE sources_new (
    id          INTEGER PRIMARY KEY,
    kind        TEXT NOT NULL CHECK (kind IN ('rss', 'gdelt', 'article_import', 'social_import', 'file_import')),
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
INSERT INTO sources_new (id, kind, name, url, language, region, owner_group, enabled, config_json, last_run_at,
    last_status, created_at, created_by)
SELECT id, kind, name, url, language, region, owner_group, enabled, config_json, last_run_at, last_status,
    created_at, created_by
FROM sources;
DROP TABLE sources;
ALTER TABLE sources_new RENAME TO sources;

CREATE TABLE readings (
    id             INTEGER PRIMARY KEY,
    item_id        INTEGER NOT NULL REFERENCES items(id) ON DELETE CASCADE,
    reader         TEXT NOT NULL CHECK (reader IN ('text', 'picture', 'video')),
    origin         TEXT NOT NULL CHECK (origin IN ('upload', 'folder', 'article_page')),
    file_name      TEXT,
    file_ext       TEXT,
    file_size      INTEGER,
    file_sha256    TEXT,
    file_path      TEXT,
    status         TEXT NOT NULL DEFAULT 'pending'
                   CHECK (status IN ('pending', 'waiting', 'done', 'failed', 'skipped')),
    method         TEXT,
    title          TEXT,
    text           TEXT,
    language       TEXT,
    details_json   TEXT NOT NULL DEFAULT '{}',
    model_call_ids TEXT NOT NULL DEFAULT '[]',
    error          TEXT,
    created_by     INTEGER REFERENCES users(id) ON DELETE SET NULL,
    created_at     TEXT NOT NULL,
    read_at        TEXT
);
CREATE INDEX idx_readings_item ON readings(item_id);
CREATE INDEX idx_readings_status ON readings(status);
CREATE UNIQUE INDEX idx_readings_item_file ON readings(item_id, file_sha256) WHERE file_sha256 IS NOT NULL;
