from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any


@dataclass(frozen=True)
class AgentProfile:
    key: str
    label: str
    memory_namespace: str
    source_policy: str
    allowed_domains: tuple[str, ...]
    tools: tuple[str, ...]
    system_rules: tuple[str, ...]

    def public(self) -> dict[str, Any]:
        return asdict(self)


JULCO_LEARNING = AgentProfile(
    key="julco-learning",
    label="JUL.CO Learning",
    memory_namespace="learning",
    source_policy="academic-allowlist",
    allowed_domains=(
        "phet.colorado.edu",
        "geogebra.org",
        "kemdikbud.go.id",
        "pubchem.ncbi.nlm.nih.gov",
    ),
    tools=("learning_progress", "question_generator", "sympy", "pint", "chempy", "rdkit", "pubchem"),
    system_rules=(
        "Jaga proses belajar Socratic dan jangan membocorkan solusi sebelum siswa mencoba.",
        "Klaim materi harus berasal dari sumber akademik yang diizinkan atau diberi label belum terverifikasi.",
        "Gunakan hanya memori namespace learning; jangan membaca memori tugas desktop.",
    ),
)


DESKTOP_AGENT = AgentProfile(
    key="desktop-agent",
    label="Desktop Agent",
    memory_namespace="desktop",
    source_policy="general-with-permission-gates",
    allowed_domains=(),
    tools=(
        "windows_ui",
        "installed_app_discovery",
        "filesystem",
        "browser",
        "office_automation",
        "cad_automation",
        "terminal",
        "video_pipeline",
        "ffmpeg",
        "whisper",
        "davinci_resolve",
    ),
    system_rules=(
        "Gunakan hanya memori namespace desktop; jangan membawa progres atau jawaban belajar JUL.CO.",
        "Minta persetujuan sebelum menghapus, menimpa, mengirim, mempublikasikan, membeli, atau mengubah akun.",
        "Dapat bekerja lintas aplikasi Windows; nama aplikasi di control center hanyalah shortcut, bukan allowlist.",
        "Batasi setiap aksi ke tujuan dan ruang kerja yang diminta pengguna.",
        "Jangan memakai GPT atau Claude; provider yang diizinkan hanya Qwen lokal, DeepSeek, dan MiniMax.",
        "Jangan menurunkan kualitas atau melewati langkah secara diam-diam; laporkan hambatan dan pertahankan file editable.",
    ),
)


AGENT_PROFILES = {
    JULCO_LEARNING.key: JULCO_LEARNING,
    DESKTOP_AGENT.key: DESKTOP_AGENT,
}


def get_agent_profile(key: str) -> AgentProfile:
    try:
        return AGENT_PROFILES[key]
    except KeyError as exc:
        raise ValueError(f"Profil agent tidak dikenal: {key}") from exc


def public_agent_profiles() -> dict[str, dict[str, Any]]:
    return {key: profile.public() for key, profile in AGENT_PROFILES.items()}
