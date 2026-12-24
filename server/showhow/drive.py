"""Google Drive through a Google Apps Script web app.

The script belongs to the operator and hands out a short-lived pass that only reaches files it created itself. Files go
straight to Google in pieces, so their size doesn't matter and an interrupted upload picks up where it stopped.
"""
import hashlib
import json
import secrets
import threading
import time
from collections.abc import Callable
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import urlsplit

import httpx

from . import db
from .mail import SCRIPT_URL

API = "https://www.googleapis.com/drive/v3"
UPLOAD = "https://www.googleapis.com/upload/drive/v3/files"
FOLDER = "application/vnd.google-apps.folder"
FIELDS = "id,name,size,md5Checksum,trashed,appProperties"
CHUNK = 16 << 20  # Google wants multiples of 256 KB
PASS_LASTS = 300  # Google may hand out one that is already part used
ASSETS = Path(__file__).parent / "assets"

client = httpx.Client(timeout=60)
_lock = threading.Lock()
_pass: tuple[str, str, float] | None = None  # address, token, when
sleep = time.sleep


class DriveError(Exception):
    pass


class Missing(DriveError):
    """The file isn't there any more."""


class Full(DriveError):
    """There is no room left in the Google account."""


def settings() -> dict:
    s = db.get_setting("drive", {}) or {}
    if not s.get("key"):
        s = {"enabled": False, "url": "", **s, "key": secrets.token_urlsafe(32)}
        db.set_setting("drive", s)
    return s


def script() -> str:
    return (ASSETS / "drive.gs").read_text("utf-8").replace("__KEY__", settings()["key"])


def manifest() -> str:
    return (ASSETS / "drive.json").read_text("utf-8")


def connected() -> bool:
    return bool((db.get_setting("drive", {}) or {}).get("url"))


def enabled() -> bool:
    s = db.get_setting("drive", {}) or {}
    return bool(s.get("enabled") and s.get("url"))


def forget_pass() -> None:
    global _pass
    with _lock:
        _pass = None


def _token(url: str = "") -> str:
    global _pass
    s = settings()
    url = url or s["url"]
    if not SCRIPT_URL.fullmatch(url):
        raise DriveError("Google Drive isn't connected.")
    with _lock:
        if _pass and _pass[0] == url and time.monotonic() - _pass[2] < PASS_LASTS:
            return _pass[1]
        try:
            # Apps Script answers a post with a redirect to the result.
            answer = client.post(url, content=json.dumps({"key": s["key"]}),
                                 headers={"Content-Type": "application/json"}, follow_redirects=True).json()
        except httpx.HTTPError:
            raise DriveError("Google couldn't be reached. Showhow keeps trying.") from None
        except ValueError:
            raise DriveError("The script didn't answer. Check that it's deployed as a web app with access for "
                             "Anyone.") from None
        if not isinstance(answer, dict) or not answer.get("ok") or not answer.get("token"):
            wrong = isinstance(answer, dict) and answer.get("error") == "wrong key"
            raise DriveError("The script has a different key. Copy it from Showhow again and deploy a new version." if wrong else
                             "The script wasn't allowed to use Google Drive. Open it, deploy it again and approve access.")
        _pass = (url, answer["token"], time.monotonic())
        return answer["token"]


def _explain(r: httpx.Response) -> DriveError:
    try:
        error = r.json()["error"]
        reason = (error.get("errors") or [{}])[0].get("reason", "")
    except (ValueError, KeyError, TypeError, AttributeError, IndexError):
        reason = ""
    if r.status_code == 404:
        return Missing("That file is no longer in Google Drive.")
    if reason in ("storageQuotaExceeded", "quotaExceeded"):
        return Full("Google Drive is full.")
    if reason in ("accessNotConfigured", "insufficientPermissions", "insufficientFilePermissions"):
        return DriveError("The script is missing its settings file. Copy appsscript.json from Showhow, then deploy a new "
                          "version.")
    if r.status_code == 401:
        return DriveError("Google didn't accept the script's access. Open the script, deploy it again and approve access.")
    return DriveError(f"Google Drive answered with an error ({r.status_code}). Showhow keeps trying.")


def _busy(r: httpx.Response) -> bool:
    return r.status_code == 429 or r.status_code >= 500 or \
        (r.status_code == 403 and any(w in r.text for w in ("rateLimitExceeded", "userRateLimitExceeded")))


def _ask(method: str, url: str, script_url: str = "", **kw) -> httpx.Response:
    headers, tries = kw.pop("headers", {}), 0
    while True:
        try:
            r = client.request(method, url, headers={**headers, "Authorization": f"Bearer {_token(script_url)}"}, **kw)
        except httpx.HTTPError:
            r = None
        tries += 1
        if r is not None and r.is_success:
            return r
        if r is not None and r.status_code == 401 and tries == 1:
            forget_pass()
            continue
        if r is not None and not _busy(r):
            raise _explain(r)
        if tries >= 4:
            raise DriveError("Google couldn't be reached. Showhow keeps trying.") if r is None else _explain(r)
        sleep(2 ** tries)


def space(script_url: str = "") -> dict:
    """Bytes used and in total for the Google account. The total is None when there is no limit."""
    q = _ask("GET", f"{API}/about", script_url, params={"fields": "storageQuota"}).json()["storageQuota"]
    return {"used": int(q.get("usage", 0)), "total": int(q["limit"]) if q.get("limit") else None}


