"""PDF extraction (backend/ingest/pdf_extract.py) on PDFs written by tests/pdf_fixtures.py."""
import shutil

import pytest

from backend.ingest import pdf_extract
from backend.ingest.pdf_extract import ExtractError, Limits, extract, run_extract
from tests.pdf_fixtures import SALES, Page, Table, make_pdf, report_pdf, text_image

NO_OCR = Limits(ocr=False)
has_tesseract = shutil.which("tesseract") is not None


def test_tables_text_and_continuation():
    out = extract(report_pdf(), NO_OCR)
    assert out.page_count == 3
    assert [t.key for t in out.tables] == ["p1_1", "p2_2"]
    sales, staff = out.tables
    # page 2 starts with the same header: one table, its repeated header dropped
    assert sales.pages == [1, 2]
    assert sales.header == SALES[0]
    assert sales.rows == SALES[1:] + [["West", "2026-03", "2,000"]]
    assert staff.header == ["employee", "team"] and staff.rows == [["ann", "north"], ["bob", "south"]]
    # text outside the tables only; table cells are not repeated in the text
    texts = {p.page: p.text for p in out.pages}
    assert texts[1] == "Quarterly report"
    assert 2 not in texts
    assert "refund policy" in texts[3] and not any(p.ocr for p in out.pages)
    assert out.skipped == []


def test_continuation_needs_the_same_header():
    pdf = make_pdf([Page(tables=[Table(SALES)]), Page(tables=[Table([["West", "2026-03", "2,000"], ["x", "y", "z"]], top=760)])])
    assert [t.key for t in extract(pdf, NO_OCR).tables] == ["p1_1", "p2_1"]


def test_header_only_tables_and_the_table_limit_are_reported():
    pdf = make_pdf([Page(tables=[Table([["a", "b"]]), Table(SALES, top=500), Table(SALES, top=300)])])
    out = extract(pdf, Limits(ocr=False, max_tables=1))
    assert [t.key for t in out.tables] == ["p1_2"]
    assert out.skipped == [{"page": 1, "reason": "table 1 has no data rows"},
                           {"page": 1, "reason": "table 3 not read: limit of 1 tables"}]


def test_cell_cleanup():
    pdf = make_pdf([Page(tables=[Table([["name", "", "qty"], ["  a  b ", "", "1"], ["", "", ""], ["c", "", "2"]])])])
    t = extract(pdf, NO_OCR).tables[0]
    assert t.header == ["name", "qty"]  # the column empty everywhere is dropped, so is the empty row
    assert t.rows == [["a b", "1"], ["c", "2"]]


def test_text_limit():
    pdf = make_pdf([Page(lines=["a" * 50]), Page(lines=["b" * 50])])
    out = extract(pdf, Limits(ocr=False, max_text_chars=60))
    assert [p.page for p in out.pages] == [1]
    assert out.skipped == [{"page": 2, "reason": "text not read: limit of 60 characters"}]


def test_cell_limit():
    with pytest.raises(ExtractError) as e:
        extract(report_pdf(), Limits(ocr=False, max_cells=5))
    assert e.value.code == "resources"


def test_owner_password_only_opens():
    out = extract(make_pdf([Page(lines=["hello"], tables=[Table(SALES, top=600)])], encrypt="owner"), NO_OCR)
    assert out.tables[0].rows[0] == SALES[1] and out.pages[0].text == "hello"


@pytest.mark.parametrize("data, code", [
    (make_pdf([Page(lines=["x"])], encrypt="user"), "encrypted"),
    (b"id,name\n1,a\n", "not_pdf"),
    (b"%PDF-1.4\nnot a pdf at all", "malformed"),
    (report_pdf()[:300], "malformed"),
    (make_pdf([Page(lines=["x"])] * 3), "too_many_pages"),
])
def test_rejected(data, code):
    with pytest.raises(ExtractError) as e:
        extract(data, Limits(ocr=False, max_pages=2))
    assert e.value.code == code
    assert str(e.value)


def test_scanned_page_without_ocr_is_skipped():
    out = extract(make_pdf([Page(image=text_image(["hello"]))]), NO_OCR)
    assert out.pages == [] and not out.ocr_available
    assert out.skipped == [{"page": 1, "reason": "scanned page (no text layer); OCR is not available"}]


def test_scanned_pages_go_through_ocr_up_to_the_limit(monkeypatch):
    monkeypatch.setattr(pdf_extract, "_ocr_available", lambda limits: True)
    monkeypatch.setattr(pdf_extract, "_ocr", lambda page, limits: f"scanned text {page.page_number}")
    scan = Page(image=text_image(["x"], width=50, height=50))
    out = extract(make_pdf([scan, Page(lines=["typed"]), scan]), Limits(ocr_max_pages=1))
    assert [(p.page, p.text, p.ocr) for p in out.pages] == [(1, "scanned text 1", True), (2, "typed", False)]
    assert out.skipped == [{"page": 3, "reason": "scanned page not read: limit of 1 OCR pages"}]


@pytest.mark.skipif(not has_tesseract, reason="Tesseract is not installed")
def test_real_ocr():
    out = extract(make_pdf([Page(image=text_image(["Invoice total 4200", "Paid by card"]))]), Limits())
    assert out.ocr_available
    assert out.pages[0].ocr and "Invoice total 4200" in out.pages[0].text
    assert out.tables == []  # OCR gives text only


async def test_child_process_round_trip():
    out = await run_extract(report_pdf(), NO_OCR)
    assert [t.key for t in out.tables] == ["p1_1", "p2_2"]
    assert out.tables[0].pages == [1, 2]


async def test_child_process_errors_and_timeout():
    with pytest.raises(ExtractError) as e:
        await run_extract(make_pdf([Page()], encrypt="user"), NO_OCR)
    assert e.value.code == "encrypted"
    with pytest.raises(ExtractError) as e:
        await run_extract(report_pdf(), Limits(ocr=False, timeout_seconds=0.01))
    assert e.value.code == "resources" and "longer than" in str(e.value)


def test_limits_from_config():
    limits = pdf_extract.limits_from_config()
    assert limits.max_pages == 100 and limits.timeout_seconds == 120


async def test_health_reports_ocr_as_optional(client):
    body = (await client.get("/health")).json()
    ocr = body["checks"]["ocr"]
    assert ocr["required"] is False and ocr["enabled"] is True
    assert ocr["ok"] is has_tesseract
