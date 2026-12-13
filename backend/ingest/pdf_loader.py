"""Turn a PDF extraction (backend/ingest/pdf_extract.py) into what the app stores.

Each table becomes CSV bytes and goes through the CSV loader, so it gets the same column
cleaning, type inference, chunked writes and column cap as an uploaded CSV, and the same
re-upload, version, change report and undo path afterwards (D34). Page text becomes chunks
for document answers (D33): split on paragraph and sentence boundaries, never across pages,
so each chunk cites exactly one page.
"""
from __future__ import annotations

import csv
import io
import re
from dataclasses import dataclass

from backend.core.config import cfg
from backend.ingest.embedding import embed_many  # noqa: F401 - patched in tests
from backend.ingest.pdf_extract import Extraction, PdfPageText, PdfTable

# pandas.read_csv options for tables read from a PDF: "1,234.50" is a number there.
PDF_CSV_OPTIONS = {"thousands": ","}


@dataclass
class Chunk:
    page: int
    index: int  # order within the page
    text: str
    ocr: bool


def table_csv(t: PdfTable) -> bytes:
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(t.header)
    w.writerows(t.rows)
    return buf.getvalue().encode("utf-8")


def _pieces(text: str, size: int) -> list[str]:
    """Paragraphs, then sentences, then hard cuts: pieces of at most `size` characters."""
    out: list[str] = []
    for para in re.split(r"\n\s*\n", text):
        para = " ".join(para.split())
        if not para:
            continue
        if len(para) <= size:
            out.append(para)
            continue
        for sent in re.split(r"(?<=[.!?])\s+", para):
            while len(sent) > size:
                out.append(sent[:size])
                sent = sent[size:]
            if sent:
                out.append(sent)
    return out


def chunk_page(page: PdfPageText, size: int, overlap: int) -> list[Chunk]:
    chunks: list[str] = []
    cur = ""
    for piece in _pieces(page.text, size):
        if cur and len(cur) + 1 + len(piece) > size:
            chunks.append(cur)
            tail = cur[-overlap:] if overlap else ""
            tail = tail[tail.find(" ") + 1:] if " " in tail else tail  # start the overlap on a word
            cur = f"{tail} {piece}".strip() if len(tail) + 1 + len(piece) <= size else piece
        else:
            cur = f"{cur} {piece}".strip()
    if cur:
        chunks.append(cur)
    return [Chunk(page.page, i, c, page.ocr) for i, c in enumerate(chunks)]


def chunks_of(ex: Extraction) -> tuple[list[Chunk], int]:
    """The chunks to store, and how many were left out by `max_chunks`."""
    size = int(cfg("ingest", "pdf", "chunk_chars", default=1000))
    overlap = int(cfg("ingest", "pdf", "chunk_overlap", default=150))
    limit = int(cfg("ingest", "pdf", "max_chunks", default=1000))
    out = [c for p in ex.pages for c in chunk_page(p, size, overlap)]
    return out[:limit], max(len(out) - limit, 0)


def report(ex: Extraction, tables: list[dict], chunks: list[Chunk], skipped_chunks: int = 0) -> dict:
    """What the upload did, for the response (and the UI's summary)."""
    skipped = list(ex.skipped)
    if skipped_chunks:
        skipped.append({"page": None, "reason": f"{skipped_chunks} text chunks not stored: limit reached"})
    return {
        "page_count": ex.page_count,
        "tables": tables,
        "text_chunks": len(chunks),
        "text_pages": sorted({c.page for c in chunks}),
        "ocr_pages": sorted({c.page for c in chunks if c.ocr}),
        "ocr_available": ex.ocr_available,
        "skipped": skipped,
    }
