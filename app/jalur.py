"""Jalur Pribadi: kurikulum milik sendiri di luar SIBI (mis. Master Kurikulum AI) + feed kartu ala TikTok.

Konten SIBI tidak disentuh. Data jalur ada di app/jalur_data/:
- kurikulum-*.json : kurikulum (fase -> modul -> sumber/proyek/ujian), lihat Master Kurikulum AI v1.2
- feed-*.json      : bank kartu feed per modul (konsep, kuis, tebak_output, cari_bug, recall, challenge)

Feed = sesi pendek (maks. 20 kartu / 15 menit). Kuis & tebak output dinilai lokal di server.
Recall, cari bug, dan challenge dinilai DeepSeek; kalau AI mati / gagal, pengguna menilai sendiri
setelah melihat kunci. Setiap kartu punya jadwal ulang (1, 7, 30 hari, lalu 90 hari).
Berkas disinkronkan saat startup (idempoten). Kartu yang hilang dari JSON dinonaktifkan, bukan dihapus,
supaya riwayat jawaban tetap utuh.
"""
from __future__ import annotations

import json
import random
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.config import settings
from app.db import db, utc_now

DATA_DIR = Path(__file__).resolve().parent / "jalur_data"
DEFAULT_FEED = {
    "sesi_maks_kartu": 20,
    "sesi_maks_menit": 15,
    "pesan_akhir_sesi": "Mantap, sesi feed selesai. Sekarang buka proyek lu dan ngoding.",
    "minimal_kartu_aktif": 0.5,
    "jadwal_recall_hari": [1, 7, 30],
    "xp": {"konsep": 2, "kuis": 5, "tebak_output": 5, "cari_bug": 8, "recall": 8, "challenge": 15},
}
LONG_INTERVAL = 90          # hari, setelah semua jadwal recall lulus
WRONG_XP = 1                # tetap dapat 1 XP karena sudah mencoba
FRONTIER_MODULES = 2        # kalau belum ada modul "belajar", ambil N modul pertama yang belum lulus
AI_TYPES = {"recall", "cari_bug", "challenge"}
CHOICE_TYPES = {"kuis", "tebak_output"}
HIDDEN_FIELDS = {"jawaban", "penjelasan", "kunci_jawaban", "poin_kunci", "contoh_solusi"}

router = APIRouter(prefix="/api/jalur", tags=["jalur"])

SCHEMA = """
CREATE TABLE IF NOT EXISTS jalur_modul_progress (
    profile_id INTEGER NOT NULL,
    jalur_id TEXT NOT NULL,
    modul_id TEXT NOT NULL,
    status TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (profile_id, jalur_id, modul_id)
);
CREATE TABLE IF NOT EXISTS jalur_cards (
    id TEXT PRIMARY KEY,
    jalur_id TEXT NOT NULL,
    fase_id TEXT NOT NULL,
    modul_id TEXT NOT NULL,
    tipe TEXT NOT NULL,
    order_index INTEGER NOT NULL DEFAULT 0,
    data TEXT NOT NULL,
    active INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS idx_jalur_cards_modul ON jalur_cards(jalur_id, modul_id);
CREATE TABLE IF NOT EXISTS jalur_card_state (
    profile_id INTEGER NOT NULL,
    card_id TEXT NOT NULL,
    step INTEGER NOT NULL DEFAULT 0,
    due TEXT,
    seen INTEGER NOT NULL DEFAULT 0,
    correct INTEGER NOT NULL DEFAULT 0,
    wrong INTEGER NOT NULL DEFAULT 0,
    last_result INTEGER,
    last_at TEXT,
    PRIMARY KEY (profile_id, card_id)
);
CREATE TABLE IF NOT EXISTS jalur_feed_sessions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    profile_id INTEGER NOT NULL,
    jalur_id TEXT NOT NULL,
    card_ids TEXT NOT NULL,
    xp INTEGER NOT NULL DEFAULT 0,
    answered INTEGER NOT NULL DEFAULT 0,
    started_at TEXT NOT NULL,
    finished_at TEXT
);
CREATE TABLE IF NOT EXISTS jalur_card_answers (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id INTEGER NOT NULL REFERENCES jalur_feed_sessions(id) ON DELETE CASCADE,
    profile_id INTEGER NOT NULL,
    card_id TEXT NOT NULL,
    tipe TEXT NOT NULL,
    correct INTEGER,
    score INTEGER,
    xp INTEGER NOT NULL DEFAULT 0,
    answer TEXT NOT NULL DEFAULT '',
    feedback TEXT NOT NULL DEFAULT '',
    graded_by TEXT NOT NULL DEFAULT 'lokal',
    local_day TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_jalur_answers_session ON jalur_card_answers(session_id, card_id);
CREATE INDEX IF NOT EXISTS idx_jalur_answers_day ON jalur_card_answers(profile_id, local_day);
"""

