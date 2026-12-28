"""Read models for the KB analysis screen."""
from datetime import timedelta

from .search import KB_UPDATE_DAY


def product_and_return_insights(db, today):
    start = today - timedelta(weeks=13)
    weekly = {}
    for product, week, count in db.execute(f"""
        WITH current_updates AS (
            SELECT a.current_version_id AS version_id, {KB_UPDATE_DAY} AS day
            FROM articles a JOIN fetch_events f ON f.id=a.current_fetch_id
        )
        SELECT p.product_name, CAST((julianday(u.day) - julianday(?)) / 7 AS INTEGER), count(*)
        FROM current_updates u JOIN article_products p ON p.version_id=u.version_id
        WHERE p.origin='official' AND u.day >= ? AND u.day < ?
        GROUP BY 1, 2 ORDER BY 1, 2
    """, (start.isoformat(), start.isoformat(), today.isoformat())):
        weekly.setdefault(product, [0] * 13)[week] = count
    ranked = sorted(weekly, key=lambda name: (-sum(weekly[name]), name))[:8]

    recent = today - timedelta(days=28)
    returns = db.execute(f"""
        WITH current_updates AS (
            SELECT a.id, a.article_number, a.current_fetch_id, v.title, v.public_id AS version_id,
                   {KB_UPDATE_DAY} AS day
            FROM articles a JOIN article_versions v ON v.id=a.current_version_id
            JOIN fetch_events f ON f.id=a.current_fetch_id
        ), previous AS (
            SELECT u.*, (
                SELECT max({KB_UPDATE_DAY}) FROM fetch_events f
                WHERE f.article_id=u.id AND f.version_id IS NOT NULL AND f.error IS NULL
                  AND f.id<>u.current_fetch_id AND {KB_UPDATE_DAY}<u.day
            ) AS previous_day
            FROM current_updates u WHERE u.day>=? AND u.day<?
        )
        SELECT article_number, title, version_id, day, previous_day
        FROM previous WHERE previous_day<=date(day, '-3 years')
        ORDER BY day DESC, article_number LIMIT 12
    """, (recent.isoformat(), today.isoformat()))
    return {
        "weeks": [(start + timedelta(weeks=i)).isoformat() for i in range(13)],
        "products": [{"name": name, "counts": weekly[name]} for name in ranked],
        "returns": [dict(row) for row in returns],
        "returns_start": recent.isoformat(),
        "end": today.isoformat(),
    }
