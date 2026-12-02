from __future__ import annotations

import re
import textwrap
import uuid
import zipfile
from dataclasses import dataclass
from datetime import datetime, timezone
from html import escape
from pathlib import Path
from typing import Any


EXPORT_FORMATS = {
    "html": (".html", "text/html; charset=utf-8"),
    "docx": (".docx", "application/vnd.openxmlformats-officedocument.wordprocessingml.document"),
    "pdf": (".pdf", "application/pdf"),
    "pptx": (".pptx", "application/vnd.openxmlformats-officedocument.presentationml.presentation"),
}


@dataclass(frozen=True)
class ExportArtifact:
    path: Path
    media_type: str
    filename: str


def _safe_stem(value: str) -> str:
    cleaned = re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-")
    return (cleaned or "ai-tutor")[:60]


def _content_lines(content: str) -> list[tuple[str, str]]:
    result: list[tuple[str, str]] = []
    for raw in str(content or "").splitlines():
        line = raw.strip()
        if not line:
            continue
        heading = re.match(r"^(#{1,3})\s+(.+)$", line)
        if heading:
            result.append((f"h{len(heading.group(1))}", heading.group(2).strip()))
        elif re.match(r"^[-*]\s+", line):
            result.append(("bullet", re.sub(r"^[-*]\s+", "", line)))
        elif re.match(r"^\d+[.)]\s+", line):
            result.append(("number", re.sub(r"^\d+[.)]\s+", "", line)))
        else:
            result.append(("body", line))
    return result or [("body", "Tidak ada isi.")]


def _html_document(title: str, content: str, sources: list[dict[str, Any]]) -> bytes:
    blocks: list[str] = []
    for kind, value in _content_lines(content):
        safe = escape(value)
        if kind in {"h1", "h2", "h3"}:
            blocks.append(f"<{kind}>{safe}</{kind}>")
        elif kind in {"bullet", "number"}:
            blocks.append(f'<p class="list-item"><span>{"•" if kind == "bullet" else "→"}</span>{safe}</p>')
        else:
            blocks.append(f"<p>{safe}</p>")
    source_html = ""
    clean_sources = [item for item in sources if item.get("url")]
    if clean_sources:
        links = "".join(
            f'<li><a href="{escape(str(item["url"]), quote=True)}">{escape(str(item.get("title") or item.get("domain") or item["url"]))}</a></li>'
            for item in clean_sources
        )
        source_html = f"<section><h2>Sumber yang diperiksa</h2><ol>{links}</ol></section>"
    document = f"""<!doctype html>
<html lang="id"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{escape(title)}</title><style>
:root{{--ink:#10120f;--paper:#f7f8f3;--lime:#b8f238;--muted:#626a5e}}*{{box-sizing:border-box}}
body{{margin:0;background:var(--paper);color:var(--ink);font:16px/1.65 Arial,sans-serif}}main{{max-width:860px;margin:0 auto;padding:64px 54px 80px}}
header{{border-top:8px solid var(--lime);padding-top:28px;margin-bottom:38px}}h1{{font-size:38px;line-height:1.12;margin:0 0 10px}}h2{{font-size:23px;margin:34px 0 10px}}h3{{font-size:18px;margin:26px 0 8px}}
p{{margin:0 0 14px}}.meta{{color:var(--muted);font-size:13px;letter-spacing:.08em;text-transform:uppercase}}.list-item{{display:flex;gap:12px;margin-left:12px}}.list-item span{{color:#659300;font-weight:700}}
a{{color:#315e00}}ol{{padding-left:24px}}@media(max-width:600px){{main{{padding:34px 24px}}h1{{font-size:30px}}}}
</style></head><body><main><header><div class="meta">JUL.CO · AI Tutor</div><h1>{escape(title)}</h1></header>
<article>{''.join(blocks)}</article>{source_html}</main></body></html>"""
    return document.encode("utf-8")


