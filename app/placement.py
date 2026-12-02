"""Tes diagnostik & penempatan bab (belajar berbasis penguasaan).

Tidak memakai AI saat dipakai: soal pilihan ganda berasal dari bank lokal
(app/placement_bank/*.json) dan dinilai langsung di server. Alurnya:

1. Tes diagnostik per pelajaran mencari "kelas batas" dengan pencarian biner antarkelas.
   Tiap kelas diuji maksimal ROUND_SIZE soal dari bab yang berbeda; lulus = minimal 80% benar.
2. Kelas pertama yang belum lulus diperiksa per bab (TOPIC_ITEMS soal per bab; lulus = semua benar).
3. Bab di kelas yang lulus + bab yang lulus per bab ditandai "mastered" (boleh dilewati) dan
   dijadwalkan uji ulang. Gagal uji ulang -> bab kembali ke "learn".

"Tidak tahu" selalu dihitung salah, supaya tebakan tidak dianggap penguasaan.
"""
from __future__ import annotations

import json
import math
import random
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.config import settings
from app.db import db, utc_now

BANK_DIR = Path(__file__).resolve().parent / "placement_bank"
ROUND_SIZE = 5            # soal per kelas saat mencari kelas batas
PASS_RATIO = 0.8          # 4 dari 5 benar = lulus kelas
TOPIC_ITEMS = 2           # soal per bab saat memeriksa bab / uji ulang
RETEST_TOPICS_PER_RUN = 5
FIRST_RETEST_SPREAD = 14  # uji ulang pertama disebar ke hari ke-1..14 supaya tidak menumpuk (±4 bab per hari)
RETEST_INTERVALS = (7, 14)  # jeda setelah lulus uji ulang ke-1 dan ke-2; sesudahnya terkonfirmasi

router = APIRouter(prefix="/api/placement", tags=["placement"])

SCHEMA = """
CREATE TABLE IF NOT EXISTS placement_items (
    key TEXT PRIMARY KEY,
    topic_id INTEGER NOT NULL REFERENCES topics(id) ON DELETE CASCADE,
    prompt TEXT NOT NULL,
    options TEXT NOT NULL,
    answer_index INTEGER NOT NULL,
    explanation TEXT NOT NULL DEFAULT '',
    difficulty INTEGER NOT NULL DEFAULT 2,
    bank TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_placement_items_topic ON placement_items(topic_id);
CREATE TABLE IF NOT EXISTS placement_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    profile_id INTEGER NOT NULL,
    subject_id INTEGER NOT NULL,
    kind TEXT NOT NULL DEFAULT 'diagnostic',
    status TEXT NOT NULL DEFAULT 'active',
    state TEXT NOT NULL DEFAULT '{}',
    result TEXT NOT NULL DEFAULT '{}',
    started_at TEXT NOT NULL,
    finished_at TEXT
);
CREATE TABLE IF NOT EXISTS placement_answers (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id INTEGER NOT NULL REFERENCES placement_runs(id) ON DELETE CASCADE,
    item_key TEXT NOT NULL,
    topic_id INTEGER NOT NULL,
    grade INTEGER NOT NULL,
    chosen_index INTEGER,
    correct INTEGER NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_placement_answers_run ON placement_answers(run_id);
CREATE TABLE IF NOT EXISTS topic_placement (
    profile_id INTEGER NOT NULL,
    topic_id INTEGER NOT NULL REFERENCES topics(id) ON DELETE CASCADE,
    status TEXT NOT NULL,
    basis TEXT NOT NULL,
    retest_step INTEGER NOT NULL DEFAULT 0,
    retest_due TEXT,
    decided_at TEXT NOT NULL,
    PRIMARY KEY (profile_id, topic_id)
);
"""

# Judul bab yang terpotong saat ekstraksi buku (slug-nya masih utuh).
TITLE_REPAIRS = {
    "sibi-math-k1-penjumlahan-dan-pengurangan-sampai-dengan-20": ("dengan 20", "Penjumlahan dan Pengurangan sampai dengan 20"),
}


class RunCreate(BaseModel):
    subject: str = Field(min_length=1, max_length=80)
    kind: Literal["diagnostic", "retest"] = "diagnostic"
    restart: bool = False


class AnswerIn(BaseModel):
    key: str = Field(min_length=1, max_length=120)
    choice: int | None = Field(default=None, ge=0, le=9)


# ---------- bank soal ----------

