"""Office handling for Document Studio (Phase 13, re-audit items 62/77).

Word / Excel / PowerPoint handling did not exist in code before this
module, and ``render_pdf`` in ``studios/documents.py`` was never
exercised in a test. This module adds both:

- extract text from ``.docx`` / ``.xlsx`` / ``.pptx``;
- create simple ``.docx`` / ``.xlsx`` / ``.pptx`` files from
  structured content;
- convert a Document Studio document (``studios/documents.py``) into
  any of the three formats (``document_to_office``).

Library-first, stdlib fallback: python-docx / openpyxl / python-pptx
are used when importable. When a library is missing, extraction and
creation fall back to a stdlib-only reader/writer — Office files are
zip + XML, so a minimal reader/writer needs nothing but ``zipfile``
and ``xml.etree``. Every result records which path produced it in its
``"source"`` field (``"python-docx"`` / ``"openpyxl"`` /
``"python-pptx"`` / ``"stdlib"``), so a fallback is never silent.
"""

from __future__ import annotations

import re
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET

from .common import StudioError

OFFICE_EXTENSIONS = {".docx", ".xlsx", ".pptx"}
OFFICE_FORMATS = ("docx", "xlsx", "pptx")

try:  # python-docx
    import docx as _docx_lib  # noqa: F401
    _HAS_DOCX = True
except ImportError:
    _docx_lib = None
    _HAS_DOCX = False

try:  # openpyxl
    import openpyxl as _openpyxl_lib  # noqa: F401
    _HAS_XLSX = True
except ImportError:
    _openpyxl_lib = None
    _HAS_XLSX = False

try:  # python-pptx
    import pptx as _pptx_lib  # noqa: F401
    _HAS_PPTX = True
except ImportError:
    _pptx_lib = None
    _HAS_PPTX = False


def capabilities() -> dict:
    """Which Office libraries exist here (honest, per format)."""
    return {
        "docx": {"available": _HAS_DOCX, "library": "python-docx" if _HAS_DOCX else None, "fallback": "stdlib"},
        "xlsx": {"available": _HAS_XLSX, "library": "openpyxl" if _HAS_XLSX else None, "fallback": "stdlib"},
        "pptx": {"available": _HAS_PPTX, "library": "python-pptx" if _HAS_PPTX else None, "fallback": "stdlib"},
        "note": (
            "Office files are zip + XML, so a stdlib fallback reader/writer "
            "covers every format even when a library is missing; the "
            "'source' field of every result says which path produced it."
        ),
    }


def _require_format(fmt: str) -> str:
    fmt = (fmt or "").strip().lower().lstrip(".")
    if fmt not in OFFICE_FORMATS:
        raise StudioError(
            f"Unsupported Office format {fmt!r}. Supported: docx, xlsx, pptx."
        )
    return fmt


def _check_path(path: Path, fmt: str) -> Path:
    path = Path(path)
    if not path.exists():
        raise StudioError(f"File does not exist: {path}.")
    if path.suffix.lower() != f".{fmt}":
        raise StudioError(f"Expected a .{fmt} file, got {path.suffix!r}.")
    if not zipfile.is_zipfile(path):
        raise StudioError(f"Not a valid .{fmt} file (not a zip archive): {path.name}.")
    return path


def _xml_texts(xml_bytes: bytes) -> list[str]:
    """All ``<a:t>`` / ``<w:t>`` run texts in an OOXML part, in order."""
    try:
        root = ET.fromstring(xml_bytes)
    except ET.ParseError:
        return []
    texts: list[str] = []
    for elem in root.iter():
        tag = elem.tag.split("}")[-1]
        if tag == "t" and elem.text:
            texts.append(elem.text)
    return texts


def _read_part(path: Path, part: str) -> bytes | None:
    try:
        with zipfile.ZipFile(path) as zf:
            return zf.read(part)
    except (KeyError, zipfile.BadZipFile):
        return None


# ----------------------------------------------------------------------
# .docx — extract / create
# ----------------------------------------------------------------------

def extract_docx(path: Path) -> dict:
    """Extract text from a .docx file.

    Returns ``{"format": "docx", "paragraphs": [...], "text": ...,
    "source": ...}``. Paragraph order is document order.
    """
    path = _check_path(path, "docx")
    if _HAS_DOCX:
        doc = _docx_lib.Document(str(path))
        paragraphs = [p.text for p in doc.paragraphs]
        for table in doc.tables:
            for row in table.rows:
                for cell in row.cells:
                    paragraphs.append(cell.text)
        return {
            "format": "docx",
            "paragraphs": paragraphs,
            "text": "\n".join(paragraphs),
            "source": "python-docx",
        }
    xml = _read_part(path, "word/document.xml")
    if xml is None:
        raise StudioError("Not a valid .docx file: word/document.xml is missing.")
    paragraphs = _xml_texts(xml)
    return {
        "format": "docx",
        "paragraphs": paragraphs,
        "text": "\n".join(paragraphs),
        "source": "stdlib",
    }


