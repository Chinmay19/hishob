-- core 0001: people, events and links (G1). Released migrations are never edited: change the schema with a new file.
CREATE TABLE people(
    id           INTEGER PRIMARY KEY,
    display_name TEXT NOT NULL,
    notes        TEXT NOT NULL DEFAULT ''
);
CREATE TABLE events(
    id        INTEGER PRIMARY KEY,
    name      TEXT NOT NULL,
    date_from TEXT,                        -- ISO yyyy-mm-dd, optional
    date_to   TEXT,
    kind      TEXT NOT NULL DEFAULT ''     -- trip, party, move ... free text
);
CREATE UNIQUE INDEX idx_events_name ON events(name COLLATE NOCASE);
-- A link between two things, by type and id only. Types are namespaced by module: finance.txn, core.event, core.person.
CREATE TABLE links(
    from_type TEXT NOT NULL,
    from_id   INTEGER NOT NULL,
    to_type   TEXT NOT NULL,
    to_id     INTEGER NOT NULL,
    kind      TEXT NOT NULL,
    PRIMARY KEY (from_type, from_id, to_type, to_id, kind)
);
CREATE INDEX idx_links_to ON links(to_type, to_id);