def get(file_id: str, script_url: str = "") -> dict:
    return _ask("GET", f"{API}/files/{file_id}", script_url, params={"fields": FIELDS}).json()


def find(query: str) -> list[dict]:
    out, page = [], None
    while True:
        params = {"q": f"{query} and trashed=false", "fields": f"nextPageToken,files({FIELDS})", "pageSize": 1000}
        r = _ask("GET", f"{API}/files", params={**params, **({"pageToken": page} if page else {})}).json()
        out += r.get("files", [])
        page = r.get("nextPageToken")
        if not page:
            return out


def folder(name: str, parent: str | None, props: dict) -> str:
    body = {"name": name, "mimeType": FOLDER, "appProperties": props, **({"parents": [parent]} if parent else {})}
    return _ask("POST", f"{API}/files", params={"fields": "id"}, json=body).json()["id"]


def rename(file_id: str, name: str) -> None:
    _ask("PATCH", f"{API}/files/{file_id}", params={"fields": "id"}, json={"name": name})


def trash(file_id: str) -> None:
    """Google empties its trash after 30 days."""
    try:
        _ask("PATCH", f"{API}/files/{file_id}", params={"fields": "id"}, json={"trashed": True})
    except Missing:
        pass


def md5(path: Path) -> str:
    h = hashlib.md5(usedforsecurity=False)
    with open(path, "rb") as f:
        while part := f.read(1 << 20):
            h.update(part)
    return h.hexdigest()


def upload(path: Path, name: str, parent: str, props: dict, file_id: str | None = None,
           between: Callable[[], None] = lambda: None) -> dict:
    """Send a file and check that all of it arrived. With `file_id` it takes the place of that file."""
    size, mine = path.stat().st_size, md5(path)
    body = {"name": name, "appProperties": props, **({} if file_id else {"parents": [parent]})}
    r = _ask("PATCH" if file_id else "POST", f"{UPLOAD}/{file_id}" if file_id else UPLOAD, json=body,
             params={"uploadType": "resumable", "fields": FIELDS}, headers={"X-Upload-Content-Length": str(size)})
    session = r.headers.get("location", "")
    if urlsplit(session).scheme != "https" or not (urlsplit(session).hostname or "").endswith("googleapis.com"):
        raise DriveError("Google Drive didn't start the upload. Showhow keeps trying.")
    at, problems, unsure = 0, 0, False
    with open(path, "rb") as f:
        while True:
            f.seek(at)
            part = b"" if unsure else f.read(CHUNK)  # after a problem, first ask how much arrived
            span = f"bytes {at}-{at + len(part) - 1}/{size}" if part else f"bytes */{size}"
            try:
                r = client.put(session, content=part, headers={"Content-Range": span}, timeout=300)
            except httpx.HTTPError:
                r = None
            if r is not None and r.status_code in (200, 201):
                got = r.json()
                break
            if r is not None and r.status_code == 308:
                reached = int(r.headers["range"].rpartition("-")[2]) + 1 if "range" in r.headers else 0
                if unsure or reached > at:
                    problems = problems if unsure else 0
                    at, unsure = reached, False
                    between()
                    continue
            elif r is not None and not _busy(r):
                raise _explain(r)
            problems, unsure = problems + 1, True
            if problems >= 6:
                raise DriveError("The upload to Google Drive keeps stopping. Showhow tries again later.")
            sleep(2 ** problems)
    if got.get("md5Checksum") != mine:
        raise DriveError("A copy in Google Drive didn't match the original. Showhow makes it again.")
    return {"id": got["id"], "md5": mine, "size": size}


@contextmanager
def _open(file_id: str, span: str = ""):
    for attempt in (1, 2):
        # Unpacked, so that the length Google reports is the length that is passed on.
        headers = {"Authorization": f"Bearer {_token()}", "Accept-Encoding": "identity", **({"Range": span} if span else {})}
        try:
            with client.stream("GET", f"{API}/files/{file_id}", params={"alt": "media"}, headers=headers, timeout=120) as r:
                if r.status_code == 401 and attempt == 1:
                    forget_pass()
                    continue
                if not r.is_success:
                    r.read()
                    raise _explain(r)
                yield r
                return
        except httpx.HTTPError:
            raise DriveError("Google Drive couldn't be reached. Try again.") from None


def download(file_id: str, dst: Path, checksum: str) -> None:
    tmp, h = dst.with_name(f"{dst.name}.part"), hashlib.md5(usedforsecurity=False)
    try:
        with _open(file_id) as r, open(tmp, "wb") as f:
            for part in r.iter_bytes(1 << 20):
                f.write(part)
                h.update(part)
        if h.hexdigest() != checksum:
            raise DriveError("The copy from Google Drive arrived damaged. Try again.")
        tmp.replace(dst)
    finally:
        tmp.unlink(missing_ok=True)


def stream(file_id: str, span: str = ""):
    """Status, headers and pieces of a file, for playing a video without keeping it here."""
    opened = _open(file_id, span)
    r = opened.__enter__()

    def pieces():
        try:
            yield from r.iter_bytes(1 << 18)
        finally:
            opened.__exit__(None, None, None)
    keep = ("content-length", "content-range", "accept-ranges")
    return r.status_code, {k: r.headers[k] for k in keep if k in r.headers}, pieces()
