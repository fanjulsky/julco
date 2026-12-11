from __future__ import annotations

import math
import re
from concurrent.futures import ThreadPoolExecutor
from typing import Any
from urllib.parse import quote_plus

import httpx
import json
try:  # yt-dlp opsional: tanpa library ini pencarian video YouTube dimatikan, fitur lain tetap jalan.
    import yt_dlp
except ImportError:  # pragma: no cover
    yt_dlp = None
from pathlib import Path


def _subchapter_title(objective: str) -> str:
    title = re.sub(
        r"^(memahami|mengenal|menggunakan|mengerjakan|menjelaskan|membaca|menghitung|"
        r"membandingkan|menghubungkan|menyelesaikan|memeriksa|menerapkan|menentukan)\s+",
        "",
        objective.strip(),
        flags=re.IGNORECASE,
    )
    return title[:1].upper() + title[1:] if title else objective


def _short_label(title: str, max_words: int = 6) -> str:
    words = title.split()
    if len(words) <= max_words:
        return title
    return " ".join(words[:max_words]) + "…"


def _video_for(topic: dict[str, Any], title: str) -> dict[str, Any]:
    subject = str(topic.get("subject_name") or topic.get("subject_slug") or "pelajaran").strip()
    query = quote_plus(f"{title} {topic['title']} {subject} kelas penjelasan Bahasa Indonesia")
    return {
        "title": f"Cari video: {title}",
        "channel": "YouTube · pencarian terarah",
        "language": "Indonesia diprioritaskan",
        "verified": False,
        "url": f"https://www.youtube.com/results?search_query={query}",
        "embed_url": "",
    }


def video_search_fallbacks(topic: dict[str, Any], subchapter: dict[str, Any]) -> dict[str, Any]:
    """Grade-aware YouTube searches used when verified web research is unavailable."""
    subject = str(topic.get("subject_name") or topic.get("subject_slug") or "pelajaran")
    level = str(topic.get("level") or "")
    grade_raw = str(topic.get("grade") or "").strip()
    grade = f"Kelas {grade_raw} {level}" if grade_raw.isdigit() else (grade_raw or level or "semua jenjang")
    chapter = str(topic.get("title") or "")
    title = str(subchapter.get("title") or chapter)
    objective = str(subchapter.get("objective") or "")
    variants = [
        ("Penjelasan paling dasar", f"{subject} {grade} {chapter} {title} penjelasan mudah Bahasa Indonesia"),
        ("Visual dan contoh konkret", f"{subject} {grade} {title} animasi visual contoh soal Bahasa Indonesia"),
        ("Penguatan dan latihan", f"{subject} {grade} {title} {objective} pembahasan latihan bertahap"),
    ]
    recommendations = []
    for label, query in variants:
        recommendations.append({
            "title": label,
            "channel": "YouTube · pencarian sesuai kelas",
            "language": "Indonesia diprioritaskan",
            "reason": f"Kueri dibentuk dari {subject}, {grade}, bab {chapter}, dan subbab {title}.",
            "level_fit": f"{level} · {grade}".strip(" ·"),
            "verified": False,
            "url": f"https://www.youtube.com/results?search_query={quote_plus(query)}",
            "embed_url": "",
        })
    return {
        "mode": "guided_search",
        "query_strategy": "Tiga pencarian: konsep dasar, visual, lalu latihan bertahap.",
        "recommendations": recommendations,
    }


_GENERIC_TITLE_TOKENS = {
    "materi", "belajar", "video", "kelas", "bahasa", "indonesia", "contoh", "soal",
    "pembahasan", "mudah", "lengkap", "dasar", "mulai", "dari", "sini", "mula",
    "overview", "ilmu", "fisik", "fisika", "kimia", "matematika", "dan", "yang",
    "untuk", "dengan", "pada", "atau", "smp", "sma", "pengertian", "konsep",
    "sifat", "bagian", "semester", "bab", "topik", "rangkuman", "sd",
}
# Kata operasi/kerja yang muncul di banyak materi: boleh ikut dihitung, tapi tidak cukup sendirian.
_WEAK_TITLE_TOKENS = {
    "bilangan", "penjumlahan", "pengurangan", "perkalian", "pembagian", "operasi", "hitung", "menghitung",
    "berhitung", "membaca", "menulis", "membandingkan", "mengurutkan", "menentukan", "menyelesaikan", "mengenal",
    "memahami", "menganalisis", "mengidentifikasi", "menyajikan", "mempresentasikan", "membuat", "cara", "rumus",
    "jenis", "bentuk", "sederhana", "sehari", "hari", "kehidupan", "teks", "unsur", "struktur", "sistem", "proses",
    "penerapan", "aplikasi", "ayo", "sampai", "listening", "speaking", "reading", "writing", "viewing", "presenting",
    "the", "our", "you", "your", "and", "with", "for",
}