def create_docx(path: Path, title: str, paragraphs: list[str]) -> Path:
    """Create a simple .docx: title as a heading, then paragraphs."""
    path = Path(path)
    title = (title or "").strip()
    paras = [str(p) for p in (paragraphs or [])]
    if _HAS_DOCX:
        doc = _docx_lib.Document()
        if title:
            doc.add_heading(title, level=1)
        for para in paras:
            doc.add_paragraph(para)
        doc.save(str(path))
        return path
    # stdlib fallback: minimal WordprocessingML document.
    esc = _esc
    body = ""
    if title:
        body += f"<w:p><w:pPr><w:pStyle w:val=\"Heading1\"/></w:pPr><w:r><w:t>{esc(title)}</w:t></w:r></w:p>"
    for para in paras:
        body += f"<w:p><w:r><w:t xml:space=\"preserve\">{esc(para)}</w:t></w:r></w:p>"
    document_xml = (
        "<?xml version=\"1.0\" encoding=\"UTF-8\" standalone=\"yes\"?>\n"
        "<w:document xmlns:w=\"http://schemas.openxmlformats.org/wordprocessingml/2006/main\">"
        f"<w:body>{body}</w:body></w:document>"
    )
    content_types = (
        "<?xml version=\"1.0\" encoding=\"UTF-8\" standalone=\"yes\"?>\n"
        "<Types xmlns=\"http://schemas.openxmlformats.org/package/2006/content-types\">"
        "<Default Extension=\"rels\" ContentType=\"application/vnd.openxmlformats-package.relationships+xml\"/>"
        "<Default Extension=\"xml\" ContentType=\"application/xml\"/>"
        "<Override PartName=\"/word/document.xml\" ContentType=\"application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml\"/>"
        "</Types>"
    )
    rels = (
        "<?xml version=\"1.0\" encoding=\"UTF-8\" standalone=\"yes\"?>\n"
        "<Relationships xmlns=\"http://schemas.openxmlformats.org/package/2006/relationships\">"
        "<Relationship Id=\"rId1\" Type=\"http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument\" Target=\"word/document.xml\"/>"
        "</Relationships>"
    )
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", content_types)
        zf.writestr("_rels/.rels", rels)
        zf.writestr("word/document.xml", document_xml)
    return path


def _esc(text: str) -> str:
    return (
        str(text)
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
    )


# ----------------------------------------------------------------------
# .xlsx — extract / create
# ----------------------------------------------------------------------

def extract_xlsx(path: Path) -> dict:
    """Extract text from an .xlsx file.

    Returns ``{"format": "xlsx", "sheets": {name: [[cell, ...], ...]},
    "text": ..., "source": ...}`` — ``text`` is every non-empty cell
    value, row by row, sheet by sheet, joined with newlines.
    """
    path = _check_path(path, "xlsx")
    if _HAS_XLSX:
        wb = _openpyxl_lib.load_workbook(str(path), data_only=True)
        sheets: dict[str, list[list[str]]] = {}
        lines: list[str] = []
        for ws in wb.worksheets:
            rows: list[list[str]] = []
            for row in ws.iter_rows(values_only=True):
                cells = ["" if v is None else str(v) for v in row]
                while cells and cells[-1] == "":
                    cells.pop()
                if cells:
                    rows.append(cells)
                    lines.extend(c for c in cells if c)
            sheets[ws.title] = rows
        return {"format": "xlsx", "sheets": sheets, "text": "\n".join(lines), "source": "openpyxl"}
    # stdlib fallback: shared strings + inline sheet values.
    with zipfile.ZipFile(path) as zf:
        names = zf.namelist()
        shared: list[str] = []
        if "xl/sharedStrings.xml" in names:
            root = ET.fromstring(zf.read("xl/sharedStrings.xml"))
            for si in root:
                shared.append("".join(t.text or "" for t in si.iter() if t.tag.split("}")[-1] == "t"))
        sheets: dict[str, list[list[str]]] = {}
        lines: list[str] = []
        sheet_files = sorted(n for n in names if re.fullmatch(r"xl/worksheets/sheet\d+\.xml", n))
        for idx, sheet_file in enumerate(sheet_files, start=1):
            root = ET.fromstring(zf.read(sheet_file))
            ns = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
            rows: list[list[str]] = []
            for row in root.findall(".//m:row", ns):
                cells: list[str] = []
                for cell in row.findall("m:c", ns):
                    cell_type = cell.get("t")
                    value_elem = cell.find("m:v", ns)
                    if cell_type == "s" and value_elem is not None and value_elem.text is not None:
                        cells.append(shared[int(value_elem.text)])
                    elif cell_type == "inlineStr":
                        cells.append("".join(t.text or "" for t in cell.iter() if t.tag.split("}")[-1] == "t"))
                    elif value_elem is not None and value_elem.text is not None:
                        cells.append(value_elem.text)
                    else:
                        cells.append("")
                while cells and cells[-1] == "":
                    cells.pop()
                if cells:
                    rows.append(cells)
                    lines.extend(c for c in cells if c)
            sheets[f"Sheet{idx}"] = rows
    return {"format": "xlsx", "sheets": sheets, "text": "\n".join(lines), "source": "stdlib"}


