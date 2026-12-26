"""Read models for the dashboard and article screens."""
import json
import re
from datetime import datetime, timedelta, timezone

from .analyses import analysis_summaries
from .search import KB_UPDATE_DAY, KB_UPDATE_ORDER
from .sources import chrome_pending_count, source_totals


def rows(db, sql, args=()):
    return [dict(row) for row in db.execute(sql, args)]


def inventory(db, number="", after="", limit="100"):
    if any(value and not re.fullmatch(r"[0-9]{1,32}", value) for value in (number, after)):
        raise ValueError("Invalid article number")
    limit = int(limit)
    if not 1 <= limit <= 500 or (number and after):
        raise ValueError("Invalid inventory query")
    base = """
        SELECT a.article_number, f.updated_raw, f.updated_at, f.fetched_at
        FROM articles a JOIN fetch_events f ON f.id=a.current_fetch_id
        WHERE a.current_version_id IS NOT NULL
    """
    if number:
        result = rows(db, base + " AND a.article_number=?", (number,))
        return {"article_number": number, "imported": bool(result), "item": result[0] if result else None}
    result = rows(db, base + " AND a.article_number>? ORDER BY a.article_number LIMIT ?", (after, limit + 1))
    return {"items": result[:limit], "next_after": result[limit - 1]["article_number"] if len(result) > limit else None}


def registration_activity(db, today=None):
    today = today or datetime.now(timezone.utc).date()
    start = today - timedelta(days=29)
    end = today + timedelta(days=1)
    counts = dict(db.execute("""
        SELECT substr(first_seen_at, 1, 10), count(*) FROM articles
        WHERE first_seen_at >= ? AND first_seen_at < ? GROUP BY 1
    """, (start.isoformat(), end.isoformat())).fetchall())
    return {"timezone": "UTC", "days": daily_window(counts, today)}


def daily_window(counts, today):
    days = [(today - timedelta(days=offset)).isoformat() for offset in range(29, -1, -1)]
    return [{"date": day, "count": counts.get(day, 0)} for day in days]


def update_activity(distribution, today=None):
    today = today or datetime.now(timezone.utc).date()
    counts = {item["date"]: item["count"] for item in distribution}
    return {"days": daily_window(counts, today)}


def update_date_distribution(db):
    return rows(db, f"""
        SELECT day AS date, count(*) AS count
        FROM (
            SELECT {KB_UPDATE_DAY} AS day
            FROM articles a JOIN fetch_events f ON f.id=a.current_fetch_id
            WHERE a.current_version_id IS NOT NULL
        )
        WHERE day IS NOT NULL
        GROUP BY day ORDER BY day
    """)


def overview(db, queue_path=None):
    metrics = dict(db.execute("""
        SELECT (SELECT count(*) FROM articles) AS articles,
               (SELECT count(*) FROM article_versions) AS versions,
               (SELECT count(*) FROM article_changes WHERE kind='content') AS changes,
               (SELECT count(*) FROM fetch_events WHERE error IS NOT NULL) AS failed_fetches,
               (SELECT count(*) FROM import_files WHERE error IS NOT NULL) AS files_with_errors,
               (SELECT max(checked_at) FROM import_files) AS last_file_check
    """).fetchone())
    metrics["chrome_pending"] = chrome_pending_count(db, queue_path) if queue_path is not None else 0
    recent = rows(db, f"""
        SELECT a.article_number, v.title, v.public_id AS version_id, c.kind,
               f.updated_raw, f.updated_at, f.fetched_at, f.ingested_at
        FROM articles a JOIN article_versions v ON v.id=a.current_version_id
        JOIN fetch_events f ON f.id=a.current_fetch_id
        LEFT JOIN article_changes c ON c.fetch_id=f.id
        ORDER BY {KB_UPDATE_ORDER} LIMIT 12
    """)
    products = rows(db, """
        SELECT p.product_name AS name, count(*) AS articles
        FROM articles a JOIN article_products p ON p.version_id=a.current_version_id
        WHERE p.origin='official' GROUP BY p.product_name ORDER BY articles DESC, name
    """)
    issues = rows(db, """
        SELECT f.article_number, f.path AS filename, f.error, f.checked_at,
               a.current_version_id IS NOT NULL AS has_article
        FROM import_files f LEFT JOIN articles a ON a.article_number=f.article_number
        WHERE f.error IS NOT NULL ORDER BY f.checked_at DESC, f.path
    """)
    update_dates = update_date_distribution(db)
    return {"metrics": metrics, "recent": recent, "products": products, "import_issues": issues,
            "sources": source_totals(db), "registration_activity": registration_activity(db),
            "update_dates": update_dates, "update_activity": update_activity(update_dates)}


def article(db, number, version_id=None):
    record = db.execute("""
        SELECT a.id,a.article_number,a.first_seen_at,v.public_id AS current_version_id
        FROM articles a JOIN article_versions v ON v.id=a.current_version_id
        WHERE a.article_number=?
    """, (number,)).fetchone()
    if record is None:
        return None
    version = db.execute("""
        SELECT id,public_id,title,url,body_text,attachment_state FROM article_versions
        WHERE article_id=? AND public_id=?
    """, (record["id"], version_id or record["current_version_id"])).fetchone()
    if version is None:
        return None
    key = (version["id"],)
    versions = rows(db, """
        SELECT v.public_id AS version_id, v.title,
               max(f.fetched_at) AS fetched_at, max(f.ingested_at) AS ingested_at
        FROM article_versions v JOIN fetch_events f ON f.version_id=v.id
        WHERE v.article_id=? GROUP BY v.id ORDER BY fetched_at DESC, v.id DESC
    """, (record["id"],))
    changes = rows(db, """
        SELECT c.kind,c.diff_json,old.public_id AS from_version_id,new.public_id AS to_version_id,
               f.fetched_at,f.ingested_at,f.updated_raw
        FROM article_changes c LEFT JOIN article_versions old ON old.id=c.from_version_id
        JOIN article_versions new ON new.id=c.to_version_id
        JOIN fetch_events f ON f.id=c.fetch_id WHERE c.article_id=? ORDER BY c.id DESC
    """, (record["id"],))
    for change in changes:
        change["diff"] = json.loads(change.pop("diff_json"))
    info = dict(version)
    info.pop("id")
    return {
        "article_number": number,
        "first_seen_at": record["first_seen_at"],
        "current_version_id": record["current_version_id"],
        "version": info,
        "analysis_summary": analysis_summaries(db, [version["public_id"]]).get(version["public_id"]),
        "versions": versions,
        "changes": changes,
        "sections": rows(db, "SELECT heading,text FROM article_sections WHERE version_id=? ORDER BY position", key),
        "attachments": rows(db, """SELECT filename,display_updated_time,parse_status FROM article_attachments
                                  WHERE version_id=? ORDER BY position""", key),
        "products": [row[0] for row in db.execute(
            "SELECT product_name FROM article_products WHERE version_id=? ORDER BY product_name", key)],
        "fetch": dict(db.execute("""
            SELECT fetched_at,updated_raw,updated_at FROM fetch_events WHERE version_id=?
            ORDER BY fetched_at DESC, raw_hash DESC LIMIT 1
        """, key).fetchone()),
    }
