-- Plan item M7: a hand-grouped test set used to tune the event grouping threshold.

CREATE TABLE tuning_sets (
    id         INTEGER PRIMARY KEY,
    name       TEXT NOT NULL,
    notes      TEXT NOT NULL DEFAULT '',
    created_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
    created_at TEXT NOT NULL
);

-- group_label is the person's name for the event an item belongs to.
-- Items with the same label are the same event; an empty label means "not labelled yet".
CREATE TABLE tuning_labels (
    set_id      INTEGER NOT NULL REFERENCES tuning_sets(id) ON DELETE CASCADE,
    item_id     INTEGER NOT NULL REFERENCES items(id) ON DELETE CASCADE,
    group_label TEXT NOT NULL DEFAULT '',
    updated_by  INTEGER REFERENCES users(id) ON DELETE SET NULL,
    updated_at  TEXT,
    PRIMARY KEY (set_id, item_id)
);
