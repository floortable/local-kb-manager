"""Shared text queue and durable request identities."""
import fcntl
import os
import re
import stat
from collections import Counter
from contextlib import contextmanager
from tempfile import NamedTemporaryFile

from .normalize import display_time, fetched

NUMBER = re.compile(r"[0-9]{1,32}")
MAX_BYTES = 32 * 1024 * 1024


@contextmanager
def locked_queue(path, *, create=False):
    lock_path = path.with_name(path.name + ".lock")
    flags = os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK
    with os.fdopen(os.open(lock_path, flags | os.O_CREAT, 0o640), "r+b") as lock:
        if not stat.S_ISREG(os.fstat(lock.fileno()).st_mode):
            raise OSError("Expected a regular queue lock file")
        fcntl.flock(lock, fcntl.LOCK_EX)
        fd = os.open(path, flags | os.O_APPEND | (os.O_CREAT if create else 0), 0o640)
        with os.fdopen(fd, "a+b") as output:
            if not stat.S_ISREG(os.fstat(output.fileno()).st_mode):
                raise OSError("Expected a regular queue file")
            yield output


def read_queue(output):
    output.seek(0)
    data = output.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise OSError("Queue full")
    try:
        entries = [line.strip() for line in data.decode("utf-8-sig").splitlines() if line.strip()]
    except UnicodeError as exc:
        raise OSError("Invalid queue encoding") from exc
    if any(not NUMBER.fullmatch(entry) for entry in entries):
        raise OSError("Invalid queue format")
    return data, entries


def revision_time(value, zone):
    return fetched(value) or display_time(value, zone)


def queue_status(db, path, number, item, source_updated=None, zone=None):
    if source_updated is not None and (not isinstance(source_updated, str) or len(source_updated) > 128):
        raise ValueError("Invalid update timestamp")
    if item is not None:
        if source_updated is None:
            return "imported"
        revision = revision_time(source_updated, zone)
        stored = item["updated_at"] or revision_time(item["updated_raw"], zone)
        if not revision or not stored:
            return "update_unknown"
        if revision <= stored:
            return "imported"
        exists = db.execute("""
            SELECT 1 FROM queue_requests WHERE article_number=? AND revision>=? LIMIT 1
        """, (number, revision)).fetchone()
        return "update_queued" if exists else "update_available"

    if db.execute("SELECT 1 FROM queue_requests WHERE article_number=? LIMIT 1", (number,)).fetchone():
        return "queued"
    # Older deployments may have queue entries from before request identities.
    if not path.exists():
        return "missing"
    try:
        with locked_queue(path) as output:
            _, entries = read_queue(output)
    except FileNotFoundError:
        entries = ()
    return "queued" if number in entries else "missing"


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
    with locked_queue(path, create=True) as output:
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
            revision = revision_time(source_updated, zone)
            stored = article[0] or revision_time(article[1], zone)
            if not revision or not stored:
                return "not_comparable"
            if revision <= stored:
                return "imported"
        if db.execute("""
            SELECT 1 FROM queue_requests WHERE article_number=? AND revision>=? LIMIT 1
        """, (number, revision)).fetchone():
            return "refresh_pending" if revision else "pending"
        data, entries = read_queue(output)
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


def prune_imported(db, path, zone=None):
    if not path.exists():
        return
    with locked_queue(path) as output:
        deliver_pending(db, output)
        _, entries = read_queue(output)
        if not entries:
            return
        # Read current versions and pending revision identities from one DB snapshot.
        with db:
            db.execute("BEGIN")
            imported = {
                number: updated or fetched(raw) or display_time(raw, zone)
                for number, updated, raw in db.execute("""
                    SELECT a.article_number, f.updated_at, f.updated_raw
                    FROM articles a LEFT JOIN fetch_events f ON f.id=a.current_fetch_id
                    WHERE a.current_version_id IS NOT NULL
                """)
            }
            outstanding = Counter(
                number for number, revision in db.execute(
                    "SELECT article_number,revision FROM queue_requests WHERE revision<>''"
                )
                if number in imported and (imported[number] is None or revision > imported[number])
            )
        # Revision requests are appended in increasing order. Retain the last
        # N entries so an older request cannot consume a newer request's row.
        kept = []
        for number in reversed(entries):
            if number not in imported:
                kept.append(number)
            elif outstanding[number] > 0:
                kept.append(number)
                outstanding[number] -= 1
        if len(kept) == len(entries):
            return
        with NamedTemporaryFile(dir=path.parent, prefix=".kb-queue-", delete=False) as replacement:
            temporary = path.with_name(os.path.basename(replacement.name))
            try:
                os.fchmod(replacement.fileno(), stat.S_IMODE(os.fstat(output.fileno()).st_mode))
                replacement.writelines((number + "\n").encode("ascii") for number in reversed(kept))
                replacement.flush()
                os.fsync(replacement.fileno())
                os.replace(temporary, path)
            finally:
                temporary.unlink(missing_ok=True)
