from __future__ import annotations

import asyncio
import json
import re
from pathlib import Path
from typing import Any

import httpx

from app.config import settings
from app.db import db


NOTES_REFERENCE_PATH = Path(__file__).resolve().parent.parent / "data" / "learning_notes.json"


def safe_filename(value: str) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9_-]+", "-", value.strip()).strip("-").lower()
    return cleaned or "study-note"


def write_notebooklm_pack(title: str, content: str) -> Path:
    settings.exports_dir.mkdir(parents=True, exist_ok=True)
    path = settings.exports_dir / f"{safe_filename(title)}.md"
    path.write_text(content, encoding="utf-8")
    return path


async def _post_json(url: str, payload: dict[str, Any], headers: dict[str, str] | None = None) -> None:
    async with httpx.AsyncClient(timeout=20) as client:
        response = await client.post(url, json=payload, headers=headers)
        response.raise_for_status()


async def dispatch_learning_event(event_type: str, payload: dict[str, Any]) -> dict[str, str]:
    """Best-effort cloud sync. Local learning never fails because a connector is down."""
    outcomes: dict[str, str] = {}

    async def n8n() -> None:
        if not settings.n8n_save_webhook_url:
            outcomes["n8n"] = "not_configured"
            return
        body = {"event_type": event_type, "payload": payload}
        try:
            await _post_json(
                settings.n8n_save_webhook_url,
                body,
                {"X-Belajar-Secret": settings.n8n_shared_secret},
            )
            outcomes["n8n"] = "sent"
            db.integration_event("n8n", event_type, body, "sent")
        except Exception as exc:
            outcomes["n8n"] = "failed"
            db.integration_event("n8n", event_type, body, "failed", str(exc))

    async def supabase() -> None:
        if not settings.supabase_url or not settings.supabase_service_role_key:
            outcomes["supabase"] = "not_configured"
            return
        body = {"event_type": event_type, "payload": payload}
        headers = {
            "apikey": settings.supabase_service_role_key,
            "Authorization": f"Bearer {settings.supabase_service_role_key}",
            "Content-Type": "application/json",
            "Prefer": "return=minimal",
        }
        try:
            await _post_json(f"{settings.supabase_url.rstrip('/')}/rest/v1/learning_events", body, headers)
            outcomes["supabase"] = "sent"
            db.integration_event("supabase", event_type, body, "sent")
        except Exception as exc:
            outcomes["supabase"] = "failed"
            db.integration_event("supabase", event_type, body, "failed", str(exc))

    await asyncio.gather(n8n(), supabase())
    return outcomes


