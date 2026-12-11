#!/usr/bin/env python3
"""Aimomo Assignments — the simple IP version.

Run:  python3 server.py          (0.0.0.0:2137)

No login, no accounts, no database. The IP address of the connection decides
everything:
  * 127.0.0.1 / ::1 / this machine's own LAN IP  -> host (teacher)
  * any other IP                                 -> student, identified by that IP

Files live on disk only:
  data/tasks/                     host uploads
  data/submissions/<ip>/          one folder per student IP

Students type their name+surname on every upload. It is stored in a small
sidecar file next to each submission ("<filename>.uploader.json"), and when
the host downloads a submission whose filename doesn't already match that
name, the download is renamed to "<EnteredName><original extension>"
(e.g. homework1.pdf -> AnnaKowalska.pdf). Stored files are never renamed.
"""
import argparse
import json
import mimetypes
import os
import re
import socket
import sys
import tempfile
import threading
import unicodedata
import uuid
import zipfile
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import quote, unquote, urlparse

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
TASK_DIR = DATA_DIR / "tasks"
SUB_DIR = DATA_DIR / "submissions"
TMP_DIR = DATA_DIR / "tmp"

FILE_LIMIT = 50 * 1024 * 1024  # 50 MB per file
SIDECAR_SUFFIX = ".uploader.json"
LOCK = threading.RLock()
HOST_IPS = {"127.0.0.1", "::1"}


# --------------------------------------------------------------------------
# IP helpers
# --------------------------------------------------------------------------

def normalize_ip(ip: str) -> str:
    ip = str(ip or "").strip()
    if ip.lower().startswith("::ffff:"):
        rest = ip[7:]
        if re.fullmatch(r"\d{1,3}(\.\d{1,3}){3}", rest):
            return rest
    return ip


def lan_ip() -> str:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("8.8.8.8", 80))
            return s.getsockname()[0]
    except Exception:
        pass
    try:
        return socket.gethostbyname(socket.gethostname())
    except Exception:
        return "127.0.0.1"


def is_host_ip(ip: str) -> bool:
    return normalize_ip(ip) in HOST_IPS


# --------------------------------------------------------------------------
# Files on disk
# --------------------------------------------------------------------------

def sanitize_filename(name: str) -> str:
    name = (name or "file").replace("\\", "/").split("/")[-1]
    name = re.sub(r"[\x00-\x1f\x7f]", "", name).strip().strip(".")
    if not name:
        name = "file"
    if len(name) > 180:
        stem, dot, ext = name.rpartition(".")
        name = stem[:167] + "." + ext if dot and len(ext) <= 12 else name[:180]
    return name


def clean_uploader_name(raw) -> str:
    """Tidy a name typed by a student: collapse whitespace, drop illegal chars."""
    name = re.sub(r"[\x00-\x1f\x7f]", "", str(raw or "")).strip()
    name = re.sub(r"\s+", " ", name)
    name = re.sub(r'[/\\:*?"<>|]', "-", name).strip(" .")
    return name[:80].strip()


# Letters that NFKD does not decompose into base letter + accent (e.g. Ł).
_EXTRA_FOLD = {"ł": "l", "đ": "d", "ø": "o", "æ": "ae", "œ": "oe", "ð": "d", "þ": "th", "ı": "i"}


def _normalize_for_compare(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text or "")
    plain = "".join(c for c in decomposed if not unicodedata.combining(c)).casefold()
    plain = "".join(_EXTRA_FOLD.get(c, c) for c in plain)
    return re.sub(r"[\s\-_]+", "", plain)


def download_name_for(original_name: str, uploader_name) -> str:
    """Name the host sees when downloading a submission.

    If the filename (without extension) already matches the entered name,
    keep it. Otherwise rename to the entered name with spaces removed,
    keeping the original extension: homework1.pdf -> AnnaKowalska.pdf
    """
    if not uploader_name:
        return original_name
    stem = Path(original_name).stem
    extension = Path(original_name).suffix
    if _normalize_for_compare(stem) == _normalize_for_compare(uploader_name):
        return original_name
    compact = re.sub(r"\s+", "", clean_uploader_name(uploader_name)).strip(".")
    if not compact:
        return original_name
    return compact + extension


def is_sidecar(path: Path) -> bool:
    return path.name.endswith(SIDECAR_SUFFIX)