def _write_docx(path: Path, title: str, content: str, sources: list[dict[str, Any]]) -> None:
    from docx import Document
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.shared import Inches, Pt, RGBColor

    document = Document()
    section = document.sections[0]
    section.top_margin = Inches(0.8)
    section.bottom_margin = Inches(0.75)
    section.left_margin = Inches(0.9)
    section.right_margin = Inches(0.9)
    styles = document.styles
    styles["Normal"].font.name = "Arial"
    styles["Normal"].font.size = Pt(10.5)
    for style_name, size, color in (
        ("Title", 26, "10120F"), ("Heading 1", 18, "315E00"),
        ("Heading 2", 15, "315E00"), ("Heading 3", 12, "315E00"),
    ):
        styles[style_name].font.name = "Arial"
        styles[style_name].font.size = Pt(size)
        styles[style_name].font.color.rgb = RGBColor.from_string(color)
    title_p = document.add_paragraph(style="Title")
    title_p.add_run(title)
    subtitle = document.add_paragraph("JUL.CO  ·  AI TUTOR")
    subtitle.alignment = WD_ALIGN_PARAGRAPH.LEFT
    subtitle.runs[0].font.size = Pt(8)
    subtitle.runs[0].font.bold = True
    subtitle.runs[0].font.color.rgb = RGBColor(101, 147, 0)
    for kind, value in _content_lines(content):
        if kind in {"h1", "h2", "h3"}:
            document.add_paragraph(value, style={"h1": "Heading 1", "h2": "Heading 2", "h3": "Heading 3"}[kind])
        elif kind == "bullet":
            document.add_paragraph(value, style="List Bullet")
        elif kind == "number":
            document.add_paragraph(value, style="List Number")
        else:
            paragraph = document.add_paragraph(value)
            paragraph.paragraph_format.space_after = Pt(7)
            paragraph.paragraph_format.line_spacing = 1.15
    clean_sources = [item for item in sources if item.get("url")]
    if clean_sources:
        document.add_paragraph("Sumber yang diperiksa", style="Heading 1")
        for item in clean_sources:
            label = item.get("title") or item.get("domain") or "Sumber resmi"
            document.add_paragraph(f"{label}: {item['url']}", style="List Bullet")
    footer = section.footer.paragraphs[0]
    footer.text = "JUL.CO · Dibuat dari respons AI Tutor"
    footer.alignment = WD_ALIGN_PARAGRAPH.CENTER
    if footer.runs:
        footer.runs[0].font.size = Pt(8)
        footer.runs[0].font.color.rgb = RGBColor(98, 106, 94)
    document.save(path)


def _pdf_font_names() -> tuple[str, str]:
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont

    candidates = [
        (Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"), Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf")),
        (Path("C:/Windows/Fonts/arial.ttf"), Path("C:/Windows/Fonts/arialbd.ttf")),
    ]
    for regular, bold in candidates:
        if regular.exists() and bold.exists():
            pdfmetrics.registerFont(TTFont("BelajarSans", str(regular)))
            pdfmetrics.registerFont(TTFont("BelajarSansBold", str(bold)))
            return "BelajarSans", "BelajarSansBold"
    return "Helvetica", "Helvetica-Bold"


