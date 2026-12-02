"""Pengaman mode publik (PUBLIC_MODE=true) untuk JUL.CO yang di-deploy ke internet.

- Fitur khusus laptop (agen desktop, jembatan TypingMind, Telegram, video, upload) dimatikan.
- Semua DELETE ditolak, supaya pengunjung tidak bisa menghapus data.
- Panggilan AI dibatasi per pengunjung per hari dan ada batas total harian,
  supaya saldo API DeepSeek tidak bisa dihabiskan orang lain.
"""
from __future__ import annotations

import os
import threading
from datetime import datetime
from zoneinfo import ZoneInfo

from fastapi import Request
from fastapi.responses import JSONResponse

PUBLIC_MODE = os.getenv("PUBLIC_MODE", "false").strip().lower() in {"1", "true", "yes", "on"}
AI_LIMIT_PER_VISITOR = int(os.getenv("AI_LIMIT_PER_VISITOR", "30"))
AI_LIMIT_TOTAL = int(os.getenv("AI_LIMIT_TOTAL", "600"))
MAX_BODY_BYTES = int(os.getenv("PUBLIC_MAX_BODY_BYTES", str(64 * 1024)))

BLOCKED_PREFIXES = (
    "/api/desktop",
    "/v1/",
    "/chat",
    "/api/integrations",
    "/api/video",
    "/api/tutor-memory",
    "/api/assistant/messages/file",
    "/api/attempts/image",
    "/api/profile",
    "/api/library/sources",
    "/api/library/upload",
    "/api/free-study/upload",
    "/api/free-study/font",
    "/api/free-study/materials",
)

AI_PREFIXES = (
    "/api/assistant/messages",
    "/api/hints",
    "/api/teachback",
    "/api/attempts",
    "/api/artifacts",
    "/api/library/chat",
    "/api/library/generate",
)

_lock = threading.Lock()
_day = ""
_per_visitor: dict[str, int] = {}
_total = 0


def _today() -> str:
    return datetime.now(ZoneInfo("Asia/Jakarta")).date().isoformat()


def _visitor(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for", "")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


def _is_ai_call(path: str) -> bool:
    return path.startswith(AI_PREFIXES) or path.endswith("/questions/generate")


def _take_quota(visitor: str) -> str | None:
    """Kurangi kuota; kembalikan pesan penolakan bila habis."""
    global _day, _total
    with _lock:
        today = _today()
        if today != _day:
            _day, _total = today, 0
            _per_visitor.clear()
        if _total >= AI_LIMIT_TOTAL:
            return "Kuota tutor AI demo untuk hari ini sudah habis. Coba lagi besok, ya."
        used = _per_visitor.get(visitor, 0)
        if used >= AI_LIMIT_PER_VISITOR:
            return f"Batas {AI_LIMIT_PER_VISITOR} pertanyaan AI per hari untuk versi uji coba sudah tercapai. Coba lagi besok, ya."
        _per_visitor[visitor] = used + 1
        _total += 1
    return None


def usage() -> dict:
    with _lock:
        return {"day": _day, "total": _total, "limit_total": AI_LIMIT_TOTAL, "limit_per_visitor": AI_LIMIT_PER_VISITOR}


async def public_guard(request: Request, call_next):
    if not PUBLIC_MODE:
        return await call_next(request)
    path = request.url.path
    method = request.method.upper()
    if method == "DELETE":
        return JSONResponse(status_code=403, content={"detail": "Menghapus data tidak tersedia di versi uji coba."})
    if path.startswith(BLOCKED_PREFIXES) and (method != "GET" or path.startswith(("/api/desktop", "/v1/", "/api/tutor-memory"))):
        return JSONResponse(status_code=403, content={"detail": "Fitur ini hanya tersedia di JUL.CO versi laptop."})
    if method in {"POST", "PUT", "PATCH"}:
        length = request.headers.get("content-length")
        if length and length.isdigit() and int(length) > MAX_BODY_BYTES:
            return JSONResponse(status_code=413, content={"detail": "Isian terlalu besar untuk versi uji coba."})
        if _is_ai_call(path):
            refusal = _take_quota(_visitor(request))
            if refusal:
                return JSONResponse(status_code=429, content={"detail": refusal})
    return await call_next(request)
