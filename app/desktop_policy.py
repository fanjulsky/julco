from __future__ import annotations

import ast
import json
import re
import shlex
from typing import Any


_FAMILY_RULES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("excel", ("excel", "workbook", "spreadsheet", "xlsx", "xlsm", "pivot", "vba", "formula", "rumus tabel")),
    ("word", ("word", "docx", "dokumen", "laporan", "makalah", "surat", "proposal")),
    ("powerpoint", ("powerpoint", "power point", "ppt", "pptx", "slide", "presentasi", "deck")),
    ("autocad", ("autocad", "auto cad", "dwg", "dxf", "gambar teknik", "denah", "cad ")),
    ("video", ("video", "footage", "vlog", "subtitle", "color grading", "colour grading", "davinci", "premiere", "ffmpeg")),
    ("browser", ("browser", "chrome", "edge", "website", "web ", "youtube", "internet", "unduh dari situs")),
    ("files", ("folder", "file", "berkas", "direktori", "download", "downloads", "arsip", "zip")),
    ("terminal", ("terminal", "powershell", "command prompt", "cmd ", "python", "script", "kode", "coding", "git ")),
)

_TOOLS: dict[str, tuple[str, ...]] = {
    "desktop": ("windows_ui", "installed_app_discovery"),
    "excel": ("office_automation", "windows_ui", "filesystem"),
    "word": ("office_automation", "windows_ui", "filesystem"),
    "powerpoint": ("office_automation", "windows_ui", "filesystem"),
    "autocad": ("cad_automation", "windows_ui", "filesystem"),
    "video": ("video_pipeline", "ffmpeg", "whisper", "davinci_resolve", "filesystem"),
    "browser": ("browser", "windows_ui", "filesystem"),
    "files": ("filesystem",),
    "terminal": ("terminal", "filesystem"),
    "other": ("windows_ui", "installed_app_discovery", "filesystem"),
}

_VALIDATION: dict[str, tuple[str, ...]] = {
    "desktop": ("status aplikasi", "hasil akhir terlihat", "tidak ada dialog error"),
    "excel": ("formula dan referensi sel", "nilai total", "format tabel/grafik", "workbook dapat dibuka ulang"),
    "word": ("struktur heading", "ejaan dan keterbacaan", "layout halaman", "DOCX dapat dibuka ulang"),
    "powerpoint": ("alur cerita", "konsistensi visual", "overflow teks", "PPTX dan render dapat dibuka"),
    "autocad": ("unit dan skala", "layer/dimensi", "geometri", "DWG/DXF dapat dibuka ulang"),
    "video": ("durasi dan timeline", "sinkron audio", "subtitle", "resolusi 1080p", "render dan project editable"),
    "browser": ("URL dan sumber", "hasil halaman", "status unduhan bila ada"),
    "files": ("path sumber/tujuan", "jumlah dan ukuran file", "integritas hasil"),
    "terminal": ("exit code", "stdout/stderr", "artefak hasil", "perintah dapat diaudit"),
    "other": ("hasil aplikasi", "file keluaran", "tidak ada dialog error"),
}

_EDITABLE: dict[str, tuple[str, ...]] = {
    "excel": (".xlsx atau .xlsm",),
    "word": (".docx",),
    "powerpoint": (".pptx",),
    "autocad": (".dwg dan/atau .dxf",),
    "video": ("project-editable.json atau project editor", "subtitle .srt", "video final .mp4"),
    "files": ("file asli dipertahankan kecuali pengguna menyetujui overwrite",),
    "terminal": ("script atau konfigurasi sumber bila dibuat",),
}

_REASONING_SIGNALS = (
    "rumus", "formula", "macro", "makro", "vba", "analisis", "hitung", "perhitungan",
    "optimasi", "algoritma", "debug", "dimensi", "skala", "struktur", "simulasi",
)