def _write_pdf(path: Path, title: str, content: str, sources: list[dict[str, Any]]) -> None:
    from reportlab.lib import colors
    from reportlab.lib.enums import TA_CENTER
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer

    regular, bold = _pdf_font_names()
    styles = getSampleStyleSheet()
    body = ParagraphStyle("BelajarBody", parent=styles["BodyText"], fontName=regular, fontSize=10.5, leading=16, textColor=colors.HexColor("#10120f"), spaceAfter=7)
    heading = {
        "h1": ParagraphStyle("BelajarH1", parent=body, fontName=bold, fontSize=20, leading=24, textColor=colors.HexColor("#315e00"), spaceBefore=16, spaceAfter=8),
        "h2": ParagraphStyle("BelajarH2", parent=body, fontName=bold, fontSize=16, leading=20, textColor=colors.HexColor("#315e00"), spaceBefore=14, spaceAfter=6),
        "h3": ParagraphStyle("BelajarH3", parent=body, fontName=bold, fontSize=13, leading=17, textColor=colors.HexColor("#315e00"), spaceBefore=12, spaceAfter=5),
    }
    title_style = ParagraphStyle("BelajarTitle", parent=body, fontName=bold, fontSize=26, leading=31, spaceAfter=8)
    meta_style = ParagraphStyle("BelajarMeta", parent=body, fontName=bold, fontSize=8, textColor=colors.HexColor("#659300"), spaceAfter=20)
    story: list[Any] = [Paragraph(escape(title), title_style), Paragraph("JUL.CO · AI TUTOR", meta_style), Spacer(1, 3 * mm)]
    for kind, value in _content_lines(content):
        safe = escape(value)
        if kind in heading:
            story.append(Paragraph(safe, heading[kind]))
        elif kind in {"bullet", "number"}:
            marker = "•" if kind == "bullet" else "→"
            story.append(Paragraph(f"{marker}&nbsp;&nbsp;{safe}", body))
        else:
            story.append(Paragraph(safe, body))
    clean_sources = [item for item in sources if item.get("url")]
    if clean_sources:
        story.append(Paragraph("Sumber yang diperiksa", heading["h1"]))
        for item in clean_sources:
            label = escape(str(item.get("title") or item.get("domain") or "Sumber resmi"))
            story.append(Paragraph(f"•&nbsp;&nbsp;{label}: {escape(str(item['url']))}", body))

    def footer(canvas, document) -> None:
        canvas.saveState()
        canvas.setFont(regular, 8)
        canvas.setFillColor(colors.HexColor("#626a5e"))
        canvas.drawCentredString(A4[0] / 2, 12 * mm, f"JUL.CO  ·  {document.page}")
        canvas.restoreState()

    pdf = SimpleDocTemplate(str(path), pagesize=A4, rightMargin=20 * mm, leftMargin=20 * mm, topMargin=20 * mm, bottomMargin=20 * mm, title=title, author="JUL.CO")
    pdf.build(story, onFirstPage=footer, onLaterPages=footer)


def _ppt_text_paragraphs(text: str, size: int = 1800, color: str = "F4F6EF") -> str:
    paragraphs: list[str] = []
    for line in text.splitlines() or [""]:
        safe = escape(line)
        paragraphs.append(
            f'<a:p><a:r><a:rPr lang="id-ID" sz="{size}"><a:solidFill><a:srgbClr val="{color}"/></a:solidFill>'
            f'<a:latin typeface="Arial"/></a:rPr><a:t>{safe}</a:t></a:r><a:endParaRPr lang="id-ID" sz="{size}"/></a:p>'
        )
    return "".join(paragraphs)


def _ppt_slide_xml(title: str, body: str, title_slide: bool = False) -> str:
    title_size = 5000 if title_slide else 3500
    body_size = 2400 if title_slide else 1700
    title_y = 1250000 if title_slide else 420000
    body_y = 3000000 if title_slide else 1450000
    body_h = 1500000 if title_slide else 4550000
    return f'''<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<p:sld xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"><p:cSld><p:bg><p:bgPr><a:solidFill><a:srgbClr val="10120F"/></a:solidFill><a:effectLst/></p:bgPr></p:bg><p:spTree><p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr><p:grpSpPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="0" cy="0"/><a:chOff x="0" y="0"/><a:chExt cx="0" cy="0"/></a:xfrm></p:grpSpPr>
<p:sp><p:nvSpPr><p:cNvPr id="2" name="Accent"/><p:cNvSpPr/><p:nvPr/></p:nvSpPr><p:spPr><a:xfrm><a:off x="685800" y="260000"/><a:ext cx="1250000" cy="85000"/></a:xfrm><a:prstGeom prst="rect"><a:avLst/></a:prstGeom><a:solidFill><a:srgbClr val="B8F238"/></a:solidFill><a:ln><a:noFill/></a:ln></p:spPr></p:sp>
<p:sp><p:nvSpPr><p:cNvPr id="3" name="Title"/><p:cNvSpPr txBox="1"/><p:nvPr/></p:nvSpPr><p:spPr><a:xfrm><a:off x="685800" y="{title_y}"/><a:ext cx="10800000" cy="1250000"/></a:xfrm><a:noFill/><a:ln><a:noFill/></a:ln></p:spPr><p:txBody><a:bodyPr wrap="square"/><a:lstStyle/><a:p><a:r><a:rPr lang="id-ID" sz="{title_size}" b="1"><a:solidFill><a:srgbClr val="B8F238"/></a:solidFill><a:latin typeface="Arial"/></a:rPr><a:t>{escape(title)}</a:t></a:r><a:endParaRPr lang="id-ID" sz="{title_size}"/></a:p></p:txBody></p:sp>
<p:sp><p:nvSpPr><p:cNvPr id="4" name="Body"/><p:cNvSpPr txBox="1"/><p:nvPr/></p:nvSpPr><p:spPr><a:xfrm><a:off x="900000" y="{body_y}"/><a:ext cx="10200000" cy="{body_h}"/></a:xfrm><a:noFill/><a:ln><a:noFill/></a:ln></p:spPr><p:txBody><a:bodyPr wrap="square"/><a:lstStyle/>{_ppt_text_paragraphs(body, body_size)}</p:txBody></p:sp>
</p:spTree></p:cSld><p:clrMapOvr><a:masterClrMapping/></p:clrMapOvr></p:sld>'''


