CREATE VIRTUAL TABLE article_terms USING fts5vocab(article_fts, 'row');
PRAGMA user_version = 8;
