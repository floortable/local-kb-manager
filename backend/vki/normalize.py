import hashlib
import json
import re
from datetime import datetime, timezone

REVISION = 1
DISPLAY_DATE = re.compile(r"\d{2}-\d{2}-\d{4} \d{2}:\d{2}")
FILENAME = re.compile(r"[^/\\\x00-\x1f]+\.[A-Za-z0-9]{1,16}")
HEADINGS = {
    "issue", "introduction", "issue/introduction", "issue / introduction",
    "environment", "cause", "resolution", "additional information",
}


def canonical(value):
    return json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(",", ":"), allow_nan=False)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def utc(value):
    return value.astimezone(timezone.utc).isoformat(timespec="microseconds")


def fetched(value):
    try:
        date = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return utc(date) if date.tzinfo else None
    except (AttributeError, ValueError, OverflowError):
        return None


def display_time(value, zone):
    if not value or zone is None:
        return None
    try:
        date = datetime.strptime(value, "%m-%d-%Y %H:%M")
        first = date.replace(tzinfo=zone, fold=0)
        second = date.replace(tzinfo=zone, fold=1)
        return utc(first) if first.utcoffset() == second.utcoffset() else None
    except (ValueError, OverflowError):
        return None


def split_attachments(body):
    lines = body.split("\n")
    headings = [i for i, line in enumerate(lines)
                if line.strip().lower() in {"attachment", "attachments"}]
    if not headings:
        return body, "unreported", []
    start = headings[-1]
    tail = [line.strip() for line in lines[start + 1:] if line.strip()]
    if any(line.lower() in HEADINGS for line in tail):
        return body, "unreported", []
    entries = []
    for i, line in enumerate(tail):
        if line.lower() != "download":
            continue
        candidate = tail[i - 1] if i else ""
        stamp = DISPLAY_DATE.fullmatch(tail[i + 1]) if i + 1 < len(tail) else None
        name = candidate if FILENAME.fullmatch(candidate) else None
        entries.append((name, stamp.group() if stamp else None))
    if not entries:
        return body, "partial", [(None, None)]
    state = "confirmed" if all(name for name, _ in entries) else "partial"
    return "\n".join(lines[:start]).rstrip("\n"), state, entries


def sections(body):
    heading, lines = None, []
    for line in body.split("\n"):
        if line.strip().lower() in HEADINGS:
            if heading is not None or any(value.strip() for value in lines):
                yield heading, "\n".join(lines).strip("\n")
            heading, lines = line.strip(), []
        else:
            lines.append(line)
    yield heading, "\n".join(lines).strip("\n")
