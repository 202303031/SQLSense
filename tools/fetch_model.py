"""Save the embedding model (config.yaml `embedding.model`) to `embedding.path`, once.

The API only loads it from there and never downloads it (D32). Uses the HuggingFace cache
if the model is already in it. Run with `make models`; pass --force to fetch it again.
"""
from __future__ import annotations

import sys

from backend.ingest.embedding import model_name, model_path, model_present


def main() -> int:
    path = model_path()
    if model_present(path) and "--force" not in sys.argv:
        print(f"embedding model already at {path}")
        return 0
    from sentence_transformers import SentenceTransformer

    print(f"fetching {model_name()} -> {path}")
    SentenceTransformer(model_name()).save(str(path))
    if not model_present(path):
        print("saved, but the files the API looks for are missing", file=sys.stderr)
        return 1
    print("done")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
