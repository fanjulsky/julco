"""A small local shelf for the user's own study materials. No AI calls."""
from __future__ import annotations

import copy
import io
import json
import os
import struct
import tempfile
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal
from urllib.parse import unquote, urlsplit

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field

DATA_DIR = Path(__file__).resolve().parent.parent / "data" / "free-study"
MAX_FILE_BYTES = 25 * 1024 * 1024
MAX_TEXT_BYTES = 1024 * 1024
MAX_FONT_BYTES = 5 * 1024 * 1024
router = APIRouter(prefix="/api/free-study", tags=["free-study"])
_lock = threading.RLock()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _empty() -> dict:
    return {"version": 1, "materials": [], "selected_id": None, "fonts": [], "font_id": None}


def _read() -> dict:
    path = DATA_DIR / "state.json"
    if not path.exists():
        return _empty()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or not isinstance(data.get("materials"), list) or not isinstance(data.get("fonts"), list):
            raise ValueError("Invalid study shelf")
        return {**_empty(), **data}
    except (OSError, ValueError) as exc:
        raise HTTPException(503, "Materi tersimpan belum bisa dibaca. Berkas lama tetap dipertahankan.") from exc


def _write(data: dict) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    path = None
    try:
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=DATA_DIR, suffix=".tmp", delete=False) as handle:
            path = Path(handle.name)
            json.dump(data, handle, ensure_ascii=False, indent=2)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(path, DATA_DIR / "state.json")
    finally:
        if path is not None and path.exists():
            path.unlink()


def _origin(request: Request) -> None:
    origin = request.headers.get("origin")
    allowed = {"http://localhost:8000", "http://127.0.0.1:8000", str(request.base_url).rstrip("/")}
    if (origin and origin not in allowed) or request.headers.get("sec-fetch-site") == "cross-site":
        raise HTTPException(403, "Tambahkan materi dari halaman JUL.CO di laptop ini.")


def _item(data: dict, material_id: str) -> dict:
    for material in data["materials"]:
        if material["id"] == material_id:
            return material
    raise HTTPException(404, "Materi tidak ditemukan.")


def _public_material(material: dict) -> dict:
    result = {key: value for key, value in material.items() if key not in {"stored_file", "media_type"}}
    if material.get("stored_file"):
        result["url"] = f"/api/free-study/files/{material['id']}"
    return result


def _public_font(font: dict | None) -> dict | None:
    return {"id": font["id"], "name": font["name"], "url": f"/api/free-study/fonts/{font['id']}"} if font else None


def _public(data: dict) -> dict:
    return {"materials": [_public_material(m) for m in data["materials"]], "selected_id": data["selected_id"],
            "font": _public_font(next((f for f in data["fonts"] if f["id"] == data["font_id"]), None))}


def _filename(request: Request) -> str:
    name = unquote(request.headers.get("x-filename", "")).strip()
    if not name or len(name) > 255 or any(char in name for char in ("/", "\\", "\x00", "\r", "\n")) or name in {".", ".."}:
        raise HTTPException(422, "Nama berkas tidak valid.")
    return name


async def _body(request: Request, limit: int) -> bytes:
    try:
        declared = int(request.headers.get("content-length", "0"))
    except ValueError:
        raise HTTPException(400, "Ukuran berkas tidak valid.")
    if declared > limit:
        raise HTTPException(413, f"Berkas terlalu besar. Maksimal {limit // (1024 * 1024)} MB.")
    chunks = bytearray()
    async for chunk in request.stream():
        chunks.extend(chunk)
        if len(chunks) > limit:
            raise HTTPException(413, f"Berkas terlalu besar. Maksimal {limit // (1024 * 1024)} MB.")
    if not chunks:
        raise HTTPException(422, "Berkas masih kosong.")
    return bytes(chunks)


def _title(value: str) -> str:
    value = value.strip()
    if not value or len(value) > 180:
        raise HTTPException(422, "Isi judul materi, maksimal 180 karakter.")
    return value


def _new_material(title: str, kind: str, **values) -> dict:
    now = _now()
    return {"id": uuid.uuid4().hex, "title": _title(title), "kind": kind, "url": None,
            "filename": None, "pages": 1, "page": 1, "notes": "", "text": "", "created_at": now, "updated_at": now, **values}