# Kurikulum yang sudah dimuat: id -> {"data": kurikulum, "modules": [...], "feed": pengaturan}
_JALUR: dict[str, dict[str, Any]] = {}


class ModulStatus(BaseModel):
    status: Literal["belum", "belajar", "lulus"]


class AnswerIn(BaseModel):
    card_id: str = Field(min_length=1, max_length=80)
    choice: int | None = Field(default=None, ge=0, le=9)
    text: str | None = Field(default=None, max_length=6000)
    self_correct: bool | None = None
    peek: bool = False  # minta kunci tanpa mencatat jawaban (lalu dinilai sendiri)


# ---------- muat data ----------

def _modules(kurikulum: dict[str, Any]) -> list[dict[str, Any]]:
    """Daftar modul berurutan + sumber utama pertamanya (untuk tombol 'Pelajari lengkap')."""
    out = []
    for fase in kurikulum.get("fase") or []:
        sources = {s.get("id"): s for s in fase.get("sumber") or []}
        main = sorted((s for s in fase.get("sumber") or [] if s.get("peran") == "utama"), key=lambda s: s.get("urutan", 99))
        for modul in fase.get("modul") or []:
            ids = modul.get("sumber_ids") or []
            src = sources.get(ids[0]) if ids else (main[0] if main else None)
            out.append({
                "id": str(modul["id"]), "fase_id": fase["id"], "fase_nomor": fase.get("nomor"),
                "judul": modul.get("judul", ""), "sumber": {"judul": src["judul"], "url": src.get("url")} if src else None,
            })
    return out


def validate_cards(doc: dict[str, Any]) -> list[str]:
    problems: list[str] = []
    seen: set[str] = set()
    for index, card in enumerate(doc.get("kartu") or []):
        label = str(card.get("id") or f"#{index}")
        if not card.get("id") or label in seen:
            problems.append(f"{label}: id kosong atau ganda")
        seen.add(label)
        tipe = card.get("tipe")
        if tipe not in DEFAULT_FEED["xp"]:
            problems.append(f"{label}: tipe tidak dikenal")
        if not card.get("modul_id") or not card.get("fase_id"):
            problems.append(f"{label}: modul_id/fase_id kosong")
        if tipe in CHOICE_TYPES:
            options = card.get("opsi")
            if not isinstance(options, list) or len(options) < 2 or not isinstance(card.get("jawaban"), int) or not 0 <= card["jawaban"] < len(options):
                problems.append(f"{label}: opsi/jawaban tidak valid")
    return problems