def _argument_list(value: str) -> tuple[list[str], bool]:
    """Accept JSON first, then safely normalize common LLM list/CLI spellings."""
    clean = str(value or "").strip()
    if not clean:
        return [], False
    try:
        parsed = json.loads(clean)
        if isinstance(parsed, list) and all(isinstance(item, str) for item in parsed):
            return parsed, False
    except json.JSONDecodeError:
        pass
    if clean.startswith("[") and clean.endswith("]"):
        try:
            parsed = ast.literal_eval(clean)
            if isinstance(parsed, list) and all(isinstance(item, str) for item in parsed):
                return parsed, True
        except (SyntaxError, ValueError):
            pass
    try:
        parsed = shlex.split(clean, posix=False)
    except ValueError as exc:
        raise ValueError("argumen command line tidak dapat dipisahkan dengan aman") from exc
    normalized = [
        item[1:-1] if len(item) >= 2 and item[0] == item[-1] and item[0] in {"'", '"'} else item
        for item in parsed
    ]
    if not normalized:
        raise ValueError("argumen kosong")
    return normalized, True


def desktop_task_contract(instruction: str, target_app: str) -> dict[str, Any]:
    """Build a deterministic capability contract without turning UI shortcuts into an allowlist."""
    normalized = " ".join(str(instruction or "").lower().split())
    families: list[str] = []
    for family, keywords in _FAMILY_RULES:
        if any(keyword in normalized for keyword in keywords):
            families.append(family)
    hint = target_app if target_app in _TOOLS else "desktop"
    if hint not in {"desktop", "other"} and hint not in families:
        families.insert(0, hint)
    if not families:
        families = [hint]

    tools = list(dict.fromkeys(tool for family in families for tool in _TOOLS.get(family, _TOOLS["other"])))
    validations = list(dict.fromkeys(check for family in families for check in _VALIDATION.get(family, _VALIDATION["other"])))
    editable = list(dict.fromkeys(item for family in families for item in _EDITABLE.get(family, ())))
    technical = any(family in {"autocad", "terminal"} for family in families)
    analytical = technical or (
        "excel" in families and any(signal in normalized for signal in _REASONING_SIGNALS)
    )
    visual = any(family in {"word", "excel", "powerpoint", "video"} for family in families)

    reviewers: list[str] = []
    if analytical:
        reviewers.append("deepseek-reasoning-local")
    if visual:
        reviewers.append("minimax-m3-visual-structure-when-configured")
    if not reviewers:
        reviewers.append("deterministic-output-validation")

    return {
        "families": families,
        "shortcut_is_allowlist": False,
        "primary": "qwen-local-orchestrator",
        "reviewers": reviewers,
        "required_tools": tools,
        "validation_contract": validations,
        "editable_output_contract": editable,
        "reasoning_review_required": analytical,
        "visual_review_recommended": visual,
        "execution_policy": "inspectable-actions-with-explicit-sensitive-confirmation",
    }


