import json
import logging
import os
import re
import stat
from datetime import datetime, timezone
from difflib import unified_diff
from uuid import uuid4

from .normalize import (
    REVISION, canonical, digest, display_time, fetched, sections, split_attachments, utc,
)

MAX_BYTES = 8 * 1024 * 1024


def now():
    return utc(datetime.now(timezone.utc))


def field(record, key):
    value = record.get(key)
    return value if isinstance(value, str) else None


def prepare(data):
    record = json.loads(data.decode("utf-8-sig"))
    if not isinstance(record, dict):
        raise ValueError("Expected an object")
    identity = record
    if "status" in record and record_status(record) == "ok" and record.get("parsed") is True:
        # Match the legacy spelling for event identity while preserving the raw JSON.
        # This also separates accepted records from their old lowercase rejection.
        identity = {key: value for key, value in record.items() if key != "status"}
        identity["Status"] = "ok"
    return record, digest(canonical(identity).encode())


def record_status(record):
    if "status" in record and "Status" in record and record["status"] != record["Status"]:
        return None
    return record.get("status", record.get("Status"))


def validate(record, number):
    if record_status(record) != "ok" or record.get("parsed") is not True:
        return "unsuccessful_scrape"
    title, body, url = (field(record, key) for key in ("title", "body", "url"))
    products = record.get("products")
    if not number or not all(value and value.strip() and "\x00" not in value
                             for value in (title, body, url)):
        return "invalid_article"
    if not isinstance(products, list) or not all(isinstance(p, str) and p.strip() for p in products):
        return "invalid_products"
    if re.search(r"(?im)^\s*(?:<!doctype html|<html\b|access denied\s*$|sign in to continue\s*$)", body):
        return "suspected_fallback"
    return None


def store_version(db, article, record, zone):
    body = record["body"].replace("\r\n", "\n").replace("\r", "\n")
    body = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", body)
    text, state, attachments = split_attachments(body)
    products = sorted({p.strip() for p in record["products"]})
    snapshot = [record["title"], record["url"], text, products, state, attachments]
    content_hash = digest(canonical(snapshot).encode())
    existing = db.execute(
        "SELECT id FROM article_versions WHERE article_id=? AND content_hash=? AND normalizer_revision=?",
        (article, content_hash, REVISION),
    ).fetchone()
    if existing:
        return existing["id"]
    version = db.execute(
        """INSERT INTO article_versions(public_id,article_id,content_hash,normalizer_revision,
           title,url,body_raw,body_text,attachment_state) VALUES(?,?,?,?,?,?,?,?,?)""",
        (str(uuid4()), article, content_hash, REVISION, record["title"], record["url"],
         record["body"], text, state),
    ).lastrowid
    db.executemany("INSERT INTO article_sections(public_id,version_id,position,heading,text) VALUES(?,?,?,?,?)",
                   ((str(uuid4()), version, i, heading, content)
                    for i, (heading, content) in enumerate(sections(text))))
    db.executemany("INSERT OR IGNORE INTO products VALUES(?)", ((p,) for p in products))
    db.executemany("INSERT INTO article_products(version_id,product_name) VALUES(?,?)",
                   ((version, p) for p in products))
    db.executemany("INSERT INTO article_attachments VALUES(?,?,?,?,?,?,?)",
                   ((version, i, name, stamp, display_time(stamp, zone),
                     "\n".join(filter(None, (name, stamp))) or None, "parsed" if name else "partial")
                    for i, (name, stamp) in enumerate(attachments)))
    return version


