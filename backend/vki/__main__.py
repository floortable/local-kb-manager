import argparse
import hmac
import json
import logging
import os
import re
import sqlite3
import time
from contextlib import closing
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import BoundedSemaphore
from urllib.parse import parse_qs, urlsplit
from zoneinfo import ZoneInfo

from . import extension
from .analyses import (
    MissingAnalysisTarget, ReviewConflict, analysis_package, analysis_result, category_catalog,
    manage_category, review_field, submit_analysis, submit_text_analysis,
)
from .analysis_json import AnalysisJSONError, parse_analysis_json
from .analysis_schema import AnalysisError
from .capture import MAX_CAPTURE_BYTES, capture_article
from .importer import now, scan
from .queue import enqueue, prune_imported, queue_status
from .related import queue_related
from .search import search
from .search_runtime import SearchCancelled, SearchRuntime
from .semantic import watch_index
from .sources import client_nickname, origin_metadata, recent_sources, record_notice, save_nickname
from .views import article, inventory, overview
from .attention import attention_changes
from .trends import TRENDS_LOCK, cached_trends

DB = Path(os.environ.get("VKI_DB", "data/database/vki.sqlite3"))
SCHEMA = 16
STATIC = Path(__file__).with_name("static")
ANALYSIS_ROUTE = re.compile(r"/api/v1/articles/([0-9]{1,32})/(analysis-kit|analysis(?:/review)?)")
CATEGORY_ROUTE = "/api/v1/analysis/categories"


SEMANTIC_SLOT = BoundedSemaphore(1)
SEMANTIC_ADMISSION = BoundedSemaphore(12)
SEARCH_RUNTIME = SearchRuntime()


def serve_search(db, params, cancelled=None, semantic_cache=None):
    is_cancelled = cancelled.is_set if cancelled else lambda: False

    def execute(options, deadline=None):
        def stopped():
            return is_cancelled() or (deadline is not None and time.monotonic() >= deadline)

        if is_cancelled():
            raise SearchCancelled()
        db.set_progress_handler(stopped, 500)
        try:
            result = search(db, **options, semantic_cache=semantic_cache)
            if is_cancelled():
                raise SearchCancelled()
            return None if stopped() else result
        except sqlite3.OperationalError as error:
            if getattr(error, "sqlite_errorcode", None) != sqlite3.SQLITE_INTERRUPT:
                raise
            if is_cancelled():
                raise SearchCancelled() from error
            return None
        finally:
            db.set_progress_handler(None, 0)

    text = params.get("q", "").strip()
    if (params.get("mode") != "hybrid" or not text or
            re.fullmatch(r"(?:KB\s*)?[0-9]{1,32}", text, re.IGNORECASE)):
        return execute(params)
    status = "busy"
    if SEMANTIC_ADMISSION.acquire(blocking=False):
        try:
            wait_until = time.monotonic() + 0.35
            while not is_cancelled() and time.monotonic() < wait_until:
                if SEMANTIC_SLOT.acquire(timeout=0.01):
                    try:
                        result = execute(params, time.monotonic() + 1.2)
                        if result is not None:
                            return result
                        status = "timeout"
                    finally:
                        SEMANTIC_SLOT.release()
                    break
        finally:
            SEMANTIC_ADMISSION.release()
    return {**execute({**params, "mode": "auto"}), "semantic_status": status}


