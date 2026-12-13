"""The embedding model is loaded from a local directory only and never downloaded (D32)."""
import pytest

from backend.ingest import embedding


@pytest.fixture
def model_at(monkeypatch):
    def use(path):
        monkeypatch.setattr(embedding, "model_path", lambda: path)
        embedding._model.cache_clear()
    yield use
    embedding._model.cache_clear()


def test_missing_model_is_skipped_without_downloading(model_at, tmp_path, monkeypatch):
    import sentence_transformers

    def no_load(*a, **k):
        raise AssertionError("must not try to load or download a missing model")

    monkeypatch.setattr(sentence_transformers, "SentenceTransformer", no_load)
    model_at(tmp_path / "absent")
    assert embedding.model_present() is False
    assert embedding.embed("hello") is None
    st = embedding.status(deep=True)
    assert st["ok"] is False and st["loaded"] is False and "make models" in st["error"]


async def test_health_reports_embedding_without_failing(client, model_at, tmp_path):
    model_at(tmp_path / "absent")
    r = await client.get("/health")
    body = r.json()
    assert body["checks"]["embedding"]["ok"] is False and body["checks"]["embedding"]["required"] is False
    assert r.status_code == 200 and body["status"] == "ok"  # optional checks don't make it degraded


def test_local_model_loads_offline(model_at, monkeypatch):
    path = embedding.REPO_ROOT / embedding.DEFAULT_PATH
    if not embedding.model_present(path):
        pytest.skip("run `make models` first")
    monkeypatch.setenv("HF_HUB_OFFLINE", "1")
    model_at(path)
    vec = embedding.embed("average salary by department")
    assert vec is not None and len(vec) == 384
    assert embedding.status(deep=True) | {"path": None} == {
        "ok": True, "model": embedding.model_name(), "path": None, "loaded": True, "dim": 384}