def validate_bank(data: dict[str, Any]) -> list[str]:
    """Kembalikan daftar masalah pada berkas bank; kosong berarti sehat."""
    problems: list[str] = []
    seen: set[str] = set()
    for index, item in enumerate(data.get("items") or []):
        label = str(item.get("key") or f"#{index}")
        options = item.get("options")
        if not item.get("key") or label in seen:
            problems.append(f"{label}: key kosong atau ganda")
        seen.add(label)
        if not str(item.get("topic") or "").strip() or not str(item.get("prompt") or "").strip():
            problems.append(f"{label}: topic/prompt kosong")
        if not isinstance(options, list) or len(options) != 4 or len({str(o).strip() for o in options}) != 4:
            problems.append(f"{label}: harus 4 pilihan yang berbeda")
        elif not isinstance(item.get("answer"), int) or not 0 <= item["answer"] < 4:
            problems.append(f"{label}: answer harus indeks 0-3")
    return problems


def load_bank(directory: Path | None = None) -> dict[str, int]:
    """Sinkronkan bank soal dari berkas JSON ke database (idempoten)."""
    directory = directory or BANK_DIR
    stats = {"files": 0, "items": 0, "skipped": 0}
    with db.connect() as connection:
        connection.executescript(SCHEMA)
        for slug, (broken, fixed) in TITLE_REPAIRS.items():
            connection.execute("UPDATE topics SET title = ? WHERE slug = ? AND title = ?", (fixed, slug, broken))
        if not directory.exists():
            return stats
        for path in sorted(directory.glob("*.json")):
            data = json.loads(path.read_text(encoding="utf-8"))
            if validate_bank(data):
                stats["skipped"] += len(data.get("items") or [])
                continue
            bank = path.stem
            stats["files"] += 1
            keep: list[str] = []
            for item in data["items"]:
                topic = connection.execute("SELECT id FROM topics WHERE slug = ?", (item["topic"],)).fetchone()
                if not topic:
                    stats["skipped"] += 1
                    continue
                keep.append(item["key"])
                connection.execute(
                    """INSERT INTO placement_items(key, topic_id, prompt, options, answer_index, explanation, difficulty, bank)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                       ON CONFLICT(key) DO UPDATE SET topic_id = excluded.topic_id, prompt = excluded.prompt,
                           options = excluded.options, answer_index = excluded.answer_index,
                           explanation = excluded.explanation, difficulty = excluded.difficulty, bank = excluded.bank""",
                    (
                        item["key"], int(topic["id"]), item["prompt"].strip(),
                        json.dumps([str(option).strip() for option in item["options"]], ensure_ascii=False),
                        int(item["answer"]), str(item.get("explanation") or "").strip(),
                        int(item.get("difficulty") or 2), bank,
                    ),
                )
                stats["items"] += 1
            kept = set(keep)
            stale = [row["key"] for row in connection.execute("SELECT key FROM placement_items WHERE bank = ?", (bank,)) if row["key"] not in kept]
            connection.executemany("DELETE FROM placement_items WHERE key = ?", [(key,) for key in stale])
    return stats


# ---------- bantuan data ----------

def _today() -> date:
    return date.fromisoformat(db._local_day(settings.default_profile_id))


def _subject(connection, slug: str) -> dict[str, Any]:
    row = connection.execute("SELECT * FROM subjects WHERE slug = ?", (slug,)).fetchone()
    if not row:
        raise HTTPException(404, "Pelajaran tidak ditemukan.")
    return dict(row)


def _topics(connection, subject_id: int) -> list[dict[str, Any]]:
    rows = connection.execute(
        """SELECT id, grade, title, short_title, order_index FROM topics
           WHERE subject_id = ? AND curriculum_role = 'core' ORDER BY grade, order_index, id""",
        (subject_id,),
    ).fetchall()
    return [dict(row) for row in rows]


def _items(connection, subject_id: int, profile_id: int) -> dict[int, list[dict[str, Any]]]:
    """Soal per bab, yang paling jarang keluar lebih dulu."""
    rows = connection.execute(
        """SELECT i.*, t.grade,
                  (SELECT COUNT(*) FROM placement_answers a JOIN placement_runs r ON r.id = a.run_id
                   WHERE a.item_key = i.key AND r.profile_id = ?) AS seen
           FROM placement_items i JOIN topics t ON t.id = i.topic_id
           WHERE t.subject_id = ? AND t.curriculum_role = 'core'
           ORDER BY seen, i.difficulty, i.key""",
        (profile_id, subject_id),
    ).fetchall()
    grouped: dict[int, list[dict[str, Any]]] = {}
    for row in rows:
        grouped.setdefault(int(row["topic_id"]), []).append(dict(row))
    return grouped