def _focus_title_tokens(topic: dict[str, Any], subchapter: dict[str, Any]) -> set[str]:
    """Token bermakna dari judul subbab + bab (tanpa kata generik)."""
    focus = str(subchapter.get("title") or "").lower()
    chapter = str(topic.get("title") or "").lower()
    tokens: set[str] = set()
    for text in (focus, chapter):
        for token in re.findall(r"[a-z0-9]+", text):
            if len(token) > 2 and token not in _GENERIC_TITLE_TOKENS:
                tokens.add(token)
    return tokens


def title_matches_focus(candidate_title: str, topic: dict[str, Any], subchapter: dict[str, Any]) -> bool:
    """True bila judul video memuat kata kunci topik/subbab.

    Aturan: judul topik dengan 2+ kata kunci menuntut minimal 2 kecocokan
    (menolak video yang cuma kebetulan punya 1 kata ambigu — mis. 'periodik'
    pada Fungsi Periodik matematika vs Tabel Periodik kimia). Judul dengan 1
    kata kunci menuntut 1 kecocokan. Judul yang seluruhnya generik tidak
    memberlakukan syarat.
    """
    tokens = _focus_title_tokens(topic, subchapter)
    if not tokens:
        return True
    haystack = str(candidate_title or "").lower()
    hits = [token for token in tokens if token in haystack]
    strong = tokens - _WEAK_TITLE_TOKENS
    if strong and not any(token in haystack for token in strong):
        return False  # hanya kata umum yang cocok ('penjumlahan bilangan bulat' untuk subbab pecahan)
    if len(tokens) >= 2:
        return len(hits) >= 2
    return len(hits) >= 1


def _youtube_queries(topic: dict[str, Any], subchapter: dict[str, Any]) -> list[str]:
    subject = str(topic.get("subject_name") or topic.get("subject_slug") or "pelajaran").strip()
    level = str(topic.get("level") or "").strip()
    grade_raw = str(topic.get("grade") or "").strip()
    grade = f"Kelas {grade_raw} {level}" if grade_raw.isdigit() else (grade_raw or level or "semua jenjang")
    chapter = str(topic.get("title") or "").strip()
    title = str(subchapter.get("title") or chapter).strip()
    objective = str(subchapter.get("objective") or "").strip()
    clean_title = re.sub(r"\s*[-–—]\s*subbab\s*\d+\s*$", "", title, flags=re.IGNORECASE).strip()
    focus = clean_title or chapter
    return [
        f"{focus} {subject} {grade} penjelasan mudah",
        f"belajar {focus} {grade} Bahasa Indonesia visual",
        f"{subject} {grade} {focus} contoh soal pembahasan bertahap {objective}",
    ]


TRUSTED_CHANNELS_PATH = Path(__file__).resolve().parents[1] / "data" / "youtube_trusted_channels.json"
# Video dari channel di luar daftar pilihan hanya dipakai bila channel-nya cukup besar.
MIN_CHANNEL_SUBSCRIBERS = 10_000