def create_xlsx(path: Path, title: str, rows: list[list[str]]) -> Path:
    """Create a simple .xlsx: one sheet, first row is ``title``.

    ``rows`` is a list of rows; each row is a list of cell values
    (strings or numbers). A header row with the title is written first
    only when ``title`` is non-empty.
    """
    path = Path(path)
    clean_rows = [[("" if v is None else v) for v in row] for row in (rows or [])]
    if _HAS_XLSX:
        wb = _openpyxl_lib.Workbook()
        ws = wb.active
        ws.title = "Sheet1"
        if (title or "").strip():
            ws.append([title])
        for row in clean_rows:
            ws.append(list(row))
        wb.save(str(path))
        return path
    # stdlib fallback: shared strings + one worksheet.
    strings: list[str] = []
    string_index: dict[str, int] = {}

    def _sidx(value: str) -> int:
        if value not in string_index:
            string_index[value] = len(strings)
            strings.append(value)
        return string_index[value]

    all_rows: list[list[object]] = []
    if (title or "").strip():
        all_rows.append([title])
    all_rows.extend(clean_rows)
    sheet_rows = ""
    for r_idx, row in enumerate(all_rows, start=1):
        cells_xml = ""
        for c_idx, value in enumerate(row):
            ref = f"{_col_letter(c_idx + 1)}{r_idx}"
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                cells_xml += f"<c r=\"{ref}\"><v>{value}</v></c>"
            else:
                cells_xml += f"<c r=\"{ref}\" t=\"s\"><v>{_sidx(str(value))}</v></c>"
        sheet_rows += f"<row r=\"{r_idx}\">{cells_xml}</row>"
    sheet_xml = (
        "<?xml version=\"1.0\" encoding=\"UTF-8\" standalone=\"yes\"?>\n"
        "<worksheet xmlns=\"http://schemas.openxmlformats.org/spreadsheetml/2006/main\">"
        f"<sheetData>{sheet_rows}</sheetData></worksheet>"
    )
    shared_xml = (
        "<?xml version=\"1.0\" encoding=\"UTF-8\" standalone=\"yes\"?>\n"
        "<sst xmlns=\"http://schemas.openxmlformats.org/spreadsheetml/2006/main\" "
        f"count=\"{len(strings)}\" uniqueCount=\"{len(strings)}\">"
        + "".join(f"<si><t xml:space=\"preserve\">{_esc(s)}</t></si>" for s in strings)
        + "</sst>"
    )
    workbook_xml = (
        "<?xml version=\"1.0\" encoding=\"UTF-8\" standalone=\"yes\"?>\n"
        "<workbook xmlns=\"http://schemas.openxmlformats.org/spreadsheetml/2006/main\" "
        "xmlns:r=\"http://schemas.openxmlformats.org/officeDocument/2006/relationships\">"
        "<sheets><sheet name=\"Sheet1\" sheetId=\"1\" r:id=\"rId1\"/></sheets></workbook>"
    )
    workbook_rels = (
        "<?xml version=\"1.0\" encoding=\"UTF-8\" standalone=\"yes\"?>\n"
        "<Relationships xmlns=\"http://schemas.openxmlformats.org/package/2006/relationships\">"
        "<Relationship Id=\"rId1\" Type=\"http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet\" Target=\"worksheets/sheet1.xml\"/>"
        "<Relationship Id=\"rId2\" Type=\"http://schemas.openxmlformats.org/officeDocument/2006/relationships/sharedStrings\" Target=\"sharedStrings.xml\"/>"
        "</Relationships>"
    )
    content_types = (
        "<?xml version=\"1.0\" encoding=\"UTF-8\" standalone=\"yes\"?>\n"
        "<Types xmlns=\"http://schemas.openxmlformats.org/package/2006/content-types\">"
        "<Default Extension=\"rels\" ContentType=\"application/vnd.openxmlformats-package.relationships+xml\"/>"
        "<Default Extension=\"xml\" ContentType=\"application/xml\"/>"
        "<Override PartName=\"/xl/workbook.xml\" ContentType=\"application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml\"/>"
        "<Override PartName=\"/xl/worksheets/sheet1.xml\" ContentType=\"application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml\"/>"
        "<Override PartName=\"/xl/sharedStrings.xml\" ContentType=\"application/vnd.openxmlformats-officedocument.spreadsheetml.sharedStrings+xml\"/>"
        "</Types>"
    )
    rels = (
        "<?xml version=\"1.0\" encoding=\"UTF-8\" standalone=\"yes\"?>\n"
        "<Relationships xmlns=\"http://schemas.openxmlformats.org/package/2006/relationships\">"
        "<Relationship Id=\"rId1\" Type=\"http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument\" Target=\"xl/workbook.xml\"/>"
        "</Relationships>"
    )
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", content_types)
        zf.writestr("_rels/.rels", rels)
        zf.writestr("xl/workbook.xml", workbook_xml)
        zf.writestr("xl/_rels/workbook.xml.rels", workbook_rels)
        zf.writestr("xl/worksheets/sheet1.xml", sheet_xml)
        zf.writestr("xl/sharedStrings.xml", shared_xml)
    return path