def _pass_mark(need: int) -> int:
    return max(1, math.ceil(PASS_RATIO * need))


# ---------- mesin tes ----------

def _plan_round(state: dict[str, Any], grade: int, topics: list[dict], items: dict[int, list[dict]]) -> list[str]:
    """Ambil soal bergiliran antarbab supaya satu kelas diwakili bab yang berbeda."""
    asked = set(state["asked"])
    pools = [[item["key"] for item in items.get(topic["id"], []) if item["key"] not in asked]
             for topic in topics if topic["grade"] == grade]
    picked: list[str] = []
    depth = 0
    while len(picked) < ROUND_SIZE and any(len(pool) > depth for pool in pools):
        for pool in pools:
            if len(pool) > depth and len(picked) < ROUND_SIZE:
                picked.append(pool[depth])
        depth += 1
    return picked


def _enter_refine(state: dict[str, Any], topics: list[dict], items: dict[int, list[dict]], answers: list[dict]) -> None:
    state["phase"] = "refine"
    state["queue"] = []
    frontier = state["lo"] + 1
    if frontier >= len(state["grades"]):
        state["phase"] = "done"
        return
    grade = state["grades"][frontier]
    asked = set(state["asked"])
    failed_topics = {answer["topic_id"] for answer in answers if not answer["correct"]}
    for topic in topics:
        if topic["grade"] != grade or topic["id"] in failed_topics:
            continue
        pool = [item["key"] for item in items.get(topic["id"], [])][:TOPIC_ITEMS]
        state["queue"].extend(key for key in pool if key not in asked)
    if not state["queue"]:
        state["phase"] = "done"


def _next_locate(state: dict[str, Any], topics: list[dict], items: dict[int, list[dict]], answers: list[dict]) -> None:
    while state["hi"] - state["lo"] > 1:
        index = (state["lo"] + state["hi"]) // 2
        keys = _plan_round(state, state["grades"][index], topics, items)
        if not keys:  # kelas tanpa soal tersisa: anggap belum lulus supaya tidak ada bab yang dilewati tanpa bukti
            state["hi"] = index
            continue
        state["g"] = index
        state["round"] = {"need": len(keys), "right": 0, "wrong": 0}
        state["queue"] = keys
        return
    _enter_refine(state, topics, items, answers)


def _advance(state: dict[str, Any]) -> None:
    state["current"] = state["queue"].pop(0) if state.get("queue") else None
    if state["current"]:
        state["asked"].append(state["current"])
    elif state["phase"] != "done":
        state["phase"] = "done"


def _new_diagnostic_state(topics: list[dict], items: dict[int, list[dict]]) -> dict[str, Any]:
    grades = sorted({topic["grade"] for topic in topics if items.get(topic["id"])})
    if not grades:
        raise HTTPException(409, "Bank soal diagnostik untuk pelajaran ini belum tersedia.")
    state: dict[str, Any] = {"phase": "locate", "grades": grades, "lo": -1, "hi": len(grades), "g": 0,
                             "round": {}, "rounds": {}, "queue": [], "asked": [], "current": None}
    _next_locate(state, topics, items, [])
    _advance(state)
    return state


def _new_retest_state(connection, profile_id: int, subject_id: int, items: dict[int, list[dict]], today: date) -> dict[str, Any]:
    rows = connection.execute(
        """SELECT p.topic_id FROM topic_placement p JOIN topics t ON t.id = p.topic_id
           WHERE p.profile_id = ? AND t.subject_id = ? AND p.status = 'mastered'
             AND p.retest_due IS NOT NULL AND p.retest_due <= ?
           ORDER BY p.retest_due, t.grade DESC, t.order_index""",
        (profile_id, subject_id, today.isoformat()),
    ).fetchall()
    due = [int(row["topic_id"]) for row in rows if items.get(int(row["topic_id"]))][:RETEST_TOPICS_PER_RUN]
    if not due:
        raise HTTPException(409, "Belum ada bab yang jatuh tempo uji ulang.")
    queue = [item["key"] for topic_id in due for item in items[topic_id][:TOPIC_ITEMS]]
    state = {"phase": "retest", "topics": due, "queue": queue, "asked": [], "current": None}
    _advance(state)
    return state


