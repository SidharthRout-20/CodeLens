"""Search helpers shared by the dense (embedding) and sparse (BM25) rankings.

Reciprocal Rank Fusion merges two rankings without needing their scores to be comparable:
    score(d) = Σ_r 1 / (k + rank_r(d))      (k = 60 per the original paper)
"""

from __future__ import annotations

import re

_TOKEN_RE = re.compile(r"[a-z0-9]+(?:[.+#][a-z0-9]+)*[+#]*")  # keeps node.js, c++, c#
RRF_K = 60


def tokenize(text: str) -> list[str]:
    return _TOKEN_RE.findall(text.lower())


def reciprocal_rank_fusion(rankings: list[list[str]], k: int = RRF_K) -> dict[str, float]:
    scores: dict[str, float] = {}
    for ranking in rankings:
        for rank, doc_id in enumerate(ranking, start=1):
            scores[doc_id] = scores.get(doc_id, 0.0) + 1.0 / (k + rank)
    return scores
