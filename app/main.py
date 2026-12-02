from __future__ import annotations

import asyncio
import json
import logging
import re
import shlex
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote, urlparse

import httpx
from fastapi import FastAPI, File, Form, Header, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from app.agent_profiles import public_agent_profiles
from app.desktop_executor import desktop_executor

from app.ai import tutor_ai
from app.attachments import (
    DOCX_MIME,
    HTML_MIMES,
    PPTX_MIME,
    build_attachment_context,
    public_attachment_metadata,
)
from app.checker import check_answer
from app.config import settings
from app.db import db
from app.library import book_evidence, router as library_router
from app.free_study import router as free_study_router
from app.tutor_memory import router as tutor_memory_router
from app.placement import load_bank as load_placement_bank, router as placement_router
from app.jalur import load as load_jalur, router as jalur_router

logger = logging.getLogger("uvicorn.error")  # ikut konfigurasi log uvicorn
from app.file_formats import export_learning_content
from app.fusion import fusion_engine
from app.integrations import (
    build_complete_note,
    dispatch_learning_event,
    load_note_reference,
    write_notebooklm_pack,
)
from app.learning import (
    prefer_trusted_candidates,
    trusted_channel_for,
    _candidate_score,
    build_learning_room,
    search_youtube_learning_videos,
    title_matches_focus,
    video_search_fallbacks,
)
from app.schemas import (
    ActivityHeartbeat,
    ArtifactCreate,
    AssistantMessage,
    AttemptCreate,
    ChemicalBalance,
    DesktopExecuteRequest,
    DesktopPlanRequest,
    DesktopStopRequest,
    HintRequest,
    LearningCheckpointUpdate,
    ProfileUpdate,
    QuestionGenerate,
    QuantityConvert,
    SessionCreate,
    TeachBackCreate,
    TelegramMessage,
    MoleculeAnalyze,
)
from app.science_tools import (
    analyze_molecule,
    balance_equation,
    build_assistant_tool_context,
    convert_quantity,
    format_assistant_tool_reply,
    lookup_pubchem,
    validator_status,
)


app = FastAPI(
    title=settings.app_name,
    description="Personal learning orchestrator: active recall, Socratic hints, error memory, and spaced review.",
    version="1.0.0",
)

# TypingMind runs on HTTPS but is allowed to call a localhost model endpoint.
# Keep the browser surface narrow; JUL.CO itself is same-origin.
app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "https://www.typingmind.com",
        "https://typingmind.com",
        "http://localhost:8000",
        "http://127.0.0.1:8000",
    ],
    allow_credentials=False,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["*"],
    expose_headers=["X-JULCO-Route", "X-JULCO-Models"],
)

STATIC_DIR = Path(__file__).resolve().parent / "static"
ALLOWED_IMAGE_TYPES = {"image/jpeg", "image/png", "image/webp"}
MAX_IMAGE_BYTES = 12 * 1024 * 1024
MAX_PROFILE_PHOTO_BYTES = 5 * 1024 * 1024
PROFILE_PHOTO_DIR = settings.uploads_dir / "profiles"
ALLOWED_ASSISTANT_FILE_TYPES = {
    "image/jpeg", "image/png", "image/webp", "application/pdf",
    DOCX_MIME, PPTX_MIME, *HTML_MIMES,
}
ASSISTANT_EXTENSION_MIMES = {
    ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".webp": "image/webp",
    ".pdf": "application/pdf", ".docx": DOCX_MIME, ".pptx": PPTX_MIME,
    ".html": "text/html", ".htm": "text/html",
}
MAX_ASSISTANT_FILE_BYTES = 20 * 1024 * 1024
ALLOWED_VIDEO_EXTENSIONS = {".mp4", ".mov", ".mkv", ".avi", ".mts", ".m2ts", ".webm", ".m4v"}
VIDEO_STYLES = {"auto", "natural", "automotive", "cinematic", "clean", "vibrant", "warm", "cool", "neutral"}
VIDEO_CONTENT_TYPES = {
    "auto", "vlog", "automotive", "travel", "tutorial", "education", "talking_head",
    "podcast", "gaming", "screen_recording", "product_review", "documentary", "event",
    "sports", "food", "music", "other",
}
VIDEO_ASPECT_RATIOS = {"auto", "16:9", "9:16", "1:1"}


@app.on_event("startup")
def startup() -> None:
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    settings.uploads_dir.mkdir(parents=True, exist_ok=True)
    settings.exports_dir.mkdir(parents=True, exist_ok=True)
    db.initialize()
    try:
        load_placement_bank()  # bank soal tes diagnostik (app/placement_bank/*.json)
    except Exception:  # noqa: BLE001 - bank diagnostik tidak boleh menggagalkan startup
        pass
    try:
        load_jalur()  # Jalur Pribadi: kurikulum AI + kartu feed (app/jalur_data/*.json)
    except Exception:  # noqa: BLE001 - jalur pribadi tidak boleh menggagalkan startup
        pass


async def _warm_local_models() -> None:
    """Muat indeks buku + model lokal sekali di awal, supaya pesan pertama tidak menunggu pemuatan."""
    if not getattr(settings, "ollama_enabled", False):
        return
    try:
        await book_evidence("pemanasan indeks buku", None)  # memuat nomic-embed-text + indeks vektor
    except Exception:  # noqa: BLE001 - pemanasan tidak boleh menggagalkan startup
        pass
    try:
        async with httpx.AsyncClient(timeout=300) as client:
            await client.post(
                f"{settings.ollama_base_url.rstrip('/')}/api/chat",
                json={
                    "model": settings.ollama_model,
                    "messages": [{"role": "user", "content": "ok"}],
                    "stream": False,
                    "keep_alive": settings.ollama_keep_alive,
                    "options": {"num_predict": 1},
                },
            )
    except Exception:  # noqa: BLE001
        pass


@app.on_event("startup")
async def warm_up() -> None:
    asyncio.create_task(_warm_local_models())


app.include_router(library_router)
app.include_router(free_study_router)
app.include_router(tutor_memory_router)
app.include_router(placement_router)
app.include_router(jalur_router)


@app.middleware("http")
async def subscription_only_policy(request, call_next):
    # The study room never falls back to a paid API or a locally running model.
    # Preserve legacy read/export access, but block older AI entry points.
    path = request.url.path
    if settings.study_subscription_only and request.method == "POST" and not path.startswith("/api/study/"):
        ai_paths = {"/v1/chat/completions", "/api/attempts", "/api/attempts/image", "/api/hints", "/api/teachback",
                    "/api/library/chat", "/api/library/generate", "/api/library/sources", "/api/artifacts"}
        if path in ai_paths or path.startswith("/api/assistant/messages") or path.endswith("/questions/generate") or path.startswith("/api/desktop/") or path == "/api/video/projects":
            return JSONResponse(status_code=503, content={"detail": "AI lewat API dan model lokal dinonaktifkan. Buka menu Belajar bebas untuk memakai DeepSeek web."})
    return await call_next(request)


@app.get("/", include_in_schema=False)
def home() -> FileResponse:
    # no-cache: browser wajib cek ulang ke server (murah lewat ETag), jadi perubahan tampilan
    # langsung terlihat tanpa pengguna harus hard refresh.
    return FileResponse(STATIC_DIR / "index.html", headers={"Cache-Control": "no-cache"})


@app.get("/belajar", include_in_schema=False)
def study_home():
    from fastapi.responses import RedirectResponse
    return RedirectResponse("/#free-study", status_code=307)


@app.get("/dasar", include_in_schema=False)
def foundation_home() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html", headers={"Cache-Control": "no-cache"})