class NewMaterial(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str = Field(min_length=1, max_length=180)
    kind: Literal["text", "link"]
    text: str = Field(default="", max_length=MAX_TEXT_BYTES)
    url: str | None = Field(default=None, max_length=4000)


class MaterialPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str | None = Field(default=None, min_length=1, max_length=180)
    notes: str | None = Field(default=None, max_length=100000)
    page: int | None = Field(default=None, ge=1, strict=True)


class Preferences(BaseModel):
    model_config = ConfigDict(extra="forbid")
    selected_id: str | None = Field(default=None, max_length=32)
    font_id: str | None = Field(default=None, max_length=32)


@router.get("")
def get_shelf() -> dict:
    with _lock:
        return _public(_read())


@router.post("/materials", status_code=201)
def create_material(body: NewMaterial, request: Request) -> dict:
    _origin(request)
    values = {}
    if body.kind == "link":
        try:
            url = (body.url or "").strip()
            parsed = urlsplit(url)
            valid = parsed.scheme in {"http", "https"} and bool(parsed.hostname) and not parsed.username and not parsed.password
            if not valid or any(ord(c) < 32 for c in url) or "\\" in url:
                raise ValueError("Invalid URL")
        except ValueError:
            raise HTTPException(422, "Gunakan tautan http atau https yang lengkap.")
        values["url"] = url
    else:
        if not body.text.strip():
            raise HTTPException(422, "Isi materi teks terlebih dahulu.")
        values["text"] = body.text
    material = _new_material(body.title, body.kind, **values)
    with _lock:
        data = _read()
        data["materials"].append(material)
        data["selected_id"] = material["id"]
        _write(data)
    return _public_material(material)


@router.post("/upload", status_code=201)
async def upload_material(request: Request) -> dict:
    _origin(request)
    filename = _filename(request)
    extension = Path(filename).suffix.lower()
    if extension not in {".pdf", ".png", ".jpg", ".jpeg", ".webp", ".txt", ".md"}:
        raise HTTPException(422, "Pilih PDF, PNG, JPG, WebP, TXT, atau Markdown. Simpan PPT sebagai PDF dulu.")
    raw = await _body(request, MAX_TEXT_BYTES if extension in {".txt", ".md"} else MAX_FILE_BYTES)
    title = unquote(request.headers.get("x-title", "")).strip() or Path(filename).stem
    values = {"filename": filename}
    media_type = ""
    if extension in {".txt", ".md"}:
        try:
            values["text"] = raw.decode("utf-8-sig")
            if "\x00" in values["text"] or not values["text"].strip():
                raise ValueError("Not text")
        except (UnicodeError, ValueError):
            raise HTTPException(422, "Berkas teks harus berisi teks UTF-8.")
        kind = "text"
    elif extension == ".pdf":
        try:
            import pymupdf
            if not raw.lstrip().startswith(b"%PDF-"):
                raise ValueError("Not PDF")
            with pymupdf.open(stream=raw, filetype="pdf") as pdf:
                if pdf.needs_pass:
                    raise HTTPException(422, "Buka sandi PDF terlebih dahulu, lalu tambahkan ulang.")
                if pdf.page_count < 1 or pdf.page_count > 10000:
                    raise ValueError("Invalid page count")
                values["pages"] = pdf.page_count
        except HTTPException:
            raise
        except Exception as exc:
            raise HTTPException(422, "PDF tidak bisa dibaca. Coba ekspor ulang sebagai PDF.") from exc
        kind, media_type = "pdf", "application/pdf"
    else:
        try:
            from PIL import Image
            formats = {".png": "PNG", ".jpg": "JPEG", ".jpeg": "JPEG", ".webp": "WEBP"}
            with Image.open(io.BytesIO(raw)) as image:
                if image.format != formats[extension] or image.width * image.height > 60000000:
                    raise ValueError("Invalid image")
                image.verify()
        except Exception as exc:
            raise HTTPException(422, "Gambar tidak bisa dibaca. Pilih PNG, JPG, atau WebP yang valid.") from exc
        kind, media_type = "image", {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp"}[extension]
    material = _new_material(title, kind, **values)
    with _lock:
        data = _read()
        target = None
        if kind != "text":
            directory = DATA_DIR / "files"
            directory.mkdir(parents=True, exist_ok=True)
            material["stored_file"] = material["id"] + extension
            material["media_type"] = media_type
            target = directory / material["stored_file"]
            target.write_bytes(raw)
        data["materials"].append(material)
        data["selected_id"] = material["id"]
        try:
            _write(data)
        except Exception:
            if target is not None:
                target.unlink(missing_ok=True)
            raise
    return _public_material(material)


@router.patch("/materials/{material_id}")
def patch_material(material_id: str, body: MaterialPatch, request: Request) -> dict:
    _origin(request)
    patch = body.model_dump(exclude_unset=True)
    if any(value is None for value in patch.values()):
        raise HTTPException(422, "Judul, halaman, dan catatan tidak boleh null.")
    with _lock:
        data = _read()
        material = _item(data, material_id)
        if "page" in patch and patch["page"] > material["pages"]:
            raise HTTPException(422, "Nomor halaman melebihi jumlah halaman materi.")
        if "title" in patch:
            patch["title"] = _title(patch["title"])
        material.update(patch)
        material["updated_at"] = _now()
        _write(data)
        return _public_material(material)


@router.patch("/preferences")
def patch_preferences(body: Preferences, request: Request) -> dict:
    _origin(request)
    patch = body.model_dump(exclude_unset=True)
    with _lock:
        data = _read()
        if patch.get("selected_id") is not None:
            _item(data, patch["selected_id"])
        if patch.get("font_id") is not None and not any(font["id"] == patch["font_id"] for font in data["fonts"]):
            raise HTTPException(404, "Font tidak ditemukan.")
        data.update(patch)
        _write(data)
        return _public(data)


def _safe_file(directory: str, stored_file: str) -> Path:
    # State references generated names only. Also defend a manually corrupted index.
    if Path(stored_file).name != stored_file or "/" in stored_file or "\\" in stored_file:
        raise HTTPException(404, "Berkas tidak ditemukan.")
    base = (DATA_DIR / directory).resolve()
    path = (base / stored_file).resolve()
    if path.parent != base or not path.is_file():
        raise HTTPException(404, "Berkas tidak ditemukan.")
    return path


@router.get("/files/{material_id}")
def get_file(material_id: str) -> FileResponse:
    with _lock:
        material = copy.deepcopy(_item(_read(), material_id))
    if not material.get("stored_file"):
        raise HTTPException(404, "Materi ini tidak memiliki berkas.")
    return FileResponse(_safe_file("files", material["stored_file"]), media_type=material["media_type"],
                        filename=material["filename"], content_disposition_type="inline",
                        headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "private, max-age=31536000, immutable"})


def _valid_font(raw: bytes, extension: str) -> bool:
    signatures = {".woff": b"wOFF", ".woff2": b"wOF2", ".otf": b"OTTO", ".ttf": b"\x00\x01\x00\x00"}
    if not raw.startswith(signatures[extension]):
        return False
    if extension in {".woff", ".woff2"}:
        header_size = 44 if extension == ".woff" else 48
        return len(raw) >= header_size and struct.unpack_from(">I", raw, 8)[0] == len(raw) and 0 < struct.unpack_from(">H", raw, 12)[0] <= 512
    if len(raw) < 12:
        return False
    count = struct.unpack_from(">H", raw, 4)[0]
    if not 0 < count <= 512 or len(raw) < 12 + count * 16:
        return False
    for index in range(count):
        offset, size = struct.unpack_from(">II", raw, 12 + index * 16 + 8)
        if offset < 12 + count * 16 or offset + size > len(raw):
            return False
    return True


@router.post("/font", status_code=201)
async def upload_font(request: Request) -> dict:
    _origin(request)
    filename = _filename(request)
    extension = Path(filename).suffix.lower()
    if extension not in {".woff", ".woff2", ".ttf", ".otf"}:
        raise HTTPException(422, "Pilih font WOFF, WOFF2, TTF, atau OTF.")
    raw = await _body(request, MAX_FONT_BYTES)
    if not _valid_font(raw, extension):
        raise HTTPException(422, "Berkas font tidak valid atau tidak cocok dengan ekstensinya.")
    font_id = uuid.uuid4().hex
    font = {"id": font_id, "name": filename, "stored_file": font_id + extension,
            "media_type": {".woff": "font/woff", ".woff2": "font/woff2", ".ttf": "font/ttf", ".otf": "font/otf"}[extension]}
    with _lock:
        data = _read()
        directory = DATA_DIR / "fonts"
        directory.mkdir(parents=True, exist_ok=True)
        target = directory / font["stored_file"]
        target.write_bytes(raw)
        data["fonts"].append(font)
        data["font_id"] = font_id
        try:
            _write(data)
        except Exception:
            target.unlink(missing_ok=True)
            raise
    return _public_font(font)


@router.get("/fonts/{font_id}")
def get_font(font_id: str) -> FileResponse:
    with _lock:
        font = next((copy.deepcopy(f) for f in _read()["fonts"] if f["id"] == font_id), None)
    if font is None:
        raise HTTPException(404, "Font tidak ditemukan.")
    return FileResponse(_safe_file("fonts", font["stored_file"]), media_type=font["media_type"],
                        headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "private, max-age=31536000, immutable"})