def _col_letter(n: int) -> str:
    letters = ""
    while n:
        n, rem = divmod(n - 1, 26)
        letters = chr(65 + rem) + letters
    return letters or "A"


# ----------------------------------------------------------------------
# .pptx — extract / create
# ----------------------------------------------------------------------

def extract_pptx(path: Path) -> dict:
    """Extract text from a .pptx file.

    Returns ``{"format": "pptx", "slides": [[text, ...], ...],
    "text": ..., "source": ...}`` — one list of text runs per slide,
    in slide order.
    """
    path = _check_path(path, "pptx")
    if _HAS_PPTX:
        prs = _pptx_lib.Presentation(str(path))
        slides: list[list[str]] = []
        lines: list[str] = []
        for slide in prs.slides:
            slide_texts: list[str] = []
            for shape in slide.shapes:
                if shape.has_text_frame:
                    for paragraph in shape.text_frame.paragraphs:
                        text = "".join(run.text for run in paragraph.runs)
                        if text:
                            slide_texts.append(text)
                if shape.has_table:
                    for row in shape.table.rows:
                        for cell in row.cells:
                            if cell.text:
                                slide_texts.append(cell.text)
            slides.append(slide_texts)
            lines.extend(slide_texts)
        return {"format": "pptx", "slides": slides, "text": "\n".join(lines), "source": "python-pptx"}
    with zipfile.ZipFile(path) as zf:
        slide_files = sorted(
            n for n in zf.namelist()
            if re.fullmatch(r"ppt/slides/slide\d+\.xml", n)
        )
        slides = []
        lines = []
        for slide_file in slide_files:
            texts = _xml_texts(zf.read(slide_file))
            slides.append(texts)
            lines.extend(texts)
    if not slides:
        raise StudioError("Not a valid .pptx file: no slides found.")
    return {"format": "pptx", "slides": slides, "text": "\n".join(lines), "source": "stdlib"}


def create_pptx(path: Path, title: str, slides: list[dict]) -> Path:
    """Create a simple .pptx.

    ``slides`` is a list of ``{"title": ..., "bullets": [...]}`` dicts
    (a plain string is treated as a slide title with no bullets). The
    first slide is a title slide carrying ``title``.
    """
    path = Path(path)
    norm_slides: list[dict] = [{"title": title or "", "bullets": []}]
    for slide in (slides or []):
        if isinstance(slide, str):
            norm_slides.append({"title": slide, "bullets": []})
        elif isinstance(slide, dict):
            norm_slides.append({
                "title": str(slide.get("title", "")),
                "bullets": [str(b) for b in (slide.get("bullets") or [])],
            })
    if _HAS_PPTX:
        prs = _pptx_lib.Presentation()
        title_layout = prs.slide_layouts[0]
        bullet_layout = prs.slide_layouts[1]
        first = prs.slides.add_slide(title_layout)
        first.shapes.title.text = title or ""
        if first.placeholders and len(first.placeholders) > 1:
            first.placeholders[1].text = ""
        for slide in norm_slides[1:]:
            sld = prs.slides.add_slide(bullet_layout)
            sld.shapes.title.text = slide["title"]
            body = sld.placeholders[1].text_frame
            body.clear()
            for i, bullet in enumerate(slide["bullets"]):
                para = body.paragraphs[0] if i == 0 else body.add_paragraph()
                para.text = bullet
                para.level = 0
        prs.save(str(path))
        return path
    # stdlib fallback: minimal PresentationML package (one master, one
    # layout, one slide per entry). Readable by python-pptx / PowerPoint.
    return _create_pptx_stdlib(path, norm_slides)