def load(directory: Path | None = None) -> dict[str, int]:
    """Sinkronkan kurikulum & kartu dari JSON ke database (idempoten)."""
    directory = directory or DATA_DIR
    stats = {"jalur": 0, "kartu": 0, "skipped": 0}
    _JALUR.clear()
    with db.connect() as connection:
        connection.executescript(SCHEMA)
        if not directory.exists():
            return stats
        for path in sorted(directory.glob("kurikulum-*.json")):
            data = json.loads(path.read_text(encoding="utf-8"))
            _JALUR[data["id"]] = {"data": data, "modules": _modules(data), "feed": dict(DEFAULT_FEED)}
            stats["jalur"] += 1
        for path in sorted(directory.glob("feed-*.json")):
            doc = json.loads(path.read_text(encoding="utf-8"))
            jalur_id = (doc.get("kurikulum") or {}).get("id")
            if jalur_id not in _JALUR or validate_cards(doc):
                stats["skipped"] += len(doc.get("kartu") or [])
                continue
            feed = _JALUR[jalur_id]["feed"]
            feed.update({k: v for k, v in (doc.get("pengaturan_feed") or {}).items() if k in DEFAULT_FEED})
            keep = []
            for order, card in enumerate(doc["kartu"]):
                keep.append(card["id"])
                connection.execute(
                    """INSERT INTO jalur_cards(id, jalur_id, fase_id, modul_id, tipe, order_index, data, active)
                       VALUES (?, ?, ?, ?, ?, ?, ?, 1)
                       ON CONFLICT(id) DO UPDATE SET jalur_id = excluded.jalur_id, fase_id = excluded.fase_id,
                           modul_id = excluded.modul_id, tipe = excluded.tipe, order_index = excluded.order_index,
                           data = excluded.data, active = 1""",
                    (card["id"], jalur_id, card["fase_id"], str(card["modul_id"]), card["tipe"], order,
                     json.dumps(card, ensure_ascii=False)),
                )
                stats["kartu"] += 1
            placeholders = ",".join("?" * len(keep)) or "''"
            connection.execute(
                f"UPDATE jalur_cards SET active = 0 WHERE jalur_id = ? AND id NOT IN ({placeholders})",
                (jalur_id, *keep),
            )
    return stats


# ---------- bantuan ----------

def _profile() -> int:
    return settings.default_profile_id


def _today() -> date:
    return date.fromisoformat(db._local_day(_profile()))


def _jalur(jalur_id: str) -> dict[str, Any]:
    if jalur_id not in _JALUR:
        raise HTTPException(404, "Jalur tidak ditemukan.")
    return _JALUR[jalur_id]


def _progress(connection, jalur_id: str) -> dict[str, str]:
    rows = connection.execute(
        "SELECT modul_id, status FROM jalur_modul_progress WHERE profile_id = ? AND jalur_id = ?", (_profile(), jalur_id)
    ).fetchall()
    return {row["modul_id"]: row["status"] for row in rows}


def _cards(connection, jalur_id: str) -> list[dict[str, Any]]:
    rows = connection.execute(
        """SELECT c.id, c.modul_id, c.tipe, c.order_index, c.data, s.step, s.due, s.seen, s.correct, s.wrong, s.last_result
           FROM jalur_cards c LEFT JOIN jalur_card_state s ON s.card_id = c.id AND s.profile_id = ?
           WHERE c.jalur_id = ? AND c.active = 1 ORDER BY c.order_index""",
        (_profile(), jalur_id),
    ).fetchall()
    return [dict(row) for row in rows]


def _public(card: dict[str, Any]) -> dict[str, Any]:
    data = json.loads(card["data"]) if isinstance(card.get("data"), str) else dict(card)
    return {key: value for key, value in data.items() if key not in HIDDEN_FIELDS}


def _reveal(data: dict[str, Any]) -> dict[str, Any]:
    return {key: data[key] for key in HIDDEN_FIELDS if key in data}


def _xp_stats(connection, jalur_id: str) -> dict[str, int]:
    today = _today().isoformat()
    row = connection.execute(
        """SELECT COALESCE(SUM(a.xp), 0) AS total,
                  COALESCE(SUM(CASE WHEN a.local_day = ? THEN a.xp ELSE 0 END), 0) AS today,
                  COALESCE(SUM(CASE WHEN a.local_day = ? THEN 1 ELSE 0 END), 0) AS cards_today
           FROM jalur_card_answers a JOIN jalur_feed_sessions f ON f.id = a.session_id
           WHERE a.profile_id = ? AND f.jalur_id = ?""",
        (today, today, _profile(), jalur_id),
    ).fetchone()
    days = [r["local_day"] for r in connection.execute(
        """SELECT DISTINCT a.local_day FROM jalur_card_answers a JOIN jalur_feed_sessions f ON f.id = a.session_id
           WHERE a.profile_id = ? AND f.jalur_id = ? ORDER BY a.local_day DESC""", (_profile(), jalur_id))]
    streak, cursor = 0, _today()
    if days and days[0] != cursor.isoformat():
        cursor -= timedelta(days=1)  # streak tetap hidup kalau hari ini belum main
    for day in days:
        if day == cursor.isoformat():
            streak += 1
            cursor -= timedelta(days=1)
        elif day < cursor.isoformat():
            break
    return {"xp_total": int(row["total"]), "xp_today": int(row["today"]), "cards_today": int(row["cards_today"]), "streak": streak}