def difference(db, old, new):
    def snapshot(version):
        row = db.execute("SELECT title,url,body_text,attachment_state FROM article_versions WHERE id=?",
                         (version,)).fetchone()
        if not row:
            return {}
        result = dict(row)
        result["products"] = [r[0] for r in db.execute(
            "SELECT product_name FROM article_products WHERE version_id=? ORDER BY product_name", (version,))]
        result["attachments"] = [list(r) for r in db.execute(
            "SELECT filename,display_updated_time FROM article_attachments WHERE version_id=? ORDER BY position",
            (version,))]
        return result

    before, after = snapshot(old), snapshot(new)
    body_diff = list(unified_diff(before.pop("body_text", "").split("\n"),
                                  after.pop("body_text", "").split("\n"), lineterm=""))
    def section_map(version):
        counts, result = {}, {}
        for row in db.execute("SELECT heading,text FROM article_sections WHERE version_id=? ORDER BY position",
                              (version,)):
            heading = row["heading"]
            counts[heading] = counts.get(heading, 0) + 1
            result[(heading, counts[heading])] = row["text"]
        return result

    previous, following = section_map(old), section_map(new)
    section_diffs = [
        {"heading": key[0], "occurrence": key[1],
         "kind": "removed" if key not in following else "added" if key not in previous else "modified",
         "lines": list(unified_diff(previous.get(key, "").splitlines(),
                                    following.get(key, "").splitlines(), lineterm=""))}
        for key in dict.fromkeys([*previous, *following]) if previous.get(key) != following.get(key)
    ]
    return {**{key: [before.get(key), value] for key, value in after.items()
               if before.get(key) != value}, "body": body_diff, "sections": section_diffs}