def _answers(connection, run_id: int) -> list[dict[str, Any]]:
    return [dict(row) for row in connection.execute("SELECT * FROM placement_answers WHERE run_id = ? ORDER BY id", (run_id,))]


def _topic_verdicts(topic_ids: list[int], items: dict[int, list[dict]], answers: list[dict]) -> dict[int, bool]:
    verdicts: dict[int, bool] = {}
    for topic_id in topic_ids:
        mine = [answer for answer in answers if answer["topic_id"] == topic_id]
        need = min(TOPIC_ITEMS, len(items.get(topic_id, [])))
        verdicts[topic_id] = bool(need) and len(mine) >= need and all(answer["correct"] for answer in mine)
    return verdicts


def _wrong_review(connection, answers: list[dict]) -> list[dict[str, Any]]:
    review = []
    for answer in answers:
        if answer["correct"]:
            continue
        item = connection.execute(
            """SELECT i.*, t.title, t.short_title, t.grade FROM placement_items i JOIN topics t ON t.id = i.topic_id
               WHERE i.key = ?""",
            (answer["item_key"],),
        ).fetchone()
        if not item:
            continue
        options = json.loads(item["options"])
        chosen = answer["chosen_index"]
        review.append({
            "prompt": item["prompt"], "grade": item["grade"], "topic": item["short_title"] or item["title"],
            "yours": options[chosen] if chosen is not None and 0 <= chosen < len(options) else None,
            "correct": options[item["answer_index"]], "explanation": item["explanation"],
        })
    return review


def _finish_diagnostic(connection, profile_id: int, subject: dict, state: dict, topics: list[dict],
                       items: dict[int, list[dict]], answers: list[dict], today: date) -> dict[str, Any]:
    grades = state["grades"]
    passed = set(grades[: state["lo"] + 1])
    frontier = grades[state["lo"] + 1] if state["lo"] + 1 < len(grades) else None
    frontier_ids = [topic["id"] for topic in topics if topic["grade"] == frontier]
    verdicts = _topic_verdicts(frontier_ids, items, answers)
    now = utc_now()
    connection.execute(
        "DELETE FROM topic_placement WHERE profile_id = ? AND topic_id IN (SELECT id FROM topics WHERE subject_id = ?)",
        (profile_id, subject["id"]),
    )
    skipped = learn = 0
    by_grade = [topic for topic in topics if topic["grade"] in passed]
    # Kelas tertinggi diuji ulang lebih dulu: di situlah perkiraan "sudah dikuasai" paling berisiko meleset.
    for position, topic in enumerate(sorted(by_grade, key=lambda item: (-item["grade"], item["order_index"]))):
        due = (today + timedelta(days=1 + position % FIRST_RETEST_SPREAD)).isoformat() if items.get(topic["id"]) else None
        connection.execute(
            "INSERT INTO topic_placement(profile_id, topic_id, status, basis, retest_step, retest_due, decided_at) VALUES (?, ?, 'mastered', 'grade', 0, ?, ?)",
            (profile_id, topic["id"], due, now),
        )
        skipped += 1
    for topic_id, ok in verdicts.items():
        connection.execute(
            "INSERT INTO topic_placement(profile_id, topic_id, status, basis, retest_step, retest_due, decided_at) VALUES (?, ?, ?, 'topic', 0, ?, ?)",
            (profile_id, topic_id, "mastered" if ok else "learn", (today + timedelta(days=3)).isoformat() if ok else None, now),
        )
        skipped += ok
        learn += not ok
    return {
        "kind": "diagnostic",
        "questions": len(answers),
        "right": sum(1 for answer in answers if answer["correct"]),
        "passed_through": max(passed) if passed else None,
        "frontier_grade": frontier,
        "rounds": [{"grade": int(grade), **info} for grade, info in sorted(state["rounds"].items(), key=lambda pair: int(pair[0]))],
        "skipped": int(skipped),
        "learn": int(learn),
        "wrong": _wrong_review(connection, answers),
    }


