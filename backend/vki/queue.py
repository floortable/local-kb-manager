"""Append-only shared KB request queue."""
import fcntl
import os
import re
import stat

from .normalize import display_time, fetched

NUMBER = re.compile(r"[0-9]{1,32}")
MAX_BYTES = 32 * 1024 * 1024


def deliver_pending(db, output):
    pending = db.execute(
        "SELECT file_offset,line FROM queue_requests WHERE delivered=0"
    ).fetchone()
    if pending is None:
        return
    offset, line = pending
    if os.fstat(output.fileno()).st_size < offset:
        raise OSError("Queue was truncated during an unfinished append")
    output.seek(offset)
    tail = output.read(len(line) + 1)
    if not line.startswith(tail):
        raise OSError("Queue changed during an unfinished append")
    output.write(line[len(tail):])
    output.flush()
    os.fsync(output.fileno())
    with db:
        db.execute("UPDATE queue_requests SET delivered=1 WHERE delivered=0")


def enqueue(db, path, number, source_updated=None, zone=None):
    if not isinstance(number, str) or not NUMBER.fullmatch(number):
        raise ValueError("Invalid article number")
    if source_updated is not None and (not isinstance(source_updated, str) or len(source_updated) > 128):
        raise ValueError("Invalid update timestamp")
    fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW | os.O_NONBLOCK, 0o640)
    with os.fdopen(fd, "a+b") as output:
        if not stat.S_ISREG(os.fstat(output.fileno()).st_mode):
            raise OSError("Expected a regular queue file")
        fcntl.flock(output, fcntl.LOCK_EX)
        deliver_pending(db, output)
        article = db.execute("""
            SELECT f.updated_at, f.updated_raw
            FROM articles a LEFT JOIN fetch_events f ON f.id=a.current_fetch_id
            WHERE a.article_number=? AND a.current_version_id IS NOT NULL
        """, (number,)).fetchone()
        revision = ""
        if article is not None:
            if source_updated is None:
                return "imported"
            revision = fetched(source_updated) or display_time(source_updated, zone)
            stored = article[0] or fetched(article[1]) or display_time(article[1], zone)
            if not revision or not stored:
                return "not_comparable"
            if revision <= stored:
                return "imported"
        if db.execute("""
            SELECT 1 FROM queue_requests WHERE article_number=? AND revision>=? LIMIT 1
        """, (number, revision)).fetchone():
            return "refresh_pending" if revision else "pending"
        output.seek(0)
        data = output.read(MAX_BYTES + 1)
        if len(data) > MAX_BYTES:
            raise OSError("Queue full")
        entries = {line.strip() for line in data.decode("utf-8-sig").splitlines() if line.strip()}
        if any(not NUMBER.fullmatch(entry) for entry in entries):
            raise OSError("Invalid queue format")
        if not revision and number in entries:
            return "pending"
        separator = b"" if not data or data.endswith(b"\n") else b"\n"
        line = separator + number.encode("ascii") + b"\n"
        if len(data) + len(line) > MAX_BYTES:
            raise OSError("Queue full")
        # Record the intended offset before writing. On retry, finish or
        # acknowledge the existing bytes instead of appending a second line.
        with db:
            db.execute("INSERT INTO queue_requests(article_number,revision,file_offset,line) VALUES(?,?,?,?)",
                       (number, revision, len(data), line))
        deliver_pending(db, output)
        return "refresh_queued" if revision else "queued"
