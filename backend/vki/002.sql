CREATE VIRTUAL TABLE article_fts USING fts5(title, body, products, tokenize='unicode61');
CREATE VIRTUAL TABLE article_trigram USING fts5(title, body, tokenize='trigram');

CREATE VIEW current_search_documents AS
SELECT a.id, v.title, v.body_text AS body,
       coalesce((SELECT group_concat(p.product_name, ' ') FROM article_products p
                 WHERE p.version_id = v.id), '') AS products
FROM articles a JOIN article_versions v ON v.id = a.current_version_id;

INSERT INTO article_fts(rowid,title,body,products)
SELECT id,title,body,products FROM current_search_documents;
INSERT INTO article_trigram(rowid,title,body)
SELECT id,title,body FROM current_search_documents;

CREATE TRIGGER refresh_article_search AFTER UPDATE OF current_version_id ON articles
WHEN old.current_version_id IS NOT new.current_version_id
BEGIN
    DELETE FROM article_fts WHERE rowid = new.id;
    DELETE FROM article_trigram WHERE rowid = new.id;
    INSERT INTO article_fts(rowid,title,body,products)
    SELECT id,title,body,products FROM current_search_documents WHERE id = new.id;
    INSERT INTO article_trigram(rowid,title,body)
    SELECT id,title,body FROM current_search_documents WHERE id = new.id;
END;

PRAGMA user_version = 2;
