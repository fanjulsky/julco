from __future__ import annotations

import re
import zipfile
from io import BytesIO
from typing import Any
from xml.etree import ElementTree


MAX_PDF_PAGES = 200
MAX_TEXT_PAGES = 80
MAX_OCR_PAGES = 6
MAX_ATTACHMENT_TEXT = 40_000
MAX_OFFICE_UNCOMPRESSED = 100 * 1024 * 1024
MAX_OFFICE_FILES = 5_000

DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
PPTX_MIME = "application/vnd.openxmlformats-officedocument.presentationml.presentation"
HTML_MIMES = {"text/html", "application/xhtml+xml"}


def _safe_office_zip(data: bytes) -> zipfile.ZipFile:
    try:
        archive = zipfile.ZipFile(BytesIO(data))
        entries = archive.infolist()
    except (zipfile.BadZipFile, OSError) as exc:
        raise ValueError("File Office rusak atau formatnya tidak valid.") from exc
    if len(entries) > MAX_OFFICE_FILES:
        archive.close()
        raise ValueError("File Office memiliki terlalu banyak bagian internal.")
    if sum(item.file_size for item in entries) > MAX_OFFICE_UNCOMPRESSED:
        archive.close()
        raise ValueError("Isi file Office terlalu besar setelah diekstrak.")
    return archive


def _extract_docx_text(data: bytes) -> tuple[str, int]:
    archive = _safe_office_zip(data)
    try:
        names = set(archive.namelist())
        if "word/document.xml" not in names:
            raise ValueError("DOCX tidak memiliki dokumen utama yang valid.")
    finally:
        archive.close()
    try:
        from docx import Document

        document = Document(BytesIO(data))
    except Exception as exc:
        raise ValueError("DOCX belum dapat dibaca atau filenya rusak.") from exc
    parts: list[str] = []
    for paragraph in document.paragraphs:
        value = paragraph.text.strip()
        if value:
            parts.append(value)
    for table_index, table in enumerate(document.tables, 1):
        rows: list[str] = []
        for row in table.rows:
            cells = [cell.text.strip().replace("\n", " ") for cell in row.cells]
            if any(cells):
                rows.append(" | ".join(cells))
        if rows:
            parts.append(f"[TABEL {table_index}]\n" + "\n".join(rows))
    text = "\n\n".join(parts).strip()
    if not text:
        raise ValueError("DOCX tidak memiliki teks yang dapat dibaca.")
    return text[:MAX_ATTACHMENT_TEXT], max(1, len(document.sections))


def _slide_number(name: str) -> int:
    match = re.search(r"slide(\d+)\.xml$", name)
    return int(match.group(1)) if match else 0


def _extract_pptx_text(data: bytes) -> tuple[str, int, int]:
    archive = _safe_office_zip(data)
    try:
        slide_names = sorted(
            (
                name for name in archive.namelist()
                if re.fullmatch(r"ppt/slides/slide\d+\.xml", name)
            ),
            key=_slide_number,
        )
        if not slide_names:
            raise ValueError("PPTX tidak memiliki slide yang valid.")
        parts: list[str] = []
        slides_read = 0
        for index, name in enumerate(slide_names, 1):
            try:
                root = ElementTree.fromstring(archive.read(name))
            except ElementTree.ParseError:
                continue
            texts = [
                (node.text or "").strip()
                for node in root.iter("{http://schemas.openxmlformats.org/drawingml/2006/main}t")
                if (node.text or "").strip()
            ]
            slides_read += 1
            if texts:
                parts.append(f"[SLIDE {index}]\n" + "\n".join(texts))
            if sum(len(part) for part in parts) >= MAX_ATTACHMENT_TEXT:
                break
    finally:
        archive.close()
    text = "\n\n".join(parts)[:MAX_ATTACHMENT_TEXT].strip()
    if not text:
        raise ValueError("PPTX tidak memiliki teks yang dapat dibaca.")
    return text, len(slide_names), slides_read