@app.get("/api/health")
def health() -> dict:
    local_ai = tutor_ai.local_runtime_status()
    runtime_provider = tutor_ai.provider
    runtime_model = tutor_ai.model if tutor_ai.enabled else None
    if runtime_provider == "ollama" and not local_ai["model_available"]:
        if settings.deepseek_api_key:
            runtime_provider = "deepseek"
            runtime_model = settings.deepseek_model
        elif settings.minimax_api_key:
            runtime_provider = "minimax"
            runtime_model = settings.minimax_model
        else:
            runtime_provider = "offline"
            runtime_model = None
    effective_ai_enabled = bool(
        local_ai["model_available"]
        or settings.deepseek_api_key
        or settings.minimax_api_key
    )
    vision_provider = tutor_ai.vision_provider
    if not local_ai["model_available"] and settings.minimax_api_key:
        vision_provider = "minimax"
    effective_vision_enabled = bool(
        local_ai["model_available"] or settings.minimax_api_key
    )
    return {
        "status": "ok",
        "app": settings.app_name,
        "ai_enabled": effective_ai_enabled,
        "ai_web_research": bool(settings.deepseek_api_key),
        "ai_provider": runtime_provider,
        "ai_model": runtime_model,
        "ai_models": tutor_ai.models if tutor_ai.enabled else {},
        "ai_routing": "local-first" if settings.ollama_enabled else "cloud-adaptive" if settings.deepseek_api_key else "single",
        "local_ai": local_ai,
        "agent_profiles": public_agent_profiles(),
        "vision_enabled": effective_vision_enabled,
        "vision_provider": vision_provider,
        "strict_verification": True,
        "provider_policy": {
            "allowed": list(settings.provider_allowlist),
            "blocked": ["openai-gpt", "anthropic-claude"],
            "frontier_escalation": False,
        },
        "validators": validator_status(),
        "database": str(settings.database_path),
        "timezone": settings.timezone,
    }


@app.get("/api/fusion/status")
def fusion_status() -> dict:
    """Inspectable state for the one local brain shared by TypingMind and JUL.CO."""
    return fusion_engine.status()


@app.get("/v1/models")
def openai_compatible_models() -> dict:
    return {
        "object": "list",
        "data": [{
            "id": settings.fusion_model_id,
            "object": "model",
            "created": 0,
            "owned_by": "jul.co-local",
        }],
    }