def ingest(db, path, raw, record, raw_hash, zone):
    if db.execute("SELECT 1 FROM fetch_events WHERE raw_hash=?", (raw_hash,)).fetchone():
        return "duplicate"
    number = field(record, "articleNumber")
    number = number if number and re.fullmatch(r"[0-9]{1,32}", number) else None
    error = validate(record, number)
    stamp = now()
    article = db.execute("SELECT * FROM articles WHERE article_number=?", (number,)).fetchone()
    if not error and not article:
        db.execute("INSERT INTO articles(public_id,article_number,first_seen_at,last_seen_at) VALUES(?,?,?,?)",
                   (str(uuid4()), number, stamp, stamp))
        article = db.execute("SELECT * FROM articles WHERE article_number=?", (number,)).fetchone()
    article_id = article["id"] if article else None
    version = store_version(db, article_id, record, zone) if not error else None
    acquired = field(record, "fetchedAt")
    first = field(record, "firstFetchedAt")
    updated = field(record, "updatedTime")
    acquired_utc = fetched(acquired)
    fetch_id = db.execute(
        """INSERT INTO fetch_events(raw_hash,article_id,article_number,version_id,path,source_file,raw_json,
           fetched_raw,fetched_at,first_fetched_raw,first_fetched_at,updated_raw,updated_at,ingested_at,
           status,parsed,error) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (raw_hash, article_id, number, version, path, field(record, "sourceFile") if not error else None,
         raw.decode("utf-8-sig") if not error else None, acquired if not error else None, acquired_utc,
         first if not error else None, fetched(first), updated if not error else None,
         display_time(updated, zone), stamp,
         record_status(record) if record_status(record) in ("ok", "error") else None,
         record.get("parsed") if type(record.get("parsed")) is bool else None, error),
    ).lastrowid
    if error:
        return error
    db.execute("UPDATE articles SET last_seen_at=? WHERE id=?", (stamp, article_id))
    current = db.execute("SELECT * FROM fetch_events WHERE id=?", (article["current_fetch_id"],)).fetchone()
    if current and (not acquired_utc or (acquired_utc, raw_hash) <=
                    (current["fetched_at"] or "", current["raw_hash"])):
        return "historical"
    old = article["current_version_id"]
    kind = "initial" if old is None else "content" if old != version else "metadata"
    diff = difference(db, old, version) if old != version else {}
    if current and current["updated_raw"] != updated:
        diff["updated_time"] = [current["updated_raw"], updated]
    db.execute("INSERT INTO article_changes(article_id,from_version_id,to_version_id,fetch_id,kind,diff_json) "
               "VALUES(?,?,?,?,?,?)", (article_id, old, version, fetch_id, kind, canonical(diff)))
    db.execute("UPDATE articles SET current_version_id=?, current_fetch_id=? WHERE id=?",
               (version, fetch_id, article_id))
    return kind


def read_file(path):
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:
        before = os.fstat(stream.fileno())
        if not stat.S_ISREG(before.st_mode) or before.st_size > MAX_BYTES:
            raise OSError("Unsupported input file")
        data = stream.read(MAX_BYTES + 1)
        after = path.lstat()
        attributes = ("st_dev", "st_ino", "st_size", "st_mtime_ns", "st_ctime_ns")
        if len(data) != before.st_size or any(getattr(before, key) != getattr(after, key) for key in attributes):
            raise OSError("File changed while reading")
        return data


def archive_file(path, directory, expected_hash):
    """Claim a pathname before the final hash check so a producer rename cannot race the move."""
    if digest(read_file(path)) != expected_hash:
        return
    name = str(uuid4())
    claimed = path.parent / f"vki-pending-{name}.json"
    os.rename(path, claimed)
    published = False
    try:
        if digest(read_file(claimed)) != expected_hash:
            return
        # A directory reserved exclusively for this move makes rename safe
        # without requiring permission to hard-link a producer-owned file.
        destination = directory / name
        destination.mkdir()
        try:
            os.rename(claimed, destination / path.name)
        except OSError:
            destination.rmdir()
            raise
        published = True
    finally:
        if not published:
            try:
                os.link(claimed, path, follow_symlinks=False)
            except FileExistsError:
                # The producer has already published a new file. Keep both inputs.
                pass
            else:
                claimed.unlink()


def try_archive(path, directory, file_hash):
    if directory is None:
        return
    try:
        archive_file(path, directory, file_hash)
    except OSError as exc:
        logging.warning("Could not archive input (errno %s); retrying on a later scan.", exc.errno)


def scan(db, root, zone, *, archive=False):
    if not root.is_dir():
        raise OSError("Incoming directory is unavailable")
    archive_dir = None
    if archive:
        archive_dir = root / "Archive"
        archive_dir.mkdir(exist_ok=True)
        if not stat.S_ISDIR(archive_dir.lstat().st_mode):
            raise OSError("Archive must be a directory under incoming")
    pending = []
    # Unlike glob, a failed directory read raises and leaves current errors intact.
    for path in sorted(entry for entry in root.iterdir() if entry.name.endswith(".json")):
        if path.is_symlink():
            continue
        file_hash = ""
        try:
            raw = read_file(path)
            file_hash = digest(raw)
            previous = db.execute("SELECT file_hash,error FROM import_files WHERE path=?", (path.name,)).fetchone()
            if previous and previous[0] == file_hash:
                if previous["error"] is None:
                    try_archive(path, archive_dir, file_hash)
                continue
            record, raw_hash = prepare(raw)
            pending.append((fetched(field(record, "fetchedAt")) or "", path.name, raw, record, raw_hash, file_hash))
        except (ValueError, OSError, RecursionError) as exc:
            with db:
                mark(db, path.name, file_hash, "unreadable_file" if isinstance(exc, OSError) else "invalid_json")
    for _, path, raw, record, raw_hash, file_hash in sorted(pending, key=lambda item: item[:2]):
        with db:
            db.execute("BEGIN IMMEDIATE")
            ingest(db, path, raw, record, raw_hash, zone)
            event = db.execute("SELECT error,article_number FROM fetch_events WHERE raw_hash=?", (raw_hash,)).fetchone()
            mark(db, path, file_hash, event["error"], event["article_number"])
        if event["error"] is None:
            try_archive(root / path, archive_dir, file_hash)
    clear_missing_errors(db, root)


def clear_missing_errors(db, root):
    missing = []
    for row in db.execute("SELECT path FROM import_files WHERE error IS NOT NULL"):
        try:
            (root / row["path"]).lstat()
        except FileNotFoundError:
            missing.append((row["path"],))
    if missing:
        with db:
            db.executemany("DELETE FROM import_files WHERE path=? AND error IS NOT NULL", missing)


def mark(db, path, file_hash, error, article_number=None):
    db.execute("INSERT INTO import_files(path,file_hash,checked_at,error,article_number) VALUES(?,?,?,?,?) "
               "ON CONFLICT(path) DO UPDATE SET file_hash=excluded.file_hash,checked_at=excluded.checked_at,"
               "error=excluded.error,article_number=excluded.article_number",
               (path, file_hash, now(), error, article_number))
