"""Compatibility entry point for the read-only project diagnostics CLI."""

from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.diagnostics import main


if __name__ == "__main__":
    raise SystemExit(main())