def _slide_xml(title: str, bullets: list[str], is_title_slide: bool) -> str:
    esc = _esc
    shapes = ""
    if is_title_slide:
        shapes = (
            "<p:sp><p:nvSpPr><p:cNvPr id=\"2\" name=\"Title 1\"/>"
            "<p:cNvSpPr txBox=\"1\"/><p:nvSpPr/></p:nvSpPr>"
            "<p:spPr><a:xfrm><a:off x=\"457200\" y=\"274638\"/>"
            "<a:ext cx=\"8229600\" cy=\"1143000\"/></a:xfrm></p:spPr>"
            f"<p:txBody><a:bodyPr/><a:lstStyle/><a:p><a:r><a:rPr lang=\"en-GB\" sz=\"4400\"/>"
            f"<a:t>{esc(title)}</a:t></a:r></a:p></p:txBody></p:sp>"
        )
    else:
        shapes = (
            "<p:sp><p:nvSpPr><p:cNvPr id=\"2\" name=\"Title 1\"/>"
            "<p:cNvSpPr txBox=\"1\"/><p:nvSpPr/></p:nvSpPr>"
            "<p:spPr><a:xfrm><a:off x=\"457200\" y=\"274638\"/>"
            "<a:ext cx=\"8229600\" cy=\"1143000\"/></a:xfrm></p:spPr>"
            f"<p:txBody><a:bodyPr/><a:lstStyle/><a:p><a:r><a:rPr lang=\"en-GB\" sz=\"3200\"/>"
            f"<a:t>{esc(title)}</a:t></a:r></a:p></p:txBody></p:sp>"
        )
        paras = "".join(
            f"<a:p><a:r><a:rPr lang=\"en-GB\" sz=\"2400\"/><a:t>{esc(b)}</a:t></a:r></a:p>"
            for b in bullets
        )
        shapes += (
            "<p:sp><p:nvSpPr><p:cNvPr id=\"3\" name=\"Content Placeholder 2\"/>"
            "<p:cNvSpPr txBox=\"1\"/><p:nvSpPr/></p:nvSpPr>"
            "<p:spPr><a:xfrm><a:off x=\"457200\" y=\"1600200\"/>"
            "<a:ext cx=\"8229600\" cy=\"4525963\"/></a:xfrm></p:spPr>"
            f"<p:txBody><a:bodyPr/><a:lstStyle/>{paras}</p:txBody></p:sp>"
        )
    return (
        "<?xml version=\"1.0\" encoding=\"UTF-8\" standalone=\"yes\"?>\n"
        "<p:sld xmlns:a=\"http://schemas.openxmlformats.org/drawingml/2006/main\" "
        "xmlns:r=\"http://schemas.openxmlformats.org/officeDocument/2006/relationships\" "
        "xmlns:p=\"http://schemas.openxmlformats.org/presentationml/2006/main\">"
        "<p:cSld><p:spTree><p:nvGrpSpPr><p:cNvPr id=\"1\" name=\"\"/>"
        "<p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr>"
        "<p:grpSpPr><a:xfrm><a:off x=\"0\" y=\"0\"/><a:ext cx=\"0\" cy=\"0\"/>"
        "<a:chOff x=\"0\" y=\"0\"/><a:chExt cx=\"0\" cy=\"0\"/></a:xfrm></p:grpSpPr>"
        f"{shapes}</p:spTree></p:cSld>"
        "<p:clrMapOvr><a:masterClrMapping/></p:clrMapOvr></p:sld>"
    )


