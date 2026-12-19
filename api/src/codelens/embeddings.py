"""Local, free embeddings via FastEmbed (ONNX Runtime: no PyTorch, no GPU, no API).

`bge-small-en-v1.5` is a 384-dim model (~130 MB) with strong retrieval quality.
FastEmbed returns L2-normalised vectors, so a dot product == cosine similarity.
"""

from __future__ import annotations

import threading
from collections.abc import Sequence
from pathlib import Path

import numpy as np

MODEL = "BAAI/bge-small-en-v1.5"


class Embedder:
    def __init__(self, cache_dir: Path, model: str = MODEL) -> None:
        from fastembed import TextEmbedding  # imported here: tests use a fake embedder and never load the model

        cache_dir.mkdir(parents=True, exist_ok=True)
        self._model = TextEmbedding(model_name=model, cache_dir=str(cache_dir))
        # ONNX sessions are thread-safe for inference, but serialising keeps memory flat on small serverless functions.
        self._lock = threading.Lock()

    def embed_documents(self, texts: Sequence[str]) -> np.ndarray:
        with self._lock:
            # Small batches: one batch of hundreds of long passages can exceed a serverless function's memory.
            return np.array(list(self._model.passage_embed(list(texts), batch_size=16)), dtype=np.float32)

    def embed_query(self, text: str) -> np.ndarray:
        # query_embed adds the model-specific query instruction prefix for BGE.
        with self._lock:
            return np.array(next(iter(self._model.query_embed(text))), dtype=np.float32)


class LazyEmbedder:
    """An Embedder made on first use. Vercel's Hobby plan counts active CPU, and loading the model costs about 20 s of
    it on every fresh server; most requests (a pack, the readiness check, the router page) never need it."""

    def __init__(self, cache_dir: Path, model: str = MODEL) -> None:
        self._args = (cache_dir, model)
        self._real: Embedder | None = None
        self._lock = threading.Lock()

    @property
    def loaded(self) -> bool:
        return self._real is not None

    def _get(self) -> Embedder:
        with self._lock:
            if self._real is None:
                self._real = Embedder(*self._args)
            return self._real

    def embed_documents(self, texts: Sequence[str]) -> np.ndarray:
        return self._get().embed_documents(texts)

    def embed_query(self, text: str) -> np.ndarray:
        return self._get().embed_query(text)