def _summary(connection, jalur_id: str) -> dict[str, Any]:
    info = _jalur(jalur_id)
    progress = _progress(connection, jalur_id)
    cards = _cards(connection, jalur_id)
    today = _today().isoformat()
    total = len(info["modules"])
    lulus = sum(1 for m in info["modules"] if progress.get(m["id"]) == "lulus")
    belajar = [m for m in info["modules"] if progress.get(m["id"]) == "belajar"]
    nxt = belajar[0] if belajar else next((m for m in info["modules"] if progress.get(m["id"]) != "lulus"), None)
    return {
        "id": jalur_id, "judul": info["data"].get("judul"), "versi": info["data"].get("versi"),
        "modul_total": total, "modul_lulus": lulus, "modul_belajar": len(belajar),
        "persen": round(100 * lulus / total) if total else 0,
        "modul_berikutnya": nxt,
        "kartu_total": len(cards),
        "kartu_jatuh_tempo": sum(1 for c in cards if c["seen"] and c["due"] and c["due"] <= today),
        "kartu_baru": sum(1 for c in cards if not c["seen"]),
        "feed": info["feed"],
        **_xp_stats(connection, jalur_id),
    }


def _active_modules(info: dict[str, Any], progress: dict[str, str], card_modules: set[str]) -> list[str]:
    belajar = [m["id"] for m in info["modules"] if progress.get(m["id"]) == "belajar"]
    if belajar:
        return belajar
    frontier = [m["id"] for m in info["modules"] if progress.get(m["id"]) != "lulus" and m["id"] in card_modules]
    return frontier[:FRONTIER_MODULES]


def build_feed(cards: list[dict[str, Any]], progress: dict[str, str], info: dict[str, Any], today: str,
               limit: int, rng: random.Random | None = None) -> list[dict[str, Any]]:
    """Pilih kartu sesi: jatuh tempo -> lemah -> baru di modul aktif -> ulasan acak, lalu variasikan tipe."""
    rng = rng or random.Random()
    card_modules = {c["modul_id"] for c in cards}
    active = _active_modules(info, progress, card_modules)
    lulus = {m for m, s in progress.items() if s == "lulus"}
    picked: list[dict[str, Any]] = []
    used: set[str] = set()

    def take(pool):
        for card in pool:
            if len(picked) >= limit:
                return
            if card["id"] not in used:
                used.add(card["id"])
                picked.append(card)

    take(sorted((c for c in cards if c["seen"] and c["due"] and c["due"] <= today), key=lambda c: c["due"]))
    take(sorted((c for c in cards if c["seen"] and (c["wrong"] or 0) > (c["correct"] or 0)), key=lambda c: -(c["wrong"] or 0)))
    order = {m: i for i, m in enumerate(active)}
    take(sorted((c for c in cards if not c["seen"] and c["modul_id"] in order), key=lambda c: (order[c["modul_id"]], c["order_index"])))
    review = [c for c in cards if c["seen"] and c["modul_id"] in lulus]
    rng.shuffle(review)
    take(review)
    if len(picked) < limit:  # semua modul aktif habis: lanjut kartu baru berikutnya sesuai urutan kurikulum
        take(c for c in cards if not c["seen"])

    # jaga porsi kartu aktif (minimal 50% bukan 'konsep')
    min_active = info["feed"].get("minimal_kartu_aktif", 0.5)
    while picked and sum(c["tipe"] != "konsep" for c in picked) / len(picked) < min_active:
        konsep = [c for c in picked if c["tipe"] == "konsep"]
        picked.remove(konsep[-1])

    # variasikan tipe tanpa melanggar 'konsep dulu' untuk kartu baru satu modul
    result: list[dict[str, Any]] = []
    remaining = list(picked)
    while remaining:
        prev = result[-1]["tipe"] if result else None

        def allowed(card):
            if card["seen"] or card["tipe"] == "konsep":
                return True
            return not any(o["modul_id"] == card["modul_id"] and o["tipe"] == "konsep" and not o["seen"] for o in remaining)

        choice = next((c for c in remaining if allowed(c) and c["tipe"] != prev), None) or next((c for c in remaining if allowed(c)), remaining[0])
        remaining.remove(choice)
        result.append(choice)
    return result