def search_response(params):
    if "semantic_cache" in params:
        raise ValueError("Invalid search parameter")
    cancelled = SEARCH_RUNTIME.request(params)
    generation = SEARCH_RUNTIME.generation(DB)
    key = (generation, tuple(sorted((name, tuple(value) if isinstance(value, list) else value)
                                    for name, value in params.items())))
    candidates_key = (generation, "semantic", tuple(
        (name, value) for name, value in key[1] if name not in {"page", "limit"}
    ))

    def semantic_cache(compute):
        candidates = SEARCH_RUNTIME.lookup(candidates_key)
        if candidates is None:
            candidates = compute()
            if candidates is not None and not cancelled.is_set():
                SEARCH_RUNTIME.store(candidates_key, candidates)
        return candidates

    result = SEARCH_RUNTIME.lookup(key)
    if result is None:
        with closing(connect(read_only=True)) as db:
            db.execute("BEGIN")
            result = serve_search(db, params, cancelled, semantic_cache)
        result["semantic_enabled"] = bool(os.environ.get("VKI_EMBEDDING_MODEL_DIR"))
        if result.get("semantic_status") not in {"busy", "timeout", "unavailable"} and not cancelled.is_set():
            SEARCH_RUNTIME.store(key, result)
    if cancelled.is_set():
        raise SearchCancelled()
    return result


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


class SearchHTTPServer(ThreadingHTTPServer):
    # Search, cancellation and static requests can arrive in the same burst.
    request_queue_size = 64


