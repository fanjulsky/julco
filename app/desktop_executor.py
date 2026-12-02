from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import httpx

from app.config import settings


class DesktopExecutorClient:
    """Small authenticated bridge from the Docker API to the Windows host."""

    def _token(self) -> str:
        token_path = settings.data_dir / "executor.token"
        try:
            return token_path.read_text(encoding="utf-8").strip()
        except OSError:
            return ""

    def _headers(self) -> dict[str, str]:
        token = self._token()
        return {"X-JULCO-Executor": token} if token else {}

    def _base_url(self) -> str:
        value = settings.desktop_executor_url.rstrip("/")
        if os.name == "nt":
            value = value.replace("host.docker.internal", "127.0.0.1")
        return value

    def status(self) -> dict[str, Any]:
        fallback = {
            "connected": False,
            "mode": "offline",
            "emergency_stop_available": False,
            "capabilities": [],
            "tools": {},
            "message": "Host executor Windows belum berjalan.",
        }
        if not self._token():
            return fallback
        try:
            response = httpx.get(
                f"{self._base_url()}/v1/status",
                headers=self._headers(),
                timeout=settings.desktop_executor_timeout_seconds,
            )
            response.raise_for_status()
            payload = response.json()
            payload["connected"] = True
            return payload
        except (httpx.HTTPError, ValueError):
            return fallback

    async def submit(self, payload: dict[str, Any]) -> dict[str, Any]:
        if not self._token():
            raise RuntimeError("Token executor belum dibuat. Jalankan host executor Windows terlebih dahulu.")
        try:
            async with httpx.AsyncClient(timeout=max(30, settings.ai_timeout_seconds)) as client:
                response = await client.post(
                    f"{self._base_url()}/v1/jobs",
                    headers=self._headers(),
                    json=payload,
                )
                response.raise_for_status()
                return response.json()
        except httpx.HTTPError as exc:
            raise RuntimeError("Host executor Windows tidak dapat menerima pekerjaan.") from exc

    async def job(self, job_id: str) -> dict[str, Any]:
        try:
            async with httpx.AsyncClient(timeout=settings.desktop_executor_timeout_seconds) as client:
                response = await client.get(
                    f"{self._base_url()}/v1/jobs/{job_id}",
                    headers=self._headers(),
                )
                response.raise_for_status()
                return response.json()
        except httpx.HTTPError as exc:
            raise RuntimeError("Status pekerjaan executor tidak dapat dibaca.") from exc

    async def stop(self, job_id: str | None = None) -> dict[str, Any]:
        try:
            async with httpx.AsyncClient(timeout=settings.desktop_executor_timeout_seconds) as client:
                response = await client.post(
                    f"{self._base_url()}/v1/emergency-stop",
                    headers=self._headers(),
                    json={"job_id": job_id},
                )
                response.raise_for_status()
                return response.json()
        except httpx.HTTPError as exc:
            raise RuntimeError("Stop darurat tidak berhasil dikirim ke executor.") from exc

    async def submit_video(self, payload: dict[str, Any]) -> dict[str, Any]:
        if not self._token():
            raise RuntimeError("Host executor Windows belum membuat token lokal.")
        try:
            async with httpx.AsyncClient(timeout=max(30, settings.ai_timeout_seconds)) as client:
                response = await client.post(
                    f"{self._base_url()}/v1/video/jobs",
                    headers=self._headers(),
                    json=payload,
                )
                response.raise_for_status()
                return response.json()
        except httpx.HTTPError as exc:
            raise RuntimeError("Pipeline video Windows tidak dapat menerima footage.") from exc


desktop_executor = DesktopExecutorClient()