def _ppt_chunks(content: str) -> list[str]:
    normalized = "\n".join(value for _, value in _content_lines(content))
    wrapped: list[str] = []
    for paragraph in normalized.splitlines():
        wrapped.extend(textwrap.wrap(paragraph, width=78, break_long_words=False, replace_whitespace=False) or [""])
    return ["\n".join(wrapped[index:index + 13]) for index in range(0, len(wrapped), 13)] or ["Tidak ada isi."]


def _write_pptx(path: Path, title: str, content: str, sources: list[dict[str, Any]]) -> None:
    chunks = _ppt_chunks(content)
    slides = [(title, "AI Tutor · JUL.CO", True)] + [
        (f"{title} · {index}/{len(chunks)}", chunk, False) for index, chunk in enumerate(chunks, 1)
    ]
    clean_sources = [item for item in sources if item.get("url")]
    if clean_sources:
        source_body = "\n".join(f"{item.get('title') or item.get('domain') or 'Sumber'}: {item['url']}" for item in clean_sources)
        slides.append(("Sumber yang diperiksa", source_body, False))
    slide_overrides = "".join(
        f'<Override PartName="/ppt/slides/slide{index}.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.slide+xml"/>'
        for index in range(1, len(slides) + 1)
    )
    content_types = f'''<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/ppt/presentation.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.presentation.main+xml"/><Override PartName="/ppt/slideMasters/slideMaster1.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.slideMaster+xml"/><Override PartName="/ppt/slideLayouts/slideLayout1.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.slideLayout+xml"/><Override PartName="/ppt/theme/theme1.xml" ContentType="application/vnd.openxmlformats-officedocument.theme+xml"/><Override PartName="/ppt/presProps.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.presProps+xml"/><Override PartName="/ppt/viewProps.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.viewProps+xml"/><Override PartName="/ppt/tableStyles.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.tableStyles+xml"/><Override PartName="/docProps/core.xml" ContentType="application/vnd.openxmlformats-package.core-properties+xml"/><Override PartName="/docProps/app.xml" ContentType="application/vnd.openxmlformats-officedocument.extended-properties+xml"/>{slide_overrides}</Types>'''
    root_rels = '''<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="ppt/presentation.xml"/><Relationship Id="rId2" Type="http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties" Target="docProps/core.xml"/><Relationship Id="rId3" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/extended-properties" Target="docProps/app.xml"/></Relationships>'''
    slide_ids = "".join(f'<p:sldId id="{255 + index}" r:id="rId{4 + index}"/>' for index in range(1, len(slides) + 1))
    presentation = f'''<?xml version="1.0" encoding="UTF-8" standalone="yes"?><p:presentation xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"><p:sldMasterIdLst><p:sldMasterId id="2147483648" r:id="rId1"/></p:sldMasterIdLst><p:sldIdLst>{slide_ids}</p:sldIdLst><p:sldSz cx="12192000" cy="6858000" type="screen16x9"/><p:notesSz cx="6858000" cy="9144000"/><p:defaultTextStyle><a:defPPr><a:defRPr lang="id-ID"/></a:defPPr></p:defaultTextStyle></p:presentation>'''
    slide_rels = "".join(f'<Relationship Id="rId{4 + index}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slide" Target="slides/slide{index}.xml"/>' for index in range(1, len(slides) + 1))
    presentation_rels = f'''<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideMaster" Target="slideMasters/slideMaster1.xml"/><Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/presProps" Target="presProps.xml"/><Relationship Id="rId3" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/viewProps" Target="viewProps.xml"/><Relationship Id="rId4" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/tableStyles" Target="tableStyles.xml"/>{slide_rels}</Relationships>'''
    slide_master = '''<?xml version="1.0" encoding="UTF-8" standalone="yes"?><p:sldMaster xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"><p:cSld name="JUL.CO"><p:spTree><p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr><p:grpSpPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="0" cy="0"/><a:chOff x="0" y="0"/><a:chExt cx="0" cy="0"/></a:xfrm></p:grpSpPr></p:spTree></p:cSld><p:clrMap accent1="accent1" accent2="accent2" accent3="accent3" accent4="accent4" accent5="accent5" accent6="accent6" bg1="lt1" bg2="lt2" folHlink="folHlink" hlink="hlink" tx1="dk1" tx2="dk2"/><p:sldLayoutIdLst><p:sldLayoutId id="1" r:id="rId1"/></p:sldLayoutIdLst><p:txStyles><p:titleStyle><a:lvl1pPr><a:defRPr sz="3200" b="1"/></a:lvl1pPr></p:titleStyle><p:bodyStyle><a:lvl1pPr><a:defRPr sz="1800"/></a:lvl1pPr></p:bodyStyle><p:otherStyle><a:defPPr><a:defRPr lang="id-ID"/></a:defPPr></p:otherStyle></p:txStyles></p:sldMaster>'''
    master_rels = '''<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideLayout" Target="../slideLayouts/slideLayout1.xml"/><Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/theme" Target="../theme/theme1.xml"/></Relationships>'''
    slide_layout = '''<?xml version="1.0" encoding="UTF-8" standalone="yes"?><p:sldLayout xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" type="blank" preserve="1"><p:cSld name="Blank"><p:spTree><p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr><p:grpSpPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="0" cy="0"/><a:chOff x="0" y="0"/><a:chExt cx="0" cy="0"/></a:xfrm></p:grpSpPr></p:spTree></p:cSld><p:clrMapOvr><a:masterClrMapping/></p:clrMapOvr></p:sldLayout>'''
    layout_rels = '''<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideMaster" Target="../slideMasters/slideMaster1.xml"/></Relationships>'''
    theme = '''<?xml version="1.0" encoding="UTF-8" standalone="yes"?><a:theme xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" name="JUL.CO"><a:themeElements><a:clrScheme name="JUL.CO"><a:dk1><a:srgbClr val="10120F"/></a:dk1><a:lt1><a:srgbClr val="F4F6EF"/></a:lt1><a:dk2><a:srgbClr val="263020"/></a:dk2><a:lt2><a:srgbClr val="E7EBDD"/></a:lt2><a:accent1><a:srgbClr val="B8F238"/></a:accent1><a:accent2><a:srgbClr val="35C99A"/></a:accent2><a:accent3><a:srgbClr val="8B7CF6"/></a:accent3><a:accent4><a:srgbClr val="4AA8FF"/></a:accent4><a:accent5><a:srgbClr val="F2A63B"/></a:accent5><a:accent6><a:srgbClr val="D96666"/></a:accent6><a:hlink><a:srgbClr val="4AA8FF"/></a:hlink><a:folHlink><a:srgbClr val="8B7CF6"/></a:folHlink></a:clrScheme><a:fontScheme name="Arial"><a:majorFont><a:latin typeface="Arial"/><a:ea typeface=""/><a:cs typeface=""/></a:majorFont><a:minorFont><a:latin typeface="Arial"/><a:ea typeface=""/><a:cs typeface=""/></a:minorFont></a:fontScheme><a:fmtScheme name="JUL.CO"><a:fillStyleLst><a:solidFill><a:schemeClr val="phClr"/></a:solidFill></a:fillStyleLst><a:lnStyleLst><a:ln w="12700"><a:solidFill><a:schemeClr val="phClr"/></a:solidFill></a:ln></a:lnStyleLst><a:effectStyleLst><a:effectStyle><a:effectLst/></a:effectStyle></a:effectStyleLst><a:bgFillStyleLst><a:solidFill><a:schemeClr val="phClr"/></a:solidFill></a:bgFillStyleLst></a:fmtScheme></a:themeElements></a:theme>'''
    now = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    core = f'''<?xml version="1.0" encoding="UTF-8" standalone="yes"?><cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:dcterms="http://purl.org/dc/terms/" xmlns:dcmitype="http://purl.org/dc/dcmitype/" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"><dc:title>{escape(title)}</dc:title><dc:creator>JUL.CO</dc:creator><cp:lastModifiedBy>JUL.CO</cp:lastModifiedBy><dcterms:created xsi:type="dcterms:W3CDTF">{now}</dcterms:created><dcterms:modified xsi:type="dcterms:W3CDTF">{now}</dcterms:modified></cp:coreProperties>'''
    app = f'''<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Properties xmlns="http://schemas.openxmlformats.org/officeDocument/2006/extended-properties" xmlns:vt="http://schemas.openxmlformats.org/officeDocument/2006/docPropsVTypes"><Application>JUL.CO</Application><PresentationFormat>Widescreen</PresentationFormat><Slides>{len(slides)}</Slides><Notes>0</Notes><HiddenSlides>0</HiddenSlides></Properties>'''
    slide_rel = '''<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideLayout" Target="../slideLayouts/slideLayout1.xml"/></Relationships>'''
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        files = {
            "[Content_Types].xml": content_types, "_rels/.rels": root_rels,
            "docProps/core.xml": core, "docProps/app.xml": app,
            "ppt/presentation.xml": presentation, "ppt/_rels/presentation.xml.rels": presentation_rels,
            "ppt/slideMasters/slideMaster1.xml": slide_master,
            "ppt/slideMasters/_rels/slideMaster1.xml.rels": master_rels,
            "ppt/slideLayouts/slideLayout1.xml": slide_layout,
            "ppt/slideLayouts/_rels/slideLayout1.xml.rels": layout_rels,
            "ppt/theme/theme1.xml": theme,
            "ppt/presProps.xml": '<?xml version="1.0" encoding="UTF-8" standalone="yes"?><p:presentationPr xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"/>',
            "ppt/viewProps.xml": '<?xml version="1.0" encoding="UTF-8" standalone="yes"?><p:viewPr xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"/>',
            "ppt/tableStyles.xml": '<?xml version="1.0" encoding="UTF-8" standalone="yes"?><a:tblStyleLst xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" def="{5C22544A-7EE6-4342-B048-85BDC9FD1C3A}"/>',
        }
        for name, value in files.items():
            archive.writestr(name, value)
        for index, (slide_title, slide_body, title_slide) in enumerate(slides, 1):
            archive.writestr(f"ppt/slides/slide{index}.xml", _ppt_slide_xml(slide_title, slide_body, title_slide))
            archive.writestr(f"ppt/slides/_rels/slide{index}.xml.rels", slide_rel)


def export_learning_content(
    output_dir: Path,
    title: str,
    content: str,
    output_format: str,
    sources: list[dict[str, Any]] | None = None,
) -> ExportArtifact:
    fmt = output_format.lower().strip()
    if fmt not in EXPORT_FORMATS:
        raise ValueError("Format output harus PDF, PPTX, DOCX, atau HTML.")
    output_dir.mkdir(parents=True, exist_ok=True)
    extension, media_type = EXPORT_FORMATS[fmt]
    filename = f"{_safe_stem(title)}-{uuid.uuid4().hex[:8]}{extension}"
    path = output_dir / filename
    source_items = sources or []
    if fmt == "html":
        path.write_bytes(_html_document(title, content, source_items))
    elif fmt == "docx":
        _write_docx(path, title, content, source_items)
    elif fmt == "pdf":
        _write_pdf(path, title, content, source_items)
    else:
        _write_pptx(path, title, content, source_items)
    if not path.exists() or path.stat().st_size < 100:
        raise RuntimeError("File output gagal dibuat.")
    return ExportArtifact(path=path, media_type=media_type, filename=filename)
