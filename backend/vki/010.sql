CREATE TABLE related_kb_indexed_versions (
    version_id INTEGER PRIMARY KEY REFERENCES article_versions(id) ON DELETE CASCADE
);

CREATE TABLE related_kb_references (
    source_version_id INTEGER NOT NULL REFERENCES article_versions(id) ON DELETE CASCADE,
    article_number TEXT NOT NULL,
    queue_result TEXT,
    PRIMARY KEY (source_version_id, article_number)
);

CREATE INDEX related_kb_dispatch ON related_kb_references(source_version_id, article_number)
WHERE queue_result IS NULL;

PRAGMA user_version=10;
