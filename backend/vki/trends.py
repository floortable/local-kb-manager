"""Group recent KBs using the first indexed passage of each current version."""
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from threading import Lock

from .insights import product_and_return_insights
from .search import KB_UPDATE_DAY
from .semantic import EMBEDDING_REVISION, SOURCE_KIND, SOURCE_REVISION


TRENDS_LOCK = Lock()
MAX_ARTICLES = 12000


@lru_cache(maxsize=2)
def cached_trends(cache_window, today, connect, include_insights=False):
    from contextlib import closing

    with closing(connect(read_only=True)) as db:
        db.execute("BEGIN")
        semantic = topic_trends(db, today, include_insights)
        if not include_insights:
            return semantic
        return {**product_and_return_insights(db, today), "semantic": semantic}


def topic_trends(db, today=None, include_insights=False):
    try:
        import numpy as np
    except ImportError:
        return {"status": "unavailable", "items": []}

    today = today or datetime.now(timezone.utc).date()
    start, middle = (today - timedelta(days=days) for days in (56, 28))
    records = db.execute(f"""
        SELECT a.article_number, v.title, v.public_id, {KB_UPDATE_DAY} AS update_day,
               p.vector, v.id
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
    topics = []
    for index in range(size):
        members = (memberships == index) & (scores[:, index] >= .78)
        before = int((members & previous).sum())
        after = int((members & ~previous).sum())
        share_before = before / max(1, coverage[0])
        share_after = after / max(1, coverage[1])
        if include_insights and before + after >= 5:
            matching = np.flatnonzero(members)
            representative = matching[scores[matching, index].argmax()]
            topics.append((index, matching, indexed[representative][1]))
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
    if include_insights:
        result.update(semantic_insights(db, np, indexed, vectors, centers, topics, previous))
    return result


def semantic_insights(db, np, indexed, vectors, centers, topics, previous):
    topics = sorted(topics, key=lambda topic: -len(topic[1]))[:8]
    if not topics:
        return {"matrix": [], "map": []}
    assignments = {indexed[row][5]: (topic, bool(previous[row]))
                   for topic, rows, _ in topics for row in rows}
    products = {}
    version_ids = list(assignments)
    for offset in range(0, len(version_ids), 500):
        batch = version_ids[offset:offset + 500]
        placeholders = ",".join("?" for _ in batch)
        for version, product in db.execute(f"""
            SELECT version_id, product_name FROM article_products
            WHERE origin='official' AND version_id IN ({placeholders})
        """, batch):
            topic, older = assignments[version]
            periods = products.setdefault(product, {}).setdefault(topic, [0, 0])
            periods[0 if older else 1] += 1
    ranked = sorted(products, key=lambda name: (-sum(sum(pair) for pair in products[name].values()), name))
    matrix = [{"name": name, "counts": [products[name].get(topic, [0, 0]) for topic, _, _ in topics]}
              for name in ranked[:8]]

    mean = centers.mean(axis=0)
    _, _, axes = np.linalg.svd(centers - mean, full_matrices=False)
    points = []
    for topic_index, (topic, members, _) in enumerate(topics):
        rng = np.random.default_rng(topic)
        sample = np.sort(rng.choice(members, size=min(40, len(members)), replace=False))
        coordinates = (vectors[sample] - mean) @ axes[:2].T
        for row, (x, y) in zip(sample, coordinates):
            number, title, version, day = indexed[row][:4]
            points.append({"article_number": number, "title": title, "version_id": version,
                           "day": day, "topic": topic_index, "x": round(float(x), 5), "y": round(float(y), 5)})
    return {"topics": [title for _, _, title in topics], "matrix": matrix, "map": points}
