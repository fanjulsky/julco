from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent


def _env_bool(name: str, default: bool = False) -> bool:
    value = os.getenv(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _load_dotenv() -> None:
    """Small .env loader so local startup has no extra dependency."""
    env_path = ROOT / ".env"
    if not env_path.exists():
        return
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


_load_dotenv()


@dataclass(frozen=True)
class Settings:
    study_subscription_only: bool = _env_bool("STUDY_SUBSCRIPTION_ONLY", True)
    app_name: str = os.getenv("APP_NAME", "JUL.CO")
    app_host: str = os.getenv("APP_HOST", "0.0.0.0")
    app_port: int = int(os.getenv("APP_PORT", "8000"))
    app_base_url: str = os.getenv("APP_BASE_URL", "http://localhost:8000")
    timezone: str = os.getenv("APP_TIMEZONE", "Asia/Jakarta")
    database_path: Path = ROOT / os.getenv("DATABASE_PATH", "data/belajar.db")
    default_profile_id: int = int(os.getenv("DEFAULT_PROFILE_ID", "1"))

    # GPT/Claude escalation is intentionally disabled for this installation.
    # These legacy fields remain empty so older call sites cannot silently pick
    # an unapproved provider even when a machine-level environment variable is
    # present.
    openai_api_key: str = ""
    openai_model: str = ""
    openai_base_url: str = ""
    provider_allowlist: tuple[str, ...] = ("ollama", "deepseek", "minimax")
    frontier_escalation_enabled: bool = False
    ai_timeout_seconds: int = int(os.getenv("AI_TIMEOUT_SECONDS", "120"))

    # Local-first model. One Qwen runtime is shared by JUL.CO and the desktop
    # agent, while each mode keeps its own prompt, tools, and memory boundary.
    ollama_enabled: bool = False if _env_bool("STUDY_SUBSCRIPTION_ONLY", True) else _env_bool("OLLAMA_ENABLED", True)
    ollama_base_url: str = os.getenv("OLLAMA_BASE_URL", "http://127.0.0.1:11434")
    ollama_model: str = os.getenv("OLLAMA_MODEL", "qwen3.5:9b")
    ollama_reasoning_model: str = os.getenv("OLLAMA_REASONING_MODEL", "deepseek-r1:8b")
    ollama_ocr_model: str = os.getenv("OLLAMA_OCR_MODEL", "glm-ocr")
    ollama_video_model: str = os.getenv("OLLAMA_VIDEO_MODEL", "openbmb/minicpm-v4.5")
    ollama_keep_alive: str = os.getenv("OLLAMA_KEEP_ALIVE", "30m")
    ollama_keep_alive_embed: str = os.getenv("OLLAMA_KEEP_ALIVE_EMBED", "30m")
    # Context is adaptive: normal chat stays responsive, while long documents
    # and dense conversations can use a larger window when they need it.
    # Nilai ini dipakai SAMA untuk semua panggilan lokal: Ollama memuat ulang model tiap kali
    # num_ctx berubah (±9 detik di RTX 4060), jadi variasi per permintaan justru memperlambat.
    ollama_num_ctx: int = int(os.getenv("OLLAMA_NUM_CTX", "8192"))
    ollama_long_num_ctx: int = int(os.getenv("OLLAMA_LONG_NUM_CTX", "32768"))
    ollama_long_context_threshold: int = int(
        os.getenv("OLLAMA_LONG_CONTEXT_THRESHOLD", "6000")
    )

    # One OpenAI-compatible local endpoint shared by TypingMind and JUL.CO.
    # Output is adaptive: callers can request a smaller budget, while the
    # server keeps enough room for complete answers on difficult local work.
    fusion_model_id: str = os.getenv("FUSION_MODEL_ID", "julco-fusion-local")
    fusion_max_output_tokens: int = int(os.getenv("FUSION_MAX_OUTPUT_TOKENS", "6000"))
    fusion_timeout_seconds: int = int(os.getenv("FUSION_TIMEOUT_SECONDS", "300"))
    fusion_cloud_fallback: bool = _env_bool("FUSION_CLOUD_FALLBACK", False)

    # JUL.CO Library (mode NotebookLM, tanpa video): sumber dokumen -> chat
    # berbasis kutipan -> artefak belajar. Jawaban default memakai DeepSeek
    # flash (kualitas di atas model lokal); set LIBRARY_LOCAL_ONLY=true agar
    # dokumen library tidak pernah dikirim ke cloud.
    library_embedding_model: str = os.getenv("LIBRARY_EMBEDDING_MODEL", "nomic-embed-text")
    library_chat_model: str = os.getenv("LIBRARY_CHAT_MODEL", "deepseek-v4-flash")
    library_local_only: bool = _env_bool("LIBRARY_LOCAL_ONLY", False)
    library_local_model: str = os.getenv("LIBRARY_LOCAL_MODEL", "deepseek-r1:8b")
    library_verify_answers: bool = _env_bool("LIBRARY_VERIFY_ANSWERS", True)
    library_chunk_size: int = int(os.getenv("LIBRARY_CHUNK_SIZE", "1000"))
    library_top_k: int = int(os.getenv("LIBRARY_TOP_K", "6"))

    deepseek_api_key: str = "" if _env_bool("STUDY_SUBSCRIPTION_ONLY", True) else os.getenv("DEEPSEEK_API_KEY", "")
    deepseek_model: str = os.getenv("DEEPSEEK_MODEL", "deepseek-v4-flash")
    deepseek_pro_model: str = os.getenv("DEEPSEEK_PRO_MODEL", "deepseek-v4-pro")
    deepseek_base_url: str = os.getenv("DEEPSEEK_BASE_URL", "https://api.deepseek.com")

    minimax_api_key: str = "" if _env_bool("STUDY_SUBSCRIPTION_ONLY", True) else os.getenv("MINIMAX_API_KEY", "")
    minimax_api_host: str = os.getenv("MINIMAX_API_HOST", "https://api.minimax.io")
    minimax_model: str = os.getenv("MINIMAX_MODEL", "MiniMax-M3")

    # The API runs in Docker while the executor runs directly on Windows.
    desktop_executor_url: str = os.getenv(
        "DESKTOP_EXECUTOR_URL", "http://host.docker.internal:8765"
    )
    desktop_executor_timeout_seconds: int = int(os.getenv("DESKTOP_EXECUTOR_TIMEOUT_SECONDS", "8"))
    video_max_upload_gb: int = int(os.getenv("VIDEO_MAX_UPLOAD_GB", "20"))

    n8n_save_webhook_url: str = os.getenv("N8N_SAVE_WEBHOOK_URL", "")
    n8n_shared_secret: str = os.getenv("N8N_SHARED_SECRET", "change-me")

    supabase_url: str = os.getenv("SUPABASE_URL", "")
    supabase_service_role_key: str = os.getenv("SUPABASE_SERVICE_ROLE_KEY", "")

    @property
    def data_dir(self) -> Path:
        return self.database_path.parent

    @property
    def uploads_dir(self) -> Path:
        return self.data_dir / "uploads"

    @property
    def exports_dir(self) -> Path:
        return self.data_dir / "exports"


settings = Settings()
