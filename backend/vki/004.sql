CREATE TABLE queue_requests (
    article_number TEXT NOT NULL,
    revision TEXT NOT NULL,
    file_offset INTEGER NOT NULL,
    line BLOB NOT NULL,
    delivered INTEGER NOT NULL DEFAULT 0 CHECK(delivered IN (0, 1)),
    PRIMARY KEY (article_number, revision)
);
CREATE UNIQUE INDEX queue_one_undelivered ON queue_requests(delivered) WHERE delivered=0;
PRAGMA user_version = 4;