def write_uploader_name(file_path: Path, uploader_name: str):
    sidecar = file_path.with_name(file_path.name + SIDECAR_SUFFIX)
    sidecar.write_text(json.dumps({"name": uploader_name}, ensure_ascii=False), encoding="utf-8")


def read_uploader_name(file_path: Path):
    sidecar = file_path.with_name(file_path.name + SIDECAR_SUFFIX)
    try:
        data = json.loads(sidecar.read_text(encoding="utf-8"))
        name = clean_uploader_name(data.get("name"))
        return name or None
    except Exception:
        return None


def save_file(folder: Path, original_name: str, data: bytes) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    name = sanitize_filename(original_name)
    target = folder / name
    if target.exists():  # keep both copies: "essay.docx" -> "essay (2).docx"
        stem, dot, ext = name.rpartition(".")
        i = 2
        while True:
            candidate = f"{stem} ({i}).{ext}" if dot and stem else f"{name} ({i})"
            target = folder / candidate
            if not target.exists():
                break
            i += 1
    target.write_bytes(data)
    return target


def list_files(folder: Path, include_uploader=False):
    if not folder.is_dir():
        return []
    out = []
    for p in folder.iterdir():
        if not p.is_file() or (include_uploader and is_sidecar(p)):
            continue
        st = p.stat()
        entry = {
            "name": p.name,
            "size": st.st_size,
            "modified": datetime.fromtimestamp(st.st_mtime).isoformat(timespec="seconds"),
        }
        if include_uploader:
            entry["uploader_name"] = read_uploader_name(p)
        out.append(entry)
    out.sort(key=lambda f: f["modified"], reverse=True)
    return out


def list_submission_groups(only_ip=None):
    groups = []
    if not SUB_DIR.is_dir():
        return groups
    for folder in sorted(SUB_DIR.iterdir(), key=lambda p: p.name):
        if not folder.is_dir():
            continue
        if only_ip is not None and folder.name != only_ip:
            continue
        files = list_files(folder, include_uploader=True)
        if files:
            groups.append({"ip": folder.name, "files": files})
    return groups


def safe_path(root: Path, *parts) -> Path | None:
    """Resolve root/parts and make sure the result stays inside root."""
    candidate = (root.joinpath(*parts)).resolve()
    try:
        candidate.relative_to(root.resolve())
    except Exception:
        return None
    return candidate


# --------------------------------------------------------------------------
# Multipart parsing (one file per request from our frontend, but we accept many)
# --------------------------------------------------------------------------

def parse_multipart(body: bytes, content_type: str):
    m = re.search(r'boundary=(?:"([^"]+)"|([^;]+))', content_type or "")
    if not m:
        raise ValueError("Missing multipart boundary.")
    delimiter = b"--" + (m.group(1) or m.group(2)).strip().encode()
    parts = []
    for segment in body.split(delimiter):
        if segment in (b"", b"\r\n", b"--", b"--\r\n"):
            continue
        if segment.startswith(b"\r\n"):
            segment = segment[2:]
        if segment.endswith(b"--"):
            segment = segment[:-2]
        if segment.endswith(b"\r\n"):
            segment = segment[:-2]
        head_end = segment.find(b"\r\n\r\n")
        if head_end == -1:
            continue
        headers = {}
        for line in segment[:head_end].split(b"\r\n"):
            if b":" in line:
                k, v = line.split(b":", 1)
                headers[k.decode("utf-8", "ignore").strip().lower()] = v.decode("utf-8", "replace").strip()
        disp = headers.get("content-disposition", "")
        fm = re.search(r'filename="([^"]*)"', disp)
        nm = re.search(r'name="([^"]*)"', disp)
        parts.append({
            "name": nm.group(1) if nm else "",
            "filename": fm.group(1) if fm else None,
            "data": segment[head_end + 4:],
        })
    return parts


# --------------------------------------------------------------------------
# HTTP handler
# --------------------------------------------------------------------------

