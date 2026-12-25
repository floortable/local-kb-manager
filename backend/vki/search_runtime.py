"""Process-local search coordination and bounded response caching."""

import json
import re
import sqlite3
import time
from collections import OrderedDict
from threading import Event, Lock


class SearchCancelled(Exception):
    pass


class SearchRuntime:
    def __init__(self):
        self.lock = Lock()
        self.clients = OrderedDict()
        self.cache = OrderedDict()
        self.cache_bytes = 0
        self.monitor = None
        self.database = None
        self.revision = None
        self.epoch = 0

    def request(self, params):
        client = params.pop("search_client", None)
        sequence = params.pop("search_sequence", None)
        if client is None and sequence is None:
            return Event()
        if (not re.fullmatch(r"[0-9a-f]{32}", client or "") or
                not re.fullmatch(r"[0-9]{1,12}", sequence or "")):
            raise ValueError("Invalid search generation")
        sequence = int(sequence)
        with self.lock:
            previous = self.clients.get(client)
            if previous and sequence < previous[0]:
                raise SearchCancelled()
            if previous and sequence == previous[0]:
                self.clients.move_to_end(client)
                return previous[1]
            if previous:
                previous[1].set()
            event = Event()
            self.clients[client] = (sequence, event)
            self.clients.move_to_end(client)
            if len(self.clients) > 2048:
                _, (_, oldest) = self.clients.popitem(last=False)
                oldest.set()
            return event

    def generation(self, path):
        path = path.resolve()
        stat = path.stat()
        identity = (path, stat.st_dev, stat.st_ino)
        with self.lock:
            if self.database != identity:
                monitor = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True,
                                          check_same_thread=False)
                if self.monitor is not None:
                    self.monitor.close()
                self.monitor = monitor
                self.database = identity
                self.revision = None
            revision = self.monitor.execute("PRAGMA data_version").fetchone()[0]
            if self.revision != revision:
                self.revision = revision
                self.epoch += 1
                self.cache.clear()
                self.cache_bytes = 0
            return self.epoch

    def lookup(self, key):
        with self.lock:
            entry = self.cache.pop(key, None)
            if entry:
                expires, size, result = entry
                if expires > time.monotonic():
                    self.cache[key] = entry
                    return result
                self.cache_bytes -= size
        return None

    def store(self, key, result):
        size = len(json.dumps(result, ensure_ascii=False).encode()) + len(repr(key).encode())
        if size > 1024 * 1024:
            return
        with self.lock:
            if key[0] != self.epoch:
                return
            previous = self.cache.pop(key, None)
            if previous:
                self.cache_bytes -= previous[1]
            self.cache[key] = (time.monotonic() + 60, size, result)
            self.cache_bytes += size
            while self.cache_bytes > 64 * 1024 * 1024 or len(self.cache) > 512:
                _, (_, removed, _) = self.cache.popitem(last=False)
                self.cache_bytes -= removed
