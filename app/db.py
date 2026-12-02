from __future__ import annotations

import json
import re
import sqlite3
import unicodedata
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterator

from app.config import ROOT, settings
from app.scheduler import ReviewState, blend_mastery, schedule_review


SCHEMA = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS profiles (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    display_name TEXT NOT NULL,
    avatar_filename TEXT,
    avatar_zoom REAL NOT NULL DEFAULT 1.0,
    avatar_position_x REAL NOT NULL DEFAULT 0.0,
    avatar_position_y REAL NOT NULL DEFAULT 0.0,
    timezone TEXT NOT NULL DEFAULT 'Asia/Jakarta',
    daily_goal_minutes INTEGER NOT NULL DEFAULT 35,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS subjects (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    slug TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    icon TEXT NOT NULL,
    color TEXT NOT NULL,
    description TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS topics (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    subject_id INTEGER NOT NULL REFERENCES subjects(id) ON DELETE CASCADE,
    slug TEXT NOT NULL UNIQUE,
    title TEXT NOT NULL,
    level TEXT NOT NULL,
    grade INTEGER NOT NULL DEFAULT 0,
    chapter TEXT NOT NULL,
    order_index INTEGER NOT NULL DEFAULT 0,
    prerequisites TEXT NOT NULL DEFAULT '[]',
    objectives TEXT NOT NULL DEFAULT '[]',
    subchapters TEXT NOT NULL DEFAULT '[]',
    source_url TEXT NOT NULL DEFAULT '',
    source_provider TEXT NOT NULL DEFAULT 'Kemendikdasmen SIBI',
    curriculum_role TEXT NOT NULL DEFAULT 'core',
    short_title TEXT NOT NULL DEFAULT '',
    sources TEXT NOT NULL DEFAULT '[]',
    visualizer TEXT NOT NULL DEFAULT 'none',
    visualizer_url TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS topic_objectives (
    topic_id INTEGER PRIMARY KEY REFERENCES topics(id) ON DELETE CASCADE,
    objectives TEXT NOT NULL,
    short_titles TEXT
);

CREATE TABLE IF NOT EXISTS questions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    topic_id INTEGER NOT NULL REFERENCES topics(id) ON DELETE CASCADE,
    prompt TEXT NOT NULL,
    answer TEXT NOT NULL,
    solution TEXT NOT NULL,
    question_type TEXT NOT NULL,
    difficulty INTEGER NOT NULL DEFAULT 1,
    origin TEXT NOT NULL DEFAULT 'curriculum',
    generation_meta TEXT NOT NULL DEFAULT '{}'
);

CREATE TABLE IF NOT EXISTS study_sessions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    profile_id INTEGER NOT NULL REFERENCES profiles(id),
    topic_id INTEGER NOT NULL REFERENCES topics(id),
    mode TEXT NOT NULL,
    started_at TEXT NOT NULL,
    completed_at TEXT,
    status TEXT NOT NULL DEFAULT 'active'
);

CREATE TABLE IF NOT EXISTS learning_checkpoints (
    profile_id INTEGER NOT NULL REFERENCES profiles(id),
    topic_id INTEGER NOT NULL REFERENCES topics(id) ON DELETE CASCADE,
    subchapter_index INTEGER NOT NULL DEFAULT 0,
    stage TEXT NOT NULL DEFAULT 'learn',
    completed_subchapters TEXT NOT NULL DEFAULT '[]',
    updated_at TEXT NOT NULL,
    PRIMARY KEY (profile_id, topic_id)
);

CREATE TABLE IF NOT EXISTS attempts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    profile_id INTEGER NOT NULL REFERENCES profiles(id),
    session_id INTEGER REFERENCES study_sessions(id),
    topic_id INTEGER NOT NULL REFERENCES topics(id),
    question_id INTEGER NOT NULL REFERENCES questions(id),
    answer TEXT NOT NULL DEFAULT '',
    image_path TEXT,
    status TEXT NOT NULL,
    score REAL NOT NULL,
    error_type TEXT NOT NULL,
    feedback TEXT NOT NULL,
    reasoning_summary TEXT NOT NULL DEFAULT '',
    analysis_json TEXT NOT NULL DEFAULT '{}',
    hint_level INTEGER NOT NULL DEFAULT 0,
    source TEXT NOT NULL DEFAULT 'web',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS topic_mastery (
    profile_id INTEGER NOT NULL REFERENCES profiles(id),
    topic_id INTEGER NOT NULL REFERENCES topics(id),
    mastery REAL NOT NULL DEFAULT 0,
    attempts INTEGER NOT NULL DEFAULT 0,
    correct INTEGER NOT NULL DEFAULT 0,
    stability REAL NOT NULL DEFAULT 1,
    difficulty REAL NOT NULL DEFAULT 5,
    consecutive_correct INTEGER NOT NULL DEFAULT 0,
    last_studied TEXT,
    next_review TEXT,
    PRIMARY KEY (profile_id, topic_id)
);

CREATE TABLE IF NOT EXISTS review_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    profile_id INTEGER NOT NULL REFERENCES profiles(id),
    topic_id INTEGER NOT NULL REFERENCES topics(id),
    attempt_id INTEGER REFERENCES attempts(id),
    score REAL NOT NULL,
    interval_days INTEGER NOT NULL,
    reviewed_at TEXT NOT NULL,
    next_review TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS teachbacks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    profile_id INTEGER NOT NULL REFERENCES profiles(id),
    topic_id INTEGER NOT NULL REFERENCES topics(id),
    explanation TEXT NOT NULL,
    score REAL NOT NULL,
    feedback TEXT NOT NULL,
    missing_concepts TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS notes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    profile_id INTEGER NOT NULL REFERENCES profiles(id),
    topic_id INTEGER REFERENCES topics(id),
    title TEXT NOT NULL,
    content TEXT NOT NULL,
    kind TEXT NOT NULL DEFAULT 'chapter',
    export_path TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS assistant_messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    profile_id INTEGER NOT NULL REFERENCES profiles(id),
    topic_id INTEGER REFERENCES topics(id),
    role TEXT NOT NULL CHECK(role IN ('user', 'assistant')),
    content TEXT NOT NULL,
    action TEXT NOT NULL DEFAULT 'none',
    metadata TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS integration_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    provider TEXT NOT NULL,
    event_type TEXT NOT NULL,
    payload TEXT NOT NULL,
    status TEXT NOT NULL,
    error TEXT,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_attempts_topic_created ON attempts(topic_id, created_at);
CREATE INDEX IF NOT EXISTS idx_mastery_due ON topic_mastery(profile_id, next_review);
CREATE INDEX IF NOT EXISTS idx_questions_topic ON questions(topic_id);
CREATE INDEX IF NOT EXISTS idx_assistant_profile_created ON assistant_messages(profile_id, created_at);
CREATE INDEX IF NOT EXISTS idx_learning_checkpoint_recent ON learning_checkpoints(profile_id, updated_at);

CREATE TABLE IF NOT EXISTS library_sources (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    profile_id INTEGER NOT NULL DEFAULT 1,
    title TEXT NOT NULL,
    filename TEXT NOT NULL,
    mime_type TEXT NOT NULL,
    char_count INTEGER NOT NULL DEFAULT 0,
    chunk_count INTEGER NOT NULL DEFAULT 0,
    topic_id INTEGER REFERENCES topics(id) ON DELETE SET NULL,
    summary TEXT NOT NULL DEFAULT '',
    summary_sources TEXT NOT NULL DEFAULT '[]',
    pdf_page INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    kind TEXT NOT NULL DEFAULT 'document',
    page_start INTEGER NOT NULL DEFAULT 0,
    page_end INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS library_chunks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source_id INTEGER NOT NULL REFERENCES library_sources(id) ON DELETE CASCADE,
    chunk_index INTEGER NOT NULL,
    text TEXT NOT NULL,
    embedding_json TEXT NOT NULL DEFAULT '[]',
    page_start INTEGER NOT NULL DEFAULT 0,
    page_end INTEGER NOT NULL DEFAULT 0
);

CREATE INDEX IF NOT EXISTS idx_library_chunks_source ON library_chunks(source_id);
-- Covering index: daftar buku cukup membaca rentang halaman tanpa menyentuh kolom embedding yang besar.
CREATE INDEX IF NOT EXISTS idx_library_chunks_pages ON library_chunks(source_id, page_start, page_end);

-- Teks asli tiap halaman buku (nomor halaman PDF, mulai 1). method: text | ocr | empty.
CREATE TABLE IF NOT EXISTS book_pages (
    filename TEXT NOT NULL,
    page INTEGER NOT NULL,
    text TEXT NOT NULL DEFAULT '',
    method TEXT NOT NULL DEFAULT 'text',
    PRIMARY KEY (filename, page)
);

CREATE TABLE IF NOT EXISTS topic_videos (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    topic_id INTEGER NOT NULL REFERENCES topics(id) ON DELETE CASCADE,
    subchapter_index INTEGER NOT NULL DEFAULT -1,
    youtube_id TEXT NOT NULL,
    title TEXT NOT NULL,
    channel TEXT NOT NULL DEFAULT '',
    channel_id TEXT NOT NULL DEFAULT '',
    duration INTEGER NOT NULL DEFAULT 0,
    view_count INTEGER NOT NULL DEFAULT 0,
    subscriber_count INTEGER NOT NULL DEFAULT 0,
    url TEXT NOT NULL,
    embed_url TEXT NOT NULL DEFAULT '',
    language TEXT NOT NULL DEFAULT 'Bahasa Indonesia',
    reason TEXT NOT NULL DEFAULT '',
    level_fit TEXT NOT NULL DEFAULT '',
    query TEXT NOT NULL DEFAULT '',
    selection TEXT NOT NULL DEFAULT 'metadata',
    created_at TEXT NOT NULL,
    UNIQUE(topic_id, subchapter_index, youtube_id)
);

-- Menit belajar aktif per hari (diisi heartbeat dari halaman belajar; dipakai kartu "Target Harian").
CREATE TABLE IF NOT EXISTS daily_activity (
    profile_id INTEGER NOT NULL REFERENCES profiles(id),
    day TEXT NOT NULL,
    seconds INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (profile_id, day)
);
"""


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


class Database:
    def __init__(self, path: Path | None = None) -> None:
        self.path = path or settings.database_path
        self.path.parent.mkdir(parents=True, exist_ok=True)

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        connection = sqlite3.connect(self.path, timeout=20)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        try:
            yield connection
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    def initialize(self) -> None:
        with self.connect() as connection:
            connection.executescript(SCHEMA)
            profile_columns = {row["name"] for row in connection.execute("PRAGMA table_info(profiles)").fetchall()}
            if "avatar_filename" not in profile_columns:
                connection.execute("ALTER TABLE profiles ADD COLUMN avatar_filename TEXT")
            if "avatar_zoom" not in profile_columns:
                connection.execute("ALTER TABLE profiles ADD COLUMN avatar_zoom REAL NOT NULL DEFAULT 1.0")
            if "avatar_position_x" not in profile_columns:
                connection.execute("ALTER TABLE profiles ADD COLUMN avatar_position_x REAL NOT NULL DEFAULT 0.0")
            if "avatar_position_y" not in profile_columns:
                connection.execute("ALTER TABLE profiles ADD COLUMN avatar_position_y REAL NOT NULL DEFAULT 0.0")
            question_columns = {row["name"] for row in connection.execute("PRAGMA table_info(questions)").fetchall()}
            if "origin" not in question_columns:
                connection.execute("ALTER TABLE questions ADD COLUMN origin TEXT NOT NULL DEFAULT 'curriculum'")
            if "generation_meta" not in question_columns:
                connection.execute("ALTER TABLE questions ADD COLUMN generation_meta TEXT NOT NULL DEFAULT '{}'")
            topic_columns = {row["name"] for row in connection.execute("PRAGMA table_info(topics)").fetchall()}
            if "grade" not in topic_columns:
                connection.execute("ALTER TABLE topics ADD COLUMN grade INTEGER NOT NULL DEFAULT 0")
            if "source_provider" not in topic_columns:
                connection.execute("ALTER TABLE topics ADD COLUMN source_provider TEXT NOT NULL DEFAULT 'Kemendikdasmen SIBI'")
            if "curriculum_role" not in topic_columns:
                connection.execute("ALTER TABLE topics ADD COLUMN curriculum_role TEXT NOT NULL DEFAULT 'core'")
            if "sources" not in topic_columns:
                connection.execute("ALTER TABLE topics ADD COLUMN sources TEXT NOT NULL DEFAULT '[]'")
            if "subchapters" not in topic_columns:
                connection.execute("ALTER TABLE topics ADD COLUMN subchapters TEXT NOT NULL DEFAULT '[]'")
            if "short_title" not in topic_columns:
                connection.execute("ALTER TABLE topics ADD COLUMN short_title TEXT NOT NULL DEFAULT ''")
            topic_objectives_columns = {
                row["name"]
                for row in connection.execute("PRAGMA table_info(topic_objectives)").fetchall()
            }
            if "short_titles" not in topic_objectives_columns:
                connection.execute("ALTER TABLE topic_objectives ADD COLUMN short_titles TEXT")
            library_source_columns = {
                row["name"]
                for row in connection.execute("PRAGMA table_info(library_sources)").fetchall()
            }
            if "topic_id" not in library_source_columns:
                connection.execute("ALTER TABLE library_sources ADD COLUMN topic_id INTEGER REFERENCES topics(id) ON DELETE SET NULL")
            if "summary" not in library_source_columns:
                connection.execute("ALTER TABLE library_sources ADD COLUMN summary TEXT NOT NULL DEFAULT ''")
            if "summary_sources" not in library_source_columns:
                connection.execute("ALTER TABLE library_sources ADD COLUMN summary_sources TEXT NOT NULL DEFAULT '[]'")
            if "pdf_page" not in library_source_columns:
                connection.execute("ALTER TABLE library_sources ADD COLUMN pdf_page INTEGER NOT NULL DEFAULT 0")
            # kind: 'book' = seluruh isi buku (punya chunk per halaman), 'chapter' = rentang
            # halaman di dalam buku itu, 'document' = unggahan pengguna.
            if "kind" not in library_source_columns:
                connection.execute("ALTER TABLE library_sources ADD COLUMN kind TEXT NOT NULL DEFAULT 'document'")
            if "page_start" not in library_source_columns:
                connection.execute("ALTER TABLE library_sources ADD COLUMN page_start INTEGER NOT NULL DEFAULT 0")
            if "page_end" not in library_source_columns:
                connection.execute("ALTER TABLE library_sources ADD COLUMN page_end INTEGER NOT NULL DEFAULT 0")
            library_chunk_columns = {
                row["name"]
                for row in connection.execute("PRAGMA table_info(library_chunks)").fetchall()
            }
            if "page_start" not in library_chunk_columns:
                connection.execute("ALTER TABLE library_chunks ADD COLUMN page_start INTEGER NOT NULL DEFAULT 0")
            if "page_end" not in library_chunk_columns:
                connection.execute("ALTER TABLE library_chunks ADD COLUMN page_end INTEGER NOT NULL DEFAULT 0")
            topic_video_columns = {
                row["name"]
                for row in connection.execute("PRAGMA table_info(topic_videos)").fetchall()
            }
            if "channel_id" not in topic_video_columns:
                connection.execute("ALTER TABLE topic_videos ADD COLUMN channel_id TEXT NOT NULL DEFAULT ''")
            if "subscriber_count" not in topic_video_columns:
                connection.execute("ALTER TABLE topic_videos ADD COLUMN subscriber_count INTEGER NOT NULL DEFAULT 0")
            count = connection.execute("SELECT COUNT(*) FROM profiles").fetchone()[0]
            if not count:
                now = utc_now()
                connection.execute(
                    "INSERT INTO profiles(display_name, timezone, daily_goal_minutes, created_at, updated_at) VALUES (?, ?, ?, ?, ?)",
                    ("Bro", settings.timezone, 35, now, now),
                )
            # Keep the packaged curriculum synchronized on every start. Upserts preserve
            # topic ids, mastery, attempts, reviews, and user-created content.
            self._seed(connection)
            self._normalize_active_sessions(connection)
            connection.execute("PRAGMA optimize")

    @staticmethod
    def _normalize_active_sessions(connection: sqlite3.Connection) -> None:
        """A profile has one current session; older unfinished sessions become paused."""
        connection.execute(
            """UPDATE study_sessions
               SET status = 'paused'
               WHERE status = 'active'
                 AND id NOT IN (
                     SELECT MAX(id) FROM study_sessions
                     WHERE status = 'active' GROUP BY profile_id
                 )"""
        )

    def _seed(self, connection: sqlite3.Connection) -> None:
        curriculum_paths = [
            ROOT / "data" / "curriculum.json",
            ROOT / "data" / "curriculum_expansion.json",
        ]
        curricula = [
            json.loads(path.read_text(encoding="utf-8"))
            for path in curriculum_paths
            if path.exists()
        ]
        # Kurikulum utama = buku resmi Kemendikdasmen (SIBI), diimpor lewat
        # scripts/import_sibi_curriculum.py.
        subjects = [subject for curriculum in curricula for subject in curriculum.get("subjects", [])]
        topics = [topic for curriculum in curricula for topic in curriculum.get("topics", [])]
        subject_ids: dict[str, int] = {}
        for subject in subjects:
            connection.execute(
                """INSERT INTO subjects(slug, name, icon, color, description) VALUES (?, ?, ?, ?, ?)
                   ON CONFLICT(slug) DO UPDATE SET name=excluded.name, icon=excluded.icon,
                       color=excluded.color, description=excluded.description""",
                (subject["slug"], subject["name"], subject["icon"], subject["color"], subject["description"]),
            )
            subject_ids[subject["slug"]] = int(
                connection.execute("SELECT id FROM subjects WHERE slug = ?", (subject["slug"],)).fetchone()["id"]
            )

        for topic in topics:
            connection.execute(
                """INSERT INTO topics(
                    subject_id, slug, title, level, grade, chapter, order_index,
                    prerequisites, objectives, subchapters, source_url, source_provider,
                    curriculum_role, sources, visualizer, visualizer_url
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(slug) DO UPDATE SET subject_id=excluded.subject_id, title=excluded.title,
                    level=excluded.level, grade=excluded.grade, chapter=excluded.chapter,
                    order_index=excluded.order_index,
                    prerequisites=excluded.prerequisites, objectives=excluded.objectives,
                    subchapters=excluded.subchapters,
                    source_url=excluded.source_url, source_provider=excluded.source_provider,
                    curriculum_role=excluded.curriculum_role, sources=excluded.sources,
                    visualizer=excluded.visualizer,
                    visualizer_url=excluded.visualizer_url""",
                (
                    subject_ids[topic["subject"]], topic["slug"], topic["title"], topic["level"],
                    int(topic.get("grade") or 0), topic["chapter"], topic["order"],
                    json.dumps(topic["prerequisites"]),
                    json.dumps(topic["objectives"], ensure_ascii=False),
                    json.dumps(topic.get("subchapters") or [], ensure_ascii=False), topic["source_url"],
                    topic.get("source_provider", "Kemendikdasmen SIBI"),
                    topic.get("curriculum_role", "core"),
                    json.dumps(topic.get("sources") or [{
                        "provider": topic.get("source_provider", "Kemendikdasmen SIBI"),
                        "label": "Buku resmi Kemendikdasmen (SIBI)",
                        "url": topic["source_url"],
                        "role": "utama",
                    }], ensure_ascii=False),
                    topic["visualizer"], topic["visualizer_url"],
                ),
            )
            topic_id = int(connection.execute("SELECT id FROM topics WHERE slug = ?", (topic["slug"],)).fetchone()["id"])
            existing_prompts = {
                row["prompt"]
                for row in connection.execute(
                    "SELECT prompt FROM questions WHERE topic_id = ? AND origin = 'curriculum'",
                    (topic_id,),
                ).fetchall()
            }
            for question in topic.get("questions", []):
                if question["prompt"] in existing_prompts:
                    continue
                connection.execute(
                    """INSERT INTO questions(topic_id, prompt, answer, solution, question_type, difficulty, origin)
                       VALUES (?, ?, ?, ?, ?, ?, 'curriculum')""",
                    (
                        topic_id, question["prompt"], question["answer"], question["solution"],
                        question["type"], question["difficulty"],
                    ),
                )

    @staticmethod
    def _dict(row: sqlite3.Row | None) -> dict[str, Any] | None:
        return dict(row) if row else None

    @staticmethod
    def _hydrate_topic(item: dict[str, Any]) -> dict[str, Any]:
        item["prerequisites"] = json.loads(item.get("prerequisites") or "[]")
        item["objectives"] = json.loads(item.get("objectives") or "[]")
        item["subchapters"] = json.loads(item.get("subchapters") or "[]")
        sources = item.get("sources")
        if isinstance(sources, str):
            try:
                item["sources"] = json.loads(sources or "[]")
            except json.JSONDecodeError:
                item["sources"] = []
        return item

    @staticmethod
    def _hydrate_topic_with_effective(item: dict[str, Any]) -> dict[str, Any]:
        hydrated = Database._hydrate_topic(item)
        effective = item.get("objectives_effective")
        if effective:
            try:
                hydrated["objectives"] = json.loads(effective)
            except json.JSONDecodeError:
                pass
        short = item.get("short_titles_effective")
        if short:
            try:
                hydrated["short_titles"] = [str(s) for s in json.loads(short)]
            except json.JSONDecodeError:
                hydrated["short_titles"] = []
        else:
            hydrated["short_titles"] = []
        hydrated.pop("objectives_effective", None)
        hydrated.pop("short_titles_effective", None)
        hydrated["learning"] = Database._learning_progress(hydrated, item)
        for key in ("lc_completed", "lc_stage", "lc_index", "lc_updated"):
            hydrated.pop(key, None)
        return hydrated

    @staticmethod
    def _learning_progress(topic: dict[str, Any], row: dict[str, Any]) -> dict[str, Any]:
        """Ringkas checkpoint ruang belajar: berapa subbab selesai dari total subbab resmi."""
        total = len(topic.get("subchapters") or [])
        try:
            done_raw = json.loads(row.get("lc_completed") or "[]")
        except (TypeError, json.JSONDecodeError):
            done_raw = []
        done = sorted({int(i) for i in done_raw if isinstance(i, int) and 0 <= i < max(total, 1)}) if total else []
        has_checkpoint = row.get("lc_updated") is not None
        return {
            "completed": len(done),
            "total": total,
            "completed_indexes": done,
            "subchapter_index": int(row.get("lc_index") or 0),
            "stage": row.get("lc_stage") or "learn",
            "updated_at": row.get("lc_updated"),
            "opened": has_checkpoint,
        }

    @staticmethod
    def _hydrate_question(item: dict[str, Any]) -> dict[str, Any]:
        metadata = item.get("generation_meta")
        if isinstance(metadata, str):
            try:
                item["generation_meta"] = json.loads(metadata or "{}")
            except json.JSONDecodeError:
                item["generation_meta"] = {}
        return item

    def profile(self, profile_id: int) -> dict[str, Any]:
        with self.connect() as connection:
            row = connection.execute("SELECT * FROM profiles WHERE id = ?", (profile_id,)).fetchone()
            if not row:
                raise KeyError("Profile not found")
            return dict(row)

    def update_profile(self, profile_id: int, changes: dict[str, Any]) -> dict[str, Any]:
        allowed = {key: value for key, value in changes.items() if key in {"display_name", "timezone", "daily_goal_minutes", "avatar_zoom", "avatar_position_x", "avatar_position_y"} and value is not None}
        if not allowed:
            return self.profile(profile_id)
        allowed["updated_at"] = utc_now()
        columns = ", ".join(f"{key} = ?" for key in allowed)
        with self.connect() as connection:
            connection.execute(f"UPDATE profiles SET {columns} WHERE id = ?", (*allowed.values(), profile_id))
        return self.profile(profile_id)

    def set_profile_avatar(self, profile_id: int, filename: str | None) -> dict[str, Any]:
        with self.connect() as connection:
            connection.execute(
                "UPDATE profiles SET avatar_filename = ?, updated_at = ? WHERE id = ?",
                (filename, utc_now(), profile_id),
            )
        return self.profile(profile_id)

    def list_subjects(self, profile_id: int) -> list[dict[str, Any]]:
        with self.connect() as connection:
            rows = connection.execute(
                """SELECT s.*,
                          COUNT(CASE WHEN t.curriculum_role = 'core' THEN t.id END) AS topic_count,
                          COALESCE(AVG(CASE WHEN t.curriculum_role = 'core' THEN tm.mastery END), 0) AS mastery
                   FROM subjects s
                   LEFT JOIN topics t ON t.subject_id = s.id
                   LEFT JOIN topic_mastery tm ON tm.topic_id = t.id AND tm.profile_id = ? AND t.curriculum_role = 'core'
                   GROUP BY s.id ORDER BY s.id""",
                (profile_id,),
            ).fetchall()
            return [dict(row) for row in rows]

    def list_topics(self, profile_id: int, subject_slug: str | None = None) -> list[dict[str, Any]]:
        where = "WHERE s.slug = ?" if subject_slug else ""
        params: list[Any] = [profile_id, profile_id]
        if subject_slug:
            params.append(subject_slug)
        with self.connect() as connection:
            rows = connection.execute(
                f"""SELECT t.*, s.slug AS subject_slug, s.name AS subject_name, s.color,
                           COALESCE(tm.mastery, 0) AS mastery,
                           COALESCE(tm.attempts, 0) AS attempt_count,
                           tm.next_review,
                           COALESCE(to_.objectives, t.objectives) AS objectives_effective,
                           to_.short_titles AS short_titles_effective,
                           lc.completed_subchapters AS lc_completed, lc.stage AS lc_stage,
                           lc.subchapter_index AS lc_index, lc.updated_at AS lc_updated
                    FROM topics t
                    JOIN subjects s ON s.id = t.subject_id
                    LEFT JOIN topic_mastery tm ON tm.topic_id = t.id AND tm.profile_id = ?
                    LEFT JOIN topic_objectives to_ ON to_.topic_id = t.id
                    LEFT JOIN learning_checkpoints lc ON lc.topic_id = t.id AND lc.profile_id = ?
                    {where}
                    ORDER BY s.id, t.order_index""",
                params,
            ).fetchall()
            return [
                self._hydrate_topic_with_effective(dict(row))
                for row in rows
            ]

    def get_topic(self, topic_id: int, profile_id: int | None = None) -> dict[str, Any]:
        profile_id = profile_id or settings.default_profile_id
        with self.connect() as connection:
            row = connection.execute(
                """SELECT t.*, s.slug AS subject_slug, s.name AS subject_name, s.color,
                          COALESCE(tm.mastery, 0) AS mastery, COALESCE(tm.attempts, 0) AS attempt_count,
                          tm.next_review,
                          COALESCE(to_.objectives, t.objectives) AS objectives_effective,
                          to_.short_titles AS short_titles_effective,
                          lc.completed_subchapters AS lc_completed, lc.stage AS lc_stage,
                          lc.subchapter_index AS lc_index, lc.updated_at AS lc_updated
                   FROM topics t JOIN subjects s ON s.id = t.subject_id
                   LEFT JOIN topic_mastery tm ON tm.topic_id = t.id AND tm.profile_id = ?
                   LEFT JOIN topic_objectives to_ ON to_.topic_id = t.id
                   LEFT JOIN learning_checkpoints lc ON lc.topic_id = t.id AND lc.profile_id = ?
                   WHERE t.id = ?""",
                (profile_id, profile_id, topic_id),
            ).fetchone()
            if not row:
                raise KeyError("Topic not found")
            return self._hydrate_topic_with_effective(dict(row))

    def _local_day(self, profile_id: int) -> str:
        """Tanggal hari ini menurut zona waktu profil (fallback UTC)."""
        try:
            from zoneinfo import ZoneInfo
            tz = ZoneInfo(str(self.profile(profile_id).get("timezone") or "UTC"))
        except Exception:
            tz = timezone.utc
        return datetime.now(tz).date().isoformat()

    def add_study_seconds(self, profile_id: int, seconds: int) -> int:
        """Tambah detik belajar aktif untuk hari ini; kembalikan total detik hari ini."""
        seconds = max(0, min(int(seconds), 120))
        day = self._local_day(profile_id)
        with self.connect() as connection:
            connection.execute(
                """INSERT INTO daily_activity(profile_id, day, seconds, updated_at) VALUES (?, ?, ?, ?)
                   ON CONFLICT(profile_id, day) DO UPDATE SET seconds = seconds + excluded.seconds,
                                                              updated_at = excluded.updated_at""",
                (profile_id, day, seconds, utc_now()),
            )
            row = connection.execute(
                "SELECT seconds FROM daily_activity WHERE profile_id = ? AND day = ?", (profile_id, day)
            ).fetchone()
        return int(row["seconds"]) if row else 0

    def study_seconds_today(self, profile_id: int) -> int:
        day = self._local_day(profile_id)
        with self.connect() as connection:
            row = connection.execute(
                "SELECT seconds FROM daily_activity WHERE profile_id = ? AND day = ?", (profile_id, day)
            ).fetchone()
        return int(row["seconds"]) if row else 0

    def set_topic_objectives(self, topic_id: int, objectives: list[str]) -> None:
        with self.connect() as connection:
            connection.execute(
                """INSERT INTO topic_objectives(topic_id, objectives) VALUES (?, ?)
                   ON CONFLICT(topic_id) DO UPDATE SET objectives = excluded.objectives""",
                (topic_id, json.dumps([str(o) for o in objectives], ensure_ascii=False)),
            )

    def get_topic_by_slug(self, slug: str, profile_id: int | None = None) -> dict[str, Any]:
        profile_id = profile_id or settings.default_profile_id
        with self.connect() as connection:
            row = connection.execute("SELECT id FROM topics WHERE slug = ?", (slug,)).fetchone()
        if not row:
            raise KeyError("Topic not found")
        return self.get_topic(int(row["id"]), profile_id)

    def get_question(self, question_id: int, include_answer: bool = False) -> dict[str, Any]:
        with self.connect() as connection:
            row = connection.execute(
                """SELECT q.*, t.title AS topic_title, t.slug AS topic_slug, t.subject_id
                   FROM questions q JOIN topics t ON t.id = q.topic_id WHERE q.id = ?""",
                (question_id,),
            ).fetchone()
            if not row:
                raise KeyError("Question not found")
            result = dict(row)
            if not include_answer:
                result.pop("answer", None)
                result.pop("solution", None)
            return self._hydrate_question(result)

    def topic_questions(self, topic_id: int, include_answers: bool = False) -> list[dict[str, Any]]:
        """Return the trusted question set used as worked-example source material."""
        with self.connect() as connection:
            rows = connection.execute(
                """SELECT id, topic_id, prompt, answer, solution, question_type, difficulty, origin, generation_meta
                   FROM questions WHERE topic_id = ? ORDER BY difficulty, id""",
                (topic_id,),
            ).fetchall()
            questions = [self._hydrate_question(dict(row)) for row in rows]
            if not include_answers:
                for question in questions:
                    question.pop("answer", None)
                    question.pop("solution", None)
            return questions

    def next_question(self, profile_id: int, topic_id: int) -> dict[str, Any]:
        with self.connect() as connection:
            row = connection.execute(
                """SELECT q.*, COUNT(a.id) AS seen_count,
                          COALESCE(AVG(a.score), 0) AS average_score
                   FROM questions q
                   LEFT JOIN attempts a ON a.question_id = q.id AND a.profile_id = ?
                   WHERE q.topic_id = ?
                   GROUP BY q.id
                   ORDER BY seen_count ASC, average_score ASC, q.difficulty ASC, RANDOM()
                   LIMIT 1""",
                (profile_id, topic_id),
            ).fetchone()
            if not row:
                raise KeyError("No question for topic")
            result = dict(row)
            result.pop("answer", None)
            result.pop("solution", None)
            return self._hydrate_question(result)

    def save_generated_question(self, topic_id: int, question: dict[str, Any], metadata: dict[str, Any]) -> dict[str, Any]:
        with self.connect() as connection:
            cursor = connection.execute(
                """INSERT INTO questions(
                       topic_id, prompt, answer, solution, question_type, difficulty, origin, generation_meta
                   ) VALUES (?, ?, ?, ?, ?, ?, 'ai', ?)""",
                (
                    topic_id,
                    question["prompt"],
                    question["answer"],
                    question["solution"],
                    question["question_type"],
                    int(question["difficulty"]),
                    json.dumps(metadata, ensure_ascii=False),
                ),
            )
            row = connection.execute("SELECT * FROM questions WHERE id = ?", (cursor.lastrowid,)).fetchone()
            result = dict(row)
            result.pop("answer", None)
            result.pop("solution", None)
            result["generation_meta"] = json.loads(result.get("generation_meta") or "{}")
            return result

    def save_assistant_message(
        self,
        profile_id: int,
        role: str,
        content: str,
        topic_id: int | None = None,
        action: str = "none",
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        with self.connect() as connection:
            cursor = connection.execute(
                """INSERT INTO assistant_messages(profile_id, topic_id, role, content, action, metadata, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (profile_id, topic_id, role, content, action, json.dumps(metadata or {}, ensure_ascii=False), utc_now()),
            )
            row = connection.execute("SELECT * FROM assistant_messages WHERE id = ?", (cursor.lastrowid,)).fetchone()
            result = dict(row)
            result["metadata"] = json.loads(result["metadata"])
            return result

    def assistant_history(self, profile_id: int, limit: int = 30) -> list[dict[str, Any]]:
        with self.connect() as connection:
            rows = connection.execute(
                """SELECT am.*, t.title AS topic_title
                   FROM assistant_messages am LEFT JOIN topics t ON t.id = am.topic_id
                   WHERE am.profile_id = ? ORDER BY am.created_at DESC LIMIT ?""",
                (profile_id, limit),
            ).fetchall()
            result = [dict(row) for row in reversed(rows)]
            for item in result:
                item["metadata"] = json.loads(item.get("metadata") or "{}")
            return result

    def get_assistant_message(self, message_id: int, profile_id: int) -> dict[str, Any]:
        with self.connect() as connection:
            row = connection.execute(
                """SELECT am.*, t.title AS topic_title
                   FROM assistant_messages am LEFT JOIN topics t ON t.id = am.topic_id
                   WHERE am.id = ? AND am.profile_id = ?""",
                (message_id, profile_id),
            ).fetchone()
            if not row:
                raise KeyError("Assistant message not found")
            result = dict(row)
            result["metadata"] = json.loads(result.get("metadata") or "{}")
            return result

    def create_session(self, profile_id: int, topic_id: int, mode: str) -> dict[str, Any]:
        with self.connect() as connection:
            connection.execute(
                "UPDATE study_sessions SET status = 'paused' WHERE profile_id = ? AND status = 'active'",
                (profile_id,),
            )
            cursor = connection.execute(
                "INSERT INTO study_sessions(profile_id, topic_id, mode, started_at) VALUES (?, ?, ?, ?)",
                (profile_id, topic_id, mode, utc_now()),
            )
            session_id = int(cursor.lastrowid)
            row = connection.execute("SELECT * FROM study_sessions WHERE id = ?", (session_id,)).fetchone()
            return dict(row)

    def get_session(self, session_id: int, profile_id: int) -> dict[str, Any]:
        with self.connect() as connection:
            row = connection.execute(
                """SELECT ss.*, t.title AS topic_title, t.level, t.slug AS topic_slug,
                          s.name AS subject_name, s.slug AS subject_slug
                   FROM study_sessions ss
                   JOIN topics t ON t.id = ss.topic_id
                   JOIN subjects s ON s.id = t.subject_id
                   WHERE ss.id = ? AND ss.profile_id = ?""",
                (session_id, profile_id),
            ).fetchone()
            if not row:
                raise KeyError("Session not found")
            return dict(row)

    def learning_checkpoint(self, profile_id: int, topic_id: int) -> dict[str, Any]:
        with self.connect() as connection:
            row = connection.execute(
                """SELECT lc.*, t.title AS topic_title, t.level, t.slug AS topic_slug,
                          s.name AS subject_name, s.slug AS subject_slug
                   FROM learning_checkpoints lc
                   JOIN topics t ON t.id = lc.topic_id
                   JOIN subjects s ON s.id = t.subject_id
                   WHERE lc.profile_id = ? AND lc.topic_id = ?""",
                (profile_id, topic_id),
            ).fetchone()
            if not row:
                return {
                    "profile_id": profile_id,
                    "topic_id": topic_id,
                    "subchapter_index": 0,
                    "stage": "learn",
                    "completed_subchapters": [],
                    "updated_at": None,
                }
            result = dict(row)
            result["completed_subchapters"] = json.loads(result.get("completed_subchapters") or "[]")
            return result

    def save_learning_checkpoint(
        self,
        profile_id: int,
        topic_id: int,
        subchapter_index: int,
        stage: str,
        completed_subchapters: list[int],
    ) -> dict[str, Any]:
        completed = sorted({int(index) for index in completed_subchapters if int(index) >= 0})
        with self.connect() as connection:
            connection.execute(
                """INSERT INTO learning_checkpoints(
                       profile_id, topic_id, subchapter_index, stage,
                       completed_subchapters, updated_at
                   ) VALUES (?, ?, ?, ?, ?, ?)
                   ON CONFLICT(profile_id, topic_id) DO UPDATE SET
                       subchapter_index=excluded.subchapter_index,
                       stage=excluded.stage,
                       completed_subchapters=excluded.completed_subchapters,
                       updated_at=excluded.updated_at""",
                (
                    profile_id,
                    topic_id,
                    max(0, int(subchapter_index)),
                    stage,
                    json.dumps(completed),
                    utc_now(),
                ),
            )
        return self.learning_checkpoint(profile_id, topic_id)

    def complete_session(self, session_id: int) -> dict[str, Any]:
        with self.connect() as connection:
            connection.execute(
                "UPDATE study_sessions SET status = 'completed', completed_at = ? WHERE id = ?",
                (utc_now(), session_id),
            )
            row = connection.execute("SELECT * FROM study_sessions WHERE id = ?", (session_id,)).fetchone()
            if not row:
                raise KeyError("Session not found")
            return dict(row)

    def record_attempt(
        self,
        profile_id: int,
        question_id: int,
        answer: str,
        status: str,
        score: float,
        error_type: str,
        feedback: str,
        reasoning_summary: str = "",
        analysis_json: str = "{}",
        session_id: int | None = None,
        image_path: str | None = None,
        source: str = "web",
    ) -> dict[str, Any]:
        question = self.get_question(question_id, include_answer=True)
        topic_id = int(question["topic_id"])
        now = utc_now()
        with self.connect() as connection:
            cursor = connection.execute(
                """INSERT INTO attempts(
                    profile_id, session_id, topic_id, question_id, answer, image_path,
                    status, score, error_type, feedback, reasoning_summary, analysis_json, source, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    profile_id, session_id, topic_id, question_id, answer, image_path,
                    status, score, error_type, feedback, reasoning_summary, analysis_json, source, now,
                ),
            )
            attempt_id = int(cursor.lastrowid)
            existing = connection.execute(
                "SELECT * FROM topic_mastery WHERE profile_id = ? AND topic_id = ?",
                (profile_id, topic_id),
            ).fetchone()
            attempts = int(existing["attempts"]) if existing else 0
            mastery = float(existing["mastery"]) if existing else 0.0
            state = ReviewState(
                stability=float(existing["stability"]) if existing else 1.0,
                difficulty=float(existing["difficulty"]) if existing else 5.0,
                consecutive_correct=int(existing["consecutive_correct"]) if existing else 0,
            )
            review = schedule_review(score, state)
            new_mastery = blend_mastery(mastery, score, attempts)
            connection.execute(
                """INSERT INTO topic_mastery(
                    profile_id, topic_id, mastery, attempts, correct, stability, difficulty,
                    consecutive_correct, last_studied, next_review
                ) VALUES (?, ?, ?, 1, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(profile_id, topic_id) DO UPDATE SET
                    mastery = excluded.mastery,
                    attempts = topic_mastery.attempts + 1,
                    correct = topic_mastery.correct + excluded.correct,
                    stability = excluded.stability,
                    difficulty = excluded.difficulty,
                    consecutive_correct = excluded.consecutive_correct,
                    last_studied = excluded.last_studied,
                    next_review = excluded.next_review""",
                (
                    profile_id, topic_id, new_mastery, 1 if score >= 0.8 else 0,
                    review.stability, review.difficulty, review.consecutive_correct,
                    now, review.next_review,
                ),
            )
            connection.execute(
                """INSERT INTO review_events(profile_id, topic_id, attempt_id, score, interval_days, reviewed_at, next_review)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (profile_id, topic_id, attempt_id, score, review.interval_days, now, review.next_review),
            )
            row = connection.execute("SELECT * FROM attempts WHERE id = ?", (attempt_id,)).fetchone()
            result = dict(row)
            result["next_review"] = review.next_review
            result["interval_days"] = review.interval_days
            result["mastery"] = new_mastery
            return result

    def get_attempt(self, attempt_id: int) -> dict[str, Any]:
        with self.connect() as connection:
            row = connection.execute(
                """SELECT a.*, q.prompt, q.answer AS expected_answer, q.solution, q.question_type,
                          t.title AS topic_title
                   FROM attempts a JOIN questions q ON q.id = a.question_id
                   JOIN topics t ON t.id = a.topic_id WHERE a.id = ?""",
                (attempt_id,),
            ).fetchone()
            if not row:
                raise KeyError("Attempt not found")
            return dict(row)

    def increment_hint(self, attempt_id: int) -> dict[str, Any]:
        with self.connect() as connection:
            connection.execute(
                "UPDATE attempts SET hint_level = MIN(hint_level + 1, 4) WHERE id = ?",
                (attempt_id,),
            )
        return self.get_attempt(attempt_id)

    def due_reviews(self, profile_id: int, limit: int = 20) -> list[dict[str, Any]]:
        now = utc_now()
        with self.connect() as connection:
            rows = connection.execute(
                """SELECT tm.*, t.title, t.level, t.chapter, t.subject_id,
                          s.slug AS subject_slug, s.name AS subject_name, s.color
                   FROM topic_mastery tm JOIN topics t ON t.id = tm.topic_id
                   JOIN subjects s ON s.id = t.subject_id
                   WHERE tm.profile_id = ? AND tm.next_review <= ? AND t.curriculum_role = 'core'
                   ORDER BY tm.next_review ASC LIMIT ?""",
                (profile_id, now, limit),
            ).fetchall()
            return [dict(row) for row in rows]

    def save_teachback(
        self, profile_id: int, topic_id: int, explanation: str, score: float,
        feedback: str, missing_concepts: list[str],
    ) -> dict[str, Any]:
        with self.connect() as connection:
            cursor = connection.execute(
                """INSERT INTO teachbacks(profile_id, topic_id, explanation, score, feedback, missing_concepts, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (profile_id, topic_id, explanation, score, feedback, json.dumps(missing_concepts, ensure_ascii=False), utc_now()),
            )
            row = connection.execute("SELECT * FROM teachbacks WHERE id = ?", (cursor.lastrowid,)).fetchone()
            result = dict(row)
            result["missing_concepts"] = json.loads(result["missing_concepts"])
            return result

    def save_note(self, profile_id: int, topic_id: int | None, title: str, content: str, kind: str, export_path: str | None = None) -> dict[str, Any]:
        now = utc_now()
        with self.connect() as connection:
            cursor = connection.execute(
                """INSERT INTO notes(profile_id, topic_id, title, content, kind, export_path, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (profile_id, topic_id, title, content, kind, export_path, now, now),
            )
            row = connection.execute("SELECT * FROM notes WHERE id = ?", (cursor.lastrowid,)).fetchone()
            return dict(row)

    def list_notes(self, profile_id: int, limit: int = 50) -> list[dict[str, Any]]:
        with self.connect() as connection:
            rows = connection.execute(
                """SELECT n.id, n.topic_id, n.title, n.kind, n.export_path, n.created_at, n.updated_at,
                          t.slug AS topic_slug, s.name AS subject_name
                   FROM notes n
                   LEFT JOIN topics t ON t.id = n.topic_id
                   LEFT JOIN subjects s ON s.id = t.subject_id
                   WHERE n.profile_id = ? ORDER BY n.updated_at DESC LIMIT ?""",
                (profile_id, limit),
            ).fetchall()
            return [dict(row) for row in rows]

    def get_note(self, note_id: int, profile_id: int) -> dict[str, Any]:
        with self.connect() as connection:
            row = connection.execute(
                "SELECT * FROM notes WHERE id = ? AND profile_id = ?",
                (note_id, profile_id),
            ).fetchone()
            if not row:
                raise KeyError("Note not found")
            return dict(row)

    def topic_attempts(self, profile_id: int, topic_id: int, limit: int = 20) -> list[dict[str, Any]]:
        with self.connect() as connection:
            rows = connection.execute(
                """SELECT a.*, q.prompt, q.answer AS expected_answer, q.solution
                   FROM attempts a JOIN questions q ON q.id = a.question_id
                   WHERE a.profile_id = ? AND a.topic_id = ?
                   ORDER BY a.created_at DESC LIMIT ?""",
                (profile_id, topic_id, limit),
            ).fetchall()
            return [dict(row) for row in rows]

    def dashboard(self, profile_id: int) -> dict[str, Any]:
        with self.connect() as connection:
            totals = connection.execute(
                """SELECT COUNT(*) AS attempts,
                          COALESCE(AVG(a.score), 0) AS average_score,
                          COALESCE(SUM(CASE WHEN a.score >= 0.8 THEN 1 ELSE 0 END), 0) AS correct
                   FROM attempts a
                   JOIN topics t ON t.id = a.topic_id
                   WHERE a.profile_id = ? AND t.curriculum_role = 'core'""",
                (profile_id,),
            ).fetchone()
            mastery = connection.execute(
                """SELECT COALESCE(AVG(tm.mastery), 0) AS average_mastery, COUNT(*) AS started_topics
                   FROM topic_mastery tm
                   JOIN topics t ON t.id = tm.topic_id
                   WHERE tm.profile_id = ? AND t.curriculum_role = 'core'""",
                (profile_id,),
            ).fetchone()
            errors = connection.execute(
                """SELECT error_type, COUNT(*) AS count FROM attempts a
                   JOIN topics t ON t.id = a.topic_id
                   WHERE a.profile_id = ? AND a.score < 0.8 AND t.curriculum_role = 'core'
                   GROUP BY error_type ORDER BY count DESC LIMIT 5""",
                (profile_id,),
            ).fetchall()
            recent = connection.execute(
                """SELECT a.id, a.score, a.status, a.error_type, a.created_at, t.title AS topic_title, s.name AS subject_name
                   FROM attempts a JOIN topics t ON t.id = a.topic_id JOIN subjects s ON s.id = t.subject_id
                   WHERE a.profile_id = ? AND t.curriculum_role = 'core' ORDER BY a.created_at DESC LIMIT 8""",
                (profile_id,),
            ).fetchall()
            study_days = connection.execute(
                """SELECT DISTINCT substr(a.created_at, 1, 10) AS day
                   FROM attempts a JOIN topics t ON t.id = a.topic_id
                   WHERE a.profile_id = ? AND t.curriculum_role = 'core' ORDER BY day DESC""",
                (profile_id,),
            ).fetchall()
            active_session = connection.execute(
                """SELECT ss.*, t.title AS topic_title, t.level, t.slug AS topic_slug,
                          s.name AS subject_name, s.slug AS subject_slug
                   FROM study_sessions ss
                   JOIN topics t ON t.id = ss.topic_id
                   JOIN subjects s ON s.id = t.subject_id
                   WHERE ss.profile_id = ? AND ss.status = 'active' AND t.curriculum_role = 'core'
                   ORDER BY ss.started_at DESC, ss.id DESC LIMIT 1""",
                (profile_id,),
            ).fetchone()
            last_session = connection.execute(
                """SELECT ss.*, t.title AS topic_title, t.level, t.slug AS topic_slug,
                          s.name AS subject_name, s.slug AS subject_slug
                   FROM study_sessions ss
                   JOIN topics t ON t.id = ss.topic_id
                   JOIN subjects s ON s.id = t.subject_id
                   WHERE ss.profile_id = ? AND t.curriculum_role = 'core'
                   ORDER BY ss.started_at DESC, ss.id DESC LIMIT 1""",
                (profile_id,),
            ).fetchone()
            learning_checkpoint = connection.execute(
                """SELECT lc.*, t.title AS topic_title, t.level, t.slug AS topic_slug,
                          s.name AS subject_name, s.slug AS subject_slug
                   FROM learning_checkpoints lc
                   JOIN topics t ON t.id = lc.topic_id
                   JOIN subjects s ON s.id = t.subject_id
                   WHERE lc.profile_id = ? AND t.curriculum_role = 'core'
                   ORDER BY lc.updated_at DESC LIMIT 1""",
                (profile_id,),
            ).fetchone()
            next_topic = connection.execute(
                """SELECT t.id, t.title, t.level, t.grade, t.slug AS topic_slug,
                          s.name AS subject_name, s.slug AS subject_slug, s.color
                   FROM topics t
                   JOIN subjects s ON s.id = t.subject_id
                   WHERE t.curriculum_role = 'core'
                   ORDER BY t.grade, s.id, t.order_index
                   LIMIT 1""",
            ).fetchone()
        days = [row["day"] for row in study_days]
        streak = self._calculate_streak(days)
        return {
            **dict(totals),
            **dict(mastery),
            "streak_days": streak,
            "study_seconds_today": self.study_seconds_today(profile_id),
            "due_count": len(self.due_reviews(profile_id, 1000)),
            "top_errors": [dict(row) for row in errors],
            "recent_attempts": [dict(row) for row in recent],
            "active_session": self._dict(active_session),
            "last_session": self._dict(last_session),
            "learning_checkpoint": self._dict(learning_checkpoint),
            "next_topic": self._dict(next_topic),
        }

    @staticmethod
    def _calculate_streak(days: list[str]) -> int:
        if not days:
            return 0
        parsed = [datetime.fromisoformat(day).date() for day in days]
        today = datetime.now(timezone.utc).date()
        if parsed[0] not in {today, today - timedelta(days=1)}:
            return 0
        streak = 1
        for previous, current in zip(parsed, parsed[1:]):
            if (previous - current).days == 1:
                streak += 1
            else:
                break
        return streak

    def integration_event(self, provider: str, event_type: str, payload: dict[str, Any], status: str, error: str | None = None) -> None:
        with self.connect() as connection:
            connection.execute(
                "INSERT INTO integration_events(provider, event_type, payload, status, error, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                (provider, event_type, json.dumps(payload, ensure_ascii=False), status, error, utc_now()),
            )


    def save_topic_videos(self, topic_id: int, subchapter_index: int, videos: list[dict[str, Any]]) -> int:
        with self.connect() as connection:
            saved = 0
            for video in videos:
                cursor = connection.execute(
                    "INSERT OR IGNORE INTO topic_videos (topic_id, subchapter_index, youtube_id, title, channel, channel_id, "
                    "duration, view_count, subscriber_count, url, embed_url, language, reason, level_fit, query, selection, created_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        topic_id, subchapter_index,
                        video["youtube_id"], video["title"],
                        video.get("channel") or "", video.get("channel_id") or "", int(video.get("duration") or 0),
                        int(video.get("view_count") or 0), int(video.get("subscriber_count") or 0), video.get("url") or "",
                        video.get("embed_url") or "", video.get("language") or "Bahasa Indonesia",
                        video.get("reason") or "", video.get("level_fit") or "",
                        video.get("query") or "", video.get("selection") or "metadata", utc_now(),
                    ),
                )
                saved += cursor.rowcount
            return saved

    def replace_topic_videos(self, topic_id: int, subchapter_index: int, videos: list[dict[str, Any]]) -> int:
        """Ganti video satu unit (dipakai saat video lama diganti video dari channel pilihan)."""
        with self.connect() as connection:
            connection.execute(
                "DELETE FROM topic_videos WHERE topic_id = ? AND subchapter_index = ?", (topic_id, subchapter_index)
            )
        return self.save_topic_videos(topic_id, subchapter_index, videos)

    def get_topic_videos(self, topic_id: int, subchapter_index: int = -1) -> list[dict[str, Any]]:
        with self.connect() as connection:
            rows = connection.execute(
                "SELECT id, topic_id, subchapter_index, youtube_id, title, channel, channel_id, duration, view_count, "
                "subscriber_count, url, embed_url, language, reason, level_fit, query, selection, created_at "
                "FROM topic_videos WHERE topic_id = ? AND subchapter_index = ? ORDER BY id LIMIT 3",
                (topic_id, subchapter_index),
            ).fetchall()
        return [dict(row) for row in rows]


db = Database()
