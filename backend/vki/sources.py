"""Audit accepted queue notifications and correlate initial KB registrations."""
import re
from ipaddress import ip_address
from uuid import UUID

from .queue import locked_queue, read_queue


def origin_metadata(request):
    if not isinstance(request, dict):
        raise ValueError("Expected an object")
    installation = request.get("installation_id")
    version = request.get("extension_version")
    if installation is not None:
        if not isinstance(installation, str) or len(installation) != 36:
            raise ValueError("Invalid installation ID")
        installation = str(UUID(installation))
    if version is not None and (not isinstance(version, str) or not re.fullmatch(r"[0-9.]{1,24}", version)):
        raise ValueError("Invalid extension version")
    return installation, version


def client_nickname(request):
    nickname = request.get("nickname", "")
    if not isinstance(nickname, str) or len(nickname) > 60 or any(
        ord(char) < 32 or ord(char) == 127 for char in nickname
    ):
        raise ValueError("Invalid nickname")
    return nickname.strip() or None


def record_notice(db, number, received_at, peer, installation, version, status, nickname=None):
    with db:
        db.execute("""
            INSERT INTO queue_notices(article_number,received_at,peer_ip,installation_id,extension_version,status,
                                      client_nickname)
            VALUES(?,?,?,?,?,?,?)
        """, (number, received_at, str(ip_address(peer)), installation, version, status, nickname))


def source_totals(db):
    total, matched = db.execute("""
        SELECT count(*), count(CASE WHEN EXISTS (
            SELECT 1 FROM queue_notices n
            WHERE n.article_number=a.article_number AND n.received_at<=a.first_seen_at
            AND n.installation_id IS NOT NULL AND n.status IN ('queued','pending','capture_initial')
        ) THEN 1 END) FROM articles a
    """).fetchone()
    return {"chrome_matched": matched, "other_or_unknown": total - matched}


def chrome_pending_count(db, path):
    try:
        if not path.exists():
            return 0
        with locked_queue(path) as queue:
            _, numbers = read_queue(queue)
    except FileNotFoundError:
        return 0
    except OSError:
        return None
    pending = set(numbers)
    if not pending:
        return 0
    return sum(number in pending for number, in db.execute("""
        SELECT DISTINCT article_number FROM queue_notices
        WHERE installation_id IS NOT NULL
        AND status IN ('queued','pending','refresh_queued','refresh_pending')
    """))


def recent_sources(db, before=""):
    if before and (not before.isascii() or not before.isdecimal() or not 1 <= int(before) <= 2**63 - 1):
        raise ValueError("Invalid cursor")
    clause = "WHERE n.id < ?" if before else ""
    results = [dict(row) for row in db.execute(f"""
        SELECT n.*, s.nickname
        FROM queue_notices n LEFT JOIN source_nicknames s ON s.peer_ip=n.peer_ip
        {clause} ORDER BY n.id DESC LIMIT 51
    """, (int(before),) if before else ())]
    return {"items": results[:50], "next_before": results[49]["id"] if len(results) > 50 else None}


def save_nickname(db, ip, nickname):
    if not isinstance(ip, str) or not isinstance(nickname, str):
        raise ValueError("Invalid nickname")
    ip = str(ip_address(ip))
    nickname = nickname.strip()
    if len(nickname) > 60 or any(ord(char) < 32 for char in nickname):
        raise ValueError("Invalid nickname")
    with db:
        if nickname:
            db.execute("INSERT INTO source_nicknames VALUES(?,?) ON CONFLICT(peer_ip) "
                       "DO UPDATE SET nickname=excluded.nickname", (ip, nickname))
        else:
            db.execute("DELETE FROM source_nicknames WHERE peer_ip=?", (ip,))
