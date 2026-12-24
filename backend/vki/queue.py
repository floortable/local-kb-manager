"""Append-only shared KB request queue."""
import fcntl
import os
import re
import stat

NUMBER = re.compile(r"[0-9]{1,32}")
MAX_BYTES = 32 * 1024 * 1024


def enqueue(db, path, number):
    if not isinstance(number, str) or not NUMBER.fullmatch(number):
        raise ValueError("Invalid article number")
    fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW | os.O_NONBLOCK, 0o640)
    with os.fdopen(fd, "a+b") as output:
        if not stat.S_ISREG(os.fstat(output.fileno()).st_mode):
            raise OSError("Expected a regular queue file")
        fcntl.flock(output, fcntl.LOCK_EX)
        if db.execute("SELECT 1 FROM articles WHERE article_number=? AND current_version_id IS NOT NULL",
                      (number,)).fetchone():
            return "imported"
        output.seek(0)
        data = output.read(MAX_BYTES + 1)
        if len(data) > MAX_BYTES:
            raise OSError("Queue full")
        entries = {line.strip() for line in data.decode("utf-8-sig").splitlines() if line.strip()}
        if any(not NUMBER.fullmatch(entry) for entry in entries):
            raise OSError("Invalid queue format")
        if number in entries:
            return "pending"
        separator = b"" if not data or data.endswith(b"\n") else b"\n"
        line = separator + number.encode("ascii") + b"\n"
        if len(data) + len(line) > MAX_BYTES:
            raise OSError("Queue full")
        output.write(line)
        output.flush()
        os.fsync(output.fileno())
        return "queued"
