from dataclasses import replace
from types import SimpleNamespace

import httpx

from src.chatbot.rag_chain import OLLAMA_OFFLINE_ANSWER, ask_chatbot
from src.config.settings import settings
from src.ingestion.embeddings import resolve_embedding_config
from src.retrieval.retriever import DHVRetriever


def test_embedding_request_uses_configured_timeout_and_returns_safe_error(tmp_path, monkeypatch):
    configured = replace(
        settings,
        embedding_backend="ollama",
        embedding_model="test-embedding",
        ollama_timeout_seconds=0.25,
        chroma_persist_dir=tmp_path,
    )
    config = resolve_embedding_config(settings_obj=configured)
    collection = SimpleNamespace(metadata={
        "embedding_backend": config.backend,
        "embedding_model": config.model,
        "embedding_dimension": 3,
    })
    retriever = DHVRetriever(
        settings_obj=configured,
        store_factory=lambda **kwargs: SimpleNamespace(_collection=collection),
    )
    request_timeouts = []

    def timeout(_client, request, **kwargs):
        request_timeouts.append(request.extensions["timeout"]["read"])
        raise httpx.ReadTimeout("injected embedding timeout", request=request)

    monkeypatch.setattr(httpx.Client, "send", timeout)
    result = ask_chatbot(
        "Học phí ngành Công nghệ thông tin năm 2026 bao nhiêu?",
        retriever=retriever,
        settings_obj=configured,
    )

    assert result["status"] == "ollama_offline"
    assert result["answer"] == OLLAMA_OFFLINE_ANSWER
    assert request_timeouts == [0.25]
