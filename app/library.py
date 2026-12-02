"""JUL.CO Library — mode NotebookLM tanpa video.

Sumber dokumen milik pengguna (PDF/DOCX/PPTX/HTML/TXT/MD) dipecah menjadi
chunk, di-embed secara lokal memakai Ollama `nomic-embed-text`, lalu bisa
ditanya (jawaban berbasis kutipan [n]) atau dipakai untuk menghasilkan
artefak belajar: panduan belajar, FAQ, ringkasan singkat, garis waktu, kuis.

Kebijakan provider:
- Jawaban chat/generate: DeepSeek flash (cloud) secara default supaya kualitas
  di atas model lokal 9B; fallback otomatis ke Qwen lokal. Set
  LIBRARY_LOCAL_ONLY=true agar dokumen tidak pernah keluar mesin.
- Embedding: SELALU lokal (nomic-embed-text), tidak pernah cloud.
"""

from __future__ import annotations

import json
import math
import re
from pathlib import Path
from typing import Any

import httpx

try:
    import numpy as np
except ImportError:  # pragma: no cover - numpy terpasang lewat dependensi validator sains
    np = None
from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from app.ai import tutor_ai
from app.attachments import (
    DOCX_MIME,
    PPTX_MIME,
    _extract_docx_text,
    _extract_html_text,
    _extract_pdf_text,
    _extract_pptx_text,
    _ocr_scanned_pdf,
)
from app.config import settings
from app.db import db, utc_now

router = APIRouter(prefix="/api/library", tags=["library"])

MAX_LIBRARY_FILE_BYTES = 30 * 1024 * 1024
MAX_LIBRARY_CHUNKS = 400

LIBRARY_EXTENSION_MIMES = {
    ".pdf": "application/pdf",
    ".docx": DOCX_MIME,
    ".pptx": PPTX_MIME,
    ".html": "text/html",
    ".htm": "text/html",
    ".txt": "text/plain",
    ".md": "text/markdown",
}
LIBRARY_MIME_LABELS = {
    "application/pdf": "PDF",
    DOCX_MIME: "DOCX",
    PPTX_MIME: "PPTX",
    "text/html": "HTML",
    "application/xhtml+xml": "HTML",
    "text/plain": "TXT",
    "text/markdown": "MD",
}

SYSTEM_LIBRARY = (
    "Kamu adalah JUL.CO Library, asisten riset dokumen. Jawab HANYA berdasarkan "
    "potongan sumber [n] yang diberikan. Wajib menyertakan kutipan [n] setelah "
    "setiap klaim yang berasal dari sumber. Kalau informasi tidak ada di sumber, "
    "katakan terus terang bahwa itu belum ada di dokumen yang diunggah; jangan "
    "mengarang. Jawab dalam Bahasa Indonesia yang natural, kecuali pengguna "
    "meminta bahasa lain."
)

GENERATE_SPECS: dict[str, dict[str, Any]] = {
    "study_guide": {
        "label": "Panduan Belajar",
        "schema": {
            "type": "object",
            "properties": {
                "title": {"type": "string"},
                "summary": {"type": "string"},
                "key_concepts": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "concept": {"type": "string"},
                            "explanation": {"type": "string"},
                        },
                        "required": ["concept", "explanation"],
                    },
                },
                "study_steps": {"type": "array", "items": {"type": "string"}},
                "review_questions": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "question": {"type": "string"},
                            "answer": {"type": "string"},
                        },
                        "required": ["question", "answer"],
                    },
                },
            },
            "required": ["title", "summary", "key_concepts", "study_steps"],
        },
        "instructions": (
            "Susun panduan belajar yang benar-benar berdasarkan sumber: ringkasan, "
            "konsep kunci dengan penjelasan, langkah belajar berurutan, dan soal "
            "ulasan beserta jawabannya."
        ),
    },
    "faq": {
        "label": "FAQ",
        "schema": {
            "type": "object",
            "properties": {
                "title": {"type": "string"},
                "questions": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {"q": {"type": "string"}, "a": {"type": "string"}},
                        "required": ["q", "a"],
                    },
                },
            },
            "required": ["title", "questions"],
        },
        "instructions": (
            "Buat 8-12 pertanyaan yang paling mungkin ditanyakan pembaca tentang "
            "isi sumber, beserta jawaban ringkas yang akurat."
        ),
    },
    "briefing": {
        "label": "Ringkasan Singkat",
        "schema": {
            "type": "object",
            "properties": {
                "title": {"type": "string"},
                "summary": {"type": "string"},
                "key_points": {"type": "array", "items": {"type": "string"}},
                "takeaways": {"type": "array", "items": {"type": "string"}},
            },
            "required": ["title", "summary", "key_points"],
        },
        "instructions": (
            "Buat ringkasan eksekutif: inti dokumen dalam beberapa kalimat, poin "
            "penting, dan kesimpulan yang bisa diambil pembaca."
        ),
    },
    "timeline": {
        "label": "Garis Waktu",
        "schema": {
            "type": "object",
            "properties": {
                "title": {"type": "string"},
                "events": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "when": {"type": "string"},
                            "what": {"type": "string"},
                            "source_n": {"type": "integer"},
                        },
                        "required": ["when", "what"],
                    },
                },
            },
            "required": ["title", "events"],
        },
        "instructions": (
            "Susun peristiwa dari sumber dalam urutan waktu. `when` = waktu/periode "
            "(atau urutan jika tidak ada tanggal), `what` = peristiwa, `source_n` "
            "= nomor kutipan [n] potongan sumbernya."
        ),
    },
    "quiz": {
        "label": "Kuis",
        "schema": {
            "type": "object",
            "properties": {
                "title": {"type": "string"},
                "questions": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "question": {"type": "string"},
                            "options": {"type": "array", "items": {"type": "string"}},
                            "answer_index": {"type": "integer"},
                            "explanation": {"type": "string"},
                        },
                        "required": ["question", "options", "answer_index"],
                    },
                },
            },
            "required": ["title", "questions"],
        },
        "instructions": (
            "Buat 5-8 soal pilihan ganda dari isi sumber, 4 opsi per soal, dengan "
            "jawaban benar (`answer_index`) dan penjelasan singkat."
        ),
    },
}


