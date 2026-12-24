CREATE TABLE search_documents (
    id INTEGER PRIMARY KEY,
    version_id INTEGER NOT NULL REFERENCES article_versions(id) ON DELETE CASCADE,
    source_kind TEXT NOT NULL,
    source_revision TEXT NOT NULL,
    embedding_revision TEXT NOT NULL,
    UNIQUE (version_id, source_kind, source_revision, embedding_revision)
);

CREATE TABLE search_passages (
    document_id INTEGER NOT NULL REFERENCES search_documents(id) ON DELETE CASCADE,
    position INTEGER NOT NULL,
    excerpt TEXT NOT NULL,
    vector BLOB NOT NULL CHECK (length(vector) = 1536),
    PRIMARY KEY (document_id, position)
) WITHOUT ROWID;

PRAGMA user_version = 11;