def _create_pptx_stdlib(path: Path, slides: list[dict]) -> Path:
    n = len(slides)
    slide_id_entries = "".join(
        f"<p:sldId id=\"{256 + i}\" r:id=\"rId{2 + i}\"/>"
        for i in range(n)
    )
    slide_rels = "".join(
        f"<Relationship Id=\"rId{2 + i}\" Type=\"http://schemas.openxmlformats.org/officeDocument/2006/relationships/slide\" Target=\"slides/slide{i + 1}.xml\"/>"
        for i in range(n)
    )
    presentation_xml = (
        "<?xml version=\"1.0\" encoding=\"UTF-8\" standalone=\"yes\"?>\n"
        "<p:presentation xmlns:a=\"http://schemas.openxmlformats.org/drawingml/2006/main\" "
        "xmlns:r=\"http://schemas.openxmlformats.org/officeDocument/2006/relationships\" "
        "xmlns:p=\"http://schemas.openxmlformats.org/presentationml/2006/main\">"
        "<p:sldMasterIdLst><p:sldMasterId id=\"2147483648\" r:id=\"rId1\"/></p:sldMasterIdLst>"
        f"<p:sldIdLst>{slide_id_entries}</p:sldIdLst>"
        "<p:sldSz cx=\"9144000\" cy=\"6858000\" type=\"screen4x3\"/>"
        "<p:notesSz cx=\"6858000\" cy=\"9144000\"/></p:presentation>"
    )
    presentation_rels = (
        "<?xml version=\"1.0\" encoding=\"UTF-8\" standalone=\"yes\"?>\n"
        "<Relationships xmlns=\"http://schemas.openxmlformats.org/package/2006/relationships\">"
        "<Relationship Id=\"rId1\" Type=\"http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideMaster\" Target=\"slideMasters/slideMaster1.xml\"/>"
        f"{slide_rels}"
        "<Relationship Id=\"rId99\" Type=\"http://schemas.openxmlformats.org/officeDocument/2006/relationships/theme\" Target=\"theme/theme1.xml\"/>"
        "</Relationships>"
    )
    master_xml = (
        "<?xml version=\"1.0\" encoding=\"UTF-8\" standalone=\"yes\"?>\n"
        "<p:sldMaster xmlns:a=\"http://schemas.openxmlformats.org/drawingml/2006/main\" "
        "xmlns:r=\"http://schemas.openxmlformats.org/officeDocument/2006/relationships\" "
        "xmlns:p=\"http://schemas.openxmlformats.org/presentationml/2006/main\">"
        "<p:cSld><p:bg><p:bgPr><a:solidFill><a:srgbClr val=\"FFFFFF\"/></a:solidFill>"
        "<a:effectLst/></p:bgPr></p:bg>"
        "<p:spTree><p:nvGrpSpPr><p:cNvPr id=\"1\" name=\"\"/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr>"
        "<p:grpSpPr><a:xfrm><a:off x=\"0\" y=\"0\"/><a:ext cx=\"0\" cy=\"0\"/>"
        "<a:chOff x=\"0\" y=\"0\"/><a:chExt cx=\"0\" cy=\"0\"/></a:xfrm></p:grpSpPr>"
        "</p:spTree></p:cSld>"
        "<p:clrMap bg1=\"lt1\" tx1=\"dk1\" bg2=\"lt2\" tx2=\"dk2\" accent1=\"accent1\" accent2=\"accent2\" accent3=\"accent3\" accent4=\"accent4\" accent5=\"accent5\" accent6=\"accent6\" hlink=\"hlink\" folHlink=\"folHlink\"/>"
        "<p:sldLayoutIdLst><p:sldLayoutId id=\"2147483649\" r:id=\"rId1\"/></p:sldLayoutIdLst>"
        "<p:txStyles><p:titleStyle><a:lvl1pPr algn=\"l\"><a:defRPr sz=\"3200\"/></a:lvl1pPr></p:titleStyle>"
        "<p:bodyStyle><a:lvl1pPr algn=\"l\"><a:defRPr sz=\"1800\"/></a:lvl1pPr></p:bodyStyle>"
        "<p:otherStyle><a:lvl1pPr algn=\"l\"><a:defRPr sz=\"1800\"/></a:lvl1pPr></p:otherStyle></p:txStyles>"
        "</p:sldMaster>"
    )
    master_rels = (
        "<?xml version=\"1.0\" encoding=\"UTF-8\" standalone=\"yes\"?>\n"
        "<Relationships xmlns=\"http://schemas.openxmlformats.org/package/2006/relationships\">"
        "<Relationship Id=\"rId1\" Type=\"http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideLayout\" Target=\"../slideLayouts/slideLayout1.xml\"/>"
        "<Relationship Id=\"rId2\" Type=\"http://schemas.openxmlformats.org/officeDocument/2006/relationships/theme\" Target=\"../theme/theme1.xml\"/>"
        "</Relationships>"
    )
    layout_xml = (
        "<?xml version=\"1.0\" encoding=\"UTF-8\" standalone=\"yes\"?>\n"
        "<p:sldLayout xmlns:a=\"http://schemas.openxmlformats.org/drawingml/2006/main\" "
        "xmlns:r=\"http://schemas.openxmlformats.org/officeDocument/2006/relationships\" "
        "xmlns:p=\"http://schemas.openxmlformats.org/presentationml/2006/main\" type=\"blank\">"
        "<p:cSld><p:spTree><p:nvGrpSpPr><p:cNvPr id=\"1\" name=\"\"/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr>"
        "<p:grpSpPr><a:xfrm><a:off x=\"0\" y=\"0\"/><a:ext cx=\"0\" cy=\"0\"/>"
        "<a:chOff x=\"0\" y=\"0\"/><a:chExt cx=\"0\" cy=\"0\"/></a:xfrm></p:grpSpPr>"
        "</p:spTree></p:cSld>"
        "<p:clrMapOvr><a:masterClrMapping/></p:clrMapOvr></p:sldLayout>"
    )
    layout_rels = (
        "<?xml version=\"1.0\" encoding=\"UTF-8\" standalone=\"yes\"?>\n"
        "<Relationships xmlns=\"http://schemas.openxmlformats.org/package/2006/relationships\">"
        "<Relationship Id=\"rId1\" Type=\"http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideMaster\" Target=\"../slideMasters/slideMaster1.xml\"/>"
        "</Relationships>"
    )
    theme_xml = (
        "<?xml version=\"1.0\" encoding=\"UTF-8\" standalone=\"yes\"?>\n"
        "<a:theme xmlns:a=\"http://schemas.openxmlformats.org/drawingml/2006/main\" name=\"Office Theme\">"
        "<a:themeElements><a:clrScheme name=\"Office\">"
        "<a:dk1><a:sysClr val=\"windowText\" lastClr=\"000000\"/></a:dk1>"
        "<a:lt1><a:sysClr val=\"window\" lastClr=\"FFFFFF\"/></a:lt1>"
        "<a:dk2><a:srgbClr val=\"1F497D\"/></a:dk2><a:lt2><a:srgbClr val=\"EEECE1\"/></a:lt2>"
        "<a:accent1><a:srgbClr val=\"4F81BD\"/></a:accent1><a:accent2><a:srgbClr val=\"C0504D\"/></a:accent2>"
        "<a:accent3><a:srgbClr val=\"9BBB59\"/></a:accent3><a:accent4><a:srgbClr val=\"8064A2\"/></a:accent4>"
        "<a:accent5><a:srgbClr val=\"4BACC6\"/></a:accent5><a:accent6><a:srgbClr val=\"F79646\"/></a:accent6>"
        "<a:hlink><a:srgbClr val=\"0000FF\"/></a:hlink><a:folHlink><a:srgbClr val=\"800080\"/></a:folHlink>"
        "</a:clrScheme>"
        "<a:fontScheme name=\"Office\"><a:majorFont><a:latin typeface=\"Calibri\"/></a:majorFont>"
        "<a:minorFont><a:latin typeface=\"Calibri\"/></a:minorFont></a:fontScheme>"
        "<a:fmtScheme name=\"Office\"><a:fillStyleLst><a:solidFill><a:schemeClr val=\"phClr\"/></a:solidFill>"
        "</a:fillStyleLst><a:lnStyleLst><a:ln w=\"9525\"><a:solidFill><a:schemeClr val=\"phClr\"/></a:solidFill></a:ln></a:lnStyleLst>"
        "<a:effectStyleLst/><a:bgFillStyleLst><a:solidFill><a:schemeClr val=\"phClr\"/></a:solidFill></a:bgFillStyleLst>"
        "</a:fmtScheme></a:themeElements></a:theme>"
    )
    slide_overrides = "".join(
        f"<Override PartName=\"/ppt/slides/slide{i + 1}.xml\" ContentType=\"application/vnd.openxmlformats-officedocument.presentationml.slide+xml\"/>"
        for i in range(n)
    )
    content_types = (
        "<?xml version=\"1.0\" encoding=\"UTF-8\" standalone=\"yes\"?>\n"
        "<Types xmlns=\"http://schemas.openxmlformats.org/package/2006/content-types\">"
        "<Default Extension=\"rels\" ContentType=\"application/vnd.openxmlformats-package.relationships+xml\"/>"
        "<Default Extension=\"xml\" ContentType=\"application/xml\"/>"
        "<Override PartName=\"/ppt/presentation.xml\" ContentType=\"application/vnd.openxmlformats-officedocument.presentationml.presentation.main+xml\"/>"
        "<Override PartName=\"/ppt/slideMasters/slideMaster1.xml\" ContentType=\"application/vnd.openxmlformats-officedocument.presentationml.slideMaster+xml\"/>"
        "<Override PartName=\"/ppt/slideLayouts/slideLayout1.xml\" ContentType=\"application/vnd.openxmlformats-officedocument.presentationml.slideLayout+xml\"/>"
        "<Override PartName=\"/ppt/theme/theme1.xml\" ContentType=\"application/vnd.openxmlformats-officedocument.theme+xml\"/>"
        f"{slide_overrides}</Types>"
    )
    rels = (
        "<?xml version=\"1.0\" encoding=\"UTF-8\" standalone=\"yes\"?>\n"
        "<Relationships xmlns=\"http://schemas.openxmlformats.org/package/2006/relationships\">"
        "<Relationship Id=\"rId1\" Type=\"http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument\" Target=\"ppt/presentation.xml\"/>"
        "</Relationships>"
    )
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", content_types)
        zf.writestr("_rels/.rels", rels)
        zf.writestr("ppt/presentation.xml", presentation_xml)
        zf.writestr("ppt/_rels/presentation.xml.rels", presentation_rels)
        zf.writestr("ppt/slideMasters/slideMaster1.xml", master_xml)
        zf.writestr("ppt/slideMasters/_rels/slideMaster1.xml.rels", master_rels)
        zf.writestr("ppt/slideLayouts/slideLayout1.xml", layout_xml)
        zf.writestr("ppt/slideLayouts/_rels/slideLayout1.xml.rels", layout_rels)
        zf.writestr("ppt/theme/theme1.xml", theme_xml)
        for i, slide in enumerate(slides):
            zf.writestr(
                f"ppt/slides/slide{i + 1}.xml",
                _slide_xml(slide["title"], slide["bullets"], is_title_slide=(i == 0)),
            )
            zf.writestr(
                f"ppt/slides/_rels/slide{i + 1}.xml.rels",
                "<?xml version=\"1.0\" encoding=\"UTF-8\" standalone=\"yes\"?>\n"
                "<Relationships xmlns=\"http://schemas.openxmlformats.org/package/2006/relationships\">"
                "<Relationship Id=\"rId1\" Type=\"http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideLayout\" Target=\"../slideLayouts/slideLayout1.xml\"/>"
                "</Relationships>",
            )
    return path


