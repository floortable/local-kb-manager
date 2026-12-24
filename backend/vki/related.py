import re
from urllib.parse import parse_qsl, urlsplit

from .queue import enqueue


NUMBER = re.compile(r"[0-9]{1,32}")
REFERENCE = re.compile(
    r"(?<![a-z0-9_-])(?:KB[ \t]*[-:#：]?[ \t]*|Article[ \t]+(?:ID|Number)[ \t]*[:=#][ \t]*)"
    r"([0-9]{1,32})(?![a-z0-9_-]|\.[0-9])",
    re.IGNORECASE | re.ASCII,
)
LABELED_LIST = re.compile(
    r"^[ \t]*(?:Related[ \t]+(?:KBs?|Articles?)|関連[ \t]*KB(?:番号)?)"
    r"[ \t]*[:：][ \t]*([0-9]{1,32}(?:[ \t]*[,、][ \t]*[0-9]{1,32})*)[ \t]*$",
    re.IGNORECASE | re.MULTILINE,
)
URL = re.compile(r"""https?://[^\s<>"']+""", re.IGNORECASE)
ARTICLE_PATH = re.compile(r"/(?:kb|articles?)/([0-9]{1,32})(?:/|$)", re.IGNORECASE)


def url_host(url):
    try:
        return urlsplit(url).hostname
    except ValueError:
        return None


def related_numbers(body, source_url, source_number):
    host = url_host(source_url)
    text = URL.sub(" ", body)
    numbers = {match[1] for match in REFERENCE.finditer(text)}
    for match in LABELED_LIST.finditer(text):
        numbers.update(NUMBER.findall(match[1]))
    for match in URL.finditer(body):
        link = match[0].rstrip(".,;!)]}")
        if not host or url_host(link) != host:
            continue
        parts = urlsplit(link)
        candidates = {
            value for key, value in parse_qsl(parts.query, keep_blank_values=True)
            if key.lower() in {"articleid", "articlenumber"}
        }
        candidates.update(ARTICLE_PATH.findall(parts.path))
        if len(candidates) == 1:
            number = candidates.pop()
            if NUMBER.fullmatch(number):
                numbers.add(number)
    numbers.discard(source_number)
    return sorted(numbers)


def queue_related(db, path):
    while versions := db.execute("""
        SELECT v.id, v.body_text, v.url, a.article_number
        FROM articles a JOIN article_versions v ON v.id=a.current_version_id
        WHERE NOT EXISTS (
            SELECT 1 FROM related_kb_indexed_versions i WHERE i.version_id=v.id
        )
        ORDER BY v.id LIMIT 100
    """).fetchall():
        with db:
            for version_id, body, url, number in versions:
                db.executemany("""
                    INSERT OR IGNORE INTO related_kb_references(source_version_id, article_number)
                    VALUES (?, ?)
                """, ((version_id, target) for target in related_numbers(body, url, number)))
                db.execute("INSERT OR IGNORE INTO related_kb_indexed_versions VALUES (?)", (version_id,))

    while references := db.execute("""
        SELECT r.source_version_id, r.article_number
        FROM related_kb_references r JOIN articles a ON a.current_version_id=r.source_version_id
        WHERE r.queue_result IS NULL
        ORDER BY r.source_version_id, r.article_number LIMIT 100
    """).fetchall():
        for version_id, number in references:
            result = enqueue(db, path, number)
            with db:
                db.execute("""
                    UPDATE related_kb_references SET queue_result=?
                    WHERE source_version_id=? AND article_number=?
                """, (result, version_id, number))