def parse_subscriber_count(text: str) -> int:
    """'86,3 rb subscriber' / '1,2 jt' / '86.3K subscribers' / '90 subscriber' -> angka; 0 bila tidak terbaca."""
    value = str(text or "").lower().replace("\xa0", " ")
    match = re.search(r"(\d[\d.,]*)\s*(rb|ribu|jt|juta|miliar|mio|k|m|b)?\b", value)
    if not match:
        return 0
    number, unit = match.group(1), match.group(2) or ""
    multiplier = {"rb": 1e3, "ribu": 1e3, "k": 1e3, "jt": 1e6, "juta": 1e6, "mio": 1e6, "m": 1e6, "miliar": 1e9, "b": 1e9}.get(unit, 1)
    if multiplier == 1:
        digits = re.sub(r"[.,]", "", number)
        return int(digits) if digits.isdigit() else 0
    try:
        return int(float(number.replace(",", ".")) * multiplier)
    except ValueError:
        return 0


def channel_big_enough(candidate: dict[str, Any]) -> bool:
    # Kandidat yang belum diverifikasi (tanpa kunci subscriber_count) dinilai nanti di verify_playable.
    return int(candidate.get("subscriber_count", MIN_CHANNEL_SUBSCRIBERS) or 0) >= MIN_CHANNEL_SUBSCRIBERS


def youtube_blocked(status_code: int, final_url: str) -> bool:
    """YouTube/Google sedang membatasi IP ini (HTTP 429 atau dialihkan ke google.com/sorry)."""
    return int(status_code or 0) == 429 or "google.com/sorry" in str(final_url or "")
_TRUSTED_CACHE: dict[str, Any] = {"mtime": None, "channels": []}
_KIND_ORDER = {"resmi": 0, "platform": 1, "guru": 2, "sains-populer": 3}
_KIND_QUOTA = {"resmi": 2, "platform": 2, "guru": 3, "sains-populer": 1}
_SUBJECT_ALIASES = (
    ("math", ("matematika", "math")),
    ("physics", ("fisika", "physics")),
    ("chemistry", ("kimia", "chemistry")),
    ("bahasa_indonesia", ("bahasa indonesia",)),
    ("bahasa_inggris", ("bahasa inggris", "english")),
    ("ipa", ("ipa", "ipas", "ilmu pengetahuan alam", "sains")),
)


