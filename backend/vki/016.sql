CREATE VIEW effective_analysis_search_fields AS
WITH fields(field) AS (VALUES ('summary'), ('search_terms')),
latest AS (
    SELECT k.version_id, k.id AS analysis_id, f.field,
           coalesce(
               (SELECT r.replacement_json FROM kb_analysis_reviews r
                WHERE r.analysis_id=k.id AND r.field=f.field AND r.replacement_json IS NOT NULL
                ORDER BY r.id DESC LIMIT 1),
               json_extract(k.result_json, '$.fields.' || f.field)
           ) AS claim,
           (SELECT r.status FROM kb_analysis_reviews r
            WHERE r.analysis_id=k.id AND r.field=f.field ORDER BY r.id DESC LIMIT 1) AS review_status
    FROM kb_analyses k CROSS JOIN fields f
    WHERE k.id=(
        SELECT a.id FROM kb_analyses a WHERE a.version_id=k.version_id
          AND json_type(a.result_json, '$.fields.' || f.field)='object'
        ORDER BY a.id DESC LIMIT 1
    )
)
SELECT version_id, field, json_extract(claim, '$.value') AS value
FROM latest
WHERE review_status IS NOT 'incorrect' AND json_extract(claim, '$.status')='known';

CREATE VIEW analysis_search_index_source AS
SELECT version_id, group_concat(text, char(10)) AS terms
FROM (
    SELECT version_id, trim(value) AS text
    FROM effective_analysis_search_fields WHERE field='summary'
    UNION ALL
    SELECT f.version_id, trim(t.value)
    FROM effective_analysis_search_fields f
    CROSS JOIN json_each(CASE WHEN f.field='search_terms' THEN f.value ELSE '[]' END) t
)
WHERE length(text)>0
GROUP BY version_id;

DELETE FROM analyzed_terms;
INSERT INTO analyzed_terms(rowid, terms)
SELECT version_id, terms FROM analysis_search_index_source;

PRAGMA user_version = 16;
