-- Plan item M2 (answer: keys typed in Settings, stored encrypted).
-- ciphertext is encrypted with the key in secret.key in the data folder, which is
-- never stored in the database. hint holds the last four characters for display.
CREATE TABLE api_keys (
    provider   TEXT PRIMARY KEY,
    ciphertext BLOB NOT NULL,
    hint       TEXT NOT NULL,
    updated_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
    updated_at TEXT NOT NULL
);