def load_note_reference(topic_slug: str) -> dict[str, Any]:
    try:
        references = json.loads(NOTES_REFERENCE_PATH.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        return {}
    saved_reference = references.get(topic_slug, {})
    if saved_reference:
        return saved_reference
    for filename in ("curriculum.json",):
        curriculum_path = NOTES_REFERENCE_PATH.parent / filename
        try:
            curriculum = json.loads(curriculum_path.read_text(encoding="utf-8"))
        except (FileNotFoundError, json.JSONDecodeError):
            continue
        for topic in curriculum.get("topics", []):
            if topic.get("slug") != topic_slug:
                continue
            objectives = [str(item) for item in topic.get("objectives", [])]
            return {
                "overview": (
                    f"{topic['title']} membangun kemampuan untuk "
                    + ", ".join(objective.lower() for objective in objectives)
                    + ". Materi disusun bertahap supaya tiap konsep dipahami sebelum lanjut."
                ),
                "concepts": [
                    {
                        "title": objective,
                        "explanation": (
                            f"Pahami {objective.lower()} lewat definisi, representasi, contoh bertahap, "
                            "dan cara memeriksa hasil tanpa menghafal pola jawaban."
                        ),
                    }
                    for objective in objectives
                ],
                "formulas": [],
                "common_mistakes": [
                    "Menghafal prosedur tanpa memeriksa makna dan prasyaratnya.",
                    "Tidak mencocokkan hasil dengan satuan, grafik, atau konteks soal.",
                ],
            }
    return {}


def build_complete_note(
    topic: dict[str, Any],
    attempts: list[dict[str, Any]],
    questions: list[dict[str, Any]],
    ai_insights: dict[str, Any] | None = None,
) -> str:
    """Render a finished, source-grounded note—not a prompt for the learner to complete."""
    reference = load_note_reference(topic["slug"])
    ai_insights = ai_insights or {}
    mistakes = [attempt for attempt in attempts if float(attempt["score"]) < 0.8]
    error_counts: dict[str, int] = {}
    for attempt in mistakes:
        error_counts[attempt["error_type"]] = error_counts.get(attempt["error_type"], 0) + 1
    error_lines = "\n".join(f"- **{name}:** {count}×" for name, count in error_counts.items()) or "- Belum ada kesalahan tercatat."

    personal_corrections = "\n\n".join(
        (
            f"### Koreksi {index}: {attempt['prompt']}\n"
            f"- Jawaban saya: {attempt['answer'] or '(foto/tidak terbaca)'}\n"
            f"- Jenis kesalahan: {attempt['error_type']}\n"
            f"- Letak yang perlu diperbaiki: {attempt['feedback']}\n"
            f"- Jawaban acuan: {attempt['expected_answer']}\n"
            f"- Langkah benar: {attempt['solution']}"
        )
        for index, attempt in enumerate(mistakes[:8], start=1)
    ) or "Belum ada kesalahan personal. Bagian ini akan terisi otomatis setelah latihan."

    objective_ai = {
        item.get("objective", "").strip().lower(): item.get("explanation", "").strip()
        for item in ai_insights.get("objective_explanations", [])
        if isinstance(item, dict)
    }
    objectives = "\n".join(
        f"- **{objective}:** {objective_ai.get(objective.lower(), 'Tercakup pada konsep inti dan contoh kerja di bawah.')}"
        for objective in topic["objectives"]
    )

    concepts = "\n\n".join(
        f"### {index}. {item['title']}\n\n{item['explanation']}"
        for index, item in enumerate(reference.get("concepts", []), start=1)
    ) or "Konsep inti mengikuti tujuan belajar dan contoh terverifikasi pada bagian berikutnya."

    formulas = "\n".join(
        f"- **{item['name']}:** `{item['expression']}` — {item['description']}"
        for item in reference.get("formulas", [])
    ) or "- Topik ini tidak memerlukan rumus khusus; fokus pada definisi dan hubungan konsep."

    common_mistakes = "\n".join(f"- {item}" for item in reference.get("common_mistakes", [])) or "- Selalu periksa asumsi, tanda, satuan, dan kewajaran hasil."

    worked_examples = "\n\n".join(
        (
            f"### Contoh {index}\n\n"
            f"**Soal:** {question['prompt']}\n\n"
            f"**Langkah:** {question['solution']}\n\n"
            f"**Jawaban:** `{question['answer']}`"
        )
        for index, question in enumerate(questions, start=1)
    ) or "Belum ada contoh terverifikasi untuk topik ini."

    recall_items = ai_insights.get("recall_questions") or [
        {"question": question["prompt"], "answer": f"{question['solution']} Jawaban: {question['answer']}"}
        for question in questions
    ]
    recall_questions = "\n".join(
        f"{index}. {item.get('question', '')}" for index, item in enumerate(recall_items, start=1)
    ) or "1. Jelaskan kembali konsep inti dengan contoh buatan sendiri."
    recall_answers = "\n".join(
        f"{index}. {item.get('answer', '')}" for index, item in enumerate(recall_items, start=1)
    ) or "1. Bandingkan penjelasanmu dengan konsep inti di atas."

    personal_focus = "\n".join(f"- {item}" for item in ai_insights.get("personal_focus", []))
    if not personal_focus:
        personal_focus = "- Prioritaskan jenis kesalahan yang paling sering muncul pada bagian Pola Kesalahan Personal."

    visual = f"- Visualisasi: {topic['visualizer_url']}" if topic["visualizer_url"] else ""
    researched_sources = [
        item for item in ai_insights.get("_sources", [])
        if isinstance(item, dict) and item.get("url")
    ]
    researched_source_lines = "\n".join(
        f"- [{str(item.get('title') or item['url']).replace('[', '').replace(']', '')}]({item['url']})"
        for item in researched_sources
    ) or "- Web research tidak dijalankan; gunakan sumber utama di atas untuk pengecekan lanjutan."
    overview = ai_insights.get("summary") or reference.get("overview") or (
        f"Catatan ini membahas {topic['title']} sesuai tujuan belajar yang ditetapkan."
    )
    generation_mode = (
        "AI web-grounded + referensi kurikulum"
        if ai_insights.get("_research", {}).get("used")
        else "AI terstruktur + referensi kurikulum"
        if ai_insights
        else "referensi kurikulum terverifikasi (mode offline)"
    )

    return f"""# Catatan Lengkap: {topic['subject_name']} — {topic['title']}

> Catatan final otomatis berdasarkan materi acuan, solusi soal terverifikasi, dan riwayat belajar. Mode penyusunan: {generation_mode}.

## 1. Peta Materi

- Jenjang: {topic['level']}
- Bab: {topic['chapter']}
- Penguasaan saat ini: {round(float(topic['mastery']) * 100)}%
- Sumber utama: {topic['source_url']}
{visual}

### Ringkasan

{overview}

### Tujuan dan cakupan

{objectives}

## 2. Konsep Inti

{concepts}

## 3. Rumus dan Aturan Penting

{formulas}

## 4. Contoh Soal dengan Penyelesaian

{worked_examples}

## 5. Kesalahan Umum

{common_mistakes}

## 6. Catatan Personal dari Latihan

### Pola kesalahan

{error_lines}

### Koreksi yang perlu diingat

{personal_corrections}

### Fokus belajar berikutnya

{personal_focus}

## 7. Active Recall

Kerjakan tanpa melihat bagian atas:

{recall_questions}

### Kunci pemeriksaan

{recall_answers}

## 8. Protokol Review

1. Tutup catatan dan jelaskan konsep dengan bahasa sendiri.
2. Kerjakan satu soal baru tanpa bantuan.
3. Jika salah, buka hint bertingkat—jangan langsung melihat solusi.
4. Ulangi pada tanggal review berikutnya.

## 9. Jejak Akurasi

- Cakupan mengikuti tujuan belajar yang tercantum pada kurikulum aplikasi.
- Contoh dan jawaban diambil langsung dari bank soal serta solusi acuan aplikasi.
- Catatan personal hanya berasal dari latihan yang benar-benar tersimpan.
- Materi utama untuk pengecekan lanjutan: {topic['source_url']}

### Halaman yang diperiksa AI

{researched_source_lines}
"""


def build_study_pack(topic: dict[str, Any], attempts: list[dict[str, Any]]) -> str:
    """Backward-compatible wrapper for older integrations."""
    return build_complete_note(topic, attempts, [])