def _finish_retest(connection, profile_id: int, state: dict, items: dict[int, list[dict]], answers: list[dict], today: date) -> dict[str, Any]:
    verdicts = _topic_verdicts(state["topics"], items, answers)
    now = utc_now()
    kept, dropped = [], []
    for topic_id, ok in verdicts.items():
        row = connection.execute(
            """SELECT p.retest_step, t.title, t.short_title FROM topic_placement p JOIN topics t ON t.id = p.topic_id
               WHERE p.profile_id = ? AND p.topic_id = ?""",
            (profile_id, topic_id),
        ).fetchone()
        if not row:
            continue
        title = row["short_title"] or row["title"]
        if ok:
            step = int(row["retest_step"]) + 1
            due = (today + timedelta(days=RETEST_INTERVALS[step - 1])).isoformat() if step <= len(RETEST_INTERVALS) else None
            connection.execute(
                "UPDATE topic_placement SET basis = 'retest', retest_step = ?, retest_due = ?, decided_at = ? WHERE profile_id = ? AND topic_id = ?",
                (step, due, now, profile_id, topic_id),
            )
            kept.append({"title": title, "next_due": due})
        else:
            connection.execute(
                "UPDATE topic_placement SET status = 'learn', basis = 'retest', retest_due = NULL, decided_at = ? WHERE profile_id = ? AND topic_id = ?",
                (now, profile_id, topic_id),
            )
            dropped.append({"title": title})
    return {"kind": "retest", "questions": len(answers), "right": sum(1 for answer in answers if answer["correct"]),
            "kept": kept, "dropped": dropped, "wrong": _wrong_review(connection, answers)}


def _question(connection, run_id: int, key: str | None) -> dict[str, Any] | None:
    if not key:
        return None
    item = connection.execute(
        "SELECT i.*, t.grade FROM placement_items i JOIN topics t ON t.id = i.topic_id WHERE i.key = ?", (key,)
    ).fetchone()
    if not item:
        return None
    options = json.loads(item["options"])
    order = list(range(len(options)))
    random.Random(f"{run_id}:{key}").shuffle(order)
    return {"key": key, "prompt": item["prompt"], "grade": item["grade"], "options": [options[index] for index in order],
            "_order": order, "_answer": item["answer_index"], "_topic": item["topic_id"]}


def _remaining_max(state: dict[str, Any]) -> int:
    left = len(state.get("queue") or []) + (1 if state.get("current") else 0)
    if state["phase"] == "locate":
        span = max(1, state["hi"] - state["lo"] - 1)
        left += max(0, math.ceil(math.log2(span + 1)) - 1) * ROUND_SIZE + 10
    return left


def _payload(connection, run: dict[str, Any]) -> dict[str, Any]:
    state = json.loads(run["state"] or "{}")
    answered = connection.execute("SELECT COUNT(*) FROM placement_answers WHERE run_id = ?", (run["id"],)).fetchone()[0]
    subject = connection.execute("SELECT slug, name FROM subjects WHERE id = ?", (run["subject_id"],)).fetchone()
    body: dict[str, Any] = {"id": run["id"], "kind": run["kind"], "status": run["status"], "answered": answered,
                            "subject": subject["slug"], "subject_name": subject["name"]}
    if run["status"] == "active":
        question = _question(connection, run["id"], state.get("current"))
        body["question"] = {key: value for key, value in question.items() if not key.startswith("_")} if question else None
        body["progress"] = {"phase": state.get("phase"), "remaining_max": _remaining_max(state)}
    else:
        body["result"] = json.loads(run["result"] or "{}")
    return body


def _run(connection, run_id: int) -> dict[str, Any]:
    row = connection.execute(
        "SELECT * FROM placement_runs WHERE id = ? AND profile_id = ?", (run_id, settings.default_profile_id)
    ).fetchone()
    if not row:
        raise HTTPException(404, "Tes tidak ditemukan.")
    return dict(row)


def _close(connection, run: dict, state: dict, result: dict | None, status: str = "done") -> None:
    connection.execute(
        "UPDATE placement_runs SET status = ?, state = ?, result = ?, finished_at = ? WHERE id = ?",
        (status, json.dumps(state), json.dumps(result or {}, ensure_ascii=False), utc_now(), run["id"]),
    )
    run.update(status=status, state=json.dumps(state), result=json.dumps(result or {}, ensure_ascii=False))


# ---------- endpoint ----------

