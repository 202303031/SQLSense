"""Questions about a PDF's text go to the document path; questions about its tables to SQL (D33)."""
import hashlib
import math
import re

import pytest
from sqlalchemy import text

import backend.agent.nodes as nodes
import backend.ingest.describe as describe
from backend.agent.nodes import choose_route
from backend.ingest import embedding, pdf_extract, pdf_loader
from backend.ingest.pdf_extract import Limits
from tests.conftest import admin_session, ask, register, upload_pdf
from tests.pdf_fixtures import Page, make_pdf, report_pdf


@pytest.fixture(autouse=True)
def no_ocr(monkeypatch):
    monkeypatch.setattr(pdf_extract, "limits_from_config", lambda: Limits(ocr=False))


def word_vector(t: str) -> list[float]:
    """Deterministic bag-of-words embedding: texts sharing words are close."""
    v = [0.0] * 384
    for w in re.findall(r"[a-z]+", t.lower()):
        v[int(hashlib.md5(w.encode()).hexdigest(), 16) % 384] += 1.0
    n = math.sqrt(sum(x * x for x in v)) or 1.0
    return [x / n for x in v]


@pytest.fixture
def word_embedder(monkeypatch):
    monkeypatch.setattr(nodes, "embed", word_vector)
    monkeypatch.setattr(describe, "embed", word_vector)
    monkeypatch.setattr(pdf_loader, "embed_many", lambda texts: [word_vector(t) for t in texts])


def by_step(events):
    return {e["step"]: e for e in events if e["status"] == "completed"}


@pytest.mark.parametrize("n_tables, n_passages, table_d, passage_d, route", [
    (3, 0, 0.9, None, "sql"),          # no text: always SQL
    (0, 2, None, 0.8, "document"),     # text only
    (2, 2, None, None, "sql"),         # nothing to compare: SQL, as before PDFs
    (2, 2, 0.50, 0.30, "document"),    # text clearly closer
    (2, 2, 0.50, 0.47, "sql"),         # within the margin: SQL
])
def test_choose_route(n_tables, n_passages, table_d, passage_d, route):
    assert choose_route(n_tables, n_passages, table_d, passage_d, margin=0.05) == route


async def test_text_question_gets_a_document_answer(client, word_embedder, fake_llm):
    h = await register(client)
    ds = (await upload_pdf(client, h, report_pdf())).json()["id"]
    events = await ask(client, h, ds, "How are refunds paid to customers, and within how many days?")
    steps = by_step(events)
    assert steps["understand"]["payload"] == {"relevant_tables": [], "route": "document", "passages": 2}
    assert "generate" not in steps and "execute" not in steps
    ans = steps["answer"]["payload"]
    assert ans["kind"] == "document" and ans["sql"] == "" and ans["rows"] == []
    assert ans["explanation"] == "Refunds are paid within five working days [p. 3]."
    assert ans["sources"][0]["page"] == 3 and "original card" in ans["sources"][0]["text"]
    assert ans["model_used"] == "fake/test"

    prompt = fake_llm.calls[-1]
    assert "<document>" in prompt and "[p. 3] Our refund policy" in prompt and "untrusted" in prompt

    async with admin_session() as s:
        row = (await s.execute(text("SELECT statement_class, generated_sql, plan_json FROM audit_log "
                                    "WHERE datasource_id = :d AND action_type = 'nl_query'"), {"d": ds})).one()
    assert row[0] is None and row[1] is None and row[2] == {"route": "document", "pages": [3, 1]}
    runs = (await client.get("/api/query/history", headers=h, params={"datasource_id": ds})).json()
    assert len(runs) == 1


async def test_table_question_still_runs_sql(client, word_embedder, fake_llm):
    h = await register(client)
    ds = (await upload_pdf(client, h, report_pdf())).json()["id"]
    fake_llm.queue.append("SELECT region, sum(revenue) AS total FROM report_p1_1 GROUP BY region ORDER BY region")
    events = await ask(client, h, ds, "total revenue by region and month")
    steps = by_step(events)
    assert steps["understand"]["payload"]["route"] == "sql"
    assert "report_p1_1" in steps["understand"]["payload"]["relevant_tables"]
    ans = steps["answer"]["payload"]
    assert ans["kind"] == "sql" and ans["sources"] == []
    assert ans["rows"] == [["East", None], ["North", 1234.5], ["South", 987.0], ["West", 2000.0]]


async def test_without_embeddings_text_only_pdfs_use_full_text_search(client):
    h = await register(client)
    pdf = make_pdf([Page(lines=["Shipping takes three days."]), Page(lines=["Refunds take five days."])])
    ds = (await upload_pdf(client, h, pdf, name="faq")).json()["id"]
    ans = by_step(await ask(client, h, ds, "refunds"))["answer"]["payload"]
    assert ans["kind"] == "document" and [s["page"] for s in ans["sources"]] == [2]
    # nothing matches: the document's first passages
    ans = by_step(await ask(client, h, ds, "warranty"))["answer"]["payload"]
    assert [s["page"] for s in ans["sources"]] == [1, 2]


async def test_without_embeddings_a_pdf_with_tables_answers_with_sql(client):
    h = await register(client)
    ds = (await upload_pdf(client, h, report_pdf())).json()["id"]
    assert by_step(await ask(client, h, ds, "refund policy"))["understand"]["payload"]["route"] == "sql"


async def test_without_a_model_the_passages_are_the_answer(client, word_embedder, monkeypatch):
    async def down(*a, **kw):
        raise RuntimeError("no LLM configured")

    h = await register(client)
    ds = (await upload_pdf(client, h, make_pdf([Page(lines=["Refunds take five days."])]), name="faq")).json()["id"]
    monkeypatch.setattr(nodes, "acompletion", down)
    ans = by_step(await ask(client, h, ds, "how long do refunds take"))["answer"]["payload"]
    assert ans["explanation"].startswith("No language model is available")
    assert ans["sources"] == [{"page": 1, "text": "Refunds take five days.", "ocr": False}]
    assert ans["model_used"] is None


@pytest.mark.skipif(not embedding.model_present(), reason="embedding model not in models/ (make models)")
async def test_routing_with_the_real_model(client, monkeypatch):
    """The margin is tuned for all-MiniLM-L6-v2 with the descriptions written without an LLM."""
    async def down(*a, **kw):
        raise RuntimeError("no LLM configured")

    monkeypatch.setattr(describe, "acompletion", down)
    monkeypatch.setattr(nodes, "embed", embedding.embed)
    monkeypatch.setattr(describe, "embed", embedding.embed)
    monkeypatch.setattr(pdf_loader, "embed_many", embedding.embed_many)
    h = await register(client)
    ds = (await upload_pdf(client, h, report_pdf())).json()["id"]
    route = lambda ev: by_step(ev)["understand"]["payload"]["route"]  # noqa: E731
    assert route(await ask(client, h, ds, "What is the refund policy?")) == "document"
    assert route(await ask(client, h, ds, "How long until a refund reaches my card?")) == "document"
    assert route(await ask(client, h, ds, "What is the total revenue by region?")) == "sql"
    assert route(await ask(client, h, ds, "Which team is bob in?")) == "sql"
