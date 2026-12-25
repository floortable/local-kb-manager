"""Validate a browser capture and save it through the regular KB importer."""
import json
import re
from urllib.parse import urlsplit

from .importer import ingest, now, prepare, validate
from .normalize import canonical
from .queue import NUMBER, revision_time
from .sources import client_nickname, origin_metadata, record_notice


MAX_CAPTURE_BYTES = 2 * 1024 * 1024


def capture_article(db, request, peer, zone):
    installation, extension_version = origin_metadata(request)
    nickname = client_nickname(request)
    number = request["number"]
    title, body, url = (request[key] for key in ("title", "body", "url"))
    products, updated = request.get("products"), request.get("updated_at")
    if not installation or not isinstance(number, str) or not NUMBER.fullmatch(number):
        raise ValueError("Invalid capture identity")
    for value, limit in ((title, 1024), (body, 500_000), (url, 4096)):
        if not isinstance(value, str) or not value.strip() or len(value) > limit:
            raise ValueError("Invalid capture field")
    if re.fullmatch(r"(?:wolken|walken)\s*(?:[|–—-]\s*support)?|support", title.strip(), re.I):
        raise ValueError("Expected the KB article title")
    source = urlsplit(url)
    if (source.scheme not in {"http", "https"} or not source.hostname or source.username is not None
            or source.password is not None or any(ord(char) <= 32 or ord(char) == 127 for char in url)):
        raise ValueError("Invalid capture URL")
    if products is not None and (not isinstance(products, list) or len(products) > 100 or any(
        not isinstance(product, str) or not product.strip() or len(product) > 256 or "\0" in product
        for product in products
    )):
        raise ValueError("Invalid capture products")
    if updated is not None and (not isinstance(updated, str) or len(updated) > 128 or "\0" in updated):
        raise ValueError("Invalid capture update timestamp")
    updated = updated.strip() if updated else ""
    record = {"articleNumber": number, "title": title.strip(), "body": body.strip(), "url": url,
              "products": sorted({p.strip() for p in products or []}), "status": "ok", "parsed": True}
    if validate(record, number):
        raise ValueError("Invalid article")
    with db:
        db.execute("BEGIN IMMEDIATE")
        current = db.execute("""
            SELECT f.updated_raw, f.updated_at, f.raw_json FROM articles a
            JOIN fetch_events f ON f.id=a.current_fetch_id WHERE a.article_number=?
        """, (number,)).fetchone()
        received = now()
        status = None
        if current:
            stored = current["updated_at"] or revision_time(current["updated_raw"], zone)
            observed = revision_time(updated, zone)
            if stored and observed and observed < stored:
                return "stale"
            if current["updated_raw"] and not observed and updated != current["updated_raw"]:
                return "unverified_update"
            previous = json.loads(current["raw_json"])
            if products is None:
                record["products"] = sorted({p.strip() for p in previous["products"]})
            if (
                updated == (current["updated_raw"] or "")
                and all(previous[key] == record[key] for key in ("title", "body", "url"))
                and sorted({p.strip() for p in previous["products"]}) == record["products"]
            ):
                status = "unchanged"
        if status is None:
            record["fetchedAt"] = received
            if updated:
                record["updatedTime"] = updated
            raw = canonical(record).encode()
            _, raw_hash = prepare(raw)
            outcome = ingest(db, "chrome-extension", raw, record, raw_hash, zone)
            status = {"content": "updated", "metadata": "updated", "duplicate": "unchanged"}.get(outcome, outcome)
        db.execute("""
            DELETE FROM recapture_requests WHERE article_id=(
                SELECT id FROM articles WHERE article_number=?
            )
        """, (number,))
        record_notice(db, number, received, peer, installation, extension_version, "capture_" + status, nickname)
        return status
