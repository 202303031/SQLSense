"""Extract tables and text from an uploaded PDF, in a separate process.

The API calls `await run_extract(data, limits)`. That starts `python -I pdf_extract.py` with
the PDF on stdin and the limits as a JSON argument, waits at most `timeout_seconds` and kills
the child after that. The child caps its own CPU time and (on Linux) address space, so a PDF
that decompresses to gigabytes or makes pdfminer loop cannot take the API worker with it
(D35). The child prints one JSON object: the extraction, or {"error": {"code", "message"}}.

This file imports only the standard library at module level and nothing from `backend`, so
the child starts fast and does not load the app (or torch) a second time.

What comes out (D33, D34):
- tables: pdfplumber's default (ruling lines) table finder, first row = header. A table that
  starts a page, directly after a page that ended with a table of the same header, is a
  continuation: its repeated header row is dropped and its rows are appended. Each table is
  keyed by where it starts, `p<page>_<n>` (n-th table pdfplumber found on that page), which
  re-upload uses to find "the same table" in a new file.
- text: each page's text outside its tables, for retrieval. Pages without any text but with
  images are scans: OCR'd with Tesseract when available (text only, never tables), otherwise
  listed in `skipped`.
"""
from __future__ import annotations

import asyncio
import io
import json
import os
import sys
from dataclasses import asdict, dataclass, field
from typing import Any

ERRORS = {
    "not_pdf": "The file is not a PDF",
    "encrypted": "The PDF is password-protected; remove the password and upload it again",
    "malformed": "The PDF could not be read; it may be damaged",
    "too_many_pages": "The PDF has too many pages",
    "resources": "The PDF needs more time or memory to read than allowed",
}


@dataclass
class Limits:
    max_pages: int = 100
    max_tables: int = 50
    max_cells: int = 1_000_000          # all tables together
    max_text_chars: int = 2_000_000     # all pages together
    timeout_seconds: float = 120
    memory_mb: int = 2048               # RLIMIT_AS of the child, Linux only
    ocr: bool = True
    ocr_max_pages: int = 20
    ocr_dpi: int = 200
    ocr_lang: str = "eng"
    ocr_page_timeout_seconds: float = 30


@dataclass
class PdfTable:
    key: str            # p<first page>_<position on that page>
    page: int
    pages: list[int]
    header: list[str]
    rows: list[list[str]]


@dataclass
class PdfPageText:
    page: int
    text: str
    ocr: bool = False


@dataclass
class Extraction:
    page_count: int
    tables: list[PdfTable] = field(default_factory=list)
    pages: list[PdfPageText] = field(default_factory=list)
    skipped: list[dict[str, Any]] = field(default_factory=list)  # {page, reason}
    ocr_available: bool = False

    @classmethod
    def from_json(cls, d: dict[str, Any]) -> "Extraction":
        return cls(page_count=d["page_count"], tables=[PdfTable(**t) for t in d["tables"]],
                   pages=[PdfPageText(**p) for p in d["pages"]], skipped=d["skipped"],
                   ocr_available=d["ocr_available"])


class ExtractError(Exception):
    def __init__(self, code: str, message: str | None = None):
        super().__init__(message or ERRORS[code])
        self.code = code


# --------------------------------------------------------------------------- child side

def _clean(cell: Any) -> str:
    return " ".join(str(cell).split()) if cell is not None else ""


def _table_rows(raw: list[list[Any]]) -> list[list[str]]:
    rows = [[_clean(c) for c in r] for r in raw]
    rows = [r for r in rows if any(r)]
    if not rows:
        return []
    width = max(len(r) for r in rows)
    rows = [r + [""] * (width - len(r)) for r in rows]
    keep = [j for j in range(width) if any(r[j] for r in rows)]  # drop columns empty everywhere
    return [[r[j] for j in keep] for r in rows]


def _ocr_available(limits: Limits) -> bool:
    if not limits.ocr:
        return False
    try:
        import pytesseract

        pytesseract.get_tesseract_version()
        return True
    except Exception:  # noqa: BLE001 - not installed / not on PATH
        return False


def _ocr(page: Any, limits: Limits) -> str:
    import pytesseract

    image = page.to_image(resolution=limits.ocr_dpi).original
    return pytesseract.image_to_string(image, lang=limits.ocr_lang, timeout=limits.ocr_page_timeout_seconds)


def _open(data: bytes):
    import pdfplumber
    from pdfminer.pdfdocument import PDFEncryptionError, PDFPasswordIncorrect

    if b"%PDF-" not in data[:1024]:
        raise ExtractError("not_pdf")
    try:
        pdf = pdfplumber.open(io.BytesIO(data))  # an empty user password is tried, as viewers do
        pages = pdf.pages
    except Exception as e:  # pdfplumber wraps pdfminer's errors in PdfminerException(original)
        inner = e.args[0] if e.args and isinstance(e.args[0], Exception) else e
        if isinstance(inner, (PDFPasswordIncorrect, PDFEncryptionError)):
            raise ExtractError("encrypted") from None
        raise ExtractError("malformed") from None
    return pdf, pages