class Handler(BaseHTTPRequestHandler):
    server_version = "Aimomo/1.0"

    def log_message(self, fmt, *args):
        sys.stderr.write("%s - %s\n" % (self.address_string(), fmt % args))

    # -- who is talking? -----------------------------------------------------
    def who(self):
        ip = normalize_ip(self.client_address[0])
        return ip, ("host" if is_host_ip(ip) else "student")

    # -- plumbing ------------------------------------------------------------
    def send_json(self, obj, status=200):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def send_file(self, path: Path, download_name: str, delete_after=False):
        size = path.stat().st_size
        ctype = mimetypes.guess_type(download_name)[0] or "application/octet-stream"
        if download_name.lower().endswith(".zip"):
            ctype = "application/zip"
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(size))
        self.send_header("Content-Disposition",
                         f"attachment; filename*=UTF-8''{quote(download_name.encode('utf-8'))}")
        self.end_headers()
        try:
            if self.command != "HEAD":
                with open(path, "rb") as fh:
                    while chunk := fh.read(64 * 1024):
                        self.wfile.write(chunk)
        finally:
            if delete_after:
                try:
                    path.unlink()
                except Exception:
                    pass

    def do_GET(self):
        self.dispatch("GET")

    def do_POST(self):
        self.dispatch("POST")

    def do_HEAD(self):
        self.dispatch("GET")

    def dispatch(self, method):
        try:
            parsed = urlparse(self.path)
            parts = [unquote(p) for p in parsed.path.split("/") if p != ""]
            self.route(method, parts)
        except BrokenPipeError:
            pass
        except ValueError as exc:
            try:
                self.send_json({"error": str(exc)}, status=400)
            except Exception:
                pass
        except Exception as exc:
            try:
                self.send_json({"error": f"Server error: {exc}"}, status=500)
            except Exception:
                pass

    # -- routing ---------------------------------------------------------------
    def route(self, method, parts):
        if method == "GET" and parts in ([], ["index.html"]):
            self.serve_static("index.html")
            return
        if method == "GET" and len(parts) == 2 and parts[0] == "static":
            self.serve_static(parts[1])
            return
        if not parts or parts[0] != "api":
            self.send_json({"error": "Not found."}, status=404)
            return
        seg = parts[1:]
        ip, role = self.who()

        if seg == ["state"] and method == "GET":
            self.send_json({
                "role": role,
                "ip": ip,
                "tasks": list_files(TASK_DIR),
                # host: every IP folder; student: only their own
                "submissions": list_submission_groups(None if role == "host" else ip),
            })
            return

        if seg == ["tasks"] and method == "POST":
            if role != "host":
                self.send_json({"error": "Only the host (teacher's machine) can upload tasks."}, status=403)
                return
            self.handle_upload(TASK_DIR)
            return

        if seg == ["submissions"] and method == "POST":
            if role != "student":
                self.send_json({"error": "The host uploads tasks; students hand in assignments. Open this page on a student device to submit."}, status=403)
                return
            self.handle_upload(SUB_DIR / ip, require_uploader=True)
            return

        if len(seg) == 1 and seg[0] == "zip-all" and method == "GET":
            if role != "host":
                self.send_json({"error": "Only the host can download all submissions as ZIP."}, status=403)
                return
            self.handle_zip_all()
            return

        # /api/tasks/<name>/download
        if len(seg) == 3 and seg[0] == "tasks" and seg[2] == "download" and method == "GET":
            path = safe_path(TASK_DIR, seg[1])
            if not path or not path.is_file():
                self.send_json({"error": "File not found."}, status=404)
                return
            self.send_file(path, path.name)
            return

        # /api/submissions/<ip>/<name>/download
        if len(seg) == 4 and seg[0] == "submissions" and seg[3] == "download" and method == "GET":
            owner_ip, name = seg[1], seg[2]
            if role != "host" and normalize_ip(owner_ip) != ip:
                self.send_json({"error": "You can only download files from your own IP."}, status=403)
                return
            path = safe_path(SUB_DIR, owner_ip, name)
            if not path or not path.is_file() or is_sidecar(path):
                self.send_json({"error": "File not found."}, status=404)
                return
            # Host downloads get renamed to the entered name; students keep
            # the original filename for their own files.
            download_name = (
                download_name_for(path.name, read_uploader_name(path))
                if role == "host" else path.name
            )
            self.send_file(path, download_name)
            return

        self.send_json({"error": "Not found."}, status=404)

    def serve_static(self, name):
        path = (BASE_DIR / "static" / name).resolve()
        if path.parent != (BASE_DIR / "static").resolve() or not path.is_file():
            self.send_json({"error": "Not found."}, status=404)
            return
        data = path.read_bytes()
        ctype = mimetypes.guess_type(str(path))[0] or "application/octet-stream"
        self.send_response(200)
        self.send_header("Content-Type", ctype + ("; charset=utf-8" if ctype.startswith("text/") else ""))
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    def handle_upload(self, folder: Path, require_uploader=False):
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0:
            self.send_json({"error": "No file data received."}, status=400)
            return
        if length > FILE_LIMIT + 1024 * 1024:
            self.send_json({"error": "File is too large (max 50 MB)."}, status=413)
            return
        body = self.rfile.read(length)
        try:
            parts = parse_multipart(body, self.headers.get("Content-Type", ""))
        except Exception as exc:
            self.send_json({"error": f"Could not parse upload: {exc}"}, status=400)
            return
        file_parts = [p for p in parts if p["filename"]]
        if not file_parts:
            self.send_json({"error": "No file chosen."}, status=400)
            return
        # Folders are not uploadable: a filename carrying a path (or ending
        # in a slash) means the client tried to send a directory.
        for part in file_parts:
            raw_name = part["filename"] or ""
            if "/" in raw_name or "\\" in raw_name:
                self.send_json({"error": "Folders can't be uploaded — upload individual files only."}, status=400)
                return

        uploader_name = None
        if require_uploader:
            field = next((p for p in parts if p["name"] == "uploader_name" and not p["filename"]), None)
            raw = field["data"].decode("utf-8", "replace") if field else ""
            uploader_name = clean_uploader_name(raw)
            if len(uploader_name) < 2:
                self.send_json({"error": "Please enter your name and surname before uploading."}, status=400)
                return

        saved = []
        with LOCK:
            for part in file_parts:
                if len(part["data"]) > FILE_LIMIT:
                    self.send_json({"error": f"“{sanitize_filename(part['filename'])}” is too large (max 50 MB)."}, status=413)
                    return
                target = save_file(folder, part["filename"], part["data"])
                if uploader_name:
                    write_uploader_name(target, uploader_name)
                saved.append(target.name)
        self.send_json({"ok": True, "files": saved, "uploader_name": uploader_name}, status=201)

    def handle_zip_all(self):
        entries = []
        if SUB_DIR.is_dir():
            for folder in sorted(SUB_DIR.iterdir(), key=lambda p: p.name):
                if folder.is_dir():
                    for f in sorted(folder.iterdir(), key=lambda p: p.name):
                        if f.is_file() and not is_sidecar(f):
                            # Flat ZIP: just the (renamed) files, no folders.
                            # Name collisions are de-duplicated when writing.
                            renamed = download_name_for(f.name, read_uploader_name(f))
                            entries.append((renamed, f))
        if not entries:
            self.send_json({"error": "No handed-in files yet."}, status=404)
            return
        TMP_DIR.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(prefix="aimomo-", suffix=".zip", dir=str(TMP_DIR))
        os.close(fd)
        tmp_path = Path(tmp_name)
        with zipfile.ZipFile(tmp_path, "w", zipfile.ZIP_DEFLATED) as zf:
            used = set()
            for arc, path in entries:
                name, i = arc, 2
                while name.lower() in used:
                    stem, dot, ext = arc.rpartition(".")
                    name = f"{stem} ({i}).{ext}" if dot else f"{arc} ({i})"
                    i += 1
                used.add(name.lower())
                zf.write(path, arcname=name)
        self.send_file(tmp_path, "all-submissions.zip", delete_after=True)