@app.post("/v1/chat/completions", response_model=None)
async def openai_compatible_chat(payload: dict):
    """OpenAI Chat Completions facade used by TypingMind and local clients."""
    try:
        result = await fusion_engine.complete(payload)
    except ValueError as exc:
        return JSONResponse(
            status_code=400,
            content={"error": {"message": str(exc), "type": "invalid_request_error"}},
        )
    except RuntimeError as exc:
        return JSONResponse(
            status_code=503,
            content={"error": {"message": str(exc), "type": "local_model_error"}},
        )
    headers = {
        "X-JULCO-Route": result.route,
        "X-JULCO-Models": ",".join(result.models),
    }
    if bool(payload.get("stream")):
        return StreamingResponse(
            fusion_engine.stream_openai(result),
            media_type="text/event-stream",
            headers={**headers, "Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )
    return JSONResponse(fusion_engine.openai_response(result), headers=headers)


@app.get("/api/agent/profiles")
def agent_profiles() -> dict:
    """Public policy surface; it intentionally contains no credentials or private memory."""
    return public_agent_profiles()


@app.get("/api/desktop/status")
def desktop_agent_status() -> dict:
    """Safe public status for the local control center; no credentials or private paths."""
    local_ai = tutor_ai.local_runtime_status()
    executor = desktop_executor.status()
    connected = bool(executor.get("connected"))
    return {
        "status": "ready" if tutor_ai.enabled and connected else "planner_ready" if tutor_ai.enabled else "offline",
        "mode": "execute" if connected else "plan_only",
        "planning_quality_default": "maximum",
        "executor_connected": connected,
        "emergency_stop_available": bool(executor.get("emergency_stop_available")),
        "executor": executor,
        "profile": public_agent_profiles()["desktop-agent"],
        "models": tutor_ai.models if tutor_ai.enabled else {},
        "local_ai": {
            "service_online": local_ai["service_online"],
            "model_available": local_ai["model_available"],
            "model": local_ai["model"],
        },
        "applications": [
            {"key": "desktop", "label": "Seluruh Desktop", "state": "planner_ready"},
            {"key": "word", "label": "Word", "state": "planner_ready"},
            {"key": "excel", "label": "Excel", "state": "planner_ready"},
            {"key": "powerpoint", "label": "PowerPoint", "state": "planner_ready"},
            {"key": "autocad", "label": "AutoCAD", "state": "planner_ready"},
            {"key": "browser", "label": "Browser", "state": "planner_ready"},
            {"key": "files", "label": "File", "state": "planner_ready"},
            {"key": "terminal", "label": "Terminal", "state": "planner_ready"},
            {"key": "video", "label": "Video Studio", "state": "ready" if connected else "planner_ready"},
            {"key": "other", "label": "Aplikasi lain", "state": "planner_ready"},
        ],
        "application_shortcuts_only": True,
        "scope": "Semua aplikasi Windows setelah executor host tersambung; daftar aplikasi hanya shortcut konteks.",
        "boundary": (
            "Executor Windows tersambung. Semua aksi ditampilkan dan tindakan sensitif tetap meminta persetujuan."
            if connected else
            "AI dapat menyusun rencana. Kontrol mouse, keyboard, file, dan aplikasi Windows belum aktif sampai executor lokal dijalankan."
        ),
    }


@app.post("/api/desktop/plan")
async def desktop_agent_plan(payload: DesktopPlanRequest) -> dict:
    if not tutor_ai.enabled:
        raise HTTPException(503, "AI planner belum aktif. Nyalakan Ollama atau provider cloud.")
    try:
        result = await tutor_ai.desktop_task_plan(
            payload.instruction,
            payload.target_app,
            payload.workspace_hint,
            payload.quality_mode,
        )
    except RuntimeError as exc:
        raise HTTPException(503, str(exc)) from exc

    normalized = payload.instruction.lower()
    deterministic_permissions: list[str] = []
    risk_rank = {"low": 0, "medium": 1, "high": 2}
    risk_level = str(result.get("risk_level") or "low")
    permission_rules = [
        (("hapus", "delete", "remove"), "Konfirmasi target persis sebelum menghapus file atau data.", "high"),
        (("timpa", "overwrite", "ganti file"), "Konfirmasi sebelum menimpa file yang sudah ada.", "high"),
        (("kirim", "send", "email", "upload", "unggah", "publish"), "Konfirmasi penerima dan isi sebelum mengirim atau mempublikasikan.", "high"),
        (("beli", "purchase", "bayar", "payment"), "Konfirmasi nominal dan tujuan sebelum pembelian atau pembayaran.", "high"),
        (("password", "credential", "login", "akun"), "Jangan membaca atau mengubah kredensial tanpa persetujuan khusus.", "high"),
        (("admin", "administrator", "registry", "powershell", "terminal"), "Tampilkan perintah dan minta persetujuan sebelum eksekusi terminal berisiko.", "medium"),
    ]
    for keywords, message, rule_risk in permission_rules:
        requested = False
        for keyword in keywords:
            for match in re.finditer(re.escape(keyword), normalized):
                prefix = normalized[max(0, match.start() - 56):match.start()]
                negated = re.search(
                    r"\b(?:tanpa|jangan|tidak|hindari|dilarang)\b(?:(?!\b(?:tapi|namun|kecuali|lalu|kemudian)\b).){0,56}$",
                    prefix,
                )
                if not negated:
                    requested = True
                    break
            if requested:
                break
        if requested:
            deterministic_permissions.append(message)
            if risk_rank.get(rule_risk, 0) > risk_rank.get(risk_level, 0):
                risk_level = rule_risk
    merged_permissions = list(dict.fromkeys([
        *(str(item).strip() for item in result.get("permissions", []) if str(item).strip()),
        *deterministic_permissions,
    ]))
    execution: dict = {"actions": [], "verification_steps": [], "editable_outputs": []}
    execution_error = ""
    try:
        execution = await tutor_ai.desktop_execution_blueprint(
            result,
            payload.workspace_hint,
            payload.quality_mode,
        )
    except (RuntimeError, httpx.HTTPError) as exc:
        execution_error = str(exc)
    executor = desktop_executor.status()
    execution_validation = execution.get("validation") or {}
    blueprint_ready = (
        bool(execution_validation.get("ready"))
        if execution_validation
        else bool(execution.get("actions"))
    )
    result.update({
        "plan_id": str(uuid.uuid4()),
        "created_at": datetime.now(timezone.utc).isoformat(),
        "permissions": merged_permissions,
        "risk_level": risk_level,
        "executor_state": "ready" if executor.get("connected") and blueprint_ready else "plan_only",
        "can_execute": bool(executor.get("connected") and blueprint_ready),
        "execution_actions": execution.get("actions") or [],
        "execution_verification": execution.get("verification_steps") or [],
        "editable_outputs": execution.get("editable_outputs") or [],
        "execution_validation": execution_validation,
        "execution_provider": execution.get("_provider") or {},
        "execution_error": execution_error,
        "workspace_hint": payload.workspace_hint,
    })
    return result


@app.post("/api/desktop/execute")
async def desktop_agent_execute(payload: DesktopExecuteRequest) -> dict:
    status = desktop_executor.status()
    if not status.get("connected"):
        raise HTTPException(503, "Host executor Windows belum aktif.")
    protected_types = {"powershell", "office_com", "autocad_script", "run_process"}
    approved = set(payload.approved_action_ids)
    missing = [
        str(action.get("id") or "")
        for action in payload.actions
        if (
            bool(action.get("requires_confirmation"))
            or str(action.get("type") or "") in protected_types
        )
        and str(action.get("id") or "") not in approved
    ]
    if missing:
        raise HTTPException(409, f"Aksi sensitif belum disetujui: {', '.join(missing[:20])}")
    try:
        return await desktop_executor.submit(payload.model_dump())
    except RuntimeError as exc:
        raise HTTPException(503, str(exc)) from exc


@app.get("/api/desktop/jobs/{job_id}")
async def desktop_agent_job(job_id: str) -> dict:
    try:
        return await desktop_executor.job(job_id)
    except RuntimeError as exc:
        raise HTTPException(503, str(exc)) from exc


@app.post("/api/desktop/emergency-stop")
async def desktop_agent_stop(payload: DesktopStopRequest) -> dict:
    try:
        return await desktop_executor.stop(payload.job_id)
    except RuntimeError as exc:
        raise HTTPException(503, str(exc)) from exc


@app.get("/api/video/status")
def video_status() -> dict:
    executor = desktop_executor.status()
    tools = executor.get("tools") or {}
    return {
        "ready": bool(executor.get("connected") and tools.get("ffmpeg") and tools.get("ffprobe")),
        "executor_connected": bool(executor.get("connected")),
        "tools": tools,
        "output": {
            "resolution": "Adaptive 1080p",
            "supported_resolutions": ["1920x1080", "1080x1920", "1080x1080"],
            "orientation": "auto",
            "container": "MP4",
            "color_space": "Rec.709",
            "editable_project": True,
        },
        "provider_policy": {
            "allowed": list(settings.provider_allowlist),
            "frontier_escalation": False,
        },
        "message": executor.get("message") or "Pipeline video menunggu host executor.",
    }


@app.post("/api/video/projects")
async def create_video_project(
    file: UploadFile = File(...),
    style: str = Form(default="auto"),
    content_type: str = Form(default="auto"),
    aspect_ratio: str = Form(default="auto"),
    target_minutes: int = Form(default=12),
    instruction: str = Form(default=""),
) -> dict:
    extension = Path(file.filename or "").suffix.lower()
    if extension not in ALLOWED_VIDEO_EXTENSIONS:
        raise HTTPException(415, "Format video belum didukung. Gunakan MP4, MOV, MKV, AVI, MTS, WEBM, atau M4V.")
    if style not in VIDEO_STYLES:
        raise HTTPException(422, "Gaya color grade tidak dikenal.")
    if content_type not in VIDEO_CONTENT_TYPES:
        raise HTTPException(422, "Jenis konten tidak dikenal.")
    if aspect_ratio not in VIDEO_ASPECT_RATIOS:
        raise HTTPException(422, "Format output video tidak dikenal.")
    if not 1 <= target_minutes <= 180:
        raise HTTPException(422, "Target durasi harus 1–180 menit.")
    executor = desktop_executor.status()
    tools = executor.get("tools") or {}
    if not executor.get("connected"):
        raise HTTPException(503, "Host executor Windows belum aktif.")
    if not tools.get("ffmpeg") or not tools.get("ffprobe"):
        raise HTTPException(503, "FFmpeg/FFprobe belum siap pada host Windows.")

    project_id = str(uuid.uuid4())
    project_dir = settings.data_dir / "video" / project_id
    project_dir.mkdir(parents=True, exist_ok=False)
    source_path = project_dir / f"source{extension}"
    max_bytes = settings.video_max_upload_gb * 1024**3
    written = 0
    try:
        with source_path.open("wb") as destination:
            while chunk := await file.read(4 * 1024 * 1024):
                written += len(chunk)
                if written > max_bytes:
                    raise HTTPException(413, f"Footage melebihi batas lokal {settings.video_max_upload_gb} GB.")
                destination.write(chunk)
    except Exception:
        if source_path.exists():
            source_path.unlink()
        try:
            project_dir.rmdir()
        except OSError:
            pass
        raise
    finally:
        await file.close()

    manifest = {
        "project_id": project_id,
        "original_filename": file.filename or source_path.name,
        "source_relative_path": f"video/{project_id}/{source_path.name}",
        "size_bytes": written,
        "style": style,
        "content_type": content_type,
        "aspect_ratio": aspect_ratio,
        "target_minutes": target_minutes,
        "instruction": instruction,
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    (project_dir / "project.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    try:
        job = await desktop_executor.submit_video(manifest)
    except RuntimeError as exc:
        raise HTTPException(503, str(exc)) from exc
    return {"project": manifest, "job": job}


@app.get("/api/video/artifacts/{project_id}/{filename}")
def video_artifact(project_id: str, filename: str) -> FileResponse:
    if not re.fullmatch(r"[0-9a-f-]{36}", project_id, flags=re.IGNORECASE):
        raise HTTPException(404, "Project video tidak ditemukan.")
    safe_name = Path(filename).name
    if safe_name != filename:
        raise HTTPException(404, "Artifact tidak ditemukan.")
    path = settings.data_dir / "video" / project_id / "output" / safe_name
    if not path.exists() or not path.is_file():
        raise HTTPException(404, "Artifact belum tersedia.")
    return FileResponse(path, filename=safe_name)


@app.get("/api/profile")
def get_profile() -> dict:
    return _public_profile(db.profile(settings.default_profile_id))


@app.patch("/api/profile")
def update_profile(payload: ProfileUpdate) -> dict:
    return _public_profile(db.update_profile(settings.default_profile_id, payload.model_dump()))


def _public_profile(profile: dict) -> dict:
    public = dict(profile)
    filename = public.pop("avatar_filename", None)
    public["avatar_url"] = f"/api/profile/photo?v={public.get('updated_at', '')}" if filename else None
    return public


def _profile_photo_path(filename: str) -> Path:
    if not filename or Path(filename).name != filename:
        raise HTTPException(404, "Foto profil tidak ditemukan.")
    root = PROFILE_PHOTO_DIR.resolve()
    path = (root / filename).resolve()
    if path.parent != root:
        raise HTTPException(404, "Foto profil tidak ditemukan.")
    return path


def _profile_photo_format(content: bytes) -> tuple[str, str] | None:
    if content.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png", "image/png"
    if content.startswith(b"\xff\xd8\xff"):
        return ".jpg", "image/jpeg"
    if len(content) >= 12 and content[:4] == b"RIFF" and content[8:12] == b"WEBP":
        return ".webp", "image/webp"
    return None


def _remove_profile_photo(filename: str | None) -> None:
    if not filename:
        return
    try:
        path = _profile_photo_path(filename)
        if path.exists():
            path.unlink()
    except (HTTPException, OSError):
        pass


@app.get("/api/profile/photo", include_in_schema=False)
def profile_photo() -> FileResponse:
    profile = db.profile(settings.default_profile_id)
    filename = profile.get("avatar_filename")
    if not filename:
        raise HTTPException(404, "Foto profil belum dipasang.")
    path = _profile_photo_path(filename)
    if not path.is_file():
        raise HTTPException(404, "File foto profil tidak ditemukan.")
    media_type = {".png": "image/png", ".jpg": "image/jpeg", ".webp": "image/webp"}.get(path.suffix.lower(), "application/octet-stream")
    return FileResponse(path, media_type=media_type, headers={"Cache-Control": "private, max-age=31536000, immutable"})


@app.post("/api/profile/photo")
async def upload_profile_photo(file: UploadFile = File(...)) -> dict:
    declared_mime = (file.content_type or "").lower()
    if declared_mime not in ALLOWED_IMAGE_TYPES:
        raise HTTPException(415, "Gunakan foto JPG, PNG, atau WEBP.")
    content = await file.read(MAX_PROFILE_PHOTO_BYTES + 1)
    if not content:
        raise HTTPException(400, "File foto kosong.")
    if len(content) > MAX_PROFILE_PHOTO_BYTES:
        raise HTTPException(413, "Ukuran foto profil maksimal 5 MB.")
    detected = _profile_photo_format(content)
    if not detected:
        raise HTTPException(415, "Isi file bukan gambar JPG, PNG, atau WEBP yang valid.")
    suffix, _ = detected
    PROFILE_PHOTO_DIR.mkdir(parents=True, exist_ok=True)
    current = db.profile(settings.default_profile_id)
    stored_name = f"profile-{settings.default_profile_id}-{uuid.uuid4().hex}{suffix}"
    stored_path = _profile_photo_path(stored_name)
    stored_path.write_bytes(content)
    try:
        updated = db.set_profile_avatar(settings.default_profile_id, stored_name)
    except Exception:
        stored_path.unlink(missing_ok=True)
        raise
    _remove_profile_photo(current.get("avatar_filename"))
    return _public_profile(updated)


@app.delete("/api/profile/photo")
def delete_profile_photo() -> dict:
    current = db.profile(settings.default_profile_id)
    db.set_profile_avatar(settings.default_profile_id, None)
    updated = db.update_profile(settings.default_profile_id, {
        "avatar_zoom": 1.0,
        "avatar_position_x": 0.0,
        "avatar_position_y": 0.0,
    })
    _remove_profile_photo(current.get("avatar_filename"))
    return _public_profile(updated)


@app.get("/api/subjects")
def subjects() -> list[dict]:
    return db.list_subjects(settings.default_profile_id)


@app.get("/api/topics")
def topics(subject: str | None = None) -> list[dict]:
    return db.list_topics(settings.default_profile_id, subject)


@app.get("/api/topics/{topic_id}")
def topic(topic_id: int) -> dict:
    try:
        return db.get_topic(topic_id, settings.default_profile_id)
    except KeyError as exc:
        raise HTTPException(404, str(exc)) from exc


@app.get("/api/topics/{topic_id}/resources")
def topic_resources(topic_id: int) -> dict:
    try:
        item = db.get_topic(topic_id, settings.default_profile_id)
    except KeyError as exc:
        raise HTTPException(404, str(exc)) from exc
    resources = []
    seen_urls: set[str] = set()
    topic_sources = item.get("sources") or [{
        "provider": item.get("source_provider") or "Sumber resmi",
        "label": "Materi utama",
        "url": item["source_url"],
        "role": "utama",
    }]
    for source in topic_sources:
        url = str(source.get("url") or "").strip()
        if not url or url in seen_urls:
            continue
        seen_urls.add(url)
        resources.append({
            "kind": "source",
            "provider": source.get("provider") or "Sumber resmi",
            "role": source.get("role") or "pendamping",
            "label": source.get("label") or source.get("provider") or "Sumber resmi",
            "url": url,
        })
    if item["visualizer_url"]:
        resources.append({
            "kind": item["visualizer"],
            "label": "Buka simulasi" if item["visualizer"] == "phet" else "Buka visualisasi",
            "url": item["visualizer_url"],
        })
    resources.append({"kind": "method", "label": "Kerjakan di kertas sebelum meminta hint", "url": ""})
    return {"topic": item, "resources": resources}


@app.get("/api/topics/{topic_id}/learning")
def topic_learning(topic_id: int) -> dict:
    try:
        item = db.get_topic(topic_id, settings.default_profile_id)
    except KeyError as exc:
        raise HTTPException(404, str(exc)) from exc
    reference = load_note_reference(item["slug"])
    return {
        "topic": item,
        "room": build_learning_room(item, reference),
        "checkpoint": db.learning_checkpoint(settings.default_profile_id, topic_id),
    }


@app.put("/api/topics/{topic_id}/learning/checkpoint")
def save_topic_learning_checkpoint(topic_id: int, payload: LearningCheckpointUpdate) -> dict:
    try:
        db.get_topic(topic_id, settings.default_profile_id)
    except KeyError as exc:
        raise HTTPException(404, str(exc)) from exc
    return db.save_learning_checkpoint(
        settings.default_profile_id,
        topic_id,
        payload.subchapter_index,
        payload.stage,
        payload.completed_subchapters,
    )


def _annotate_trusted(videos: list[dict]) -> list[dict]:
    """Tandai video tersimpan yang berasal dari channel pilihan JUL.CO."""
    for video in videos:
        channel = trusted_channel_for(str(video.get("channel_id") or ""), str(video.get("channel") or ""))
        video["trusted_channel"] = bool(channel)
        video["channel_kind"] = str((channel or {}).get("kind") or "")
    return videos


@app.get("/api/topics/{topic_id}/learning/videos")
async def topic_learning_videos(topic_id: int, subchapter_index: int = 0) -> dict:
    try:
        item = db.get_topic(topic_id, settings.default_profile_id)
    except KeyError as exc:
        raise HTTPException(404, str(exc)) from exc
    room = build_learning_room(item, load_note_reference(item["slug"]))
    subchapters = room.get("subchapters") or []
    topic_cache = db.get_topic_videos(topic_id, -1)
    if topic_cache:
        return {
            "mode": "cached",
            "recommendations": _annotate_trusted(topic_cache),
            "message": "Video pembelajaran Bahasa Indonesia yang sudah tersimpan untuk materi ini.",
        }
    if subchapter_index < 0 or subchapter_index >= len(subchapters):
        raise HTTPException(404, "Subbab tidak ditemukan.")
    subchapter = subchapters[subchapter_index]
    cached = db.get_topic_videos(topic_id, subchapter_index)
    if cached:
        return {
            "mode": "cached",
            "recommendations": _annotate_trusted(cached),
            "message": "Video pembelajaran Bahasa Indonesia yang sudah tersimpan untuk subbab ini.",
        }
    fallback = video_search_fallbacks(item, subchapter)
    try:
        search_result = await asyncio.to_thread(search_youtube_learning_videos, item, subchapter)
    except Exception:
        search_result = {"queries": [], "candidates": [], "errors": ["youtube_search_failed"]}
    candidates = search_result.get("candidates") or []
    if not candidates:
        return {
            **fallback,
            "message": (
                "YouTube sedang membatasi pengecekan video dari server ini; coba lagi nanti. Pencarian terarah tetap tersedia."
                if search_result.get("rate_limited")
                else "Belum ada video dari channel berkualitas (minimal 10 ribu subscriber) yang cocok; pencarian terarah tetap tersedia."
            ),
        }
    if tutor_ai.enabled:
        try:
            preferred = prefer_trusted_candidates(candidates, item, subchapter)
            if not preferred:
                return {
                    **fallback,
                    "message": "Belum ada video yang judulnya benar-benar cocok dengan subbab ini; pencarian terarah tetap tersedia.",
                }
            result = await tutor_ai.rank_learning_video_candidates(item, subchapter, preferred)
            return {
                **result,
                "message": (
                    f"AI menilai {len(candidates)} kandidat aktif yang dikonfirmasi YouTube. "
                    "kecocokan isi dinilai dari metadata dan tetap bisa kamu cek sebelum belajar."
                ),
            }
        except RuntimeError:
            pass
    recommendations = []
    matching = prefer_trusted_candidates(candidates, item, subchapter)
    if not matching:
        return {
            **fallback,
            "message": "Belum ada video yang judulnya benar-benar cocok dengan materi ini; pencarian terarah tetap tersedia tanpa link karangan.",
        }
    scored = sorted(
        matching,
        key=lambda c: _candidate_score(c, item, subchapter),
        reverse=True,
    )
    for candidate in scored[:3]:
        recommendations.append({
            **candidate,
            "reason": "Dipilih dari hasil aktual berdasarkan kecocokan judul, kelas, durasi, dan metadata.",
            "level_fit": str(item.get("grade") or item.get("level") or "Materi aktif"),
            "verified": True,
            "selection": "metadata_fallback",
        })
    if not recommendations:
        return {
            **fallback,
            "message": "Kandidat aktual belum cukup; pencarian terarah tetap tersedia tanpa link karangan.",
        }
    return {
        "mode": "youtube_ranked",
        "query_strategy": "Peringkat metadata dipakai karena AI kurator sedang tidak tersedia.",
        "recommendations": recommendations,
        "candidate_count": len(candidates),
        "message": "URL video dikonfirmasi aktif oleh YouTube; peringkat sementara memakai metadata yang tersedia.",
    }


async def _generate_adaptive_question(
    topic_item: dict,
    mode: str = "fresh",
    focus: str = "",
    difficulty: int | None = None,
    avoid_question_id: int | None = None,
) -> dict:
    attempts = db.topic_attempts(settings.default_profile_id, int(topic_item["id"]))
    existing = db.topic_questions(int(topic_item["id"]), include_answers=True)
    if avoid_question_id:
        existing.sort(key=lambda item: item["id"] != avoid_question_id)
    reference = load_note_reference(topic_item["slug"])
    generated = await tutor_ai.generate_question(
        topic_item,
        attempts,
        existing,
        reference,
        mode=mode,
        focus=focus,
        difficulty=difficulty,
    )
    metadata = {
        "model": tutor_ai.model,
        "provider": tutor_ai.provider,
        "mode": mode,
        "concept": generated.pop("concept"),
        "verification": generated.pop("verification"),
        "independent_review": generated.pop("review", {}),
        "validator_audit": generated.pop("validator_audit", {}),
        "evidence": generated.pop("evidence", {}),
        "sources": generated.pop("_sources", []),
        "research": generated.pop("_research", {}),
        "focus": focus,
    }
    return db.save_generated_question(int(topic_item["id"]), generated, metadata)


@app.post("/api/sessions")
async def create_session(payload: SessionCreate) -> dict:
    try:
        topic_item = db.get_topic(payload.topic_id, settings.default_profile_id)
        available = db.topic_questions(payload.topic_id)
        if not available:
            if not tutor_ai.enabled:
                raise HTTPException(
                    503,
                    "Kursus ini memakai latihan dinamis. Aktifkan API model AI terlebih dahulu.",
                )
            await _generate_adaptive_question(topic_item, mode="fresh")
        session = db.create_session(settings.default_profile_id, payload.topic_id, payload.mode)
        session["question"] = db.next_question(settings.default_profile_id, payload.topic_id)
        return session
    except KeyError as exc:
        raise HTTPException(404, str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(503, f"Sesi belum bisa disiapkan: {exc}") from exc


@app.get("/api/sessions/{session_id}/resume")
async def resume_session(session_id: int) -> dict:
    try:
        session = db.get_session(session_id, settings.default_profile_id)
        if session["status"] != "active":
            raise HTTPException(409, "Sesi ini sudah selesai. Mulai sesi baru dari topik yang sama.")
        available = db.topic_questions(int(session["topic_id"]))
        if not available:
            topic_item = db.get_topic(int(session["topic_id"]), settings.default_profile_id)
            if not tutor_ai.enabled:
                raise HTTPException(503, "Topik ini belum memiliki soal pembuka.")
            await _generate_adaptive_question(topic_item, mode="fresh")
        session["question"] = db.next_question(
            settings.default_profile_id, int(session["topic_id"])
        )
        return session
    except KeyError as exc:
        raise HTTPException(404, str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(503, f"Sesi belum bisa dilanjutkan: {exc}") from exc


@app.post("/api/sessions/{session_id}/complete")
async def complete_session(session_id: int) -> dict:
    try:
        result = db.complete_session(session_id)
    except KeyError as exc:
        raise HTTPException(404, str(exc)) from exc
    sync = await dispatch_learning_event("session.completed", result)
    return {**result, "sync": sync}


@app.post("/api/sessions/{session_id}/finish-and-export")
async def finish_and_export_session(session_id: int) -> dict:
    try:
        session = db.complete_session(session_id)
        topic_item = db.get_topic(int(session["topic_id"]), settings.default_profile_id)
    except KeyError as exc:
        raise HTTPException(404, str(exc)) from exc
    attempts = db.topic_attempts(settings.default_profile_id, int(session["topic_id"]))
    questions = db.topic_questions(int(session["topic_id"]), include_answers=True)
    reference = load_note_reference(topic_item["slug"])
    ai_insights = await tutor_ai.generate_note_insights(topic_item, attempts, questions, reference)
    content = build_complete_note(topic_item, attempts, questions, ai_insights)
    title_slug = f"{topic_item['subject_slug']}-{topic_item['slug']}-catatan-lengkap"
    path = write_notebooklm_pack(title_slug, content)
    note = db.save_note(
        settings.default_profile_id,
        int(session["topic_id"]),
        f"{topic_item['subject_name']} — {topic_item['title']}",
        content,
        "complete-learning-note",
        str(path),
    )
    session_sync = await dispatch_learning_event("session.completed", session)
    note_sync = await dispatch_learning_event("note.exported", {
        "note_id": note["id"], "topic_id": session["topic_id"], "title": note["title"],
        "content": content, "export_path": str(path),
    })
    return {
        "session": session,
        "note": note,
        "download_url": f"/api/exports/{path.name}",
        "sync": {"session": session_sync, "note": note_sync},
    }


@app.get("/api/topics/{topic_id}/next-question")
def next_question(topic_id: int) -> dict:
    try:
        return db.next_question(settings.default_profile_id, topic_id)
    except KeyError as exc:
        raise HTTPException(404, str(exc)) from exc


@app.post("/api/topics/{topic_id}/questions/generate")
async def generate_question(topic_id: int, payload: QuestionGenerate) -> dict:
    try:
        topic_item = db.get_topic(topic_id, settings.default_profile_id)
        return await _generate_adaptive_question(
            topic_item,
            mode=payload.mode,
            focus=payload.focus or "",
            difficulty=payload.difficulty,
            avoid_question_id=payload.avoid_question_id,
        )
    except KeyError as exc:
        raise HTTPException(404, str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(503, str(exc)) from exc


async def _submit_attempt(
    question_id: int,
    answer: str,
    session_id: int | None,
    source: str,
    image_bytes: bytes | None = None,
    image_mime: str = "image/jpeg",
    image_path: str | None = None,
) -> dict:
    try:
        question = db.get_question(question_id, include_answer=True)
        topic_item = db.get_topic(int(question["topic_id"]), settings.default_profile_id)
    except KeyError as exc:
        raise HTTPException(404, str(exc)) from exc

    analysis = await tutor_ai.analyze_submission(topic_item, question, answer, image_bytes, image_mime)
    public_analysis = {
        "correct": analysis["correct"],
        "score": analysis["score"],
        "error_type": analysis["error_type"],
        "error_location": analysis["error_location"],
        "feedback": analysis["feedback"],
        "transcription": analysis.get("transcription", answer),
        "mode": analysis.get("mode", "ai"),
        "validation": analysis.get("validation"),
        "vision": analysis.get("vision"),
        "verification": analysis.get("verification"),
    }
    if analysis.get("mode") == "blocked":
        return {
            "attempt": {
                "id": None,
                "mastery": float(topic_item.get("mastery", 0)),
                "recorded": False,
            },
            "analysis": public_analysis,
            "next_hint_level": None,
            "sync": {"status": "skipped", "reason": "unreadable_evidence"},
        }

    status = "correct" if analysis["correct"] else "needs_revision"
    attempt = db.record_attempt(
        profile_id=settings.default_profile_id,
        question_id=question_id,
        answer=analysis.get("transcription") or answer,
        status=status,
        score=float(analysis["score"]),
        error_type=analysis["error_type"],
        feedback=analysis["feedback"],
        reasoning_summary=analysis["reasoning_summary"],
        analysis_json=json.dumps(analysis, ensure_ascii=False),
        session_id=session_id,
        image_path=image_path,
        source=source,
    )
    sync_payload = {
        "attempt_id": attempt["id"],
        "topic_id": attempt["topic_id"],
        "score": attempt["score"],
        "error_type": attempt["error_type"],
        "created_at": attempt["created_at"],
    }
    sync = await dispatch_learning_event("attempt.created", sync_payload)
    return {
        "attempt": attempt,
        "analysis": public_analysis,
        "next_hint_level": 1 if not analysis["correct"] else None,
        "sync": sync,
    }


@app.post("/api/attempts")
async def submit_attempt(payload: AttemptCreate) -> dict:
    return await _submit_attempt(payload.question_id, payload.answer, payload.session_id, payload.source)


@app.post("/api/attempts/image")
async def submit_image_attempt(
    question_id: int = Form(...),
    session_id: int | None = Form(default=None),
    answer: str = Form(default=""),
    file: UploadFile = File(...),
) -> dict:
    mime = (file.content_type or "").lower()
    if mime not in ALLOWED_IMAGE_TYPES:
        raise HTTPException(415, "Gunakan gambar JPG, PNG, atau WEBP agar dapat diverifikasi model vision.")
    content = await file.read(MAX_IMAGE_BYTES + 1)
    if len(content) > MAX_IMAGE_BYTES:
        raise HTTPException(413, "Ukuran foto maksimal 12 MB.")
    suffix = Path(file.filename or "answer.jpg").suffix.lower() or ".jpg"
    stored_name = f"{uuid.uuid4().hex}{suffix}"
    stored_path = settings.uploads_dir / stored_name
    stored_path.write_bytes(content)
    return await _submit_attempt(
        question_id,
        answer,
        session_id,
        "image",
        image_bytes=content,
        image_mime=mime,
        image_path=str(stored_path),
    )


@app.post("/api/hints")
def reveal_hint(payload: HintRequest) -> dict:
    try:
        attempt = db.increment_hint(payload.attempt_id)
    except KeyError as exc:
        raise HTTPException(404, str(exc)) from exc
    level = int(attempt["hint_level"])
    try:
        analysis = json.loads(attempt.get("analysis_json") or "{}")
    except json.JSONDecodeError:
        analysis = {}
    hints = analysis.get("hints") or [
        f"Periksa kembali: {attempt['reasoning_summary']}",
        f"Pikirkan konsep inti pada topik {attempt['topic_title']}.",
        "Coba soal analog dengan angka lebih sederhana.",
        f"Solusi lengkap: {attempt['solution']} Jawaban akhir: {attempt['expected_answer']}.",
    ]
    return {
        "attempt_id": attempt["id"],
        "level": level,
        "hint": hints[level - 1],
        "is_full_solution": level == 4,
        "can_request_more": level < 4,
    }


@app.post("/api/teachback")
async def teachback(payload: TeachBackCreate) -> dict:
    try:
        topic_item = db.get_topic(payload.topic_id, settings.default_profile_id)
    except KeyError as exc:
        raise HTTPException(404, str(exc)) from exc
    result = await tutor_ai.analyze_teachback(topic_item, payload.explanation)
    saved = db.save_teachback(
        settings.default_profile_id,
        payload.topic_id,
        payload.explanation,
        float(result["score"]),
        result["feedback"],
        result["missing_concepts"],
    )
    sync = await dispatch_learning_event("teachback.created", {
        "teachback_id": saved["id"], "topic_id": payload.topic_id, "score": result["score"]
    })
    return {"teachback": saved, "analysis": result, "sync": sync}


@app.get("/api/reviews/due")
def due_reviews(limit: int = 20) -> list[dict]:
    return db.due_reviews(settings.default_profile_id, min(max(limit, 1), 100))


@app.get("/api/dashboard")
def dashboard() -> dict:
    return db.dashboard(settings.default_profile_id)


@app.post("/api/activity/heartbeat")
def activity_heartbeat(payload: ActivityHeartbeat) -> dict:
    """Catat detik belajar aktif; menjadi sumber angka kartu Target Harian."""
    total = db.add_study_seconds(settings.default_profile_id, payload.seconds)
    goal = int(db.profile(settings.default_profile_id).get("daily_goal_minutes") or 35)
    return {"seconds_today": total, "minutes_today": total // 60, "goal_minutes": goal}


@app.get("/api/assistant/history")
def assistant_history(limit: int = 30) -> list[dict]:
    return db.assistant_history(settings.default_profile_id, min(max(limit, 1), 100))


@app.post("/api/assistant/messages")
async def assistant_message(payload: AssistantMessage) -> dict:
    return await _assistant_message(payload)


@app.post("/api/assistant/messages/stream")
async def assistant_message_stream(payload: AssistantMessage) -> StreamingResponse:
    """Jawaban dikirim selagi ditulis; hasil akhirnya sama dengan /api/assistant/messages."""
    queue: asyncio.Queue = asyncio.Queue()

    def sink(text: str) -> None:
        queue.put_nowait({"delta": text})

    async def run() -> None:
        try:
            queue.put_nowait({"done": await _assistant_message(payload, stream_sink=sink)})
        except HTTPException as exc:
            queue.put_nowait({"error": str(exc.detail)})
        except Exception as exc:  # noqa: BLE001 - klien butuh alasan, bukan koneksi yang menggantung
            queue.put_nowait({"error": str(exc)})

    async def events():
        task = asyncio.create_task(run())
        try:
            while True:
                item = await queue.get()
                yield f"data: {json.dumps(item, ensure_ascii=False)}\n\n"
                if "done" in item or "error" in item:
                    break
        finally:
            if not task.done():
                task.cancel()

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


async def _assistant_message(
    payload: AssistantMessage,
    attachment_context: dict | None = None,
    attachment_metadata: dict | None = None,
    stream_sink=None,
) -> dict:
    topic_item: dict | None = None
    current_question: dict | None = None
    attempts: list[dict] = []
    if payload.topic_id:
        try:
            topic_item = db.get_topic(payload.topic_id, settings.default_profile_id)
            attempts = db.topic_attempts(settings.default_profile_id, payload.topic_id)
        except KeyError as exc:
            raise HTTPException(404, str(exc)) from exc
    if payload.question_id:
        try:
            current_question = db.get_question(payload.question_id, include_answer=False)
        except KeyError:
            current_question = None

    tool_started = time.perf_counter()
    tool_context = await build_assistant_tool_context(
        payload.message,
        str((topic_item or {}).get("subject_slug", "")),
    )
    tool_seconds = time.perf_counter() - tool_started
    if not tutor_ai.enabled and not tool_context["results"]:
        raise HTTPException(
            503,
            "AI Assistant belum aktif. Validator lokal tetap tersedia; isi DEEPSEEK_API_KEY atau OPENAI_API_KEY untuk percakapan bebas.",
        )

    user_content = payload.message
    if attachment_metadata:
        user_content = f"{payload.message}\n\n📎 {attachment_metadata['filename']}"
    db.save_assistant_message(
        settings.default_profile_id,
        "user",
        user_content,
        payload.topic_id,
        metadata={"attachment": attachment_metadata} if attachment_metadata else None,
    )
    history = db.assistant_history(settings.default_profile_id, 20)
    if not tutor_ai.enabled:
        reply = format_assistant_tool_reply(tool_context)
        saved = db.save_assistant_message(
            settings.default_profile_id,
            "assistant",
            reply,
            payload.topic_id,
            "none",
            {"deterministic_tools": tool_context},
        )
        return {
            "message": saved,
            "action": "none",
            "question": None,
            "note": None,
            "sources": [
                {"title": "PubChem", "url": item["source_url"], "domain": "pubchem.ncbi.nlm.nih.gov"}
                for item in tool_context["results"]
                if item.get("kind") == "pubchem" and item.get("source_url")
            ],
            "research": {"used": False, "mode": "deterministic"},
            "deterministic_tools": tool_context,
            "attachment": attachment_metadata,
        }

    learning_context = {
        "profile": db.profile(settings.default_profile_id),
        "dashboard": db.dashboard(settings.default_profile_id),
        "active_topic": topic_item,
        "active_question": current_question,
        "recent_attempts": [
            {
                "prompt": item["prompt"],
                "answer": item["answer"],
                "score": item["score"],
                "error_type": item["error_type"],
                "feedback": item["feedback"],
            }
            for item in attempts[:10]
        ],
    }
    learning_context["deterministic_tools"] = tool_context
    # Kutipan asli buku pelajaran (judul + halaman) supaya penjelasan tutor bersandar pada buku.
    evidence_started = time.perf_counter()
    try:
        # Batas waktu: kalau Ollama sedang sibuk (mis. membuat ringkasan), tutor tetap menjawab tanpa kutipan.
        evidence_started = time.perf_counter()
        learning_context["book_evidence"] = await asyncio.wait_for(book_evidence(payload.message, payload.topic_id), timeout=12)
        evidence_seconds = time.perf_counter() - evidence_started
    except Exception:  # noqa: BLE001 - kutipan buku bersifat tambahan; tutor tetap menjawab tanpanya
        learning_context["book_evidence"] = []
        evidence_seconds = time.perf_counter() - evidence_started
    if attachment_context:
        learning_context["attachment"] = attachment_context
    model_started = time.perf_counter()
    try:
        result = await tutor_ai.assistant_reply(payload.message, learning_context, history, stream_sink=stream_sink)
    except RuntimeError as exc:
        raise HTTPException(503, str(exc)) from exc
    logger.info(
        "assistant turn: alat %.1fs, kutipan buku %.1fs, model %.1fs (rute %s)",
        tool_seconds,
        evidence_seconds,
        time.perf_counter() - model_started,
        (result.get("_provider") or {}).get("route", "?"),
    )

    sources = list(result.get("_sources", []))
    if (result.get("_provider") or {}).get("name") != "local-dialogue":
        sources.extend(
            {
                "title": f"{item['book']} · hal. {item['page_start']}",
                "url": f"/api/library/books/file/{quote(item['file'])}#page={item['page_start']}",
                "domain": "buku resmi",
            }
            for item in learning_context.get("book_evidence", [])
        )
    research = result.get("_research", {})
    verification = result.get("_verification", {})
    generated_question = None
    note_result = None
    if result["action"] in {"generate_question", "refresh_question"} and topic_item:
        try:
            generated_question = await _generate_adaptive_question(
                topic_item,
                mode=result["question_mode"],
                focus=result["focus"],
                avoid_question_id=payload.question_id if result["action"] == "refresh_question" else None,
            )
        except RuntimeError as exc:
            result["reply"] += f"\n\nGue belum berhasil membuat soalnya: {exc}"
    elif result["action"] == "create_note" and topic_item:
        topic_questions = db.topic_questions(int(topic_item["id"]), include_answers=True)
        reference = load_note_reference(topic_item["slug"])
        insights = await tutor_ai.generate_note_insights(topic_item, attempts, topic_questions, reference)
        content = build_complete_note(topic_item, attempts, topic_questions, insights)
        title_slug = f"{topic_item['subject_slug']}-{topic_item['slug']}-catatan-lengkap"
        path = write_notebooklm_pack(title_slug, content)
        note_item = db.save_note(
            settings.default_profile_id,
            int(topic_item["id"]),
            f"{topic_item['subject_name']} — {topic_item['title']}",
            content,
            "assistant-generated-note",
            str(path),
        )
        note_result = {"note": note_item, "download_url": f"/api/exports/{path.name}"}

    saved = db.save_assistant_message(
        settings.default_profile_id,
        "assistant",
        result["reply"],
        payload.topic_id,
        result["action"],
        {
            "focus": result["focus"],
            "action_reason": result["action_reason"],
            "sources": sources,
            "research": research,
            "verification": verification,
            "attachment": attachment_metadata,
            "provider": result.get("_provider", {}),
        },
    )
    return {
        "message": saved,
        "action": result["action"],
        "question": generated_question,
        "note": note_result,
        "sources": sources,
        "research": research,
        "verification": verification,
        "attachment": attachment_metadata,
        "provider": result.get("_provider", {}),
    }


@app.post("/api/assistant/messages/file")
async def assistant_message_file(
    file: UploadFile = File(...),
    message: str = Form(default=""),
    topic_id: int | None = Form(default=None),
    question_id: int | None = Form(default=None),
    session_id: int | None = Form(default=None),
) -> dict:
    clean_name = Path(file.filename or "lampiran").name[:180]
    extension = Path(clean_name).suffix.lower()
    mime = ASSISTANT_EXTENSION_MIMES.get(extension, (file.content_type or "").lower())
    if mime not in ALLOWED_ASSISTANT_FILE_TYPES:
        raise HTTPException(415, "Lampiran chat hanya menerima JPG, PNG, WEBP, PDF, DOCX, PPTX, atau HTML.")
    content = await file.read(MAX_ASSISTANT_FILE_BYTES + 1)
    if not content:
        raise HTTPException(422, "File lampiran kosong.")
    if len(content) > MAX_ASSISTANT_FILE_BYTES:
        raise HTTPException(413, "Ukuran lampiran chat maksimal 20 MB.")
    if mime.startswith("image/") and len(content) > MAX_IMAGE_BYTES:
        raise HTTPException(413, "Ukuran gambar maksimal 12 MB.")
    try:
        attachment_context = await build_attachment_context(
            filename=clean_name,
            mime_type=mime,
            data=content,
            tutor=tutor_ai,
        )
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(503, str(exc)) from exc

    suffix = extension or {
        "image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp",
        "application/pdf": ".pdf", DOCX_MIME: ".docx", PPTX_MIME: ".pptx",
        "text/html": ".html", "application/xhtml+xml": ".html",
    }[mime]
    stored_path = settings.uploads_dir / f"assistant-{uuid.uuid4().hex}{suffix}"
    stored_path.write_bytes(content)
    attachment_metadata = public_attachment_metadata(attachment_context, str(stored_path))
    prompt = message.strip() or "Analisis lampiran ini dan bantu saya memahaminya langkah demi langkah."
    payload = AssistantMessage(
        message=prompt,
        topic_id=topic_id,
        question_id=question_id,
        session_id=session_id,
    )
    return await _assistant_message(payload, attachment_context, attachment_metadata)


@app.get("/api/assistant/messages/{message_id}/export")
def export_assistant_message(message_id: int, format: str = "pdf") -> FileResponse:
    try:
        message_item = db.get_assistant_message(message_id, settings.default_profile_id)
    except KeyError as exc:
        raise HTTPException(404, "Pesan AI tidak ditemukan.") from exc
    if message_item["role"] != "assistant":
        raise HTTPException(422, "Hanya jawaban AI yang dapat diekspor.")
    metadata = message_item.get("metadata") or {}
    topic_title = message_item.get("topic_title")
    title = f"AI Tutor - {topic_title}" if topic_title else "Jawaban AI Tutor"
    try:
        artifact = export_learning_content(
            settings.exports_dir,
            title,
            message_item["content"],
            format,
            metadata.get("sources") or [],
        )
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(500, str(exc)) from exc
    return FileResponse(artifact.path, media_type=artifact.media_type, filename=artifact.filename)


@app.post("/api/artifacts")
def create_artifact(payload: ArtifactCreate) -> dict:
    """Create a real local Office/PDF/HTML artifact for TypingMind tools."""
    try:
        artifact = export_learning_content(
            settings.exports_dir,
            payload.title,
            payload.content,
            payload.output_format,
            payload.sources,
        )
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(500, str(exc)) from exc
    return {
        "created": True,
        "title": payload.title,
        "format": payload.output_format,
        "filename": artifact.filename,
        "size_bytes": artifact.path.stat().st_size,
        "download_url": f"http://localhost:8000/api/exports/{artifact.filename}",
    }


@app.get("/api/notes")
def notes(limit: int = 50) -> list[dict]:
    return db.list_notes(settings.default_profile_id, min(max(limit, 1), 100))


@app.get("/api/notes/{note_id}/export")
def export_note_file(note_id: int, format: str = "pdf") -> FileResponse:
    try:
        note_item = db.get_note(note_id, settings.default_profile_id)
    except KeyError as exc:
        raise HTTPException(404, "Catatan tidak ditemukan.") from exc
    try:
        artifact = export_learning_content(
            settings.exports_dir,
            note_item["title"],
            note_item["content"],
            format,
        )
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(500, str(exc)) from exc
    return FileResponse(artifact.path, media_type=artifact.media_type, filename=artifact.filename)


@app.get("/api/validators/status")
def validators_status() -> dict:
    return validator_status()


@app.post("/api/validators/physics/convert")
def physics_convert(payload: QuantityConvert) -> dict:
    try:
        return convert_quantity(payload.value, payload.from_unit, payload.to_unit)
    except (ValueError, RuntimeError) as exc:
        raise HTTPException(422, str(exc)) from exc


@app.post("/api/validators/chemistry/balance")
def chemistry_balance(payload: ChemicalBalance) -> dict:
    try:
        return balance_equation(payload.equation)
    except (ValueError, RuntimeError) as exc:
        raise HTTPException(422, str(exc)) from exc


@app.get("/api/validators/chemistry/compound")
async def chemistry_compound(query: str) -> dict:
    try:
        return await lookup_pubchem(query)
    except KeyError as exc:
        raise HTTPException(404, str(exc)) from exc
    except (ValueError, httpx.HTTPError) as exc:
        raise HTTPException(502, f"PubChem belum dapat dihubungi: {exc}") from exc


@app.post("/api/validators/chemistry/molecule")
def chemistry_molecule(payload: MoleculeAnalyze) -> dict:
    try:
        return analyze_molecule(payload.smiles)
    except (ValueError, RuntimeError) as exc:
        raise HTTPException(422, str(exc)) from exc


@app.get("/api/notes/{note_id}")
def note(note_id: int) -> dict:
    try:
        item = db.get_note(note_id, settings.default_profile_id)
    except KeyError as exc:
        raise HTTPException(404, str(exc)) from exc
    export_path = item.get("export_path")
    item["download_url"] = f"/api/exports/{Path(export_path).name}" if export_path else None
    return item


@app.post("/api/topics/{topic_id}/export")
async def export_topic(topic_id: int) -> dict:
    try:
        topic_item = db.get_topic(topic_id, settings.default_profile_id)
    except KeyError as exc:
        raise HTTPException(404, str(exc)) from exc
    attempts = db.topic_attempts(settings.default_profile_id, topic_id)
    questions = db.topic_questions(topic_id, include_answers=True)
    reference = load_note_reference(topic_item["slug"])
    ai_insights = await tutor_ai.generate_note_insights(topic_item, attempts, questions, reference)
    content = build_complete_note(topic_item, attempts, questions, ai_insights)
    title = f"{topic_item['subject_slug']}-{topic_item['slug']}-catatan-lengkap"
    path = write_notebooklm_pack(title, content)
    note = db.save_note(
        settings.default_profile_id,
        topic_id,
        f"{topic_item['subject_name']} — {topic_item['title']}",
        content,
        "complete-learning-note",
        str(path),
    )
    sync = await dispatch_learning_event("note.exported", {
        "note_id": note["id"],
        "topic_id": topic_id,
        "title": note["title"],
        "content": content,
        "export_path": str(path),
    })
    return {"note": note, "download_url": f"/api/exports/{path.name}", "sync": sync}


@app.get("/api/exports/{filename}")
def download_export(filename: str) -> FileResponse:
    safe_name = Path(filename).name
    path = settings.exports_dir / safe_name
    media_types = {
        ".md": "text/markdown",
        ".pdf": "application/pdf",
        ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
        ".html": "text/html; charset=utf-8",
    }
    if not path.exists() or path.suffix.lower() not in media_types:
        raise HTTPException(404, "Export not found")
    return FileResponse(path, media_type=media_types[path.suffix.lower()], filename=safe_name)


def _require_n8n_secret(secret: str | None) -> None:
    if secret != settings.n8n_shared_secret:
        raise HTTPException(401, "Invalid shared secret")


@app.post("/api/integrations/telegram")
async def telegram_message(payload: TelegramMessage, x_belajar_secret: str | None = Header(default=None)) -> dict:
    _require_n8n_secret(x_belajar_secret)
    text = payload.text.strip()
    try:
        parts = shlex.split(text)
    except ValueError:
        parts = text.split()
    command = (parts[0].lower() if parts else "/help").split("@")[0]

    if command in {"/start", "/mulai", "/help"}:
        return {"chat_id": payload.chat_id, "reply": (
            "JUL.CO siap.\n\n"
            "/mapel — daftar pelajaran\n"
            "/topik math — daftar topik\n"
            "/latihan linear-equations — ambil soal\n"
            "/jawab 12 5 — kirim jawaban soal #12\n"
            "/review — daftar materi yang waktunya diulang\n\n"
            "Untuk foto, beri caption: /foto <id-soal>"
        )}

    if command == "/mapel":
        items = db.list_subjects(settings.default_profile_id)
        lines = [f"{item['icon']} {item['name']} — {round(item['mastery'] * 100)}%" for item in items]
        return {"chat_id": payload.chat_id, "reply": "Pelajaran:\n" + "\n".join(lines)}

    if command == "/topik":
        slug = parts[1] if len(parts) > 1 else "math"
        items = db.list_topics(settings.default_profile_id, slug)
        if not items:
            return {"chat_id": payload.chat_id, "reply": f"Mapel '{slug}' belum ada."}
        lines = [f"• {item['slug']} — {item['title']} ({item['level']}) · {round(item['mastery'] * 100)}%" for item in items]
        return {"chat_id": payload.chat_id, "reply": "Topik tersedia:\n" + "\n".join(lines)}

    if command == "/latihan":
        if len(parts) < 2:
            return {"chat_id": payload.chat_id, "reply": "Format: /latihan <slug-topik>"}
        try:
            topic_item = db.get_topic_by_slug(parts[1])
            question = db.next_question(settings.default_profile_id, topic_item["id"])
        except KeyError:
            return {"chat_id": payload.chat_id, "reply": "Topiknya belum ditemukan."}
        return {"chat_id": payload.chat_id, "reply": (
            f"{topic_item['subject_name']} · {topic_item['title']}\n\n"
            f"Soal #{question['id']}: {question['prompt']}\n\n"
            f"Kerjakan di kertas. Balas: /jawab {question['id']} <jawaban> atau kirim foto dengan /foto {question['id']}."
        )}

    if command == "/jawab":
        if len(parts) < 3 or not parts[1].isdigit():
            return {"chat_id": payload.chat_id, "reply": "Format: /jawab <id-soal> <jawaban>"}
        result = await _submit_attempt(int(parts[1]), " ".join(parts[2:]), None, "telegram")
        analysis = result["analysis"]
        reply = f"{'✅ Benar' if analysis['correct'] else '🟠 Belum pas'}\n{analysis['feedback']}"
        if not analysis["correct"]:
            reply += f"\n\nLokasi cek: {analysis['error_location']}\nHint berikutnya tersedia di web app."
        return {"chat_id": payload.chat_id, "reply": reply, "attempt_id": result["attempt"]["id"]}

    if command == "/foto":
        if len(parts) < 2 or not parts[1].isdigit() or not payload.file_url:
            return {"chat_id": payload.chat_id, "reply": "Kirim foto dengan caption: /foto <id-soal>"}
        parsed = urlparse(payload.file_url)
        if parsed.scheme != "https" or parsed.hostname != "api.telegram.org":
            raise HTTPException(400, "Untrusted Telegram file URL")
        async with httpx.AsyncClient(timeout=30) as client:
            response = await client.get(payload.file_url)
            response.raise_for_status()
            if len(response.content) > MAX_IMAGE_BYTES:
                raise HTTPException(413, "Foto terlalu besar")
            image_content = response.content
            image_mime = response.headers.get("content-type", "image/jpeg").split(";")[0]
        stored_path = settings.uploads_dir / f"telegram-{uuid.uuid4().hex}.jpg"
        stored_path.write_bytes(image_content)
        result = await _submit_attempt(
            int(parts[1]), "", None, "telegram-image", image_content, image_mime, str(stored_path)
        )
        analysis = result["analysis"]
        return {"chat_id": payload.chat_id, "reply": (
            f"{'✅ Langkahnya benar' if analysis['correct'] else '🟠 Ada yang perlu diperbaiki'}\n"
            f"Terbaca: {analysis['transcription']}\n{analysis['feedback']}\n{analysis['error_location']}"
        ), "attempt_id": result["attempt"]["id"]}

    if command == "/review":
        items = db.due_reviews(settings.default_profile_id, 10)
        if not items:
            return {"chat_id": payload.chat_id, "reply": "Belum ada review jatuh tempo. Lanjutkan topik baru secukupnya."}
        lines = [f"• {item['title']} — /latihan {db.get_topic(item['topic_id'])['slug']}" for item in items]
        return {"chat_id": payload.chat_id, "reply": "Review hari ini:\n" + "\n".join(lines)}

    return {"chat_id": payload.chat_id, "reply": "Perintah belum dikenali. Ketik /help."}


@app.get("/api/integrations/daily-message")
def daily_message(x_belajar_secret: str | None = Header(default=None)) -> dict:
    _require_n8n_secret(x_belajar_secret)
    items = db.due_reviews(settings.default_profile_id, 10)
    profile = db.profile(settings.default_profile_id)
    if not items:
        return {
            "has_reviews": False,
            "reply": f"Pagi, {profile['display_name']}. Belum ada review jatuh tempo hari ini. Pilih satu topik baru kalau energinya cukup.",
        }
    lines = []
    for item in items:
        topic_item = db.get_topic(item["topic_id"])
        lines.append(f"• {item['title']} — /latihan {topic_item['slug']}")
    return {
        "has_reviews": True,
        "count": len(items),
        "reply": f"Pagi, {profile['display_name']}. Ada {len(items)} review hari ini:\n" + "\n".join(lines) + "\n\nMulai dari yang paling bikin ragu.",
    }


app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
app.mount(
    "/covers",
    StaticFiles(directory=str(settings.data_dir / "sibi_covers"), check_dir=False),
    name="covers",
)


# --- Mode publik (deploy internet): pengaman + info kuota ---
from app.public_guard import public_guard as _public_guard, usage as _public_usage  # noqa: E402

app.middleware("http")(_public_guard)


@app.get("/api/public-usage", include_in_schema=False)
def public_usage() -> dict:
    return _public_usage()
