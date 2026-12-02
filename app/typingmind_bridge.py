from __future__ import annotations

from pathlib import Path
from typing import Any

import httpx


class JulcoBridge:
    """Small, credential-free client exposed to TypingMind through local MCP."""

    def __init__(
        self,
        base_url: str = "http://127.0.0.1:8000",
        *,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.transport = transport

    async def _request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        payload: dict[str, Any] | None = None,
        timeout: float = 45,
    ) -> Any:
        try:
            async with httpx.AsyncClient(timeout=timeout, transport=self.transport) as client:
                response = await client.request(
                    method,
                    f"{self.base_url}{path}",
                    params=params,
                    json=payload,
                )
                response.raise_for_status()
                return response.json()
        except httpx.TimeoutException as exc:
            raise RuntimeError("JUL.CO belum menyelesaikan permintaan dalam batas waktu.") from exc
        except httpx.HTTPStatusError as exc:
            detail = ""
            try:
                body = exc.response.json()
                detail = str(body.get("detail") or body.get("message") or "") if isinstance(body, dict) else ""
            except ValueError:
                pass
            raise RuntimeError(detail or f"JUL.CO menolak permintaan ({exc.response.status_code}).") from exc
        except httpx.HTTPError as exc:
            raise RuntimeError("Layanan JUL.CO lokal belum dapat dihubungi.") from exc

    async def status(self) -> dict[str, Any]:
        health = await self._request("GET", "/api/health")
        fusion = await self._request("GET", "/api/fusion/status")
        return {
            "julco": health.get("status"),
            "fusion": fusion.get("status"),
            "model": fusion.get("model"),
            "router": fusion.get("router") or {},
            "validators": fusion.get("validators") or {},
            "local_only_default": bool(fusion.get("local_only_default")),
        }

    async def learning_context(self) -> dict[str, Any]:
        profile = await self._request("GET", "/api/profile")
        dashboard = await self._request("GET", "/api/dashboard")
        due = await self._request("GET", "/api/reviews/due", params={"limit": 20})
        return {"profile": profile, "dashboard": dashboard, "reviews_due": due}

    async def list_topics(self, subject: str = "") -> dict[str, Any]:
        params = {"subject": subject.strip()} if subject.strip() else None
        topics = await self._request("GET", "/api/topics", params=params)
        compact = [
            {
                "id": item.get("id"),
                "title": item.get("title"),
                "subject": item.get("subject_slug"),
                "level": item.get("level"),
                "grade": item.get("grade"),
                "mastery": item.get("mastery"),
            }
            for item in topics
        ]
        return {"subject_filter": subject or None, "count": len(compact), "topics": compact}

    async def topic_room(self, topic_id: int) -> dict[str, Any]:
        if topic_id < 1:
            raise ValueError("topic_id harus lebih besar dari nol.")
        topic = await self._request("GET", f"/api/topics/{topic_id}")
        learning = await self._request("GET", f"/api/topics/{topic_id}/learning")
        return {
            "topic": topic,
            "room": learning.get("room") or {},
            "checkpoint": learning.get("checkpoint") or {},
            "open_url": f"http://localhost:8000/#learn?topic={topic_id}",
        }

    async def ask_tutor(self, message: str, topic_id: int | None = None) -> dict[str, Any]:
        clean = message.strip()
        if not clean:
            raise ValueError("Pesan tutor tidak boleh kosong.")
        payload: dict[str, Any] = {"message": clean}
        if topic_id is not None:
            if topic_id < 1:
                raise ValueError("topic_id harus lebih besar dari nol.")
            payload["topic_id"] = topic_id
        return await self._request("POST", "/api/assistant/messages", payload=payload, timeout=300)

    async def create_office_artifact(
        self,
        title: str,
        content: str,
        output_format: str,
    ) -> dict[str, Any]:
        clean_format = output_format.lower().strip()
        if clean_format not in {"pptx", "docx", "pdf", "html"}:
            raise ValueError("output_format harus pptx, docx, pdf, atau html.")
        result = await self._request(
            "POST",
            "/api/artifacts",
            payload={
                "title": title.strip(),
                "content": content.strip(),
                "output_format": clean_format,
            },
            timeout=120,
        )
        filename = str(result.get("filename") or "")
        if filename:
            result["local_path"] = str(
                Path(__file__).resolve().parents[1] / "data" / "exports" / filename
            )
        result["completion_evidence"] = "File sudah dibuat; laporkan local_path kepada pengguna."
        return result

    async def plan_desktop_task(
        self,
        instruction: str,
        target_app: str = "desktop",
        workspace_hint: str = "",
        quality_mode: str = "maximum",
    ) -> dict[str, Any]:
        allowed_apps = {"desktop", "word", "excel", "powerpoint", "autocad", "browser", "files", "terminal", "video", "other"}
        if target_app not in allowed_apps:
            raise ValueError(f"target_app harus salah satu: {', '.join(sorted(allowed_apps))}.")
        if quality_mode not in {"maximum", "balanced", "fast"}:
            raise ValueError("quality_mode harus maximum, balanced, atau fast.")
        result = await self._request(
            "POST",
            "/api/desktop/plan",
            payload={
                "instruction": instruction.strip(),
                "target_app": target_app,
                "workspace_hint": workspace_hint.strip() or None,
                "quality_mode": quality_mode,
            },
            timeout=420,
        )
        # MCP never auto-executes a Windows plan. TypingMind's own MCP tools
        # perform the work after the user reviews any sensitive action.
        result["mcp_execution_policy"] = "plan_and_validate_only"
        result["can_execute_from_this_tool"] = False
        return result

    async def convert_units(self, value: float, from_unit: str, to_unit: str) -> dict[str, Any]:
        return await self._request(
            "POST",
            "/api/validators/physics/convert",
            payload={"value": value, "from_unit": from_unit, "to_unit": to_unit},
        )

    async def balance_chemistry(self, equation: str) -> dict[str, Any]:
        return await self._request(
            "POST",
            "/api/validators/chemistry/balance",
            payload={"equation": equation.strip()},
        )
