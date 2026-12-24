CREATE TABLE articles (
    id INTEGER PRIMARY KEY, public_id TEXT NOT NULL UNIQUE,
    article_number TEXT NOT NULL UNIQUE, first_seen_at TEXT NOT NULL,
    last_seen_at TEXT NOT NULL,
    current_version_id INTEGER REFERENCES article_versions(id),
    current_fetch_id INTEGER REFERENCES fetch_events(id)
);
CREATE TABLE article_versions (
    id INTEGER PRIMARY KEY, public_id TEXT NOT NULL UNIQUE,
    article_id INTEGER NOT NULL REFERENCES articles(id),
    content_hash TEXT NOT NULL, normalizer_revision INTEGER NOT NULL,
    title TEXT NOT NULL, url TEXT NOT NULL, body_raw TEXT NOT NULL, body_text TEXT NOT NULL,
    attachment_state TEXT NOT NULL,
    UNIQUE(article_id, content_hash, normalizer_revision)
);
CREATE TABLE article_sections (
    id INTEGER PRIMARY KEY, public_id TEXT NOT NULL UNIQUE,
    version_id INTEGER NOT NULL REFERENCES article_versions(id),
    position INTEGER NOT NULL, heading TEXT, text TEXT NOT NULL,
    UNIQUE(version_id, position)
);
CREATE TABLE article_attachments (
    version_id INTEGER NOT NULL REFERENCES article_versions(id),
    position INTEGER NOT NULL, filename TEXT, display_updated_time TEXT,
    updated_at TEXT, evidence_text TEXT, parse_status TEXT NOT NULL,
    PRIMARY KEY(version_id, position)
);
CREATE TABLE products (name TEXT PRIMARY KEY);
CREATE TABLE article_products (
    version_id INTEGER NOT NULL REFERENCES article_versions(id),
    product_name TEXT NOT NULL REFERENCES products(name),
    origin TEXT NOT NULL DEFAULT 'official',
    PRIMARY KEY(version_id, product_name, origin)
);
CREATE TABLE fetch_events (
    id INTEGER PRIMARY KEY, raw_hash TEXT NOT NULL UNIQUE,
    article_id INTEGER REFERENCES articles(id), article_number TEXT,
    version_id INTEGER REFERENCES article_versions(id),
    path TEXT NOT NULL, source_file TEXT, raw_json TEXT,
    fetched_raw TEXT, fetched_at TEXT, first_fetched_raw TEXT, first_fetched_at TEXT,
    updated_raw TEXT, updated_at TEXT, ingested_at TEXT NOT NULL,
    status TEXT, parsed INTEGER, error TEXT
);
CREATE INDEX fetch_article ON fetch_events(article_id, fetched_at);
CREATE TABLE article_changes (
    id INTEGER PRIMARY KEY, article_id INTEGER NOT NULL REFERENCES articles(id),
    from_version_id INTEGER REFERENCES article_versions(id),
    to_version_id INTEGER NOT NULL REFERENCES article_versions(id),
    fetch_id INTEGER NOT NULL UNIQUE REFERENCES fetch_events(id),
    kind TEXT NOT NULL, diff_json TEXT NOT NULL
);
CREATE TABLE import_files (
    path TEXT PRIMARY KEY, file_hash TEXT NOT NULL,
    checked_at TEXT NOT NULL, error TEXT
);
PRAGMA user_version = 1;
