"""A partially invalid corpus must never replace a complete existing index."""

from unittest.mock import patch

import pytest
from src.ingestion.build_vector_db import build_vector_db
from src.ingestion.loader import load_verified_documents
from tests.test_ingestion import _write_json


@pytest.mark.parametrize("reset", [False, True])
def test_partial_validation_failure_preserves_index_and_names_failed_files(tmp_path, reset):
    data = tmp_path / "processed"
    _write_json(data / "valid.json", status="verified", category="hoc_phi", title="Valid")
    (data / "broken.json").write_text("{", encoding="utf-8")
    (data / "nested").mkdir()
    (data / "nested" / "invalid.json").write_text("[]", encoding="utf-8")
    loaded = load_verified_documents(data, target_year=2026)
    assert loaded.documents
    assert loaded.stats.metadata_errors == 2
    index = tmp_path / "index"
    index.mkdir()
    (index / "chroma.sqlite3").write_bytes(b"previous index sentinel")
    before = {path.relative_to(index): path.read_bytes() for path in index.rglob("*") if path.is_file()}
    # If the validation gate is missing, return zero chunks to fail without any
    # external embedding call or index mutation, and expose the wrong exception.
    with patch("src.ingestion.build_vector_db.split_documents", return_value=[]) as split, patch(
        "src.ingestion.build_vector_db.create_embeddings"
    ) as embeddings, patch("src.ingestion.build_vector_db.publish_staged_directory") as publish:
        with pytest.raises(RuntimeError, match="validation") as error:
            build_vector_db(data_directory=data, persist_directory=index, reset=reset)
        assert "broken.json" in str(error.value)
        assert "nested/invalid.json" in str(error.value)
        split.assert_not_called()
        embeddings.assert_not_called()
        publish.assert_not_called()
    after = {path.relative_to(index): path.read_bytes() for path in index.rglob("*") if path.is_file()}
    assert after == before
    assert not list(tmp_path.glob(".index.staging-*"))