class LibraryChatRequest(BaseModel):
    question: str = Field(min_length=3, max_length=4000)
    source_ids: list[int] | None = None


class LibraryGenerateRequest(BaseModel):
    kind: str = Field(...)
    question: str | None = Field(default=None, max_length=2000)
    source_ids: list[int] | None = None


def _chunk_text(text: str, size: int | None = None, overlap: int = 150) -> list[str]:
    """Pecah teks jadi chunk ~`size` karakter dengan sambungan overlap."""
    size = size or settings.library_chunk_size
    text = re.sub(r"\r\n?", "\n", text).strip()
    paragraphs = [p.strip() for p in re.split(r"\n{2,}", text) if p.strip()]
    chunks: list[str] = []
    current = ""
    for para in paragraphs:
        if len(para) > size:
            pieces = re.split(r"(?<=[.!?])\s+", para)
            buf = ""
            for piece in pieces:
                if len(buf) + len(piece) <= size:
                    buf = f"{buf} {piece}".strip()
                else:
                    if buf:
                        chunks.append(buf)
                    # Kalimat yang lebih panjang dari size dipotong jadi beberapa
                    # chunk, bukan dibuang sisanya.
                    while len(piece) > size:
                        chunks.append(piece[:size])
                        piece = piece[size:]
                    buf = piece
            if buf:
                chunks.append(buf)
            continue
        if len(current) + len(para) + 2 <= size:
            current = f"{current}\n\n{para}".strip()
        else:
            if current:
                chunks.append(current)
            current = para
    if current:
        chunks.append(current)
    if overlap > 0 and len(chunks) > 1:
        overlapped = [chunks[0]]
        for ch in chunks[1:]:
            tail = overlapped[-1][-overlap:]
            overlapped.append(f"{tail}\n…\n{ch}")
        chunks = overlapped
    return chunks


async def _extract_text(filename: str, mime_type: str, data: bytes) -> tuple[str, str]:
    """Baca teks dari dokumen. Return (text, engine) — engine 'ocr' untuk PDF scan."""
    try:
        if mime_type == "application/pdf":
            text, pages, _warn = _extract_pdf_text(data)
            if len(text.strip()) < 120 and pages > 0:
                try:
                    ocr_text, _n, _engine = await _ocr_scanned_pdf(data, pages, tutor_ai)
                    if len(ocr_text.strip()) > len(text.strip()):
                        return ocr_text, "ocr"
                except RuntimeError:
                    pass
            return text, "text"
        if mime_type == DOCX_MIME:
            return _extract_docx_text(data)[0], "text"
        if mime_type == PPTX_MIME:
            return _extract_pptx_text(data)[0], "text"
        if mime_type in {"text/html", "application/xhtml+xml"}:
            return _extract_html_text(data), "text"
        return data.decode("utf-8", errors="replace"), "text"
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(422, f"Gagal membaca dokumen: {exc}") from exc


_QUERY_EMBED_CACHE: dict[str, list[float]] = {}


async def _embed(texts: list[str]) -> list[list[float]]:
    """Embedding lokal nomic-embed-text via Ollama.

    Pertanyaan pendek di-cache: memanggil model embedding membuat Ollama melepas model chat
    dari VRAM (server ini hanya memuat satu model), lalu model chat perlu ~9 detik dimuat ulang.
    """
    url = f"{settings.ollama_base_url.rstrip('/')}/api/embeddings"
    single_query = len(texts) == 1 and len(texts[0]) <= 400
    if single_query:
        cached = _QUERY_EMBED_CACHE.get(texts[0])
        if cached:
            return [cached]
    vectors: list[list[float]] = []
    try:
        async with httpx.AsyncClient(timeout=120) as client:
            for text in texts:
                response = await client.post(
                    url,
                    json={
                        "model": settings.library_embedding_model,
                        "prompt": text,
                        # Tanpa ini model embedding sering dilepas dari VRAM, lalu model chat
                        # ikut dimuat ulang setiap giliran: pesan pertama jadi menunggu 20 detik.
                        "keep_alive": getattr(settings, "ollama_keep_alive_embed", "30m"),
                        # num_gpu 0: embedding tanya-jawab jalan di CPU (model ini kecil) supaya
                        # tidak merebut VRAM dari model chat, yang kalau tergeser perlu ~9 detik dimuat ulang.
                        "options": {"num_gpu": 0},
                    },
                )
                response.raise_for_status()
                vectors.append(response.json()["embedding"])
        if single_query and vectors:
            if len(_QUERY_EMBED_CACHE) > 256:
                _QUERY_EMBED_CACHE.clear()
            _QUERY_EMBED_CACHE[texts[0]] = vectors[0]
    except httpx.HTTPError as exc:
        raise HTTPException(
            503,
            "Server embedding lokal (Ollama) tidak terjangkau. Nyalakan Ollama lalu coba lagi.",
        ) from exc
    return vectors


