"""A verified source without a valid year is a validation error, not "another year" (Codex finding #6)."""

from __future__ import annotations

import json
import shutil
import tempfile
import unittest
from pathlib import Path

from src.ingestion.loader import load_verified_documents

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SOURCE = PROJECT_ROOT / "data/processed/hoc_phi/08_HOC_PHI_VA_KHOAN_THU_NHAP_HOC_DHV_2026.json"


class LoaderMissingYearTests(unittest.TestCase):
    def _load_with(self, mutate) -> object:
        root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, root, True)
        target = root / "hoc_phi" / SOURCE.name
        target.parent.mkdir(parents=True)
        document = json.loads(SOURCE.read_text(encoding="utf-8"))
        mutate(document)
        target.write_text(json.dumps(document, ensure_ascii=False), encoding="utf-8")
        return load_verified_documents(root, target_year=2026)

    def test_verified_source_without_year_is_a_metadata_error(self) -> None:
        result = self._load_with(lambda document: document.pop("year", None))
        self.assertEqual(result.stats.metadata_errors, 1)
        self.assertEqual(result.stats.skipped_other_year, 0)
        self.assertIn(SOURCE.name, result.errors[0]["file"])

    def test_verified_source_with_a_real_other_year_is_still_skipped(self) -> None:
        def other_year(document: dict) -> None:
            document["year"] = 2025

        result = self._load_with(other_year)
        self.assertEqual(result.stats.skipped_other_year, 1)
        self.assertEqual(result.stats.metadata_errors, 0)


if __name__ == "__main__":
    unittest.main()