def _extract_html_text(data: bytes) -> str:
    try:
        from bs4 import BeautifulSoup
    except Exception as exc:
        raise RuntimeError("Pembaca HTML belum tersedia di server.") from exc
    decoded = data.decode("utf-8", errors="replace")
    soup = BeautifulSoup(decoded, "html.parser")
    for element in soup(["script", "style", "noscript", "template", "svg"]):
        element.decompose()
    title = soup.title.get_text(" ", strip=True) if soup.title else ""
    body = soup.get_text("\n", strip=True)
    text = "\n\n".join(part for part in (title, body) if part).strip()
    if not text:
        raise ValueError("HTML tidak memiliki teks yang dapat dibaca.")
    return text[:MAX_ATTACHMENT_TEXT]


def _pdf_reader(data: bytes):
    try:
        from pypdf import PdfReader
    except Exception as exc:
        raise RuntimeError("Pembaca PDF belum tersedia di server.") from exc
    try:
        reader = PdfReader(BytesIO(data), strict=False)
    except Exception as exc:
        raise ValueError("File PDF rusak atau bukan PDF yang valid.") from exc
    if reader.is_encrypted:
        try:
            unlocked = reader.decrypt("")
        except Exception as exc:
            raise ValueError("PDF terkunci password dan belum dapat dibaca.") from exc
        if not unlocked:
            raise ValueError("PDF terkunci password dan belum dapat dibaca.")
    return reader


def _extract_pdf_text(data: bytes) -> tuple[str, int, int]:
    reader = _pdf_reader(data)
    page_count = len(reader.pages)
    if page_count < 1:
        raise ValueError("PDF tidak memiliki halaman.")
    if page_count > MAX_PDF_PAGES:
        raise ValueError(f"PDF maksimal {MAX_PDF_PAGES} halaman per upload.")
    parts: list[str] = []
    pages_read = min(page_count, MAX_TEXT_PAGES)
    for index in range(pages_read):
        try:
            page_text = (reader.pages[index].extract_text() or "").strip()
        except Exception:
            page_text = ""
        if page_text:
            parts.append(f"[HALAMAN {index + 1}]\n{page_text}")
        if sum(len(part) for part in parts) >= MAX_ATTACHMENT_TEXT:
            break
    return "\n\n".join(parts)[:MAX_ATTACHMENT_TEXT], page_count, pages_read


async def _ocr_scanned_pdf(data: bytes, page_count: int, tutor: Any) -> tuple[str, int, str]:
    if not tutor.vision_enabled:
        raise RuntimeError(
            "PDF ini berupa scan tanpa teks. Aktifkan GLM-OCR, vision lokal, atau MiniMax M3."
        )
    try:
        import pymupdf
    except Exception as exc:
        raise RuntimeError("Renderer PDF scan belum tersedia di server.") from exc
    pages_read = min(page_count, MAX_OCR_PAGES)
    readings: list[str] = []
    runtime_provider = "vision"
    try:
        document = pymupdf.open(stream=data, filetype="pdf")
        for index in range(pages_read):
            page = document.load_page(index)
            pixmap = page.get_pixmap(matrix=pymupdf.Matrix(1.5, 1.5), alpha=False)
            png_bytes = pixmap.tobytes("png")
            read_ocr = getattr(tutor, "_read_ocr", tutor._read_vision)
            reading, runtime_provider = await read_ocr(
                png_bytes,
                "image/png",
                (
                    f"Baca halaman {index + 1} dari PDF belajar ini secara teliti. Transkripsikan judul, paragraf, "
                    "rumus, tabel, label diagram, dan soal yang terlihat. Jangan menjawab soal dan jangan menambah "
                    "informasi yang tidak terlihat. Tandai bagian yang tidak terbaca."
                ),
            )
            readings.append(f"[HALAMAN {index + 1} - OCR {runtime_provider.upper()}]\n{reading}")
    except Exception as exc:
        raise RuntimeError(f"PDF scan belum berhasil dibaca: {exc}") from exc
    finally:
        if "document" in locals():
            document.close()
    return "\n\n".join(readings)[:MAX_ATTACHMENT_TEXT], pages_read, runtime_provider


