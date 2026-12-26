CREATE INDEX fetch_events_ingested ON fetch_events(ingested_at);
CREATE INDEX fetch_events_number ON fetch_events(article_number);
PRAGMA user_version = 14;
