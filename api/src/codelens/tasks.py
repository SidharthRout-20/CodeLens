"""CodeLens's LLM tasks, registered with appcore's router when the package is imported."""

from __future__ import annotations

from appcore.llm.classify import Complexity, TaskProfile, register_tasks

M, C = Complexity.STANDARD, Complexity.COMPLEX

register_tasks(
    {
        "codelens.ask": TaskProfile(M, "rag_answer"),
        "codelens.tour": TaskProfile(C, "multi_document_analysis", "json"),
        "codelens.pack": TaskProfile(C, "multi_document_analysis", "json"),
    },
)
