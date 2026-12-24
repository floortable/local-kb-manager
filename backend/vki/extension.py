"""Package the extension distributed with this Local KB build."""
import io
import json
import os
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

DIRECTORY = Path(os.environ.get("VKI_EXTENSION_DIR", Path(__file__).resolve().parents[2] / "chrome-extension"))
DOWNLOAD = "/downloads/local-kb-queue.zip"
FILES = (
    "manifest.json", "background.js", "capture-page.mjs", "icons.mjs", "match.mjs", "native_host.py",
    "options.html", "options.js", "popup.css", "popup.html", "popup.js",
)


def release_info():
    manifest = json.loads((DIRECTORY / "manifest.json").read_bytes())
    return {"version": manifest["version"], "download_path": DOWNLOAD}


def extension_zip():
    data = io.BytesIO()
    with ZipFile(data, "w", compression=ZIP_DEFLATED) as archive:
        for name in FILES:
            archive.writestr(f"chrome-extension/{name}", (DIRECTORY / name).read_bytes())
    return data.getvalue()
