"""Uploading a PDF: one datasource, a table per detected table, the page text in chunks."""
import pytest
from sqlalchemy import text

from backend.api import datasources as ds_api
from backend.ingest import pdf_extract, pdf_loader
from backend.ingest.pdf_extract import Limits, PdfPageText
from tests.conftest import admin_session, register, rows_of, upload_pdf
from tests.pdf_fixtures import SALES, Page, Table, make_pdf, report_pdf, text_image


@pytest.fixture(autouse=True)
def no_ocr(monkeypatch):
    """Deterministic whether or not Tesseract is installed here; OCR has its own tests."""
    monkeypatch.setattr(pdf_extract, "limits_from_config", lambda: Limits(ocr=False))


async def chunks_of(ds_id: str) -> list[tuple]:
    async with admin_session() as s:
        return (await s.execute(text("SELECT page, chunk_index, text, ocr FROM document_chunks "
                                     "WHERE datasource_id = :d ORDER BY page, chunk_index"), {"d": ds_id})).all()


async def test_upload_pdf(client):
    h = await register(client)
    r = await upload_pdf(client, h, report_pdf())
    assert r.status_code == 200, r.text
    ds = r.json()
    assert ds["source_kind"] == "pdf" and ds["table_count"] == 2 and ds["row_count"] == 6
    rep = ds["report"]
    assert [(t["name"], t["source_table"], t["pages"], t["row_count"]) for t in rep["tables"]] == [
        ("report_p1_1", "p1_1", [1, 2], 4), ("report_p2_2", "p2_2", [2], 2)]
    assert rep["tables"][0]["columns"] == ["region", "month", "revenue"]
    assert rep["page_count"] == 3 and rep["text_chunks"] == 2 and rep["text_pages"] == [1, 3]
    assert rep["ocr_pages"] == [] and rep["skipped"] == []

    # "1,234.50" is a number: the revenue column is numeric
    assert await rows_of(client, h, "SELECT sum(revenue) FROM report_p1_1") == [[4221.5]]
    schema = (await client.get(f"/api/datasources/{ds['id']}/schema", headers=h)).json()
    assert {t["name"] for t in schema["tables"]} == {"report_p1_1", "report_p2_2"}

    listed = (await client.get("/api/datasources", headers=h)).json()
    assert listed[0]["source_kind"] == "pdf"

    versions = (await client.get(f"/api/datasources/{ds['id']}/versions", headers=h)).json()
    sources = {v["table"]: v["source"] for v in versions}
    assert sources["report_p1_1"] == {"kind": "pdf", "file": "report.pdf", "table": "p1_1", "pages": [1, 2]}

    chunks = await chunks_of(ds["id"])
    assert [(c[0], c[1], c[3]) for c in chunks] == [(1, 0, False), (3, 0, False)]
    assert "refund policy" in chunks[1][2]

    hist = (await client.get("/api/history", headers=h, params={"datasource_id": ds["id"]})).json()["items"]
    uploads = sorted(e["original_nl_request"] for e in hist if e["action_type"] == "upload")
    assert uploads == ["upload report.pdf (p1_1)", "upload report.pdf (p2_2)", "upload report.pdf (text)"]

    assert (await client.delete(f"/api/datasources/{ds['id']}", headers=h)).status_code == 200
    assert await chunks_of(ds["id"]) == []


async def test_csv_upload_records_its_source(client):
    h = await register(client)
    r = await client.post("/api/datasources/upload", headers=h, files={"file": ("e.csv", b"a,b\n1,2\n", "text/csv")},
                          data={"name": "e"})
    assert r.status_code == 200 and r.json()["source_kind"] == "csv" and r.json()["report"] is None
    v = (await client.get(f"/api/datasources/{r.json()['id']}/versions", headers=h)).json()[0]
    assert v["source"] == {"kind": "csv", "file": "e.csv"}


async def test_text_only_pdf(client):
    h = await register(client)
    r = await upload_pdf(client, h, make_pdf([Page(lines=["Just a letter.", "Nothing tabular."])]), name="letter")
    assert r.status_code == 200, r.text
    assert r.json()["table_count"] == 0 and r.json()["report"]["text_chunks"] == 1


async def test_chunk_embeddings_are_stored(client, monkeypatch):
    monkeypatch.setattr(pdf_loader, "embed_many", lambda texts: [[0.5] * 384 for _ in texts])
    h = await register(client)
    ds = (await upload_pdf(client, h, report_pdf())).json()
    async with admin_session() as s:
        n = (await s.execute(text("SELECT count(*) FROM document_chunks WHERE datasource_id = :d "
                                  "AND embedding IS NOT NULL"), {"d": ds["id"]})).scalar()
    assert n == 2


