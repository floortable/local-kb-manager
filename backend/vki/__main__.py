import argparse
import hmac
import json
import logging
import os
import re
import sqlite3
import time
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
from zoneinfo import ZoneInfo

from .importer import scan
from .queue import enqueue, prune_imported, queue_status
from .search import search
from .views import article, inventory, overview

DB = Path(os.environ.get("VKI_DB", "data/database/vki.sqlite3"))
SCHEMA = 4
STATIC = Path(__file__).with_name("static")


def connect(read_only=False):
    target = DB.resolve().as_uri() + "?mode=ro" if read_only else str(DB)
    db = sqlite3.connect(target, uri=read_only, timeout=5)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys=ON")
    return db


def schema_version(db):
    return db.execute("PRAGMA user_version").fetchone()[0]


def migrate():
    with closing(connect()) as db:
        version = schema_version(db)
        if not 0 <= version <= SCHEMA:
            raise RuntimeError(f"Unsupported schema {version}")
        db.execute("PRAGMA journal_mode=WAL")
        for revision in range(version + 1, SCHEMA + 1):
            sql = Path(__file__).with_name(f"{revision:03}.sql").read_text(encoding="utf-8")
            db.executescript("BEGIN IMMEDIATE;\n" + sql + "\nCOMMIT;")


class HealthHandler(BaseHTTPRequestHandler):
    def do_POST(self):
        token = os.environ.get("VKI_SHARED_QUEUE_TOKEN", "")
        code, result = 404, {"error": "not_found"}
        self.close_connection = True
        if self.path == "/api/v1/queue" and token:
            authorization = self.headers.get("Authorization", "")
            if not hmac.compare_digest(authorization.encode(), ("Bearer " + token).encode()):
                code, result = 401, {"error": "unauthorized"}
            else:
                try:
                    length = int(self.headers.get("Content-Length", "0"))
                    if not 1 <= length <= 1024:
                        raise ValueError("Invalid request size")
                    self.connection.settimeout(5)
                    request = json.loads(self.rfile.read(length))
                    zone_name = os.environ.get("VKI_DISPLAY_TZ")
                    zone = ZoneInfo(zone_name) if zone_name else None
                    with closing(connect()) as db:
                        state = enqueue(db, DB.with_name("pending-kb.txt"), request["number"],
                                        request.get("updated_at"), zone)
                    code, result = 200, {"status": state}
                except (KeyError, TypeError, ValueError):
                    code, result = 400, {"error": "invalid_parameters"}
                except (OSError, sqlite3.Error):
                    code, result = 503, {"error": "queue_unavailable"}
        body = json.dumps(result).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        route = urlsplit(self.path)
        path = route.path
        content_type = "application/json"
        article_path = re.fullmatch(r"/api/v1/articles/([0-9]{1,32})", path)
        if path in {"/", "/app.js", "/app.css"}:
            filename, content_type = {
                "/": ("index.html", "text/html; charset=utf-8"),
                "/app.js": ("app.js", "text/javascript; charset=utf-8"),
                "/app.css": ("app.css", "text/css; charset=utf-8"),
            }[path]
            code, body = 200, (STATIC / filename).read_bytes()
        elif path == "/healthz":
            code, body = 200, b'{"status":"ok"}'
        elif path == "/readyz":
            try:
                with closing(connect(read_only=True)) as db:
                    ready = schema_version(db) == SCHEMA
            except sqlite3.Error:
                ready = False
            code, body = (200, b'{"status":"ready"}') if ready else (503, b'{"status":"unavailable"}')
        elif path in {"/api/v1/search", "/api/v1/overview", "/api/v1/inventory"} or article_path:
            try:
                params = {key: values[-1] for key, values in parse_qs(route.query, max_num_fields=16).items()}
                with closing(connect(read_only=True)) as db:
                    db.execute("BEGIN")
                    if article_path:
                        result = article(db, article_path[1], params.get("version"))
                    elif path == "/api/v1/overview":
                        result = overview(db)
                    elif path == "/api/v1/inventory":
                        source_updated = params.pop("source_updated", None)
                        if source_updated is not None and not params.get("number"):
                            raise ValueError("source_updated requires a number")
                        result = inventory(db, **params)
                        if "article_number" in result:
                            zone_name = os.environ.get("VKI_DISPLAY_TZ")
                            zone = ZoneInfo(zone_name) if zone_name else None
                            result["status"] = queue_status(
                                db, DB.with_name("pending-kb.txt"), result["article_number"],
                                result["item"], source_updated, zone,
                            )
                    else:
                        result = search(db, **params)
                code, body = ((200, json.dumps(result).encode()) if result is not None
                              else (404, b'{"error":"not_found"}'))
            except (ValueError, TypeError):
                code, body = 400, b'{"error":"invalid_parameters"}'
            except (OSError, sqlite3.Error):
                code, body = 503, b'{"status":"unavailable"}'
        else:
            code, body = 404, b'{"status":"not_found"}'
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'self'; object-src 'none'; frame-ancestors 'none'")
        self.end_headers()
        self.wfile.write(body)

    def log_request(self, code="-", size="-"):
        # Search queries may contain private technical identifiers.
        self.log_message("%s %s", self.command, code)


def main():
    logging.basicConfig(level=logging.INFO)
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=("migrate", "scan", "watch", "serve", "export-ids"))
    parser.add_argument("--incoming", type=Path, default=Path("/data/incoming"))
    parser.add_argument("--archive", action="store_true", help="Move saved JSON to incoming/Archive")
    args = parser.parse_args()
    if args.command == "migrate":
        migrate()
        return
    if args.command == "export-ids":
        with closing(connect(read_only=True)) as db:
            for row in db.execute("SELECT article_number FROM articles WHERE current_version_id IS NOT NULL ORDER BY article_number"):
                print(row[0])
        return
    if args.command == "serve":
        with ThreadingHTTPServer(("0.0.0.0", 8080), HealthHandler) as server:
            server.serve_forever()
        return
    zone_name = os.environ.get("VKI_DISPLAY_TZ")
    zone = ZoneInfo(zone_name) if zone_name else None
    interval = max(1, int(os.environ.get("VKI_SCAN_SECONDS", "300")))
    with closing(connect()) as db:
        if schema_version(db) != SCHEMA:
            raise RuntimeError("Run migrate before importing")
        while True:
            try:
                scan(db, args.incoming, zone, archive=args.archive)
                prune_imported(db, DB.with_name("pending-kb.txt"), zone)
            except (OSError, sqlite3.OperationalError):
                if args.command == "scan":
                    raise
                logging.error("Scan failed. Retrying at next interval.")
            if args.command == "scan":
                return
            time.sleep(interval)


if __name__ == "__main__":
    main()