def harden_desktop_blueprint(
    blueprint: dict[str, Any],
    contract: dict[str, Any],
    *,
    target_app: str,
) -> dict[str, Any]:
    """Normalize model output and block malformed actions before they reach the Windows executor."""
    confirmation_types = {"powershell", "office_com", "autocad_script", "run_process"}
    allowed_types = {
        "launch_app", "open_path", "open_url", "ui_click", "ui_type", "hotkey", "wait",
        "run_process", "powershell", "file_list", "file_mkdir", "file_copy", "ffmpeg",
        "office_com", "autocad_script", "resource_release",
    }
    sensitive = re.compile(
        r"\b(delete|remove|hapus|overwrite|timpa|send|kirim|publish|upload|unggah|purchase|bayar|"
        r"password|credential|login|registry|administrator|format)\b",
        flags=re.IGNORECASE,
    )
    actions: list[dict[str, Any]] = []
    errors: list[str] = []
    warnings: list[str] = []
    seen: set[str] = set()

    for index, raw in enumerate(blueprint.get("actions") or [], start=1):
        if len(actions) >= 200:
            errors.append("Blueprint melebihi batas executor 200 aksi; pecah pekerjaan menjadi beberapa fase.")
            break
        if not isinstance(raw, dict):
            errors.append(f"Aksi {index} bukan object dan dibuang.")
            continue
        action = dict(raw)
        kind = str(action.get("type") or "")
        if kind not in allowed_types:
            errors.append(f"Aksi {index} memakai jenis yang tidak didukung: {kind or '(kosong)' }.")
            continue
        action_id = re.sub(r"[^a-zA-Z0-9_-]+", "-", str(action.get("id") or f"action-{index}"))[:100]
        if not action_id or action_id in seen:
            action_id = f"action-{index}"
        seen.add(action_id)
        action["id"] = action_id
        action["label"] = str(action.get("label") or f"Aksi {index}")[:500]
        action["target"] = str(action.get("target") or "")[:32000]
        action["value"] = str(action.get("value") or "")[:200000]
        action["timeout_seconds"] = max(1, min(int(action.get("timeout_seconds") or 120), 21600))
        action["verification"] = str(action.get("verification") or "Periksa hasil aksi dan pastikan tidak ada error.")[:2000]

        if kind in {"run_process", "ffmpeg"}:
            try:
                arguments, coerced = _argument_list(action["value"])
                action["value"] = json.dumps(arguments, ensure_ascii=False)
                if coerced:
                    warnings.append(f"Argumen aksi {action_id} dinormalisasi menjadi JSON array yang dapat diaudit.")
            except ValueError:
                errors.append(f"Aksi {action_id} dibuang: argumen {kind} harus JSON array string.")
                continue
        if kind == "file_list":
            try:
                options = json.loads(action["value"] or "{}")
                if not isinstance(options, dict):
                    raise ValueError
            except (json.JSONDecodeError, ValueError):
                errors.append(f"Aksi {action_id} dibuang: opsi file_list harus JSON object.")
                continue
        if kind == "ui_click" and not re.fullmatch(r"\s*\d+\s*,\s*\d+\s*", action["target"]):
            errors.append(f"Aksi {action_id} dibuang: koordinat klik belum diketahui secara valid.")
            continue
        if kind == "open_url" and not re.match(r"^https?://", action["target"], flags=re.IGNORECASE):
            errors.append(f"Aksi {action_id} dibuang: URL bukan HTTP/HTTPS.")
            continue

        combined = f"{action['label']} {action['target']} {action['value']}"
        action["requires_confirmation"] = bool(
            action.get("requires_confirmation") or kind in confirmation_types or sensitive.search(combined)
        )
        actions.append(action)

    if target_app == "video" and not any(item.get("type") == "resource_release" for item in actions):
        actions.insert(0, {
            "id": "release-gpu-for-video",
            "type": "resource_release",
            "label": "Lepaskan model lokal dari VRAM sebelum proses video",
            "target": "ollama",
            "value": "all-local-models",
            "timeout_seconds": 30,
            "requires_confirmation": False,
            "verification": "VRAM tersedia untuk encoder dan editor video.",
        })

    verification_steps = [str(item).strip() for item in blueprint.get("verification_steps") or [] if str(item).strip()]
    for check in contract.get("validation_contract") or []:
        text = f"Validasi {check}."
        if text not in verification_steps:
            verification_steps.append(text)
    editable_outputs = [str(item).strip() for item in blueprint.get("editable_outputs") or [] if str(item).strip()]
    for output in contract.get("editable_output_contract") or []:
        if output not in editable_outputs:
            editable_outputs.append(output)
    if not actions:
        warnings.append("Belum ada aksi host yang aman dan lengkap untuk dijalankan.")

    result = dict(blueprint)
    result["actions"] = actions
    result["verification_steps"] = verification_steps
    result["editable_outputs"] = editable_outputs
    result["contract"] = contract
    result["validation"] = {
        "ready": bool(actions) and not errors,
        "errors": errors,
        "warnings": warnings,
        "action_count": len(actions),
        "sensitive_action_count": sum(bool(item.get("requires_confirmation")) for item in actions),
    }
    return result