@pytest.mark.parametrize("data, filename, status, detail", [
    (make_pdf([Page(lines=["x"])], encrypt="user"), "a.pdf", 400, "password-protected"),
    (b"id,name\n1,a\n", "a.pdf", 400, "not a PDF"),
    (b"%PDF-1.4 broken", "a.pdf", 400, "could not be read"),
    (b"hello", "a.txt", 415, "Only .csv and .pdf"),
    (make_pdf([Page()]), "a.pdf", 400, "No tables or text found"),
    (make_pdf([Page(image=text_image(["hi"], 40, 40))]), "a.pdf", 400, "OCR is not available"),
])
async def test_rejected_uploads(client, data, filename, status, detail):
    h = await register(client)
    r = await upload_pdf(client, h, data, filename=filename)
    assert r.status_code == status and detail in r.json()["detail"], r.text
    assert (await client.get("/api/datasources", headers=h)).json() == []


async def test_page_and_size_limits(client, monkeypatch):
    h = await register(client)
    monkeypatch.setattr(pdf_extract, "limits_from_config", lambda: Limits(ocr=False, max_pages=1))
    r = await upload_pdf(client, h, report_pdf())
    assert r.status_code == 413 and "3 pages; the limit is 1" in r.json()["detail"]

    real_cfg = ds_api.cfg
    monkeypatch.setattr(ds_api, "cfg", lambda *k, default=None: 0 if k == ("ingest", "pdf", "max_file_size_mb") else real_cfg(*k, default=default))
    r = await upload_pdf(client, h, report_pdf())
    assert r.status_code == 413 and "larger than 0 MB" in r.json()["detail"]


async def test_failed_table_rolls_back_the_upload(client, monkeypatch):
    h = await register(client)
    calls = {"n": 0}
    real = ds_api.ingest_csv

    async def flaky(*a, **kw):
        calls["n"] += 1
        if calls["n"] == 2:
            raise ds_api.IngestError("CSV has 999 columns; the limit is 200")
        return await real(*a, **kw)

    monkeypatch.setattr(ds_api, "ingest_csv", flaky)
    r = await upload_pdf(client, h, report_pdf())
    assert r.status_code == 400 and r.json()["detail"] == "Table p2_2 (page 2): CSV has 999 columns; the limit is 200"
    assert (await client.get("/api/datasources", headers=h)).json() == []
    me = (await client.get("/api/auth/me", headers=h)).json()["user"]["id"]
    async with admin_session() as s:
        left = (await s.execute(text("SELECT count(*) FROM information_schema.tables WHERE table_name LIKE 'report_p%' "
                                     "AND table_schema = (SELECT schema_name FROM users WHERE id = :u)"), {"u": me})).scalar()
    assert left == 0


# ---------------------------------------------------------------- helpers (no database)

def test_table_csv_quotes_cells():
    t = pdf_extract.PdfTable(key="p1_1", page=1, pages=[1], header=["name", "note"], rows=[["Smith, J", 'say "hi"']])
    assert pdf_loader.table_csv(t) == b'name,note\r\n"Smith, J","say ""hi"""\r\n'


def test_chunks_stay_on_their_page_and_overlap():
    sentence = "The quick brown fox jumps over the lazy dog. "
    page = PdfPageText(page=4, text=sentence * 10 + "\n\nSecond paragraph.", ocr=True)
    chunks = pdf_loader.chunk_page(page, size=120, overlap=30)
    assert all(c.page == 4 and c.ocr and len(c.text) <= 120 for c in chunks)
    assert [c.index for c in chunks] == list(range(len(chunks)))
    assert chunks[-1].text.endswith("Second paragraph.")
    # each chunk after the first starts with the end of the one before it
    assert chunks[1].text.split()[0] in chunks[0].text[-30:]


def test_long_words_are_cut():
    chunks = pdf_loader.chunk_page(PdfPageText(page=1, text="x" * 250), size=100, overlap=0)
    assert [len(c.text) for c in chunks] == [100, 100, 50]


def test_chunk_limit(monkeypatch):
    ex = pdf_extract.Extraction(page_count=2, pages=[PdfPageText(1, "a"), PdfPageText(2, "b")])
    real = pdf_loader.cfg
    monkeypatch.setattr(pdf_loader, "cfg", lambda *k, default=None: 1 if k[-1] == "max_chunks" else real(*k, default=default))
    kept, dropped = pdf_loader.chunks_of(ex)
    assert [c.text for c in kept] == ["a"] and dropped == 1
    assert pdf_loader.report(ex, [], kept, dropped)["skipped"] == [{"page": None, "reason": "1 text chunks not stored: limit reached"}]