def extract(data: bytes, limits: Limits) -> Extraction:
    pdf, pages = _open(data)
    with pdf:
        if len(pages) > limits.max_pages:
            raise ExtractError("too_many_pages",
                               f"The PDF has {len(pages)} pages; the limit is {limits.max_pages}")
        out = Extraction(page_count=len(pages), ocr_available=_ocr_available(limits))
        cells = chars = ocr_pages = 0
        last: tuple[int, PdfTable] | None = None  # (page, table) of the table that ended the previous page

        for page in pages:
            n = page.page_number
            try:
                found = page.find_tables()
                bboxes = [t.bbox for t in found]

                ended_with: PdfTable | None = None
                for pos, t in enumerate(found, 1):
                    rows = _table_rows(t.extract())
                    prev = last[1] if last and last[0] == n - 1 and pos == 1 else None
                    if prev and rows and rows[0] == prev.header:  # continues under a repeated header
                        prev.rows.extend(rows[1:])
                        prev.pages.append(n)
                        cells += len(rows[1:]) * len(prev.header)
                        ended_with = prev
                        continue
                    if len(rows) < 2:
                        out.skipped.append({"page": n, "reason": f"table {pos} has no data rows"})
                        ended_with = None
                        continue
                    if len(out.tables) >= limits.max_tables:
                        out.skipped.append({"page": n, "reason": f"table {pos} not read: limit of {limits.max_tables} tables"})
                        ended_with = None
                        continue
                    cells += len(rows) * len(rows[0])
                    if cells > limits.max_cells:
                        raise ExtractError("resources", f"The PDF's tables have more than {limits.max_cells} cells")
                    table = PdfTable(key=f"p{n}_{pos}", page=n, pages=[n], header=rows[0], rows=rows[1:])
                    out.tables.append(table)
                    ended_with = table
                last = (n, ended_with) if ended_with else None

                if page.chars:
                    def outside(obj: dict) -> bool:
                        if obj.get("object_type") != "char":
                            return True
                        cx, cy = (obj["x0"] + obj["x1"]) / 2, (obj["top"] + obj["bottom"]) / 2
                        return not any(x0 <= cx <= x1 and top <= cy <= bottom for x0, top, x1, bottom in bboxes)

                    text = (page.filter(outside) if bboxes else page).extract_text() or ""
                    is_ocr = False
                elif page.images:
                    if not out.ocr_available:
                        out.skipped.append({"page": n, "reason": "scanned page (no text layer); OCR is not available"})
                        continue
                    if ocr_pages >= limits.ocr_max_pages:
                        out.skipped.append({"page": n, "reason": f"scanned page not read: limit of {limits.ocr_max_pages} OCR pages"})
                        continue
                    ocr_pages += 1
                    text, is_ocr = _ocr(page, limits), True
                else:
                    continue  # blank page
            except ExtractError:
                raise
            except Exception as e:  # noqa: BLE001 - one bad page must not lose the rest
                out.skipped.append({"page": n, "reason": f"could not read the page: {type(e).__name__}"})
                last = None
                continue
            text = text.strip()
            if not text:
                continue
            if chars + len(text) > limits.max_text_chars:
                out.skipped.append({"page": n, "reason": f"text not read: limit of {limits.max_text_chars} characters"})
                continue
            chars += len(text)
            out.pages.append(PdfPageText(page=n, text=text, ocr=is_ocr))
        return out


def _limit_resources(limits: Limits) -> None:
    import resource

    cpu = int(limits.timeout_seconds) + 5
    resource.setrlimit(resource.RLIMIT_CPU, (cpu, cpu))
    if sys.platform.startswith("linux"):  # macOS does not enforce RLIMIT_AS
        mem = limits.memory_mb * 1024 * 1024
        resource.setrlimit(resource.RLIMIT_AS, (mem, mem))


def main() -> None:
    limits = Limits(**json.loads(sys.argv[1]))
    _limit_resources(limits)
    data = sys.stdin.buffer.read()
    try:
        result: dict[str, Any] = asdict(extract(data, limits))
    except ExtractError as e:
        result = {"error": {"code": e.code, "message": str(e)}}
    except MemoryError:
        result = {"error": {"code": "resources", "message": ERRORS["resources"]}}
    sys.stdout.write(json.dumps(result))


# --------------------------------------------------------------------------- parent side

def ocr_status() -> dict[str, Any]:
    """For /health: OCR is optional; without it scanned pages are skipped and reported."""
    limits = limits_from_config()
    if not limits.ocr:
        return {"ok": False, "enabled": False}
    try:
        import pytesseract

        return {"ok": True, "enabled": True, "version": str(pytesseract.get_tesseract_version()), "lang": limits.ocr_lang}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "enabled": True, "error": f"Tesseract not available: {type(e).__name__}"}


def limits_from_config() -> Limits:
    from backend.core.config import cfg

    conf = cfg("ingest", "pdf", default={}) or {}
    known = Limits.__dataclass_fields__
    return Limits(**{k: v for k, v in conf.items() if k in known})


async def run_extract(data: bytes, limits: Limits | None = None) -> Extraction:
    """Extract in a child process. Raises ExtractError (codes as in ERRORS)."""
    limits = limits or limits_from_config()
    env = {k: v for k, v in os.environ.items() if k in ("PATH", "HOME", "LANG", "LC_ALL", "TMPDIR", "TESSDATA_PREFIX")}
    env["OMP_THREAD_LIMIT"] = "1"  # Tesseract: one thread per OCR, the API serves others meanwhile
    proc = await asyncio.create_subprocess_exec(
        sys.executable, "-I", os.path.abspath(__file__), json.dumps(asdict(limits)),
        stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE, env=env)
    try:
        stdout, _stderr = await asyncio.wait_for(proc.communicate(data), timeout=limits.timeout_seconds)
    except asyncio.TimeoutError:
        proc.kill()
        await proc.wait()
        raise ExtractError("resources", f"Reading the PDF took longer than {limits.timeout_seconds:g} s") from None
    try:
        result = json.loads(stdout)
    except ValueError:  # killed by a resource limit, or crashed
        raise ExtractError("resources") from None
    if "error" in result:
        raise ExtractError(result["error"]["code"], result["error"]["message"])
    return Extraction.from_json(result)


if __name__ == "__main__":
    main()
