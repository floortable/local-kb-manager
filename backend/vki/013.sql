CREATE TABLE recapture_requests (
    article_id INTEGER PRIMARY KEY REFERENCES articles(id) ON DELETE CASCADE,
    requested_at TEXT NOT NULL
);
PRAGMA user_version = 13;