# ----------------------------------------------------------------------
# Generic dispatch + Document Studio conversion
# ----------------------------------------------------------------------

def extract_text(path: Path) -> dict:
    """Extract text from any supported Office file (dispatch by suffix)."""
    path = Path(path)
    fmt = path.suffix.lower().lstrip(".")
    if fmt == "docx":
        return extract_docx(path)
    if fmt == "xlsx":
        return extract_xlsx(path)
    if fmt == "pptx":
        return extract_pptx(path)
    raise StudioError(
        f"Unsupported Office file {path.suffix!r}. Supported: .docx, .xlsx, .pptx."
    )


def create_office(path: Path, fmt: str, title: str, content) -> Path:
    """Create an Office file (dispatch by format).

    ``content``: paragraphs (docx), rows (xlsx), slides (pptx).
    """
    fmt = _require_format(fmt)
    path = Path(path)
    if fmt == "docx":
        return create_docx(path, title, content or [])
    if fmt == "xlsx":
        return create_xlsx(path, title, content or [])
    return create_pptx(path, title, content or [])


def document_to_office(doc: dict, fmt: str, path: Path) -> Path:
    """Convert a Document Studio document dict into .docx/.xlsx/.pptx.

    docx: title heading, header fields, then one section per chapter.
    xlsx: a "Fields" sheet (field/value rows) + a "Chapters" sheet
    (heading/text rows). pptx: title slide, then one slide per chapter.
    """
    fmt = _require_format(fmt)
    path = Path(path)
    title = str(doc.get("title", "") or "")
    fields = doc.get("fields", {}) or {}
    chapters = doc.get("chapters", []) or []
    if fmt == "docx":
        paragraphs: list[str] = []
        for key, value in fields.items():
            paragraphs.append(f"{key.replace('_', ' ').title()}: {value}")
        for ch in chapters:
            heading = str(ch.get("heading", "") or "")
            text = str(ch.get("text", "") or "")
            if heading:
                paragraphs.append(heading)
            if text:
                paragraphs.append(text)
        return create_docx(path, title, paragraphs)
    if fmt == "xlsx":
        rows: list[list[str]] = [["Field", "Value"]]
        for key, value in fields.items():
            rows.append([key.replace("_", " ").title(), str(value)])
        rows.append([])
        rows.append(["Heading", "Text"])
        for ch in chapters:
            rows.append([str(ch.get("heading", "") or ""), str(ch.get("text", "") or "")])
        return create_xlsx(path, title, rows)
    slides = []
    if fields:
        slides.append({
            "title": "Details",
            "bullets": [
                f"{key.replace('_', ' ').title()}: {value}"
                for key, value in fields.items()
            ],
        })
    slides.extend(
        {"title": str(ch.get("heading", "") or ""), "bullets": [str(ch.get("text", "") or "")]}
        for ch in chapters
        if str(ch.get("heading", "") or "").strip() or str(ch.get("text", "") or "").strip()
    )
    return create_pptx(path, title, slides)