class HealthHandler(BaseHTTPRequestHandler):
    def authorized(self, token):
        return bool(token) and hmac.compare_digest(
            self.headers.get("Authorization", "").encode(), ("Bearer " + token).encode())

    def do_POST(self):
        path = urlsplit(self.path).path
        if ANALYSIS_ROUTE.fullmatch(path) or path == CATEGORY_ROUTE:
            self.handle_analysis(path, post=True)
            return
        if path == "/api/v1/search/cancel":
            try:
                query = parse_qs(urlsplit(self.path).query, max_num_fields=2)
                params = {key: values[-1] for key, values in query.items()}
                if set(params) != {"search_client", "search_sequence"}:
                    raise ValueError("Missing search generation")
                SEARCH_RUNTIME.request(params)
            except SearchCancelled:
                pass
            except ValueError:
                self.send_error(400)
                return
            self.send_response(204)
            self.end_headers()
            return
        recapture = path == "/api/v1/recapture"
        source_admin = self.path == "/api/v1/sources/nickname"
        capture = self.path == "/api/v1/extension/capture"
        token = os.environ.get("VKI_SOURCE_ADMIN_TOKEN" if source_admin else "VKI_SHARED_QUEUE_TOKEN", "")
        code, result = 404, {"error": "not_found"}
        self.close_connection = True
        if (self.path == "/api/v1/queue" or source_admin or capture or recapture) and token:
            if not self.authorized(token):
                code, result = 401, {"error": "unauthorized"}
            else:
                try:
                    length = int(self.headers.get("Content-Length", "0"))
                    if not 1 <= length <= (MAX_CAPTURE_BYTES if capture else 1024):
                        raise ValueError("Invalid request size")
                    self.connection.settimeout(5)
                    request = json.loads(self.rfile.read(length))
                    with closing(connect()) as db:
                        if recapture:
                            number = request["number"]
                            if not isinstance(number, str) or not re.fullmatch(r"[0-9]{1,32}", number):
                                raise ValueError("Invalid KB number")
                            with db:
                                db.execute("""
                                    INSERT OR IGNORE INTO recapture_requests(article_id, requested_at)
                                    SELECT id, ? FROM articles
                                    WHERE article_number=? AND current_version_id IS NOT NULL
                                """, (now(), number))
                                exists = db.execute("""
                                    SELECT 1 FROM recapture_requests r JOIN articles a ON a.id=r.article_id
                                    WHERE a.article_number=?
                                """, (number,)).fetchone()
                            code, result = ((200, {"status": "update_queued"}) if exists else
                                            (404, {"error": "not_found"}))
                        elif source_admin:
                            save_nickname(db, request["ip"], request["nickname"])
                            code, result = 200, {"status": "saved"}
                        else:
                            zone_name = os.environ.get("VKI_DISPLAY_TZ")
                            zone = ZoneInfo(zone_name) if zone_name else None
                            if capture:
                                state = capture_article(db, request, self.client_address[0], zone)
                                if state in {"initial", "updated", "unchanged"}:
                                    try:
                                        prune_imported(db, DB.with_name("pending-kb.txt"), zone)
                                    except (OSError, sqlite3.Error):
                                        logging.warning("Queue cleanup deferred after browser capture.")
                            else:
                                installation, version = origin_metadata(request)
                                nickname = client_nickname(request)
                                received_at = now()
                                state = enqueue(db, DB.with_name("pending-kb.txt"), request["number"],
                                                request.get("updated_at"), zone)
                                record_notice(db, request["number"], received_at, self.client_address[0],
                                              installation, version, state, nickname)
                            code, result = 200, {"status": state}
                except (KeyError, TypeError, ValueError, RecursionError, OverflowError):
                    code, result = 400, {"error": "invalid_parameters"}
                except (OSError, sqlite3.Error):
                    code, result = 503, {"error": "capture_unavailable" if capture else "queue_unavailable"}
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
        if ANALYSIS_ROUTE.fullmatch(path) or path == CATEGORY_ROUTE:
            self.handle_analysis(path)
            return
        content_type = "application/json"
        attachment = None
        article_path = re.fullmatch(r"/api/v1/articles/([0-9]{1,32})", path)
        if path in {"/", "/app.js", "/theme.js", "/app.css", "/owl.png", "/analysis-ui.mjs"}:
            filename, content_type = {
                "/": ("index.html", "text/html; charset=utf-8"),
                "/app.js": ("app.js", "text/javascript; charset=utf-8"),
                "/theme.js": ("theme.js", "text/javascript; charset=utf-8"),
                "/app.css": ("app.css", "text/css; charset=utf-8"),
                "/owl.png": ("owl.png", "image/png"),
                "/analysis-ui.mjs": ("analysis-ui.mjs", "text/javascript; charset=utf-8"),
            }[path]
            code, body = 200, (STATIC / filename).read_bytes()
        elif path in {"/api/v1/extension", extension.DOWNLOAD, "/extension-icons.mjs"}:
            try:
                if path == extension.DOWNLOAD:
                    body = extension.extension_zip()
                    content_type = "application/zip"
                    attachment = 'attachment; filename="local-kb-queue.zip"'
                elif path == "/extension-icons.mjs":
                    body = (extension.DIRECTORY / "icons.mjs").read_bytes()
                    content_type = "text/javascript; charset=utf-8"
                else:
                    body = json.dumps(extension.release_info()).encode()
                code = 200
            except (OSError, ValueError, KeyError):
                code, body = 503, b'{"error":"extension_unavailable"}'
        elif path == "/healthz":
            code, body = 200, b'{"status":"ok"}'
        elif path == "/readyz":
            try:
                with closing(connect(read_only=True)) as db:
                    ready = schema_version(db) == SCHEMA
            except sqlite3.Error:
                ready = False
            code, body = (200, b'{"status":"ready"}') if ready else (503, b'{"status":"unavailable"}')
        elif path == "/api/v1/sources":
            token = os.environ.get("VKI_SOURCE_ADMIN_TOKEN", "")
            if not token:
                code, body = 404, b'{"error":"not_found"}'
            elif not self.authorized(token):
                code, body = 401, b'{"error":"unauthorized"}'
            else:
                try:
                    with closing(connect(read_only=True)) as db:
                        params = parse_qs(route.query, max_num_fields=1)
                        body = json.dumps(recent_sources(db, params.get("before", [""])[0])).encode()
                    code = 200
                except ValueError:
                    code, body = 400, b'{"error":"invalid_parameters"}'
                except sqlite3.Error:
                    code, body = 503, b'{"error":"unavailable"}'
        elif path in {"/api/v1/search", "/api/v1/overview", "/api/v1/inventory", "/api/v1/recapture", "/api/v1/attention", "/api/v1/trends", "/api/v1/insights"} or article_path:
            try:
                values = parse_qs(route.query, max_num_fields=128 if path == "/api/v1/search" else 16)
                params = {key: entries[-1] for key, entries in values.items()}
                if path == "/api/v1/search" and len(values.get("product", [])) > 1:
                    params["product"] = values["product"]
                if path == "/api/v1/search":
                    result = search_response(params)
                elif path in {"/api/v1/trends", "/api/v1/insights"}:
                    with TRENDS_LOCK:
                        result = cached_trends(int(time.monotonic() // 300),
                                               datetime.now(timezone.utc).date(), connect,
                                               include_insights=path.endswith("/insights"))
                elif path == "/api/v1/attention":
                    cache_key = (SEARCH_RUNTIME.generation(DB), "attention", tuple(sorted(params.items())))
                    result = SEARCH_RUNTIME.lookup(cache_key)
                    if result is None:
                        with closing(connect(read_only=True)) as db:
                            db.execute("BEGIN")
                            result = attention_changes(db, **params)
                        SEARCH_RUNTIME.store(cache_key, result)
                else:
                    with closing(connect(read_only=True)) as db:
                        db.execute("BEGIN")
                        if article_path:
                            result = article(db, article_path[1], params.get("version"))
                        elif path == "/api/v1/overview":
                            result = overview(db, DB.with_name("pending-kb.txt"))
                        elif path == "/api/v1/recapture":
                            result = {"items": [dict(row) for row in db.execute("""
                                SELECT a.article_number, v.title, v.url, r.requested_at
                                FROM recapture_requests r JOIN articles a ON a.id=r.article_id
                                JOIN article_versions v ON v.id=a.current_version_id
                                ORDER BY r.requested_at DESC, a.article_number
                            """)]}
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
                                result["recapture_requested"] = bool(db.execute("""
                                    SELECT 1 FROM recapture_requests r JOIN articles a ON a.id=r.article_id
                                    WHERE a.article_number=?
                                """, (result["article_number"],)).fetchone())
                                if result["recapture_requested"]:
                                    result["status"] = "update_queued"
                code, body = ((200, json.dumps(result).encode()) if result is not None
                              else (404, b'{"error":"not_found"}'))
            except SearchCancelled:
                code, body = 409, b'{"status":"cancelled"}'
            except (ValueError, TypeError):
                code, body = 400, b'{"error":"invalid_parameters"}'
            except (OSError, sqlite3.Error):
                code, body = 503, b'{"status":"unavailable"}'
        else:
            code, body = 404, b'{"status":"not_found"}'
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        if attachment:
            self.send_header("Content-Disposition", attachment)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'self'; object-src 'none'; frame-ancestors 'none'")
        self.end_headers()
        self.wfile.write(body)

    def handle_analysis(self, path, *, post=False):
        route = ANALYSIS_ROUTE.fullmatch(path)
        action = route[2] if route else "categories"
        number = route[1] if route else None
        writer = os.environ.get("VKI_ANALYSIS_TOKEN", "")
        reviewer = os.environ.get("VKI_ANALYSIS_REVIEW_TOKEN", "")
        if post:
            self.close_connection = True
        try:
            if (post and action == "analysis-kit") or (not post and action == "analysis/review"):
                raise MissingAnalysisTarget()
            if action == "analysis-kit" or (post and action == "analysis"):
                permitted = [writer, reviewer]
            elif post:
                permitted = [reviewer] if reviewer != writer else []
            else:
                permitted = None
            if permitted is not None and not any(self.authorized(token) for token in permitted):
                code, data = 401, {"error": "unauthorized"}
            else:
                with closing(connect(read_only=not post)) as db:
                    if post:
                        length = int(self.headers.get("Content-Length", "0"))
                        if not 1 <= length <= 512 * 1024:
                            raise AnalysisError("回答のサイズが上限を超えたか、本文がありません")
                        self.connection.settimeout(5)
                        raw = self.rfile.read(length)
                        if action == "analysis":
                            query = parse_qs(urlsplit(self.path).query, max_num_fields=4)
                            version = query.get("version", [None])[0]
                            model = self.headers.get("X-Analysis-Model")
                            try:
                                answer = raw.decode("utf-8-sig").strip()
                            except UnicodeDecodeError as exc:
                                raise AnalysisJSONError("回答はUTF-8で送信してください。") from exc
                            unfenced = re.sub(r"\A\x60{3,}(?:json)?[ \t]*\r?\n", "", answer, count=1,
                                              flags=re.IGNORECASE).lstrip()
                            if unfenced.startswith(("{", "[")) or self.headers.get_content_type() == "application/json":
                                payload, fixes = parse_analysis_json(raw)
                                if version and (not isinstance(payload, dict) or payload.get("article_version_id") != version):
                                    raise AnalysisError("現在指定しているKBの版と回答の版IDが一致しません")
                                data = submit_analysis(db, number, payload, model)
                                data["normalizations"] = fixes
                            else:
                                data = submit_text_analysis(db, number, version, answer, model)
                        elif action == "analysis/review":
                            data = review_field(db, number, json.loads(raw))
                        else:
                            data = manage_category(db, json.loads(raw))
                    else:
                        query = parse_qs(urlsplit(self.path).query, max_num_fields=4)
                        version = query.get("version", [None])[0]
                        db.execute("BEGIN")
                        if action == "analysis-kit":
                            if query.keys() - {"version"}:
                                raise AnalysisError("分析キットは共通形式です。version のみ指定できます")
                            data = analysis_package(db, number, version)
                        elif action == "analysis":
                            selected = query.get("id", [None])[0]
                            if selected and (not re.fullmatch("[0-9]{1,18}", selected) or int(selected) < 1):
                                raise AnalysisError("分析IDが不正です")
                            data = analysis_result(db, number, version, int(selected) if selected else None)
                        else:
                            data = {"items": category_catalog(db)}
                code = 200
        except MissingAnalysisTarget:
            code, data = 404, {"error": "not_found"}
        except (ReviewConflict, sqlite3.IntegrityError):
            code, data = 409, {"error": "conflict", "message": "他の更新と競合しました。表示を更新し、入力値を確認してください。"}
        except AnalysisError as exc:
            code, data = 422, {"error": "invalid_analysis", "message": str(exc)}
        except AnalysisJSONError as exc:
            code, data = 400, {"error": "invalid_analysis_json", "message": str(exc),
                               "line": exc.line, "column": exc.column}
        except (ValueError, TypeError, OverflowError, RecursionError, sqlite3.ProgrammingError):
            code, data = 400, {"error": "invalid_parameters"}
        except (OSError, sqlite3.Error):
            code, data = 503, {"error": "unavailable"}
        body = json.dumps(data).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def log_request(self, code="-", size="-"):
        # Search queries may contain private technical identifiers.
        self.log_message("%s %s", self.command, code)


def main():
    logging.basicConfig(level=logging.INFO)
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=("migrate", "scan", "watch", "serve", "export-ids", "index"))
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
        with SearchHTTPServer(("0.0.0.0", 8080), HealthHandler) as server:
            server.serve_forever()
        return
    if args.command == "index":
        with closing(connect()) as db:
            if schema_version(db) != SCHEMA:
                raise RuntimeError("Run migrate before indexing")
            watch_index(db)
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
                queue_path = DB.with_name("pending-kb.txt")
                prune_imported(db, queue_path, zone)
                if os.environ.get("VKI_QUEUE_RELATED_KBS") == "1":
                    queue_related(db, queue_path)
            except (OSError, sqlite3.OperationalError):
                if args.command == "scan":
                    raise
                logging.error("Scan failed. Retrying at next interval.")
            if args.command == "scan":
                return
            time.sleep(interval)


if __name__ == "__main__":
    main()