def _schedule(state: dict[str, Any] | None, correct: bool, today: date, intervals: list[int]) -> dict[str, Any]:
    step = int((state or {}).get("step") or 0)
    if correct:
        days = intervals[step] if step < len(intervals) else LONG_INTERVAL
        step += 1
    else:
        days, step = 1, 0
    return {"step": step, "due": (today + timedelta(days=days)).isoformat(), "days": days}


GRADE_SCHEMA = {
    "type": "object",
    "properties": {
        "score": {"type": "integer"},
        "correct": {"type": "boolean"},
        "feedback": {"type": "string"},
        "missing": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["score", "correct", "feedback", "missing"],
}


async def _ai_grade(data: dict[str, Any], answer: str) -> dict[str, Any] | None:
    """Nilai jawaban terbuka dengan DeepSeek. None = AI tidak tersedia/gagal -> pengguna menilai sendiri."""
    if getattr(settings, "study_subscription_only", False) or not getattr(settings, "deepseek_api_key", ""):
        return None
    try:
        from app.ai import tutor_ai  # impor malas: modul AI berat dan tidak perlu untuk tes
    except Exception:  # noqa: BLE001
        return None
    soal = data.get("soal") or data.get("tugas") or ""
    kunci = data.get("poin_kunci") or data.get("kunci_jawaban") or data.get("contoh_solusi") or ""
    kode = f"\nKODE:\n{data['kode']}" if data.get("kode") else ""
    prompt = (
        f"JENIS KARTU: {data['tipe']}\nSOAL: {soal}{kode}\n"
        f"KUNCI / POIN YANG DIHARAPKAN: {json.dumps(kunci, ensure_ascii=False)}\n"
        f"JAWABAN PELAJAR:\n{answer}\n\n"
        "Nilai 0-100 seberapa tepat jawaban menangkap inti kunci, bukan kesamaan kata. "
        "correct = true kalau skor minimal 70. feedback maksimal 2 kalimat, langsung ke bagian yang kurang. "
        "missing = poin penting yang belum disebut (boleh kosong). "
        "Untuk challenge: nilai logika kodenya, jangan tulis ulang solusi lengkap."
    )
    try:
        result = await tutor_ai._chat_json(
            prompt, "jalur_card_grade", GRADE_SCHEMA,
            "Anda penilai kartu latihan yang jujur dan ringkas. Bahasa Indonesia santai.",
            max_output_tokens=600, use_pro=False, force_cloud=True,
        )
    except Exception:  # noqa: BLE001 - AI gagal: jatuh ke penilaian mandiri
        return None
    score = max(0, min(100, int(result.get("score") or 0)))
    return {"score": score, "correct": bool(result.get("correct")) and score >= 70,
            "feedback": str(result.get("feedback") or "").strip(), "missing": result.get("missing") or []}


# ---------- endpoint ----------

@router.get("")
def list_jalur() -> dict[str, Any]:
    with db.connect() as connection:
        return {"jalur": [_summary(connection, jalur_id) for jalur_id in _JALUR]}


@router.get("/{jalur_id}")
def get_jalur(jalur_id: str) -> dict[str, Any]:
    info = _jalur(jalur_id)
    with db.connect() as connection:
        counts: dict[str, int] = {}
        for card in _cards(connection, jalur_id):
            counts[card["modul_id"]] = counts.get(card["modul_id"], 0) + 1
        return {"kurikulum": info["data"], "modules": info["modules"], "progress": _progress(connection, jalur_id),
                "kartu_per_modul": counts, "summary": _summary(connection, jalur_id)}


@router.put("/{jalur_id}/modul/{modul_id}")
def set_modul(jalur_id: str, modul_id: str, body: ModulStatus) -> dict[str, Any]:
    info = _jalur(jalur_id)
    if modul_id not in {m["id"] for m in info["modules"]}:
        raise HTTPException(404, "Modul tidak ditemukan.")
    with db.connect() as connection:
        if body.status == "belum":
            connection.execute("DELETE FROM jalur_modul_progress WHERE profile_id = ? AND jalur_id = ? AND modul_id = ?",
                               (_profile(), jalur_id, modul_id))
        else:
            connection.execute(
                """INSERT INTO jalur_modul_progress(profile_id, jalur_id, modul_id, status, updated_at) VALUES (?, ?, ?, ?, ?)
                   ON CONFLICT(profile_id, jalur_id, modul_id) DO UPDATE SET status = excluded.status, updated_at = excluded.updated_at""",
                (_profile(), jalur_id, modul_id, body.status, utc_now()),
            )
        return {"modul_id": modul_id, "status": body.status, "summary": _summary(connection, jalur_id)}


@router.post("/{jalur_id}/feed")
def start_feed(jalur_id: str) -> dict[str, Any]:
    info = _jalur(jalur_id)
    limit = int(info["feed"].get("sesi_maks_kartu") or 20)
    with db.connect() as connection:
        cards = build_feed(_cards(connection, jalur_id), _progress(connection, jalur_id), info, _today().isoformat(), limit)
        if not cards:
            raise HTTPException(409, "Belum ada kartu untuk modul ini. Kartu modul berikutnya menyusul.")
        cursor = connection.execute(
            "INSERT INTO jalur_feed_sessions(profile_id, jalur_id, card_ids, started_at) VALUES (?, ?, ?, ?)",
            (_profile(), jalur_id, json.dumps([c["id"] for c in cards]), utc_now()),
        )
        modules = {m["id"]: m for m in info["modules"]}
        payload = []
        for card in cards:
            item = _public(card)
            item["status"] = "ulang" if card["seen"] else "baru"
            item["pelajari_lengkap"] = item.get("pelajari_lengkap") or (modules.get(card["modul_id"]) or {}).get("sumber")
            payload.append(item)
        return {"session_id": cursor.lastrowid, "cards": payload, "feed": info["feed"]}


@router.post("/feed/{session_id}/answer")
async def answer_card(session_id: int, body: AnswerIn) -> dict[str, Any]:
    with db.connect() as connection:
        session = connection.execute(
            "SELECT * FROM jalur_feed_sessions WHERE id = ? AND profile_id = ?", (session_id, _profile())
        ).fetchone()
        if not session:
            raise HTTPException(404, "Sesi feed tidak ditemukan.")
        if body.card_id not in json.loads(session["card_ids"]):
            raise HTTPException(400, "Kartu ini bukan bagian dari sesi.")
        done = connection.execute(
            "SELECT * FROM jalur_card_answers WHERE session_id = ? AND card_id = ?", (session_id, body.card_id)
        ).fetchone()
        row = connection.execute("SELECT data FROM jalur_cards WHERE id = ?", (body.card_id,)).fetchone()
    data = json.loads(row["data"])
    if done:  # kiriman ganda: kembalikan hasil lama tanpa XP tambahan
        return {"card_id": body.card_id, "correct": None if done["correct"] is None else bool(done["correct"]),
                "score": done["score"], "xp": 0, "feedback": done["feedback"], "graded_by": done["graded_by"],
                "reveal": _reveal(data), "duplicate": True}

    info = _jalur(session["jalur_id"])
    tipe = data["tipe"]
    correct: bool | None
    score, feedback, graded_by, answer_text, missing = None, "", "lokal", "", []
    if tipe == "konsep":
        correct = None
    elif tipe in CHOICE_TYPES:
        if body.choice is None:
            raise HTTPException(400, "Pilih salah satu jawaban.")
        correct = body.choice == int(data["jawaban"])
        answer_text = str(body.choice)
        feedback = data.get("penjelasan", "")
    else:
        answer_text = (body.text or "").strip()
        if body.peek:
            return {"card_id": body.card_id, "needs_self_grade": True, "reveal": _reveal(data),
                    "feedback": "Bandingkan jawabanmu dengan kunci, lalu nilai sendiri dengan jujur."}
        if body.self_correct is not None:
            correct, graded_by = bool(body.self_correct), "mandiri"
        else:
            if not answer_text:
                raise HTTPException(400, "Tulis jawabanmu dulu.")
            graded = await _ai_grade(data, answer_text)
            if graded is None:
                return {"card_id": body.card_id, "needs_self_grade": True, "reveal": _reveal(data),
                        "feedback": "AI penilai sedang tidak tersedia. Bandingkan jawabanmu dengan kunci, lalu nilai sendiri."}
            correct, score, feedback, missing, graded_by = graded["correct"], graded["score"], graded["feedback"], graded["missing"], "ai"

    xp_table = info["feed"].get("xp") or DEFAULT_FEED["xp"]
    xp = int(xp_table.get(tipe, 0)) if correct is not False else WRONG_XP
    today = _today()
    with db.connect() as connection:
        state = connection.execute(
            "SELECT * FROM jalur_card_state WHERE profile_id = ? AND card_id = ?", (_profile(), body.card_id)
        ).fetchone()
        plan = _schedule(dict(state) if state else None, correct is not False, today,
                         list(info["feed"].get("jadwal_recall_hari") or DEFAULT_FEED["jadwal_recall_hari"]))
        connection.execute(
            """INSERT INTO jalur_card_state(profile_id, card_id, step, due, seen, correct, wrong, last_result, last_at)
               VALUES (?, ?, ?, ?, 1, ?, ?, ?, ?)
               ON CONFLICT(profile_id, card_id) DO UPDATE SET step = excluded.step, due = excluded.due, seen = seen + 1,
                   correct = correct + excluded.correct, wrong = wrong + excluded.wrong,
                   last_result = excluded.last_result, last_at = excluded.last_at""",
            (_profile(), body.card_id, plan["step"], plan["due"], 1 if correct else 0, 1 if correct is False else 0,
             None if correct is None else int(correct), utc_now()),
        )
        connection.execute(
            """INSERT INTO jalur_card_answers(session_id, profile_id, card_id, tipe, correct, score, xp, answer, feedback,
                   graded_by, local_day, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (session_id, _profile(), body.card_id, tipe, None if correct is None else int(correct), score, xp,
             answer_text, feedback, graded_by, today.isoformat(), utc_now()),
        )
        connection.execute("UPDATE jalur_feed_sessions SET xp = xp + ?, answered = answered + 1 WHERE id = ?", (xp, session_id))
    return {"card_id": body.card_id, "correct": correct, "score": score, "xp": xp, "feedback": feedback,
            "missing": missing, "graded_by": graded_by, "reveal": _reveal(data), "next_due": plan["due"],
            "next_days": plan["days"]}


@router.post("/feed/{session_id}/finish")
def finish_feed(session_id: int) -> dict[str, Any]:
    with db.connect() as connection:
        session = connection.execute(
            "SELECT * FROM jalur_feed_sessions WHERE id = ? AND profile_id = ?", (session_id, _profile())
        ).fetchone()
        if not session:
            raise HTTPException(404, "Sesi feed tidak ditemukan.")
        if not session["finished_at"]:
            connection.execute("UPDATE jalur_feed_sessions SET finished_at = ? WHERE id = ?", (utc_now(), session_id))
        stats = connection.execute(
            """SELECT COUNT(*) AS n, SUM(CASE WHEN correct = 1 THEN 1 ELSE 0 END) AS benar,
                      SUM(CASE WHEN correct = 0 THEN 1 ELSE 0 END) AS salah
               FROM jalur_card_answers WHERE session_id = ?""", (session_id,)
        ).fetchone()
        info = _jalur(session["jalur_id"])
        return {"session_id": session_id, "xp": session["xp"], "dijawab": stats["n"], "benar": stats["benar"] or 0,
                "salah": stats["salah"] or 0, "pesan": info["feed"].get("pesan_akhir_sesi"),
                "summary": _summary(connection, session["jalur_id"])}
