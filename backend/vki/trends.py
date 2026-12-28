"""Group recent KBs using the first indexed passage of each current version."""
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from threading import Lock

from .search import KB_UPDATE_DAY
from .semantic import EMBEDDING_REVISION, SOURCE_KIND, SOURCE_REVISION


TRENDS_LOCK = Lock()
MAX_ARTICLES = 12000


@lru_cache(maxsize=1)
def cached_trends(cache_window, today, connect):
    from contextlib import closing

    with closing(connect(read_only=True)) as db:
        return topic_trends(db, today)


def topic_trends(db, today=None):
    try:
        import numpy as np
    except ImportError:
        return {"status": "unavailable", "items": []}

    today = today or datetime.now(timezone.utc).date()
    start, middle = (today - timedelta(days=days) for days in (56, 28))
    records = db.execute(f"""
        SELECT a.article_number, v.title, v.public_id, {KB_UPDATE_DAY} AS update_day,
               p.vector
        FROM articles a JOIN article_versions v ON v.id=a.current_version_id
        JOIN fetch_events f ON f.id=a.current_fetch_id
        LEFT JOIN search_documents d ON d.version_id=v.id AND d.source_kind=?
            AND d.source_revision=? AND d.embedding_revision=?
        LEFT JOIN search_passages p ON p.document_id=d.id AND p.position=0
        WHERE {KB_UPDATE_DAY} >= ? AND {KB_UPDATE_DAY} < ?
        ORDER BY a.id LIMIT ?
    """, (SOURCE_KIND, SOURCE_REVISION, EMBEDDING_REVISION, start.isoformat(),
          today.isoformat(), MAX_ARTICLES + 1)).fetchall()
    if len(records) > MAX_ARTICLES:
        return {"status": "limit", "items": []}

    counts = [sum(row[3] < middle.isoformat() for row in records)]
    counts.append(len(records) - counts[0])
    indexed = [row for row in records if row[4] is not None]
    previous = np.array([row[3] < middle.isoformat() for row in indexed], dtype=bool)
    coverage = [int(previous.sum()), int((~previous).sum())]
    result = {"status": "ready", "items": [], "totals": counts, "indexed": coverage,
              "start": start.isoformat(), "middle": middle.isoformat(), "end": today.isoformat()}
    if len(indexed) < 12 or any(total and ready / total < .8 for ready, total in zip(coverage, counts)):
        return {**result, "status": "insufficient"}

    vectors = np.stack([np.frombuffer(row[4], dtype="<f4") for row in indexed])
    size = min(32, max(3, round(len(indexed) ** .5)))
    seeds = [vectors[len(vectors) // 2]]
    nearest = vectors @ seeds[0]
    for _ in range(size - 1):
        seeds.append(vectors[nearest.argmin()])
        nearest = np.maximum(nearest, vectors @ seeds[-1])
    centers = np.stack(seeds)
    for _ in range(6):
        memberships = (vectors @ centers.T).argmax(axis=1)
        for index in range(size):
            members = vectors[memberships == index]
            if len(members):
                center = members.mean(axis=0)
                centers[index] = center / max(float(np.linalg.norm(center)), 1e-8)

    scores = vectors @ centers.T
    memberships = scores.argmax(axis=1)
    for index in range(size):
        members = (memberships == index) & (scores[:, index] >= .78)
        before = int((members & previous).sum())
        after = int((members & ~previous).sum())
        share_before = before / max(1, coverage[0])
        share_after = after / max(1, coverage[1])
        if after < 5 or after - before < 3 or share_after <= share_before:
            continue
        recent = np.flatnonzero(members & ~previous)
        examples = sorted(recent, key=lambda row: -scores[row, index])[:3]
        weeks = [0] * 8
        for row in np.flatnonzero(members):
            week = (datetime.fromisoformat(indexed[row][3]).date() - start).days // 7
            weeks[week] += 1
        result["items"].append({
            "before": before, "after": after, "weeks": weeks,
            "share_before": share_before, "share_after": share_after,
            "examples": [dict(zip(("article_number", "title", "version_id"), indexed[row][:3]))
                         for row in examples],
        })
    result["items"].sort(key=lambda item: (item["after"] - item["before"],
                                          item["share_after"] - item["share_before"]), reverse=True)
    result["items"] = result["items"][:6]
    return result
