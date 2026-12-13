"""Re-uploading tables that came from a PDF (D34): same table by position, or named."""
import pytest

from backend.ingest import pdf_extract
from backend.ingest.pdf_extract import Limits
from tests.conftest import register, rows_of, upload_pdf
from tests.pdf_fixtures import SALES, Page, Table, make_pdf, report_pdf

STAFF = [["employee", "team"], ["ann", "north"], ["bob", "south"]]


@pytest.fixture(autouse=True)
def no_ocr(monkeypatch):
    monkeypatch.setattr(pdf_extract, "limits_from_config", lambda: Limits(ocr=False))


async def reupload(client, h, ds, data, filename="report_v2.pdf", **form):
    mime = "application/pdf" if filename.endswith(".pdf") else "text/csv"
    return await client.post(f"/api/datasources/{ds}/reupload", headers=h, data=form,
                             files={"file": (filename, data, mime)})


async def confirm(client, h, cr, phrase=None):
    r = await client.post(f"/api/sql/changes/{cr}/confirm", headers=h, json={"confirm": True, "confirm_phrase": phrase})
    assert r.status_code == 200, r.text
    return r.json()


async def versions_of(client, h, ds, table):
    return [v for v in (await client.get(f"/api/datasources/{ds}/versions", headers=h)).json() if v["table"] == table]


async def setup(client):
    h = await register(client)
    r = await upload_pdf(client, h, report_pdf())
    assert r.status_code == 200, r.text
    return h, r.json()["id"]


async def test_same_position_by_default_then_undo(client):
    h, ds = await setup(client)
    new = make_pdf([Page(tables=[Table(SALES + [["West", "2026-03", "3,000"]])]),
                    Page(tables=[Table(STAFF, top=600)])])
    r = await reupload(client, h, ds, new, table="report_p1_1")
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["report"]["row_count"] == {"before": 4, "after": 4}
    assert out["change_request"]["preview"]["source"] == {"kind": "pdf", "file": "report_v2.pdf", "table": "p1_1", "pages": [1]}
    assert "uploaded file report_v2.pdf table p1_1 (4 rows)" in out["change_request"]["sql"]
    await confirm(client, h, out["change_request"]["id"])
    assert await rows_of(client, h, "SELECT sum(revenue) FROM report_p1_1") == [[5221.5]]

    latest = (await versions_of(client, h, ds, "report_p1_1"))[0]
    assert latest["action"] == "reupload" and latest["source"]["file"] == "report_v2.pdf"

    r = await client.post(f"/api/sql/changes/{out['change_request']['id']}/undo", headers=h)
    assert r.status_code == 200, r.text
    undone = (await versions_of(client, h, ds, "report_p1_1"))[0]
    assert undone["action"] == "undo" and undone["source"]["file"] == "report.pdf"
    assert await rows_of(client, h, "SELECT sum(revenue) FROM report_p1_1") == [[4221.5]]


async def test_named_source_table(client):
    h, ds = await setup(client)
    new = make_pdf([Page(tables=[Table(STAFF + [["cy", "east"]])])])  # the staff table moved to page 1
    r = await reupload(client, h, ds, new, table="report_p2_2")
    assert r.status_code == 400
    assert r.json()["detail"] == "The PDF has no table p2_2; tables found: p1_1"
    r = await reupload(client, h, ds, new, table="report_p2_2", source_table="p1_1")
    assert r.status_code == 200, r.text
    await confirm(client, h, r.json()["change_request"]["id"])
    assert await rows_of(client, h, "SELECT count(*) FROM report_p2_2") == [[3]]
    assert (await versions_of(client, h, ds, "report_p2_2"))[0]["source"]["table"] == "p1_1"


async def test_csv_into_a_pdf_table_and_back(client):
    h, ds = await setup(client)
    r = await reupload(client, h, ds, b"region,month,revenue\nNorth,2026-01,1\n", filename="fix.csv", table="report_p1_1")
    assert r.status_code == 200, r.text
    assert r.json()["change_request"]["preview"]["source"] == {"kind": "csv", "file": "fix.csv"}
    assert r.json()["confirmation"] == "type_table_name"  # revenue: double precision -> bigint
    await confirm(client, h, r.json()["change_request"]["id"], phrase="report_p1_1")

    # the table now comes from a CSV: a PDF with two tables is ambiguous, one with one table is not
    r = await reupload(client, h, ds, report_pdf(), table="report_p1_1")
    assert r.status_code == 400 and r.json()["detail"] == "Name the PDF table in 'source_table'; tables found: p1_1, p2_2"
    r = await reupload(client, h, ds, make_pdf([Page(tables=[Table(SALES)])]), table="report_p1_1")
    assert r.status_code == 200, r.text


async def test_source_table_is_only_for_pdfs(client):
    h, ds = await setup(client)
    r = await reupload(client, h, ds, b"a\n1\n", filename="x.csv", table="report_p1_1", source_table="p1_1")
    assert r.status_code == 400 and "only for PDF" in r.json()["detail"]


async def test_bad_pdf_on_reupload(client):
    h, ds = await setup(client)
    r = await reupload(client, h, ds, make_pdf([Page()], encrypt="user"), table="report_p1_1")
    assert r.status_code == 400 and "password" in r.json()["detail"]
