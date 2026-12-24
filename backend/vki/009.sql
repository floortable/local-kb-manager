CREATE TABLE analysis_categories (
    id TEXT PRIMARY KEY,
    axis TEXT NOT NULL,
    label TEXT NOT NULL,
    aliases_json TEXT NOT NULL
);
CREATE TABLE analysis_category_names (
    axis TEXT NOT NULL,
    normalized TEXT NOT NULL,
    category_id TEXT NOT NULL REFERENCES analysis_categories(id),
    PRIMARY KEY (axis, normalized)
);
INSERT INTO analysis_categories VALUES
    ('type.troubleshooting','article_types','障害・トラブルシューティング','["障害","troubleshooting"]'),
    ('type.known_bug','article_types','既知バグ','["バグ","known bug"]'),
    ('type.specification','article_types','仕様・制限','["仕様","制限事項","specification"]'),
    ('type.how_to','article_types','操作手順','["how-to"]'),
    ('type.faq','article_types','FAQ','[]'),
    ('type.announcement','article_types','アナウンス','["announcement"]'),
    ('type.security','article_types','脆弱性・セキュリティ情報','["脆弱性","security advisory"]'),
    ('type.other','article_types','その他','["other"]');
INSERT INTO analysis_category_names SELECT axis, lower(label), id FROM analysis_categories;
INSERT OR IGNORE INTO analysis_category_names
    SELECT c.axis, lower(j.value), c.id FROM analysis_categories c, json_each(c.aliases_json) j;

CREATE TABLE kb_analyses (
    id INTEGER PRIMARY KEY,
    version_id INTEGER NOT NULL REFERENCES article_versions(id),
    schema_version TEXT NOT NULL,
    prompt_revision TEXT NOT NULL,
    model TEXT,
    analyzed_at TEXT NOT NULL,
    fingerprint TEXT NOT NULL,
    result_json TEXT NOT NULL,
    UNIQUE(version_id, fingerprint)
);
CREATE INDEX kb_analyses_version ON kb_analyses(version_id, id DESC);
CREATE TABLE kb_analysis_reviews (
    id INTEGER PRIMARY KEY,
    analysis_id INTEGER NOT NULL REFERENCES kb_analyses(id),
    field TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('confirmed','incorrect','corrected')),
    note TEXT NOT NULL,
    replacement_json TEXT,
    reviewed_at TEXT NOT NULL
);
CREATE INDEX kb_analysis_reviews_field ON kb_analysis_reviews(analysis_id, field, id DESC);

CREATE TABLE analysis_category_candidates (
    id INTEGER PRIMARY KEY,
    axis TEXT NOT NULL,
    normalized TEXT NOT NULL,
    label TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','accepted','merged','rejected')),
    category_id TEXT REFERENCES analysis_categories(id),
    UNIQUE(axis, normalized)
);
CREATE TABLE analysis_candidate_mentions (
    analysis_id INTEGER NOT NULL REFERENCES kb_analyses(id),
    candidate_id INTEGER NOT NULL REFERENCES analysis_category_candidates(id),
    suggestion_json TEXT NOT NULL,
    PRIMARY KEY(analysis_id, candidate_id)
);
PRAGMA user_version = 9;
