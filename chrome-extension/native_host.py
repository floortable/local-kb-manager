#!/usr/bin/env python3
"""Local Native Messaging host for POSIX Chrome installations."""
import fcntl
import json
import os
import re
import stat
import struct
import sys
from contextlib import nullcontext
from pathlib import Path

HOST = "org.local_kb_manager.queue"
NUMBER = re.compile(r"[0-9]{1,32}")
MAX_LIST = 32 * 1024 * 1024


def open_text(path, flags):
    if not isinstance(path, str) or not Path(path).is_absolute() or Path(path).suffix != ".txt":
        raise ValueError("Expected an absolute .txt path")
    fd = os.open(path, flags | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    if not stat.S_ISREG(os.fstat(fd).st_mode):
        os.close(fd)
        raise ValueError("Expected a regular file")
    return os.fdopen(fd, "rb" if flags == os.O_RDONLY else "a+b")


def load_numbers(stream):
    data = stream.read(MAX_LIST + 1)
    if len(data) > MAX_LIST:
        raise ValueError("Number list too large")
    entries = {line.strip() for line in data.decode("utf-8-sig").splitlines() if line.strip()}
    if any(not NUMBER.fullmatch(entry) for entry in entries):
        raise ValueError("Expected one KB number per line")
    return data, entries


def check(number, queue, imported=None):
    if not isinstance(number, str) or not NUMBER.fullmatch(number) or imported == queue:
        raise ValueError("Invalid request")
    with (open_text(imported, os.O_RDONLY) if imported is not None else nullcontext()) as source:
        if source is not None:
            _, numbers = load_numbers(source)
            if number in numbers:
                return "imported"
        with open_text(queue, os.O_RDWR | os.O_APPEND | os.O_CREAT) as output:
            if source is not None and os.path.samestat(os.fstat(source.fileno()), os.fstat(output.fileno())):
                raise ValueError("Expected distinct files")
            fcntl.flock(output, fcntl.LOCK_EX)
            output.seek(0)
            data, queued = load_numbers(output)
            if number in queued:
                return "pending"
            if len(data) + len(number) + 2 > MAX_LIST:
                raise ValueError("Queue is full")
            separator = "" if not data or data.endswith(b"\n") else "\n"
            output.write((separator + number + "\n").encode("ascii"))
            output.flush()
            os.fsync(output.fileno())
    return "queued"


def install(extension_id):
    if not re.fullmatch(r"[a-p]{32}", extension_id):
        raise ValueError("Invalid Chrome extension ID")
    if sys.platform == "darwin":
        base = Path.home() / "Library/Application Support/Google/Chrome"
    elif sys.platform.startswith("linux"):
        base = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "google-chrome"
    else:
        raise ValueError("This installer supports Chrome on macOS and Linux")
    manifest = base / "NativeMessagingHosts" / (HOST + ".json")
    manifest.parent.mkdir(parents=True, exist_ok=True)
    executable = Path(__file__).resolve()
    executable.chmod(executable.stat().st_mode | stat.S_IXUSR)
    manifest.write_text(json.dumps({
        "name": HOST, "description": "Local KB Queue",
        "path": str(executable), "type": "stdio",
        "allowed_origins": [f"chrome-extension://{extension_id}/"],
    }, indent=2) + "\n", encoding="utf-8")
    print(manifest)


def main():
    if len(sys.argv) == 3 and sys.argv[1] == "--install":
        install(sys.argv[2])
        return
    if len(sys.argv) < 2 or not re.fullmatch(r"chrome-extension://[a-p]{32}/", sys.argv[1]):
        raise SystemExit(1)
    stream = sys.stdin.buffer
    try:
        size, = struct.unpack("=I", stream.read(4))
        if size > 65536:
            raise ValueError("Invalid message length")
        status = check(**json.loads(stream.read(size)))
    except (OSError, ValueError, TypeError, struct.error):
        status = "error"
    result = json.dumps({"status": status}).encode()
    sys.stdout.buffer.write(struct.pack("=I", len(result)) + result)
    sys.stdout.buffer.flush()


if __name__ == "__main__":
    main()
