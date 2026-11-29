"""Updating itself: the newest release from GitHub, checked, installed while nothing is going on.

- Every few hours the companion asks GitHub for this repository's latest release (public, so no
  token). A newer version than its own is downloaded to %LOCALAPPDATA%\\dodobe-companion\\updates.
- The download must match the SHA-256 GitHub records for that release file, and its size; the file
  must be named like the companion's installer for that version. Anything else is thrown away.
- It's installed only while nothing is going on: no upload under way and no settings window open.
  The installer then runs silently (a per-user install: no admin prompt); the companion quits, and
  starts again once the installer has finished (the new version, or the old one if it failed).
- A version it has tried isn't tried again for a day, so a broken release can't make it loop.

For tests, DODOBE_COMPANION_UPDATE_URL points it at another releases address (plain http only to
this PC).
"""

import hashlib
import json
import logging
import os
import re
import time
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

from version import VERSION

log = logging.getLogger("updater")

REPO = "jiwateshwar/dodobe-windows-companion"
API = f"https://api.github.com/repos/{REPO}/releases/latest"
ASSET = re.compile(r"^dodobe-companion-setup-(\d+\.\d+\.\d+)\.exe$")
MAX_SIZE = 200 * 1024 * 1024
RETRY_AFTER = 24 * 3600   # seconds before a version that didn't install is tried again
TIMEOUT = 30


class UpdateError(Exception):
    pass


@dataclass
class Release:
    version: str
    name: str
    url: str
    size: int
    sha256: str


def parse(v: str) -> tuple[int, ...] | None:
    m = re.match(r"^v?(\d+)\.(\d+)\.(\d+)$", (v or "").strip())
    return tuple(int(x) for x in m.groups()) if m else None


def newer(candidate: str, current: str = VERSION) -> bool:
    a, b = parse(candidate), parse(current)
    return bool(a and b and b != (0, 0, 0) and a > b)


def api_url() -> str:
    return os.environ.get("DODOBE_COMPANION_UPDATE_URL") or API


def _allowed(url: str) -> bool:
    u = urlsplit(url)
    return u.scheme == "https" or (u.scheme == "http" and u.hostname in ("127.0.0.1", "localhost"))


def _open(url: str):
    if not _allowed(url):
        raise UpdateError(f"won't fetch {url}: not https")
    req = urllib.request.Request(url, headers={"User-Agent": f"dodobe-companion/{VERSION}",
                                               "Accept": "application/vnd.github+json"})
    return urllib.request.urlopen(req, timeout=TIMEOUT)


def latest(url: str | None = None) -> Release | None:
    """The latest release's installer, or None if the release has none we'd install."""
    try:
        with _open(url or api_url()) as r:
            data = json.loads(r.read(2_000_000))
    except (OSError, ValueError) as exc:
        raise UpdateError(f"couldn't ask for the latest release: {exc}") from exc
    if data.get("draft") or data.get("prerelease"):
        return None
    version = ".".join(map(str, parse(data.get("tag_name", "")) or ())) or None
    if not version:
        return None
    for a in data.get("assets") or []:
        m = ASSET.match(a.get("name", ""))
        digest = a.get("digest") or ""
        if m and m.group(1) == version and digest.startswith("sha256:") and _allowed(a.get("browser_download_url", "")):
            return Release(version, a["name"], a["browser_download_url"], int(a.get("size") or 0), digest[7:].lower())
    log.warning("release %s has no installer with a checksum: not updating", version)
    return None


def download(rel: Release, folder: Path) -> Path:
    """The installer, checked against the release's SHA-256 and size. Raises UpdateError otherwise."""
    if not 0 < rel.size <= MAX_SIZE or not re.fullmatch(r"[0-9a-f]{64}", rel.sha256):
        raise UpdateError("the release's size or checksum doesn't look right")
    folder.mkdir(parents=True, exist_ok=True)
    final = folder / rel.name
    if final.exists() and final.stat().st_size == rel.size and _sha(final) == rel.sha256:
        return final  # downloaded and checked before
    part = final.with_suffix(".part")
    h, got = hashlib.sha256(), 0
    try:
        with _open(rel.url) as r, open(part, "wb") as f:
            while chunk := r.read(1024 * 1024):
                got += len(chunk)
                if got > rel.size:
                    raise UpdateError("the download is bigger than the release says")
                h.update(chunk)
                f.write(chunk)
    except OSError as exc:
        part.unlink(missing_ok=True)
        raise UpdateError(f"the download failed: {exc}") from exc
    except UpdateError:
        part.unlink(missing_ok=True)
        raise
    if got != rel.size or h.hexdigest() != rel.sha256:
        part.unlink(missing_ok=True)
        raise UpdateError("the download doesn't match the release's checksum: thrown away")
    os.replace(part, final)
    for old in folder.glob("dodobe-companion-setup-*.exe"):  # earlier installers aren't needed
        if old != final:
            old.unlink(missing_ok=True)
    return final


def _sha(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(4 * 1024 * 1024):
            h.update(chunk)
    return h.hexdigest()


def install_command(setup: Path, exe: str, log_file: Path) -> str:
    """One cmd.exe line: run the installer silently, then start the companion again, whichever
    version that now is (the installer leaves the old one in place if it fails)."""
    return (f'cmd.exe /d /s /c ""{setup}" /VERYSILENT /SUPPRESSMSGBOXES /NORESTART /LOG="{log_file}" '
            f'& start "" "{exe}" --after-update"')


# ---- what it tried -----------------------------------------------------------------------------------

def load_state(folder: Path) -> dict:
    try:
        data = json.loads((folder / "update.json").read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_state(folder: Path, state: dict) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    tmp = folder / "update.json.tmp"
    tmp.write_text(json.dumps(state), encoding="utf-8")
    os.replace(tmp, folder / "update.json")


def may_try(state: dict, version: str, now: float | None = None) -> bool:
    now = now or time.time()
    return not (state.get("tried") == version and now - float(state.get("at", 0)) < RETRY_AFTER)
