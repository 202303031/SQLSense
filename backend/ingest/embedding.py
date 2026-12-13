"""The sentence-embedding model, loaded from a local directory only.

`make models` (tools/fetch_model.py) saves `embedding.model` to `embedding.path` once. The API
never downloads it: a request that needs an embedding loads it from disk with
`local_files_only`, and if it is missing, embedding is skipped (the agent falls back to
non-vector table lookup) and /health reports it (D32).
"""
from __future__ import annotations

import logging
import threading
from functools import lru_cache
from pathlib import Path
from typing import Any

from backend.core.config import REPO_ROOT, cfg

log = logging.getLogger(__name__)

DEFAULT_MODEL = "sentence-transformers/all-MiniLM-L6-v2"
DEFAULT_PATH = "models/all-MiniLM-L6-v2"
_warned = threading.Event()


def model_name() -> str:
    return str(cfg("embedding", "model", default=DEFAULT_MODEL))


def model_path() -> Path:
    p = Path(str(cfg("embedding", "path", default=DEFAULT_PATH))).expanduser()
    return p if p.is_absolute() else REPO_ROOT / p


def model_present(path: Path | None = None) -> bool:
    """Cheap check that a saved SentenceTransformer is there (no import, no load)."""
    path = path or model_path()
    return (path / "modules.json").is_file() and (path / "config_sentence_transformers.json").is_file()


@lru_cache(maxsize=1)
def _model() -> Any:
    path = model_path()
    if not model_present(path):
        raise FileNotFoundError(f"embedding model not found at {path}: run `make models`")
    from sentence_transformers import SentenceTransformer  # heavy import, load on first use

    return SentenceTransformer(str(path), local_files_only=True)


def loaded() -> bool:
    return _model.cache_info().currsize > 0


def embed(text_: str) -> list[float] | None:
    """Embed text, or return None if the model is not available (warns once)."""
    try:
        return _model().encode(text_).tolist()
    except Exception as e:  # noqa: BLE001 - embeddings are optional
        if not _warned.is_set():
            _warned.set()
            log.warning("Embedding unavailable, falling back to non-vector table lookup: %s", e)
        return None


def embed_many(texts: list[str], batch_size: int = 32) -> list[list[float]] | None:
    """Embed several texts in batches, or None if the model is not available."""
    if not texts:
        return []
    try:
        return [v.tolist() for v in _model().encode(texts, batch_size=batch_size)]
    except Exception as e:  # noqa: BLE001 - embeddings are optional
        if not _warned.is_set():
            _warned.set()
            log.warning("Embedding unavailable, falling back to non-vector lookup: %s", e)
        return None


def warm() -> None:
    """Load the model ahead of the first request (startup, in a worker thread)."""
    if model_present():
        embed("warm up")


def status(deep: bool = False) -> dict[str, Any]:
    out: dict[str, Any] = {"ok": model_present(), "model": model_name(), "path": str(model_path()),
                           "loaded": loaded()}
    if not out["ok"]:
        out["error"] = "model files missing: run `make models`"
    elif deep:
        vec = embed("health check")
        out.update(ok=vec is not None, loaded=loaded(), dim=len(vec) if vec else None)
    return out
