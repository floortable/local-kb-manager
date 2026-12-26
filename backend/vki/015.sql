CREATE VIRTUAL TABLE analyzed_terms USING fts5(terms, tokenize='trigram');
PRAGMA user_version = 15;