def _cosine(a: list[float], b: list[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if not na or not nb:
        return 0.0
    return dot / (na * nb)


_CHUNK_COLUMNS = (
    "c.id, c.source_id, c.chunk_index, c.text, c.embedding_json, c.page_start, c.page_end, "
    "s.title, s.filename, s.kind "
    "FROM library_chunks c JOIN library_sources s ON s.id = c.source_id"
)


_VECTOR_INDEX: dict[str, Any] = {"key": None}
_QUERY_STOPWORDS = {
    "apa", "apakah", "itu", "ini", "bagaimana", "jelaskan", "kenapa", "mengapa", "dengan", "dalam", "untuk",
    "yang", "adalah", "sampai", "harus", "cara", "kita", "saya", "kamu", "tolong", "tentang", "dari", "pada",
    "atau", "juga", "bisa", "boleh", "buku", "halaman", "menghitung", "perbedaan", "ciri", "contoh",
    "what", "how", "why", "the", "and", "for", "with", "this", "that",
}
_KEYWORD_WEIGHT = 0.08
_RERANK_POOL = 60


def _query_keywords(question: str) -> list[str]:
    """Kata kunci pertanyaan (>= 4 huruf, bukan kata tanya/umum) untuk rerank leksikal."""
    words = re.findall(r"[a-zà-ÿ0-9]{4,}", (question or "").lower())
    return list(dict.fromkeys(word for word in words if word not in _QUERY_STOPWORDS))


def _keyword_bonus(keywords: list[str], text: str) -> float:
    """Embedding saja sering menaruh halaman umum di atas halaman yang benar-benar memuat istilahnya."""
    if not keywords:
        return 0.0
    body = _chunk_body(text).lower()
    return _KEYWORD_WEIGHT * sum(1 for word in keywords if word in body) / len(keywords)


def _keyword_search(question: str, source_ids: list[int] | None, top_k: int) -> list[tuple[float, dict[str, Any]]]:
    """Pencarian kata kunci murni, dipakai saat embedding lokal tidak tersedia (mode hanya-DeepSeek).

    Skor = porsi kata kunci pertanyaan yang muncul di potongan (0..1) plus bonus kecil untuk kemunculan
    berulang, sehingga ambang skor yang dipakai pemanggil (0,2–0,35) tetap bermakna.
    """
    keywords = _query_keywords(question)[:10]
    if not keywords:
        return []
    columns = _CHUNK_COLUMNS.replace("c.embedding_json", "'' AS embedding_json")
    match = " OR ".join("c.text LIKE ?" for _ in keywords)
    params: list[Any] = [f"%{word}%" for word in keywords]
    scope = ""
    with db.connect() as connection:
        if source_ids:
            marks = ",".join("?" for _ in source_ids)
            selected = connection.execute(
                f"SELECT id, filename, kind, page_start, page_end FROM library_sources WHERE id IN ({marks})",
                tuple(source_ids),
            ).fetchall()
            parts: list[str] = []
            for row in selected:
                if row["kind"] == "chapter" and row["page_start"]:
                    parts.append("(s.kind = 'book' AND s.filename = ? AND c.page_start <= ? AND c.page_end >= ?)")
                    params.extend([row["filename"], row["page_end"], row["page_start"]])
                else:
                    parts.append("c.source_id = ?")
                    params.append(row["id"])
            if not parts:
                return []
            scope = f" AND ({' OR '.join(parts)})"
        rows = connection.execute(f"SELECT {columns} WHERE ({match}){scope}", params).fetchall()
    scored: list[tuple[float, dict[str, Any]]] = []
    for row in rows:
        body = _chunk_body(row["text"]).lower()
        counts = [body.count(word) for word in keywords]
        found = sum(1 for count in counts if count)
        if found:
            scored.append((found / len(keywords) + min(sum(counts), 20) / 1000, dict(row)))
    scored.sort(key=lambda pair: pair[0], reverse=True)
    return scored[:top_k]


async def _embed_query(question: str) -> list[float]:
    """Embedding pertanyaan. Daftar kosong berarti embedding lokal tidak dipakai/tersedia,
    dan _retrieve otomatis beralih ke pencarian kata kunci."""
    if not getattr(settings, "ollama_enabled", False):
        return []
    try:
        return (await _embed([question]))[0]
    except HTTPException:
        return []


def _vector_index() -> dict[str, Any] | None:
    """Matriks embedding ternormalisasi di memori, dibangun ulang hanya kalau isi library berubah.

    Tanpa ini setiap pertanyaan mem-parse ~18 ribu embedding JSON dan menghitung cosine di Python.
    """
    if np is None:
        return None
    with db.connect() as connection:
        count, max_id = connection.execute("SELECT COUNT(*), COALESCE(MAX(id), 0) FROM library_chunks").fetchone()
        key = (int(count), int(max_id))
        if _VECTOR_INDEX.get("key") == key:
            return _VECTOR_INDEX
        first = connection.execute("SELECT embedding_json FROM library_chunks WHERE embedding_json != '[]' LIMIT 1").fetchone()
        if not first:
            return None
        dim = len(json.loads(first["embedding_json"]))
        matrix = np.zeros((key[0], dim), dtype=np.float32)
        ids = np.zeros(key[0], dtype=np.int64)
        filled = 0
        for row in connection.execute("SELECT id, embedding_json FROM library_chunks"):
            vector = json.loads(row["embedding_json"] or "[]")
            if len(vector) != dim or filled >= key[0]:
                continue
            matrix[filled] = vector
            ids[filled] = row["id"]
            filled += 1
    matrix, ids = matrix[:filled], ids[:filled]
    norms = np.linalg.norm(matrix, axis=1, keepdims=True)
    norms[norms == 0] = 1.0
    _VECTOR_INDEX.update(key=key, matrix=matrix / norms, ids=ids, dim=dim)
    return _VECTOR_INDEX


def _search_index(question_embedding: list[float], top_k: int, question: str = "") -> list[tuple[float, dict[str, Any]]] | None:
    index = _vector_index()
    if index is None or len(question_embedding) != index["dim"] or not len(index["ids"]):
        return None
    query = np.asarray(question_embedding, dtype=np.float32)
    query /= float(np.linalg.norm(query)) or 1.0
    scores = index["matrix"] @ query
    count = min(max(top_k, _RERANK_POOL), len(scores))
    best = np.argpartition(-scores, count - 1)[:count]
    chosen = {int(index["ids"][i]): float(scores[i]) for i in best}
    marks = ",".join("?" for _ in chosen)
    with db.connect() as connection:
        rows = connection.execute(f"SELECT {_CHUNK_COLUMNS} WHERE c.id IN ({marks})", tuple(chosen)).fetchall()
    keywords = _query_keywords(question)
    scored = [(chosen[int(row["id"])] + _keyword_bonus(keywords, row["text"]), dict(row)) for row in rows]
    return sorted(scored, key=lambda pair: pair[0], reverse=True)[:top_k]


def _retrieve(
    question_embedding: list[float], source_ids: list[int] | None, top_k: int, question: str = ""
) -> list[tuple[float, dict[str, Any]]]:
    if not question_embedding:
        return _keyword_search(question, source_ids, top_k)
    if not source_ids:
        fast = _search_index(question_embedding, top_k, question)
        if fast is not None:
            return fast
    with db.connect() as connection:
        if source_ids:
            placeholders = ",".join("?" for _ in source_ids)
            selected = connection.execute(
                f"SELECT id, filename, kind, page_start, page_end FROM library_sources WHERE id IN ({placeholders})",
                tuple(source_ids),
            ).fetchall()
            # Bab buku tidak menyimpan chunk sendiri: isinya = chunk buku utuh dalam rentang halamannya.
            direct = [row["id"] for row in selected if row["kind"] != "chapter"]
            rows = []
            if direct:
                marks = ",".join("?" for _ in direct)
                rows.extend(connection.execute(f"SELECT {_CHUNK_COLUMNS} WHERE c.source_id IN ({marks})", tuple(direct)).fetchall())
            for row in selected:
                if row["kind"] == "chapter" and row["page_start"]:
                    rows.extend(connection.execute(
                        f"SELECT {_CHUNK_COLUMNS} WHERE s.kind = 'book' AND s.filename = ? AND c.page_start <= ? AND c.page_end >= ?",
                        (row["filename"], row["page_end"], row["page_start"]),
                    ).fetchall())
            unique: dict[int, Any] = {}
            for row in rows:
                unique[row["id"]] = row
            rows = list(unique.values())
        else:
            rows = connection.execute(f"SELECT {_CHUNK_COLUMNS}").fetchall()
    keywords = _query_keywords(question)
    scored: list[tuple[float, dict[str, Any]]] = []
    for row in rows:
        embedding = json.loads(row["embedding_json"] or "[]")
        if not embedding:
            continue
        scored.append((_cosine(question_embedding, embedding) + _keyword_bonus(keywords, row["text"]), dict(row)))
    scored.sort(key=lambda pair: pair[0], reverse=True)
    return scored[:top_k]


async def book_evidence(question: str, topic_id: int | None = None, limit: int = 4, min_score: float = 0.35) -> list[dict[str, Any]]:
    """Kutipan asli buku pelajaran untuk Tutor: potongan paling relevan + judul buku + halaman PDF.

    Kalau ada topik aktif, cari dulu di rentang halaman bab topik itu; kalau tidak ada yang cukup
    relevan, cari di seluruh buku.
    """
    question = (question or "").strip()
    if len(question) < 8:
        return []
    with db.connect() as connection:
        if not connection.execute("SELECT 1 FROM library_sources WHERE kind = 'book' LIMIT 1").fetchone():
            return []
    embedding = await _embed_query(question)
    chapter_ids: list[int] = []
    if topic_id:
        with db.connect() as connection:
            chapter_ids = [int(row["id"]) for row in connection.execute(
                "SELECT id FROM library_sources WHERE topic_id = ? AND kind = 'chapter' AND page_start > 0", (topic_id,)
            ).fetchall()]
    hits = _retrieve(embedding, chapter_ids, limit, question) if chapter_ids else []
    if not hits or hits[0][0] < min_score:
        hits = _retrieve(embedding, None, limit * 3, question)
    evidence = []
    for score, row in hits:
        if score < min_score or row.get("kind") != "book" or len(evidence) >= limit:
            continue
        evidence.append({
            "book": row["title"],
            "file": row["filename"],
            "page_start": int(row["page_start"] or 0),
            "page_end": int(row["page_end"] or 0),
            "score": round(score, 3),
            "text": _chunk_body(row["text"])[:900],
        })
    return evidence


_STEM_KEYWORDS = (
    "hitung", "berapa", "jumlah", "konversi", "rumus", "persamaan", "integral", "turunan",
    "luas", "volume", "kecepatan", "percepatan", "massa", "gaya", "energi", "usaha", "daya",
    "tegangan", "arus", "hambatan", "mol", "senyawa", "reaksi", "kimia", "fisika", "matematika",
    "kalkulus", "aljabar", "geometri", "trigonometri", "statistik", "probabilitas", "peluang",
    "deret", "logaritma", "eksponen", "vektor", "matriks", "limit", "fungsi", "grafik",
    "calculate", "solve", "equation", "formula", "percent", "ratio", "area", "volume",
    "derivative", "integral", "velocity", "mass", "force", "energy", "mole", "reaction",
    "temperature", "pressure", "concentration",
)
_UNIT_PATTERN = re.compile(
    r"\b(km|cm|mm|meter|kg|gram|mg|liter|ml|mol|joule|newton|pascal|watt|volt|ampere|"
    r"ohm|hertz|kelvin|celsius|derajat|persen|ph)\b",
    re.I,
)


def _classify_question(question: str) -> str:
    """Router per kasus: 'reasoning' untuk STEM/hitungan, 'general' untuk lainnya."""
    lowered = question.lower()
    if any(keyword in lowered for keyword in _STEM_KEYWORDS):
        return "reasoning"
    if _UNIT_PATTERN.search(question) and re.search(r"\d", question):
        return "reasoning"
    return "general"


def _router_models(question: str) -> tuple[str, str]:
    """(model_penjawab, model_verifikasi) — dua model lokal saling melengkapi."""
    answer_model = (
        settings.ollama_reasoning_model
        if _classify_question(question) == "reasoning"
        else settings.ollama_model
    )
    verify_model = (
        settings.ollama_model
        if answer_model == settings.ollama_reasoning_model
        else settings.ollama_reasoning_model
    )
    return answer_model, verify_model


async def _ollama_chat(model: str, system: str, prompt: str, temperature: float = 0.2, num_ctx: int | None = None) -> str:
    """Chat lokal lewat Ollama. Raise httpx.HTTPError bila server tak terjangkau."""
    async with httpx.AsyncClient(timeout=300) as client:
        response = await client.post(
            f"{settings.ollama_base_url.rstrip('/')}/api/chat",
            json={
                "model": model,
                "messages": [
                    {"role": "system", "content": system},
                    {"role": "user", "content": prompt},
                ],
                "stream": False,
                # Samakan dengan panggilan lokal lain supaya model tidak dimuat ulang.
                "options": {"num_ctx": settings.ollama_num_ctx, "temperature": temperature},
            },
        )
        response.raise_for_status()
        return str(response.json()["message"]["content"] or "").strip()


async def _ask_text(
    system: str,
    prompt: str,
    max_tokens: int = 1800,
    answer_model: str | None = None,
    verify_model: str | None = None,
) -> tuple[str, str]:
    """Jawaban chat. Default: DeepSeek cloud; bila LIBRARY_LOCAL_ONLY=true memakai
    router lokal (pertanyaan STEM -> model reasoning, umum -> model umum) plus
    verifikasi silang oleh model kedua."""
    if not settings.library_local_only and settings.deepseek_api_key:
        try:
            async with httpx.AsyncClient(timeout=settings.ai_timeout_seconds) as client:
                response = await client.post(
                    f"{settings.deepseek_base_url.rstrip('/')}/chat/completions",
                    headers={
                        "Authorization": f"Bearer {settings.deepseek_api_key}",
                        "Content-Type": "application/json",
                    },
                    json={
                        "model": settings.library_chat_model,
                        "messages": [
                            {"role": "system", "content": system},
                            {"role": "user", "content": prompt},
                        ],
                        "max_tokens": max_tokens,
                        "temperature": 0.2,
                        "thinking": {"type": "disabled"},
                        "stream": False,
                    },
                )
                response.raise_for_status()
                raw = str(response.json()["choices"][0]["message"]["content"] or "").strip()
                if raw:
                    return raw, f"deepseek:{settings.library_chat_model}"
        except (httpx.HTTPError, KeyError, IndexError, ValueError):
            pass
    if answer_model is None or verify_model is None:
        answer_model, verify_model = _router_models(prompt[:2000])
    model = answer_model
    answer = await _ollama_chat(model, system, prompt)
    if not answer:
        raise HTTPException(502, "Model lokal tidak menghasilkan jawaban. Periksa Ollama.")
    verified_by = ""
    if settings.library_verify_answers:
        try:
            verify_prompt = (
                f"{prompt}\n\n"
                f"JAWABAN KANDIDAT (perlu diperiksa):\n{answer}\n\n"
                "Tugas: tulis ulang jawaban final berdasarkan potongan sumber di atas. "
                "Perbaiki bila ada kesalahan fakta, klaim tanpa dukungan sumber, atau "
                "kutipan yang keliru. Jika sudah benar, tulis ulang apa adanya tanpa "
                "mengubah isi."
            )
            verified = await _ollama_chat(verify_model, SYSTEM_LIBRARY, verify_prompt, temperature=0.0)
            if verified:
                answer = verified
                verified_by = f"+verif:{verify_model}"
        except httpx.HTTPError:
            pass
    return answer, f"ollama:{model}{verified_by}"


def _parse_json_lenient(raw: str) -> dict[str, Any]:
    """Ambil object JSON pertama dari respons model, toleran terhadap teks ekstra."""
    raw = raw.strip()
    try:
        value = json.loads(raw)
        if isinstance(value, dict):
            return value
    except (json.JSONDecodeError, ValueError):
        pass
    decoder = json.JSONDecoder()
    for match in re.finditer(r"[{\[]", raw):
        try:
            value, _end = decoder.raw_decode(raw[match.start():])
            if isinstance(value, dict):
                return value
        except (json.JSONDecodeError, ValueError):
            continue
    raise ValueError("Tidak ada object JSON pada respons model")


async def _ask_json(system: str, prompt: str, schema: dict[str, Any], max_tokens: int = 3000) -> tuple[dict[str, Any], str]:
    if not settings.library_local_only and settings.deepseek_api_key:
        try:
            async with httpx.AsyncClient(timeout=settings.ai_timeout_seconds) as client:
                response = await client.post(
                    f"{settings.deepseek_base_url.rstrip('/')}/chat/completions",
                    headers={
                        "Authorization": f"Bearer {settings.deepseek_api_key}",
                        "Content-Type": "application/json",
                    },
                    json={
                        "model": settings.library_chat_model,
                        "messages": [
                            {
                                "role": "system",
                                "content": (
                                    f"{system}\nKembalikan SATU object JSON valid saja, tanpa markdown, "
                                    f"persis mengikuti schema: {json.dumps(schema, ensure_ascii=False)}"
                                ),
                            },
                            {"role": "user", "content": prompt},
                        ],
                        "response_format": {"type": "json_object"},
                        "max_tokens": max_tokens,
                        "temperature": 0,
                        "thinking": {"type": "disabled"},
                        "stream": False,
                    },
                )
                response.raise_for_status()
                return _parse_json_lenient(response.json()["choices"][0]["message"]["content"]), f"deepseek:{settings.library_chat_model}"
        except (httpx.HTTPError, KeyError, IndexError, ValueError, json.JSONDecodeError):
            pass
    # Generator artefak memakai model umum (qwen3.5) yang andal dalam JSON;
    # chat jawaban memakai model reasoning lokal. Mirip desain router JUL.CO.
    local_model = settings.ollama_model
    schema_system = (
        f"{system}\nKembalikan SATU object JSON valid saja, tanpa teks lain sama sekali, "
        f"persis mengikuti schema: {json.dumps(schema, ensure_ascii=False)}"
    )
    required_keys = list(schema.get("required", []))
    async with httpx.AsyncClient(timeout=300) as client:
        for attempt in range(2):
            response = await client.post(
                f"{settings.ollama_base_url.rstrip('/')}/api/chat",
                json={
                    "model": local_model,
                    "messages": [
                        {"role": "system", "content": schema_system},
                        {"role": "user", "content": prompt},
                    ],
                    "stream": False,
                    "format": "json",
                    # 8192 = nilai yang sudah dibenchmark JUL.CO untuk RTX 4060 8GB;
                    # 32K bikin prompt processing lambat/VRAM thrash.
                    "options": {"num_ctx": settings.ollama_num_ctx, "temperature": 0},
                },
            )
            response.raise_for_status()
            try:
                parsed = _parse_json_lenient(response.json()["message"]["content"])
            except (ValueError, KeyError):
                parsed = None
            if parsed and all(parsed.get(key) for key in required_keys):
                return parsed, f"ollama:{local_model}"
            if attempt == 0:
                schema_system += (
                    "\nPENTING: Respons sebelumnya JSON-nya kosong/tidak lengkap. Isi SEMUA "
                    "field yang diwajibkan schema dengan konten nyata; jangan kosong."
                )
                continue
            raise HTTPException(502, "Model lokal gagal menghasilkan artefak yang lengkap. Coba lagi.") from None


def _chunk_body(text: str) -> str:
    """Buang baris header "[judul buku · hal. N]" pada chunk buku."""
    if text.startswith("[") and "]\n" in text[:300]:
        return text.split("]\n", 1)[1]
    return text


def _chunk_label(row: dict[str, Any]) -> str:
    start, end = int(row.get("page_start") or 0), int(row.get("page_end") or 0)
    if start:
        pages = f"hal. {start}" if end in (0, start) else f"hal. {start}–{end}"
        return f"{row['title']} — {pages}"
    return f"{row['title']} — bagian {row['chunk_index'] + 1}"


def _build_citations(hits: list[tuple[float, dict[str, Any]]]) -> list[dict[str, Any]]:
    return [
        {
            "n": n,
            "source_id": row["source_id"],
            "source_title": row["title"],
            "filename": row.get("filename") or "",
            "page_start": int(row.get("page_start") or 0),
            "page_end": int(row.get("page_end") or 0),
            "score": round(score, 3),
            "snippet": _chunk_body(row["text"])[:220],
        }
        for n, (score, row) in enumerate(hits, start=1)
    ]


@router.post("/sources")
async def upload_source(file: UploadFile = File(...), title: str | None = Form(default=None)) -> dict:
    clean_name = Path(file.filename or "sumber").name[:180]
    extension = Path(clean_name).suffix.lower()
    mime_type = LIBRARY_EXTENSION_MIMES.get(extension, (file.content_type or "").lower())
    if mime_type not in LIBRARY_MIME_LABELS:
        raise HTTPException(415, "Library menerima PDF, DOCX, PPTX, HTML, TXT, atau MD.")
    content = await file.read(MAX_LIBRARY_FILE_BYTES + 1)
    if not content:
        raise HTTPException(422, "File sumber kosong.")
    if len(content) > MAX_LIBRARY_FILE_BYTES:
        raise HTTPException(413, "Ukuran sumber maksimal 30 MB.")
    text, engine = await _extract_text(clean_name, mime_type, content)
    text = text.strip()
    if len(text) < 80:
        raise HTTPException(
            422,
            "Teks yang terbaca dari dokumen terlalu sedikit. Scan PDF tanpa lapisan teks "
            "perlu OCR; pastikan dokumen memiliki teks terbaca.",
        )
    chunks = _chunk_text(text)
    if len(chunks) > MAX_LIBRARY_CHUNKS:
        chunks = chunks[:MAX_LIBRARY_CHUNKS]
    embeddings = await _embed(chunks)
    resolved_title = (title or Path(clean_name).stem).strip()[:200] or clean_name
    with db.connect() as connection:
        cursor = connection.execute(
            "INSERT INTO library_sources (profile_id, title, filename, mime_type, char_count, chunk_count, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (settings.default_profile_id, resolved_title, clean_name, mime_type, len(text), len(chunks), utc_now()),
        )
        source_id = cursor.lastrowid
        for index, (chunk, embedding) in enumerate(zip(chunks, embeddings)):
            connection.execute(
                "INSERT INTO library_chunks (source_id, chunk_index, text, embedding_json) VALUES (?, ?, ?, ?)",
                (source_id, index, chunk, json.dumps(embedding)),
            )
    return {
        "source": {
            "id": source_id,
            "title": resolved_title,
            "filename": clean_name,
            "mime_type": LIBRARY_MIME_LABELS[mime_type],
            "char_count": len(text),
            "chunk_count": len(chunks),
            "engine": engine,
            "embedding_model": settings.library_embedding_model,
        }
    }


@router.get("/sources")
def list_sources() -> dict:
    with db.connect() as connection:
        rows = connection.execute(
            "SELECT id, title, filename, mime_type, char_count, chunk_count, created_at "
            "FROM library_sources ORDER BY created_at DESC"
        ).fetchall()
    return {"sources": [dict(row) for row in rows]}


@router.get("/books")
def list_books() -> dict:
    """Daftar BUKU (bukan bab) untuk kartu buku di tab Sumber.

    Buku SIBI = sumber yang filename-nya cocok dengan sibi_books.json. Sumber
    kind='book' memuat seluruh isi buku (chunk per halaman); sumber lain dengan
    filename sama adalah bab/bagian berupa rentang halaman di buku itu.
    """
    books_map: dict[str, dict] = {}
    books_json = settings.data_dir / "sibi_books.json"
    if books_json.exists():
        try:
            for entry in json.loads(books_json.read_text(encoding="utf-8")):
                books_map[str(entry.get("file") or "")] = entry
        except json.JSONDecodeError:
            books_map = {}
    text_pages: dict[str, set[int]] = {}
    covered_pages: dict[str, set[int]] = {}
    with db.connect() as connection:
        rows = connection.execute(
            "SELECT id, title, filename, mime_type, char_count, chunk_count, topic_id, pdf_page, kind, page_start, page_end "
            "FROM library_sources ORDER BY title"
        ).fetchall()
        for row in connection.execute("SELECT filename, page FROM book_pages WHERE method != 'empty'").fetchall():
            text_pages.setdefault(row["filename"], set()).add(int(row["page"]))
        for row in connection.execute(
            "SELECT s.filename, c.page_start, c.page_end FROM library_chunks c "
            "JOIN library_sources s ON s.id = c.source_id WHERE s.kind = 'book'"
        ).fetchall():
            covered_pages.setdefault(row["filename"], set()).update(range(int(row["page_start"]), int(row["page_end"]) + 1))
    grouped: dict[str, dict] = {}
    others: list[dict] = []
    for row in rows:
        row = dict(row)
        filename = str(row.get("filename") or "")
        meta = books_map.get(filename)
        if not meta:
            others.append(row)
            continue
        book = grouped.setdefault(filename, {
            "file": filename,
            "title": meta.get("title") or filename,
            "level": meta.get("level") or "",
            "class": meta.get("class") or "",
            "subject": meta.get("subject") or "",
            "author": meta.get("author") or "",
            "cover": meta.get("cover") or "",
            "book_source_id": None,
            "page_count": 0,
            "chunk_count": 0,
            "babs": [],
        })
        if row["kind"] == "book":
            book.update(book_source_id=row["id"], page_count=int(row["page_end"] or 0), chunk_count=int(row["chunk_count"] or 0))
            continue
        if row["kind"] == "archived":
            # Bagian lama yang diganti susunan bab dari daftar isi buku (scripts/rebuild_curriculum.py).
            continue
        book["babs"].append({
            "id": row["id"],
            "title": row["title"],
            "topic_id": row["topic_id"],
            "chunk_count": row["chunk_count"],
            "char_count": row["char_count"],
            "pdf_page": row.get("pdf_page") or 0,
            "page_start": int(row["page_start"] or 0),
            "page_end": int(row["page_end"] or 0),
        })
    books = list(grouped.values())
    for book in books:
        unique: dict[tuple, dict] = {}
        for bab in sorted(book["babs"], key=lambda b: (b["page_start"] or 10**6, -len(b["title"]))):
            key = (bab["page_start"], bab["page_end"]) if bab["page_start"] else ("id", bab["id"])
            unique.setdefault(key, bab)
        book["babs"] = list(unique.values())
        if book["book_source_id"]:
            # Topik hasil daftar isi yang tidak ditemukan di halaman mana pun tidak punya rentang;
            # isinya tetap lengkap di sumber buku, jadi tidak ditampilkan sebagai bagian kosong.
            book["babs"] = [bab for bab in book["babs"] if bab["page_start"]]
        book["bab_count"] = len(book["babs"])
        if not book["book_source_id"]:
            book["chunk_count"] = sum(b["chunk_count"] or 0 for b in book["babs"])
        pages_with_text = text_pages.get(book["file"], set())
        book["text_pages"] = len(pages_with_text)
        book["covered_pages"] = len(pages_with_text & covered_pages.get(book["file"], set()))
        book["complete"] = bool(pages_with_text) and book["covered_pages"] == book["text_pages"]
        book["pdf_ready"] = (settings.data_dir / "sibi_pdf" / str(book["file"])).exists() or bool(_official_pdf_url(str(book["file"])))
    books.sort(key=lambda b: (str(b.get("class") or ""), str(b.get("title") or "")))
    return {"books": books, "others": others}


_PDF_URLS: dict[str, str] | None = None


def _official_pdf_url(file_name: str) -> str:
    """URL PDF resmi dari katalog SIBI, untuk server yang tidak menyimpan PDF lokal."""
    global _PDF_URLS
    if _PDF_URLS is None:
        path = settings.data_dir / "sibi_pdf_urls.json"
        try:
            _PDF_URLS = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        except json.JSONDecodeError:
            _PDF_URLS = {}
    return str(_PDF_URLS.get(file_name) or "")


@router.get("/books/file/{file_name}")
def book_pdf(file_name: str) -> FileResponse:
    """Serve PDF buku SIBI lokal untuk pembaca di tab Sumber."""
    safe = Path(file_name).name
    books_json = settings.data_dir / "sibi_books.json"
    allowed: set[str] = set()
    if books_json.exists():
        try:
            allowed = {str(b.get("file") or "") for b in json.loads(books_json.read_text(encoding="utf-8"))}
        except json.JSONDecodeError:
            allowed = set()
    if not safe or safe != file_name or safe not in allowed:
        raise HTTPException(404, "Buku tidak ditemukan")
    pdf_path = settings.data_dir / "sibi_pdf" / safe
    if not pdf_path.exists():
        official = _official_pdf_url(safe)
        if official:
            # Versi server tidak menyimpan 1,2 GB PDF: arahkan ke file resmi SIBI/Kemendikdasmen.
            from fastapi.responses import RedirectResponse
            return RedirectResponse(official, status_code=307)
        raise HTTPException(404, "File PDF tidak ada di server")
    # inline: buku dibaca di dalam JUL.CO (pembaca PDF.js), bukan diunduh browser.
    return FileResponse(pdf_path, media_type="application/pdf", filename=safe, content_disposition_type="inline")


@router.delete("/sources/{source_id}")
def delete_source(source_id: int) -> dict:
    with db.connect() as connection:
        cursor = connection.execute("DELETE FROM library_sources WHERE id = ?", (source_id,))
    if cursor.rowcount == 0:
        raise HTTPException(404, "Sumber tidak ditemukan.")
    return {"deleted": source_id}


@router.post("/chat")
async def library_chat(payload: LibraryChatRequest) -> dict:
    question = payload.question.strip()
    question_embedding = await _embed_query(question)
    hits = _retrieve(question_embedding, payload.source_ids, settings.library_top_k, question)
    if not hits or hits[0][0] < 0.22:
        return {
            "answer": (
                "Jawaban untuk pertanyaan itu belum ada di sumber yang kamu unggah. "
                "Coba unggah dokumen lain yang relevan, atau ubah pertanyaannya."
            ),
            "citations": [],
            "provider": "none",
            "chunks_used": 0,
        }
    context_blocks = []
    for n, (score, row) in enumerate(hits, start=1):
        context_blocks.append(f"[{n}] {_chunk_label(row)}:\n{_chunk_body(row['text'])}")
    # "Otak" bab: sertakan ringkasan lengkap sumber yang relevan supaya AI
    # menguasai seluruh isi bab, bukan cuma potongan yang kebetulan mirip.
    summary_blocks: list[str] = []
    with db.connect() as connection:
        if payload.source_ids:
            placeholders = ",".join("?" for _ in payload.source_ids)
            summary_rows = connection.execute(
                f"SELECT title, summary FROM library_sources WHERE id IN ({placeholders}) AND summary != ''",
                tuple(payload.source_ids),
            ).fetchall()
        else:
            hit_source_ids = {row["source_id"] for _, row in hits}
            if hit_source_ids:
                ph = ",".join("?" for _ in hit_source_ids)
                summary_rows = connection.execute(
                    f"SELECT title, summary FROM library_sources WHERE id IN ({ph}) AND summary != ''",
                    tuple(hit_source_ids),
                ).fetchall()
            else:
                summary_rows = []
            # Potongan dari buku utuh: pakai ringkasan bab yang rentang halamannya memuat potongan itu.
            summary_rows = list(summary_rows)
            seen_titles = {row["title"] for row in summary_rows}
            for _, row in hits:
                if row["kind"] != "book" or not row["page_start"] or len(summary_rows) >= 3:
                    continue
                chapter = connection.execute(
                    "SELECT title, summary FROM library_sources WHERE kind = 'chapter' AND filename = ? "
                    "AND page_start <= ? AND page_end >= ? AND summary != '' ORDER BY page_end - page_start LIMIT 1",
                    (row["filename"], row["page_start"], row["page_start"]),
                ).fetchone()
                if chapter and chapter["title"] not in seen_titles:
                    seen_titles.add(chapter["title"])
                    summary_rows.append(chapter)
    for row in summary_rows:
        summary_blocks.append(f"RINGKASAN BAB — {row['title']}:\n{row['summary']}")
    brain = (
        "\n\n".join(summary_blocks)
        + ("\n\n" if summary_blocks else "")
    )
    prompt = (
        f"Pertanyaan pengguna:\n{question}\n\n"
        + (f"Pengetahuan lengkap bab (ringkasan):\n\n{brain}\n\n" if brain else "")
        + f"Potongan spesifik sumber:\n\n" + "\n\n".join(context_blocks) + "\n\n"
        "Jawablah pertanyaan dengan mengutip nomor potongan [n] yang kamu pakai. "
        "Kalau potongan berasal dari buku, sebutkan juga halamannya (misalnya: hal. 45). "
        "Gunakan ringkasan bab untuk konteks umum; kutip potongan untuk detail/fakta spesifik."
    )
    # Router memakai TEKS PERTANYAAN saja (bukan konteks sumber) supaya
    # klasifikasi STEM/umum tidak terdistorsi isi dokumen.
    answer_model, verify_model = _router_models(question)
    answer, provider = await _ask_text(
        SYSTEM_LIBRARY, prompt, answer_model=answer_model, verify_model=verify_model
    )
    return {
        "answer": answer,
        "citations": _build_citations(hits),
        "provider": provider,
        "chunks_used": len(hits),
    }


@router.post("/generate")
async def library_generate(payload: LibraryGenerateRequest) -> dict:
    kind = payload.kind
    if kind not in GENERATE_SPECS:
        raise HTTPException(422, f"Jenis artefak tidak dikenal: {kind}. Pilih salah satu dari {sorted(GENERATE_SPECS)}.")
    spec = GENERATE_SPECS[kind]
    question_embedding = await _embed_query((payload.question or kind).strip())
    hits = _retrieve(question_embedding, payload.source_ids, 10, payload.question or "")
    if not hits and not question_embedding and payload.source_ids:
        # Tanpa embedding dan tanpa kata kunci yang cocok: pakai bagian awal sumber yang dipilih sebagai bahan.
        marks = ",".join("?" for _ in payload.source_ids)
        with db.connect() as connection:
            opening = connection.execute(
                f"SELECT {_CHUNK_COLUMNS.replace('c.embedding_json', chr(39) * 2 + ' AS embedding_json')} "
                f"WHERE c.source_id IN ({marks}) ORDER BY c.source_id, c.chunk_index LIMIT 10",
                tuple(payload.source_ids),
            ).fetchall()
        hits = [(0.3, dict(row)) for row in opening]
    if not hits or hits[0][0] < 0.2:
        raise HTTPException(
            422,
            "Belum ada sumber yang relevan. Upload dokumen dulu di tab Sumber.",
        )
    context_blocks = []
    for n, (score, row) in enumerate(hits, start=1):
        context_blocks.append(f"[{n}] {_chunk_label(row)}:\n{_chunk_body(row['text'])}")
    focus = f"\nFokus pengguna: {payload.question}" if payload.question else ""
    prompt = (
        f"Tugas: {spec['instructions']}{focus}\n\n"
        f"Potongan sumber:\n\n" + "\n\n".join(context_blocks)
    )
    content, provider = await _ask_json(SYSTEM_LIBRARY, prompt, spec["schema"])
    reviewed = False
    review_model = ""
    if settings.library_verify_answers:
        try:
            review_prompt = (
                f"{prompt}\n\nARTEFAK JSON KANDIDAT:\n{json.dumps(content, ensure_ascii=False)[:4000]}\n\n"
                "Periksa akurasi artefak di atas terhadap potongan sumber. Bila sudah akurat, "
                "balas persis: OK. Bila ada kesalahan fakta, balas dengan daftar koreksi singkat per butir."
            )
            review = await _ollama_chat(settings.ollama_reasoning_model, SYSTEM_LIBRARY, review_prompt, temperature=0.0)
            reviewed = True
            review_model = settings.ollama_reasoning_model
            if review and not review.strip().lower().startswith("ok"):
                content, provider = await _ask_json(
                    SYSTEM_LIBRARY,
                    f"{prompt}\n\nKOREKSI REVIEWER (perbaiki artefak sesuai ini):\n{review}",
                    spec["schema"],
                )
        except (httpx.HTTPError, HTTPException):
            pass
    return {
        "kind": kind,
        "label": spec["label"],
        "content": content,
        "citations": _build_citations(hits),
        "provider": provider,
        "reviewed": reviewed,
        "review_model": review_model,
        "chunks_used": len(hits),
    }