async def build_attachment_context(
    *,
    filename: str,
    mime_type: str,
    data: bytes,
    tutor: Any,
) -> dict[str, Any]:
    if mime_type.startswith("image/"):
        if not tutor.vision_enabled:
            raise RuntimeError("OCR/vision belum aktif untuk membaca gambar di chat.")
        try:
            read_ocr = getattr(tutor, "_read_ocr", tutor._read_vision)
            reading, runtime_provider = await read_ocr(
                data,
                mime_type,
                (
                    "Analisis gambar belajar ini sebagai bukti visual. Transkripsikan semua teks, rumus, angka, "
                    "satuan, tabel, label diagram, dan tulisan tangan yang terlihat. Jangan menebak bagian buram, "
                    "jangan mengoreksi, dan tandai bagian yang tidak terbaca. Awali dengan 'KETERBACAAN: JELAS', "
                    "'KETERBACAAN: RAGU', atau 'KETERBACAAN: TIDAK_TERBACA'."
                ),
            )
        except Exception as exc:
            raise RuntimeError(f"Gambar belum berhasil dibaca: {exc}") from exc
        uncertain, reason = tutor._vision_is_uncertain(reading)
        if uncertain and "glm-ocr" in runtime_provider:
            # GLM-OCR is optimized for transcription and may omit the explicit
            # readability label. Ask a separate local vision model to audit
            # the image instead of treating that omission as either proof of
            # clarity or a reason to send user data to the cloud.
            audit_reader = getattr(tutor, "_read_video_vision", None)
            if audit_reader:
                try:
                    audit_reading, audit_provider = await audit_reader(
                        data,
                        mime_type,
                        (
                            "Audit keterbacaan gambar ini, bukan isi jawabannya. Awali persis dengan "
                            "'KETERBACAAN: JELAS', 'KETERBACAAN: RAGU', atau "
                            "'KETERBACAAN: TIDAK_TERBACA'. Setelah itu sebutkan bagian yang buram atau "
                            "tertutup. Jangan menambah teks yang tidak terlihat."
                        ),
                    )
                    audit_uncertain, audit_reason = tutor._vision_is_uncertain(audit_reading)
                    runtime_provider = f"{runtime_provider}+audit:{audit_provider}"
                    if not audit_uncertain:
                        uncertain, reason = False, ""
                    elif audit_reason:
                        reason = f"Audit vision kedua: {audit_reason}"
                except Exception:
                    # Preserve GLM's conservative uncertain state when the
                    # independent local audit is unavailable.
                    pass
        normalized_reading = " ".join(reading.lower().split())
        fully_unreadable = bool(
            re.search(r"keterbacaan\s*:\s*(tidak_terbaca|tidak terbaca|unreadable|illegible)", normalized_reading)
        )
        if fully_unreadable:
            raise ValueError("Gambar tidak cukup terbaca untuk dianalisis tanpa menebak.")
        # The readability labels are extractor metadata, not text from the
        # user's image. Keep the uncertainty result above, but do not expose
        # the labels to the answer model where they could be misreported as
        # visible image content.
        cleaned_reading = re.sub(
            r"^\s*KETERBACAAN\s*:\s*(JELAS|RAGU|TIDAK_TERBACA|TIDAK TERBACA)\s*",
            "",
            reading,
            flags=re.IGNORECASE,
        ).strip()
        cleaned_reading = re.sub(
            r"\s*BAGIAN_RAGU\s*:\s*TIDAK ADA\s*$",
            "",
            cleaned_reading,
            flags=re.IGNORECASE,
        ).strip()
        if not cleaned_reading:
            raise ValueError("Gambar tidak menghasilkan transkripsi yang dapat dianalisis.")
        if runtime_provider == "minimax-m3":
            extraction_mode = "minimax_vision"
        elif "glm-ocr" in runtime_provider:
            extraction_mode = "ollama_glm_image_ocr"
        else:
            extraction_mode = "ollama_general_image_vision"
        return {
            "filename": filename,
            "mime_type": mime_type,
            "kind": "image",
            "content": cleaned_reading,
            "extraction_mode": extraction_mode,
            "vision_provider": runtime_provider,
            "page_count": 1,
            "pages_read": 1,
            "truncated": False,
            "uncertain": uncertain,
            "uncertainty_warning": reason if uncertain else "",
        }

    if mime_type == "application/pdf":
        text, page_count, pages_read = _extract_pdf_text(data)
        extraction_mode = "pypdf_text"
        # PDF teks yang sangat pendek tetap valid. Pakai OCR hanya ketika tidak
        # ada satu karakter pun yang dapat diekstrak dari lapisan teks PDF.
        if not text.strip():
            text, pages_read, runtime_provider = await _ocr_scanned_pdf(data, page_count, tutor)
            if runtime_provider == "minimax-m3":
                extraction_mode = "minimax_pdf_ocr"
            elif "glm-ocr" in runtime_provider:
                extraction_mode = "ollama_glm_pdf_ocr"
            else:
                extraction_mode = "ollama_general_pdf_ocr"
        return {
            "filename": filename,
            "mime_type": mime_type,
            "kind": "pdf",
            "content": text,
            "extraction_mode": extraction_mode,
            "page_count": page_count,
            "pages_read": pages_read,
            "truncated": page_count > pages_read or len(text) >= MAX_ATTACHMENT_TEXT,
            "uncertain": False,
            "uncertainty_warning": "",
            "unit_label": "halaman",
        }

    if mime_type == DOCX_MIME:
        text, section_count = _extract_docx_text(data)
        return {
            "filename": filename,
            "mime_type": mime_type,
            "kind": "document",
            "content": text,
            "extraction_mode": "docx_text",
            "page_count": section_count,
            "pages_read": section_count,
            "truncated": len(text) >= MAX_ATTACHMENT_TEXT,
            "uncertain": False,
            "uncertainty_warning": "",
            "unit_label": "bagian",
        }

    if mime_type == PPTX_MIME:
        text, slide_count, slides_read = _extract_pptx_text(data)
        return {
            "filename": filename,
            "mime_type": mime_type,
            "kind": "presentation",
            "content": text,
            "extraction_mode": "pptx_text",
            "page_count": slide_count,
            "pages_read": slides_read,
            "truncated": slide_count > slides_read or len(text) >= MAX_ATTACHMENT_TEXT,
            "uncertain": False,
            "uncertainty_warning": "",
            "unit_label": "slide",
        }

    if mime_type in HTML_MIMES:
        text = _extract_html_text(data)
        return {
            "filename": filename,
            "mime_type": mime_type,
            "kind": "html",
            "content": text,
            "extraction_mode": "html_text",
            "page_count": 1,
            "pages_read": 1,
            "truncated": len(text) >= MAX_ATTACHMENT_TEXT,
            "uncertain": False,
            "uncertainty_warning": "",
            "unit_label": "dokumen",
        }

    raise ValueError("Format lampiran hanya JPG, PNG, WEBP, PDF, DOCX, PPTX, atau HTML.")


def public_attachment_metadata(context: dict[str, Any], stored_path: str | None = None) -> dict[str, Any]:
    return {
        "filename": context["filename"],
        "mime_type": context["mime_type"],
        "kind": context["kind"],
        "extraction_mode": context["extraction_mode"],
        "page_count": context["page_count"],
        "pages_read": context["pages_read"],
        "truncated": context["truncated"],
        "uncertain": context.get("uncertain", False),
        "uncertainty_warning": context.get("uncertainty_warning", ""),
        "unit_label": context.get("unit_label", "halaman"),
        "vision_provider": context.get("vision_provider"),
        "stored": bool(stored_path),
    }