def _channel_key(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", str(name or "").lower())


def trusted_channels() -> list[dict[str, Any]]:
    """Channel pilihan JUL.CO (data/youtube_trusted_channels.json); dibaca ulang kalau file berubah."""
    try:
        mtime = TRUSTED_CHANNELS_PATH.stat().st_mtime
    except OSError:
        return []
    if _TRUSTED_CACHE["mtime"] != mtime:
        try:
            channels = json.loads(TRUSTED_CHANNELS_PATH.read_text(encoding="utf-8")).get("channels") or []
        except (OSError, ValueError):
            channels = []
        _TRUSTED_CACHE.update(mtime=mtime, channels=[c for c in channels if c.get("channel_id")])
    return _TRUSTED_CACHE["channels"]


def trusted_channel_for(channel_id: str = "", channel_name: str = "") -> dict[str, Any] | None:
    """Cocokkan lewat ID channel (nama bisa ditiru). Nama hanya untuk cache lama yang belum punya ID."""
    if channel_id:
        return next((c for c in trusted_channels() if c["channel_id"] == channel_id), None)
    wanted = _channel_key(channel_name)
    if not wanted:
        return None
    for channel in trusted_channels():
        names = [channel.get("name"), *(channel.get("aliases") or [])]
        if any(wanted == _channel_key(name) for name in names):
            return channel
    return None


def _topic_subject(topic: dict[str, Any]) -> str:
    slug = str(topic.get("subject_slug") or "").strip().lower()
    if slug in {name for name, _ in _SUBJECT_ALIASES}:
        return slug
    subject_name = str(topic.get("subject_name") or "").lower()
    for name, aliases in _SUBJECT_ALIASES:
        if any(alias in subject_name for alias in aliases):
            return name
    return ""


def _topic_level(topic: dict[str, Any]) -> str:
    level = str(topic.get("level") or "").upper()
    if "SMK" in level or "SMA" in level:
        return "SMA"
    for name in ("SMP", "SD"):
        if name in level:
            return name
    grade = str(topic.get("grade") or "")
    if grade.isdigit():
        return "SD" if int(grade) <= 6 else "SMP" if int(grade) <= 9 else "SMA"
    return ""


def trusted_channels_for_topic(topic: dict[str, Any], limit: int = 8) -> list[dict[str, Any]]:
    """Channel pilihan yang mengajar pelajaran & jenjang ini, campuran resmi/platform/guru/sains."""
    subject, level = _topic_subject(topic), _topic_level(topic)
    matches = [
        channel for channel in trusted_channels()
        if (not subject or subject in (channel.get("subjects") or []))
        and (not level or level in (channel.get("levels") or []))
    ]
    matches.sort(key=lambda channel: -int(channel.get("followers") or 0))
    picked: list[dict[str, Any]] = []
    used: dict[str, int] = {}
    for channel in matches:
        kind = str(channel.get("kind") or "guru")
        if used.get(kind, 0) < _KIND_QUOTA.get(kind, 1):
            picked.append(channel)
            used[kind] = used.get(kind, 0) + 1
    picked.sort(key=lambda channel: (_KIND_ORDER.get(str(channel.get("kind")), 9), -int(channel.get("followers") or 0)))
    return picked[:limit]


_TEACHER_CONTENT_RX = re.compile(
    r"\b(gtk|webinar|diklat|bimtek|rpp|modul ajar|bahan ajar|pembelajaran berbasis|praktik baik|pelatihan guru|untuk guru)\b",
    re.I,
)


def video_fits_topic(candidate: dict[str, Any], topic: dict[str, Any]) -> bool:
    """Tolak video yang judulnya jelas untuk kelas/jenjang lain atau ditujukan untuk guru, bukan siswa."""
    title = str(candidate.get("title") or "")
    grade = str(topic.get("grade") or "").strip()
    grades = {int(value) for value in re.findall(r"\bkelas\s*0?(\d{1,2})\b", title, re.I)}
    if grade.isdigit() and grades and int(grade) not in grades:
        return False
    level = _topic_level(topic)
    levels = {name for name in ("SD", "SMP", "SMA") if re.search(rf"\b{name}\b", title, re.I)}
    if level and levels and level not in levels:
        return False
    return not _TEACHER_CONTENT_RX.search(title)


def cap_per_channel(items: list[dict[str, Any]], cap: int) -> list[dict[str, Any]]:
    """Pertahankan urutan, tapi maksimal `cap` video dari channel yang sama."""
    counts: dict[str, int] = {}
    kept: list[dict[str, Any]] = []
    for item in items:
        key = str(item.get("channel_id") or item.get("channel") or "")
        if counts.get(key, 0) < cap:
            kept.append(item)
            counts[key] = counts.get(key, 0) + 1
    return kept


def prefer_trusted_candidates(
    candidates: list[dict[str, Any]], topic: dict[str, Any], subchapter: dict[str, Any]
) -> list[dict[str, Any]]:
    """Kandidat yang cocok dengan materi, kelas, dan jenjang; kalau ada dari channel pilihan, hanya itu yang dipakai."""
    matching = [
        c for c in candidates
        if title_matches_focus(c.get("title") or "", topic, subchapter) and video_fits_topic(c, topic) and channel_big_enough(c)
    ]
    trusted = [c for c in matching if c.get("trusted_channel")]
    return trusted or matching


def _focus_query(topic: dict[str, Any], subchapter: dict[str, Any]) -> str:
    chapter = str(topic.get("title") or "").strip()
    title = str(subchapter.get("title") or chapter).strip()
    return re.sub(r"\s*[-–—]\s*subbab\s*\d+\s*$", "", title, flags=re.IGNORECASE).strip() or chapter


def _cross_subject_penalty(haystack: str, topic: dict[str, Any]) -> float:
    """Hukum berat kandidat yang judulnya milik MATA PELAJARAN LAIN.

    Mis. video 'Latihan Soal Bahasa Indonesia Teks LHO' tidak boleh lolos
    di topik matematika. 'bahasa indonesia' dalam konteks bahasa
    ('dalam Bahasa Indonesia', 'berbahasa Indonesia') TIDAK dihukum.
    """
    subject_name = str(topic.get("subject_name") or "").lower()
    markers = {
        "matematika": ["matematika", "math"],
        "fisika": ["fisika", "physics"],
        "kimia": ["kimia", "chemistry"],
        "biologi": ["biologi"],
        "sejarah": ["sejarah"],
        "ekonomi": ["ekonomi"],
        "geografi": ["geografi"],
        "sosiologi": ["sosiologi"],
        "informatika": ["informatika"],
        "pkn": ["pancasila", "kewarganegaraan"],
    }
    penalty = 0.0
    for subject, keys in markers.items():
        if subject in subject_name:
            continue
        if subject == "matematika" and "fisika" in subject_name:
            continue  # konteks sah di video fisika
        if any(key in haystack for key in keys):
            penalty -= 15.0
            break
    if "bahasa indonesia" in haystack:
        if "bahasa indonesia" not in subject_name:
            language_context = re.search(
                r"(dalam|menggunakan|berbahasa)\s+bahasa\s+indonesia", haystack
            )
            if not language_context:
                penalty -= 15.0
    return penalty


def _candidate_score(candidate: dict[str, Any], topic: dict[str, Any], subchapter: dict[str, Any]) -> float:
    """A conservative metadata score used only when the AI ranker is unavailable."""
    haystack = " ".join(
        str(candidate.get(key) or "") for key in ("title", "channel", "description")
    ).lower()
    wanted = " ".join(
        str(value or "")
        for value in (
            topic.get("subject_name"), topic.get("subject_slug"), topic.get("grade"), topic.get("level"),
            topic.get("title"), subchapter.get("title"), subchapter.get("objective"),
        )
    ).lower()
    tokens = {
        token for token in re.findall(r"[a-z0-9]+", wanted)
        if len(token) > 2 and token not in {"yang", "dan", "dengan", "untuk", "kelas"}
    }
    score = sum(2.0 for token in tokens if token in haystack)
    grade_raw = str(topic.get("grade") or "").strip()
    if grade_raw.isdigit():
        grade_matches = {value for value in re.findall(r"kelas\s*([0-9]{1,2})", haystack)}
        if grade_raw in grade_matches:
            score += 9.0
        elif grade_matches:
            score -= 14.0  # video untuk kelas lain harus kalah dari video kelas yang tepat
    title = str(candidate.get("title") or "").lower()
    if "bahasa indonesia" in haystack or "indonesia" in haystack:
        score += 2.0
    score += _cross_subject_penalty(haystack, topic)
    if any(word in title for word in ("mudah", "dasar", "lengkap", "contoh", "pembahasan")):
        score += 1.5
    if "shorts" in haystack or "#shorts" in haystack:
        score -= 4.0
    duration = int(candidate.get("duration") or 0)
    lower_level = str(topic.get("level") or "").upper() in {"SD", "PRE-K", "TK"}
    ideal_min, ideal_max = (180, 1200) if lower_level else (300, 2100)
    if ideal_min <= duration <= ideal_max:
        score += 3.0
    elif duration and (duration < 90 or duration > 5400):
        score -= 2.0
    views = max(int(candidate.get("view_count") or 0), 0)
    score += min(math.log10(views + 1), 6.0) * 0.35
    topic_level = _topic_level(topic)
    mentioned_levels = {name for name in ("SD", "SMP", "SMA") if re.search(rf"\b{name}\b", str(candidate.get("title") or ""), re.I)}
    if topic_level and mentioned_levels and topic_level not in mentioned_levels:
        score -= 6.0  # judul menyebut jenjang lain (mis. video SD untuk materi SMP)
    if candidate.get("trusted_channel"):
        score += 12.0
    subscribers = int(candidate.get("subscriber_count") or 0)
    if subscribers >= 1_000_000:
        score += 4.0
    elif subscribers >= 100_000:
        score += 2.0
    if re.search(r"\bhalaman\s*\d+|\bno\.?\s*\d+\b|\buk\s*\d+|\bbse\b", title):
        score -= 8.0  # klip pembahasan jawaban soal buku, bukan penjelasan konsep
    if duration and duration < 120:
        score -= 8.0
    return round(score, 4)


def search_youtube_learning_videos(
    topic: dict[str, Any],
    subchapter: dict[str, Any],
    *,
    per_query: int = 6,
    limit: int = 12,
) -> dict[str, Any]:
    """Find real YouTube IDs without downloading video or relying on invented model URLs."""
    queries = _youtube_queries(topic, subchapter)
    options = {
        "quiet": True,
        "no_warnings": True,
        "skip_download": True,
        "extract_flat": "in_playlist",
        "playlistend": per_query,
        "socket_timeout": 12,
        "retries": 1,
        "extractor_retries": 1,
        # Tanpa ini YouTube bisa menerjemahkan judul ke bahasa Inggris, lalu gagal dicocokkan dengan materi.
        "extractor_args": {"youtube": {"lang": ["id"]}},
    }
    found: dict[str, dict[str, Any]] = {}
    errors: list[str] = []
    blocked = {"youtube": False}

    def add_candidate(raw: dict[str, Any], channel_hint: dict[str, Any] | None = None) -> None:
        video_id = str(raw.get("id") or "")
        if not re.fullmatch(r"[A-Za-z0-9_-]{11}", video_id) or video_id in found:
            return
        if raw.get("live_status") in {"is_live", "is_upcoming"}:
            return
        channel_id = str(raw.get("channel_id") or (channel_hint or {}).get("channel_id") or "")
        trusted = trusted_channel_for(channel_id)
        item = {
            "youtube_id": video_id,
            "title": str(raw.get("title") or "Video pembelajaran")[:220],
            "channel": str((trusted or {}).get("name") or raw.get("channel") or raw.get("uploader") or "YouTube")[:140],
            "channel_id": channel_id,
            "trusted_channel": bool(trusted),
            "channel_kind": str((trusted or {}).get("kind") or ""),
            # Pencarian di dalam channel mengembalikan durasi dalam menit; durasi asli diambil saat verifikasi.
            "duration": 0 if channel_hint else int(raw.get("duration") or 0),
            "view_count": int(raw.get("view_count") or 0),
            "description": str(raw.get("description") or "")[:700],
            "url": f"https://www.youtube.com/watch?v={video_id}",
            "embed_url": f"https://www.youtube-nocookie.com/embed/{video_id}?rel=0",
            "language": "Bahasa Indonesia diprioritaskan",
            "actual_url": True,
        }
        item["metadata_score"] = _candidate_score(item, topic, subchapter)
        found[video_id] = item

    # 1) Cari langsung di dalam channel pilihan yang mengajar pelajaran & jenjang ini.
    focus = _focus_query(topic, subchapter)
    channels = trusted_channels_for_topic(topic)

    def search_channel(channel: dict[str, Any]) -> tuple[dict[str, Any], list[dict[str, Any]], str]:
        if yt_dlp is None:
            return channel, [], "yt-dlp tidak terpasang: pencarian video dimatikan"
        url = f"https://www.youtube.com/channel/{channel['channel_id']}/search?query={quote_plus(focus)}"
        try:
            with yt_dlp.YoutubeDL({**options, "extract_flat": True}) as channel_client:
                payload = channel_client.extract_info(url, download=False) or {}
            return channel, list(payload.get("entries") or [])[:per_query], ""
        except Exception as exc:  # YouTube bisa membatasi permintaan; lanjut ke channel lain.
            return channel, [], str(exc)[:240]

    if channels and focus:
        with ThreadPoolExecutor(max_workers=min(4, len(channels))) as pool:
            for channel, entries, error in pool.map(search_channel, channels):
                if error:
                    errors.append(error)
                for raw in entries:
                    add_candidate(raw, channel)

    def run_general_search() -> None:
        """Pencarian YouTube umum (cadangan bila channel pilihan belum cukup)."""
        if yt_dlp is None:
            return
        with yt_dlp.YoutubeDL(options) as client:
            for query in queries:
                try:
                    payload = client.extract_info(f"ytsearch{per_query}:{query}", download=False) or {}
                except Exception as exc:  # YouTube can rate-limit or alter its public response.
                    errors.append(str(exc)[:240])
                    continue
                for raw in payload.get("entries") or []:
                    add_candidate(raw)


    def verify_oembed(item: dict[str, Any]) -> dict[str, Any] | None:
        try:
            response = httpx.get(
                "https://www.youtube.com/oembed",
                params={"url": item["url"], "format": "json"},
                timeout=10,
                follow_redirects=True,
            )
            if response.status_code != 200:
                return None
            evidence = response.json()
            title = str(evidence.get("title") or "").strip()
            channel = str(evidence.get("author_name") or "").strip()
            if not title:
                return None
            verified = dict(item)
            verified["title"] = title[:220]
            if item.get("trusted_channel"):
                # Pastikan video memang milik channel pilihan: author_url oEmbed harus menunjuk channel yang sama.
                trusted = trusted_channel_for(str(item.get("channel_id") or "")) or {}
                author_url = str(evidence.get("author_url") or "").lower()
                handle = str(trusted.get("handle") or "").lower()
                if ("/@" in author_url and handle and not author_url.endswith(handle)) or (
                    "/channel/" in author_url and not author_url.endswith(str(trusted.get("channel_id") or "").lower())
                ):
                    verified["trusted_channel"] = False
                    verified["channel_kind"] = ""
            if channel and not verified.get("trusted_channel"):
                verified["channel"] = channel[:140]
            verified["verified_via"] = "youtube_oembed"
            return verified
        except Exception:
            return None

    def verify_playable(item: dict[str, Any]) -> dict[str, Any] | None:
        """Baca halaman tonton YouTube: status putar, boleh di-embed, durasi & channel asli.

        oEmbed saja tidak cukup, dan ekstraksi penuh yt-dlp kadang melaporkan 'tidak tersedia' untuk
        video yang sebenarnya bisa diputar. Video hanya dibuang bila YouTube sendiri menyatakannya.
        """
        try:
            response = httpx.get(
                item["url"],
                headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)", "Accept-Language": "id-ID,id;q=0.9"},
                timeout=20,
                follow_redirects=True,
            )
            if youtube_blocked(response.status_code, str(response.url)):
                blocked["youtube"] = True
                page = ""
            else:
                page = response.text if response.status_code == 200 else ""
        except Exception:
            page = ""
        status = re.search(r'"playabilityStatus":\{"status":"([A-Z_]+)"', page)
        if status and status.group(1) != "OK":
            return None
        if '"playableInEmbed":false' in page:
            return None
        length = re.search(r'"lengthSeconds":"(\d+)"', page)
        duration = int(length.group(1)) if length else int(item.get("duration") or 0)
        if duration and duration <= 90:
            return None
        channel_match = re.search(r'"videoDetails":\{[^{}]*?"channelId":"(UC[\w-]{22})"', page)
        views = re.search(r'"viewCount":"(\d+)"', page)
        real_channel_id = channel_match.group(1) if channel_match else str(item.get("channel_id") or "")
        trusted = trusted_channel_for(real_channel_id)
        subscribers_text = re.search(
            r'"subscriberCountText":\{"accessibility":\{"accessibilityData":\{"label":"([^"]+)"', page
        ) or re.search(r'"subscriberCountText":\{[^{}]*?"simpleText":"([^"]+)"', page)
        subscribers = parse_subscriber_count(subscribers_text.group(1)) if subscribers_text else 0
        if not subscribers and not page and trusted:
            # Halaman tonton sedang diblokir YouTube: channel pilihan sudah diverifikasi (>= 10 ribu) di daftar.
            subscribers = int(trusted.get("followers") or 0)
        if subscribers < MIN_CHANNEL_SUBSCRIBERS:
            # Berlaku juga untuk channel pilihan: entri daftar yang salah channel tidak boleh lolos.
            return None  # channel kecil / jumlah subscriber tidak terbaca: bukan standar JUL.CO
        owner = re.search(r'"ownerChannelName":"([^"]+)"', page)
        verified = dict(item)
        verified.update(
            duration=duration,
            view_count=int(views.group(1)) if views else int(item.get("view_count") or 0),
            channel_id=real_channel_id,
            trusted_channel=bool(trusted),
            channel_kind=str((trusted or {}).get("kind") or ""),
            subscriber_count=subscribers,
        )
        if trusted:
            verified["channel"] = trusted["name"]
        elif owner:
            verified["channel"] = owner.group(1)[:140]
        verified["metadata_score"] = _candidate_score(verified, topic, subchapter)
        return verified

    def verify_batch(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """oEmbed (murah) lalu metadata lengkap untuk kandidat teratas yang judulnya cocok."""
        ranked = cap_per_channel(
            sorted(items, key=lambda item: (float(item["metadata_score"]), int(item["view_count"])), reverse=True), 4
        )[:16]
        with ThreadPoolExecutor(max_workers=min(6, max(1, len(ranked)))) as pool:
            checked = [item for item in pool.map(verify_oembed, ranked) if item is not None]
        fitting = [
            item for item in checked
            if title_matches_focus(item["title"], topic, subchapter) and video_fits_topic(item, topic)
        ]
        matching_first = cap_per_channel(fitting, 3) or checked
        with ThreadPoolExecutor(max_workers=4) as pool:
            return [item for item in pool.map(verify_playable, matching_first[:10]) if item is not None]

    detailed = verify_batch(list(found.values()))
    playable_matching = [item for item in detailed if title_matches_focus(item["title"], topic, subchapter)]
    if len(playable_matching) < 3:
        # Channel pilihan belum memberi cukup video yang bisa diputar & cocok: tambah dari pencarian umum.
        before = set(found)
        run_general_search()
        detailed += verify_batch([item for key, item in found.items() if key not in before])
    detailed.sort(key=lambda item: (float(item["metadata_score"]), int(item["view_count"])), reverse=True)
    candidates = detailed[:limit]
    return {
        "queries": queries,
        "candidates": candidates,
        "errors": errors,
        "rate_limited": blocked["youtube"],
    }


def build_learning_room(topic: dict[str, Any], reference: dict[str, Any]) -> dict[str, Any]:
    objectives = [str(item) for item in topic.get("objectives", [])]
    short_titles = [str(item) for item in topic.get("short_titles", [])]
    catalog_subchapters = [item for item in topic.get("subchapters", []) if isinstance(item, dict)]
    concepts = [item for item in reference.get("concepts", []) if isinstance(item, dict)]
    count = max(len(catalog_subchapters), len(objectives), len(concepts), 1)
    subchapters: list[dict[str, Any]] = []
    for index in range(count):
        catalog_item = catalog_subchapters[index] if index < len(catalog_subchapters) else {}
        concept = concepts[index] if index < len(concepts) else {}
        catalog_title = str(catalog_item.get("title") or "")
        concept_title = str(concept.get("title") or "")
        objective = (
            concept_title
            if (concept_title and concept_title != catalog_title)
            else (objectives[index] if index < len(objectives) else catalog_title)
        ) or topic["title"]
        title = catalog_title or concept_title or _subchapter_title(objective)
        label = (
            short_titles[index]
            if index < len(short_titles) and short_titles[index]
            else _short_label(_subchapter_title(objective))
        )
        explanation = str(concept.get("explanation") or "")
        reference_overview = str(reference.get("overview") or "")
        if (
            not explanation
            or explanation == reference_overview
            or explanation == objective
            or (catalog_title and catalog_title.lower() in explanation.lower())
            or "lewat definisi, representasi" in explanation
        ):
            # Jangan isi dengan kalimat templat: lebih baik kosong daripada terdengar
            # seperti penjelasan padahal tidak berasal dari buku.
            explanation = ""
        subchapters.append({
            "index": index,
            "title": title,
            "label": label,
            "objective": objective,
            "explanation": explanation,
            "video": _video_for(topic, title),
            "source_url": str(catalog_item.get("url") or topic.get("source_url", "")),
        })
    if len(subchapters) == 0:
        overview = reference.get("overview") or (
            f"{topic['title']} adalah bagian dari buku ini (bukan bab pelajaran dengan subbab). "
            "Isi lengkapnya tersedia di tab Sumber — bisa dibaca langsung dari PDF buku "
            "dan ditanyakan ke AI Tutor."
        )
    else:
        overview = reference.get("overview") or ""
    return {
        "overview": overview,
        "subchapters": subchapters,
        "formulas": reference.get("formulas", []),
        "common_mistakes": reference.get("common_mistakes", []),
        "source": {
            "title": f"Materi utama · {topic.get('source_provider') or 'sumber resmi'}",
            "url": topic.get("source_url", ""),
        },
        "sources": topic.get("sources", []),
    }