@router.get("/status")
def placement_status() -> dict[str, Any]:
    profile_id, today = settings.default_profile_id, _today().isoformat()
    with db.connect() as connection:
        connection.executescript(SCHEMA)
        subjects = []
        rows = connection.execute(
            """SELECT s.id, s.slug, s.name, s.color, COUNT(i.key) AS items, COUNT(DISTINCT i.topic_id) AS topics
               FROM subjects s JOIN topics t ON t.subject_id = s.id AND t.curriculum_role = 'core'
               JOIN placement_items i ON i.topic_id = t.id GROUP BY s.id ORDER BY s.id"""
        ).fetchall()
        for row in rows:
            active = connection.execute(
                """SELECT r.id, r.kind, (SELECT COUNT(*) FROM placement_answers a WHERE a.run_id = r.id) AS answered
                   FROM placement_runs r WHERE r.profile_id = ? AND r.subject_id = ? AND r.status = 'active' ORDER BY r.id DESC""",
                (profile_id, row["id"]),
            ).fetchall()
            last = connection.execute(
                """SELECT result, finished_at FROM placement_runs WHERE profile_id = ? AND subject_id = ?
                   AND kind = 'diagnostic' AND status = 'done' ORDER BY id DESC LIMIT 1""",
                (profile_id, row["id"]),
            ).fetchone()
            counts = connection.execute(
                """SELECT COALESCE(SUM(p.status = 'mastered'), 0) AS mastered,
                          COALESCE(SUM(p.status = 'mastered' AND p.retest_due IS NOT NULL AND p.retest_due <= ?), 0) AS due,
                          MIN(CASE WHEN p.status = 'mastered' THEN p.retest_due END) AS next_due
                   FROM topic_placement p JOIN topics t ON t.id = p.topic_id WHERE p.profile_id = ? AND t.subject_id = ?""",
                (today, profile_id, row["id"]),
            ).fetchone()
            summary = None
            if last:
                result = json.loads(last["result"] or "{}")
                summary = {key: result.get(key) for key in ("passed_through", "frontier_grade", "skipped", "learn", "questions", "right")}
                summary["finished_at"] = last["finished_at"]
            subjects.append({
                "slug": row["slug"], "name": row["name"], "color": row["color"], "items": row["items"], "topics": row["topics"],
                "active": [dict(item) for item in active], "last": summary,
                "mastered": counts["mastered"], "due": counts["due"], "next_due": counts["next_due"],
            })
        placements = {
            str(row["topic_id"]): {"status": row["status"], "basis": row["basis"], "retest_due": row["retest_due"],
                                   "due": bool(row["status"] == "mastered" and row["retest_due"] and row["retest_due"] <= today),
                                   "confirmed": bool(row["status"] == "mastered" and row["basis"] == "retest" and not row["retest_due"])}
            for row in connection.execute("SELECT * FROM topic_placement WHERE profile_id = ?", (profile_id,))
        }
    return {"today": today, "subjects": subjects, "placements": placements}


@router.post("/runs")
def create_run(payload: RunCreate) -> dict[str, Any]:
    profile_id, today = settings.default_profile_id, _today()
    with db.connect() as connection:
        connection.executescript(SCHEMA)
        subject = _subject(connection, payload.subject)
        existing = connection.execute(
            "SELECT * FROM placement_runs WHERE profile_id = ? AND subject_id = ? AND kind = ? AND status = 'active' ORDER BY id DESC",
            (profile_id, subject["id"], payload.kind),
        ).fetchall()
        if existing and not payload.restart:
            return _payload(connection, dict(existing[0]))
        connection.execute(
            "UPDATE placement_runs SET status = 'abandoned', finished_at = ? WHERE profile_id = ? AND subject_id = ? AND kind = ? AND status = 'active'",
            (utc_now(), profile_id, subject["id"], payload.kind),
        )
        items = _items(connection, subject["id"], profile_id)
        if payload.kind == "diagnostic":
            state = _new_diagnostic_state(_topics(connection, subject["id"]), items)
        else:
            state = _new_retest_state(connection, profile_id, subject["id"], items, today)
        cursor = connection.execute(
            "INSERT INTO placement_runs(profile_id, subject_id, kind, status, state, started_at) VALUES (?, ?, ?, 'active', ?, ?)",
            (profile_id, subject["id"], payload.kind, json.dumps(state), utc_now()),
        )
        return _payload(connection, _run(connection, int(cursor.lastrowid)))


@router.get("/runs/{run_id}")
def get_run(run_id: int) -> dict[str, Any]:
    with db.connect() as connection:
        return _payload(connection, _run(connection, run_id))