# --------------------------------------------------------------------------

def main(argv=None):
    global DATA_DIR, TASK_DIR, SUB_DIR, TMP_DIR
    parser = argparse.ArgumentParser(description="Aimomo Assignments (simple IP version)")
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--port", type=int, default=2137)
    parser.add_argument("--data-dir", default=str(DATA_DIR))
    args = parser.parse_args(argv)

    DATA_DIR = Path(args.data_dir)
    TASK_DIR = DATA_DIR / "tasks"
    SUB_DIR = DATA_DIR / "submissions"
    TMP_DIR = DATA_DIR / "tmp"
    for d in (TASK_DIR, SUB_DIR, TMP_DIR):
        d.mkdir(parents=True, exist_ok=True)

    HOST_IPS.add(lan_ip())

    server = ThreadingHTTPServer((args.host, args.port), Handler)
    server.daemon_threads = True
    print(f"Aimomo Assignments running on http://localhost:{args.port}")
    print(f"Students on the same network can open: http://{lan_ip()}:{args.port}")
    print("Open this page on the teacher's machine to be the host. No login needed.")
    print(f"Data folder: {DATA_DIR.resolve()}")
    print("Press Ctrl+C to stop.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")
    finally:
        server.shutdown()
        server.server_close()


if __name__ == "__main__":
    main()
