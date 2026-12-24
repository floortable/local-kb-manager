CREATE TABLE queue_notices (
    id INTEGER PRIMARY KEY,
    article_number TEXT NOT NULL,
    received_at TEXT NOT NULL,
    peer_ip TEXT NOT NULL,
    installation_id TEXT,
    extension_version TEXT,
    status TEXT NOT NULL
);
CREATE INDEX queue_notices_article ON queue_notices(article_number,received_at);
CREATE TABLE source_nicknames (
    peer_ip TEXT PRIMARY KEY,
    nickname TEXT NOT NULL
);
PRAGMA user_version = 6;
