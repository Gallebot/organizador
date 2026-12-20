"""Archivos subidos (tickets y estados de cuenta): se guardan en data/uploads y sólo se sirven autenticados."""
import uuid
from pathlib import Path

from flask import current_app

MAX_IMAGE_BYTES = 10 * 1024 * 1024
EXT = {"application/pdf": "pdf", "image/jpeg": "jpg", "image/png": "png", "image/webp": "webp", "image/heic": "heic"}
MIME = {v: k for k, v in EXT.items()}


def sniff(data):
    """Tipo real por los primeros bytes (no se confía en el nombre ni en el Content-Type)."""
    head = data[:32]
    if b"%PDF-" in data[:1024]:
        return "application/pdf"
    if head.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "image/webp"
    if head[4:8] == b"ftyp" and head[8:12] in (b"heic", b"heix", b"mif1", b"msf1", b"heis"):
        return "image/heic"
    return None


def folder():
    d = Path(current_app.config["DATA_DIR"]) / "uploads"
    d.mkdir(parents=True, exist_ok=True)
    return d


def store(data, mime, prefix=""):
    name = f"{prefix}{uuid.uuid4().hex}.{EXT[mime]}"
    (folder() / name).write_bytes(data)
    return name


def path(name):
    return folder() / Path(name).name


def mime_of(name):
    return MIME.get(Path(name).suffix.lstrip(".").lower(), "application/octet-stream")


def remove(name):
    if name:
        try:
            path(name).unlink()
        except OSError:
            pass