@router.post("/runs/{run_id}/answer")
def answer_run(run_id: int, payload: AnswerIn) -> dict[str, Any]:
    profile_id, today = settings.default_profile_id, _today()
    with db.connect() as connection:
        run = _run(connection, run_id)
        state = json.loads(run["state"] or "{}")
        # Kiriman ganda (klik dua kali / koneksi diulang) tidak dihitung dua kali: balas keadaan terbaru saja.
        if run["status"] != "active" or payload.key != state.get("current"):
            return _payload(connection, run)
        question = _question(connection, run_id, payload.key)
        if not question:
            raise HTTPException(409, "Soal ini sudah tidak ada di bank. Mulai ulang tesnya.")
        if payload.choice is not None and payload.choice >= len(question["options"]):
            raise HTTPException(422, "Pilihan tidak dikenal.")
        chosen = question["_order"][payload.choice] if payload.choice is not None else None
        correct = chosen is not None and chosen == question["_answer"]
        connection.execute(
            "INSERT INTO placement_answers(run_id, item_key, topic_id, grade, chosen_index, correct, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (run_id, payload.key, question["_topic"], question["grade"], chosen, int(correct), utc_now()),
        )
        subject = dict(connection.execute("SELECT * FROM subjects WHERE id = ?", (run["subject_id"],)).fetchone())
        topics = _topics(connection, subject["id"])
        items = _items(connection, subject["id"], profile_id)
        answers = _answers(connection, run_id)
        if not correct:  # satu salah sudah menentukan nasib bab itu; soal keduanya tidak perlu ditanyakan
            if state["phase"] in {"refine", "retest"}:
                same_topic = {item["key"] for item in items.get(question["_topic"], [])}
                state["queue"] = [key for key in state["queue"] if key not in same_topic]

        if state["phase"] == "locate":
            current = state["round"]
            current["right" if correct else "wrong"] += 1
            mark = _pass_mark(current["need"])
            passed = True if current["right"] >= mark else False if current["wrong"] > current["need"] - mark else None
            if passed is None and not state["queue"]:
                passed = current["right"] >= mark
            if passed is not None:
                grade = state["grades"][state["g"]]
                state["rounds"][str(grade)] = {"right": current["right"], "asked": current["right"] + current["wrong"], "passed": passed}
                state["lo" if passed else "hi"] = state["g"]
                state["queue"] = []
                _next_locate(state, topics, items, answers)
        _advance(state)

        if state["phase"] == "done" or not state["current"]:
            state["phase"] = "done"
            if run["kind"] == "diagnostic":
                result = _finish_diagnostic(connection, profile_id, subject, state, topics, items, answers, today)
            else:
                result = _finish_retest(connection, profile_id, state, items, answers, today)
            _close(connection, run, state, result)
        else:
            connection.execute("UPDATE placement_runs SET state = ? WHERE id = ?", (json.dumps(state), run_id))
            run["state"] = json.dumps(state)
        return _payload(connection, run)


@router.post("/runs/{run_id}/stop")
def stop_run(run_id: int) -> dict[str, Any]:
    with db.connect() as connection:
        run = _run(connection, run_id)
        if run["status"] == "active":
            _close(connection, run, json.loads(run["state"] or "{}"), None, status="abandoned")
        return {"id": run_id, "status": run["status"]}


@router.delete("/subjects/{slug}")
def reset_subject(slug: str) -> dict[str, Any]:
    """Batalkan hasil tes satu pelajaran: semua bab kembali normal (tidak ada yang dilewati)."""
    profile_id = settings.default_profile_id
    with db.connect() as connection:
        connection.executescript(SCHEMA)
        subject = _subject(connection, slug)
        removed = connection.execute(
            "DELETE FROM topic_placement WHERE profile_id = ? AND topic_id IN (SELECT id FROM topics WHERE subject_id = ?)",
            (profile_id, subject["id"]),
        ).rowcount
        connection.execute(
            "UPDATE placement_runs SET status = 'abandoned', finished_at = ? WHERE profile_id = ? AND subject_id = ? AND status = 'active'",
            (utc_now(), profile_id, subject["id"]),
        )
        # Hasil tes lama tidak lagi ditampilkan sebagai "hasil terakhir"; riwayat jawabannya tetap ada.
        connection.execute(
            "UPDATE placement_runs SET status = 'cleared' WHERE profile_id = ? AND subject_id = ? AND status = 'done'",
            (profile_id, subject["id"]),
        )
    return {"subject": slug, "removed": removed}
