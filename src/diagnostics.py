"""Read-only checks for a complete checkout, installed dependencies and local index.

Run ``python -m src.diagnostics`` after installation. Unlike opening a Chroma
client, the SQLite inspection below never creates an empty database or upgrades
the user's index. Model/network checks are opt-in with --runtime.
"""

from __future__ import annotations

import argparse
import ast
import hashlib
import importlib
import importlib.metadata
import json
import sqlite3
import sys
from pathlib import Path
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[1]


def check_local_imports(root: Path = ROOT) -> dict[str, object]:
    errors = []
    files = [root / "app.py", *sorted((root / "src").rglob("*.py")),
             *sorted((root / "evaluation").glob("*.py")), *sorted((root / "scripts").glob("*.py")),
             *sorted((root / "tests").glob("*.py"))]
    for path in files:
        try:
            tree = ast.parse(path.read_text(encoding="utf-8-sig"), filename=str(path))
        except (SyntaxError, OSError) as exc:
            errors.append(f"{path.relative_to(root)}: {exc}")
            continue
        for node in ast.walk(tree):
            targets = []
            if isinstance(node, ast.Import):
                targets = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                if node.level:
                    parts = list(path.relative_to(root).parent.parts)
                    parts = parts[:len(parts) - node.level + 1]
                    targets = [".".join([*parts, node.module])] if node.module else [".".join([*parts, alias.name]) for alias in node.names]
                else:
                    targets = [node.module or ""]
            for target in targets:
                if target.split(".")[0] not in {"src", "evaluation", "scripts", "tests"}:
                    continue
                module = root.joinpath(*target.split("."))
                if not module.is_dir() and not module.with_suffix(".py").is_file():
                    errors.append(f"{path.relative_to(root)}:{node.lineno}: missing {target}")
    return {"files_checked": len(files), "errors": errors}


def check_dependencies(root: Path = ROOT) -> dict[str, object]:
    from packaging.requirements import Requirement
    errors = []
    installed = {}
    for line in (root / "requirements.txt").read_text(encoding="utf-8").splitlines():
        line = line.partition("#")[0].strip()
        if not line:
            continue
        req = Requirement(line)
        if req.marker and not req.marker.evaluate():
            continue
        try:
            version = importlib.metadata.version(req.name)
        except importlib.metadata.PackageNotFoundError:
            errors.append(f"missing dependency: {req.name}; run python -m pip install -r requirements.lock")
            continue
        installed[req.name] = version
        if version not in req.specifier:
            errors.append(f"{req.name}=={version} does not satisfy {req.specifier}")
    for module in ("src.chatbot.chat_service", "src.chatbot.warmup", "src.supabase_auth", "src.ui_auth", "supabase", "src.retrieval.retriever"):
        try:
            loaded = importlib.import_module(module)
            if module == "supabase" and not callable(getattr(loaded, "create_client", None)):
                errors.append("supabase SDK missing: the SQL migration folder alone is not the Python package")
        except Exception as exc:
            errors.append(f"{module}: {type(exc).__name__}: {exc}")
    return {"installed": installed, "errors": errors}


def check_corpus(root: Path = ROOT) -> dict[str, object]:
    from src.ingestion.raw_manifest import validate_manifest_sync
    from src.ingestion.structured_json import validate_structured_document
    manifest = json.loads((root / "data/raw/manifest.json").read_text(encoding="utf-8"))
    errors = validate_manifest_sync(manifest, raw_root=root / "data/raw")
    entries = manifest["documents"]
    for entry in entries:
        path = (root / entry["raw_file"]).resolve()
        if not path.is_relative_to(root.resolve()) or not path.is_file():
            errors.append(f"missing or unsafe RAW path: {entry['raw_file']}")
        elif hashlib.sha256(path.read_bytes()).hexdigest() != entry["sha256"]:
            errors.append(f"RAW fingerprint mismatch: {entry['raw_file']}")
    processed = sorted((root / "data/processed").rglob("*.json"))
    processed_ids = []
    records = 0
    for path in processed:
        document = json.loads(path.read_text(encoding="utf-8"))
        processed_ids.append(document["document_id"])
        records += len(document["records"])
        errors.extend(f"{path.name}: {error}" for error in validate_structured_document(document))
        source = document["source"]
        raw = (root / source["raw_file"]).resolve()
        if not raw.is_relative_to(root.resolve()) or not raw.is_file() or hashlib.sha256(raw.read_bytes()).hexdigest() != source["source_sha256"]:
            errors.append(f"processed provenance mismatch: {path.name}")
    expected_ids = {entry["document_id"] for entry in entries}
    if set(processed_ids) != expected_ids or len(processed_ids) != len(expected_ids):
        errors.append("processed JSON does not cover each RAW document exactly once")
    return {"raw_pdfs": len(entries), "processed_json": len(processed), "records": records, "errors": errors}


def check_index(path: Path, collection: str, *, backend: str, model: str) -> dict[str, object]:
    path = path.resolve()
    database = path / "chroma.sqlite3"
    if not database.is_file():
        return {"path": str(path), "errors": ["ChromaDB missing; run python -m src.ingestion.build_vector_db --all-years"]}
    errors = []
    with sqlite3.connect(database.as_uri() + "?mode=ro", uri=True) as connection:
        integrity = connection.execute("PRAGMA quick_check").fetchone()[0]
        if integrity != "ok":
            errors.append(f"SQLite integrity: {integrity}")
        row = connection.execute("SELECT id, dimension FROM collections WHERE name=?", (collection,)).fetchone()
        if row is None:
            return {"path": str(path), "errors": [f"missing collection: {collection}"]}
        identifier, dimension = row
        count = connection.execute("SELECT COUNT(*) FROM embeddings e JOIN segments s ON s.id=e.segment_id WHERE s.collection=?", (identifier,)).fetchone()[0]
        if count <= 0:
            errors.append("Chroma collection is empty")
        metadata = {row[0]: next((value for value in row[1:] if value is not None), None)
                    for row in connection.execute("SELECT key,str_value,int_value,float_value,bool_value FROM collection_metadata WHERE collection_id=?", (identifier,))}
        for key, expected in (("embedding_backend", backend), ("embedding_model", model)):
            if metadata.get(key) != expected:
                errors.append(f"{key} mismatch: index={metadata.get(key)!r}, configured={expected!r}; rebuild with the configured embedding")
        for (segment,) in connection.execute("SELECT id FROM segments WHERE collection=? AND scope='VECTOR'", (identifier,)):
            for name in ("header.bin", "data_level0.bin", "length.bin", "link_lists.bin"):
                if not (path / segment / name).is_file():
                    errors.append(f"missing Chroma vector file: {segment}/{name}")
    return {"path": str(path), "collection": collection, "chunks": count, "dimension": dimension,
            "metadata": metadata, "errors": errors}


def check_runtime() -> dict[str, object]:
    from src.config.settings import settings
    from src.ingestion.prepare_models import main as prepare_models
    errors = []
    if prepare_models([]):
        errors.append("embedding/tokenizer preflight failed")
    with urlopen(settings.ollama_base_url.rstrip("/") + "/api/tags", timeout=5) as response:
        models = [str(item.get("name") or item.get("model") or "") for item in json.load(response).get("models", [])]
    if settings.ollama_model not in models and settings.ollama_model + ":latest" not in models:
        errors.append(f"missing chat model: ollama pull {settings.ollama_model}")
    return {"chat_model": settings.ollama_model, "errors": errors}


def run_checks(*, runtime: bool = False) -> dict[str, object]:
    report = {}
    def collect(name, function):
        try:
            report[name] = function()
        except Exception as exc:
            report[name] = {"errors": [f"{type(exc).__name__}: {exc}"]}
    collect("imports", check_local_imports)
    collect("dependencies", check_dependencies)
    collect("corpus", check_corpus)
    def datasets():
        from src.data_quality import audit_normalized_rows
        from evaluation.evaluator import validate_dataset
        master = ROOT / "data/evaluation/qa_master_500.jsonl"
        canonical = audit_normalized_rows([json.loads(line) for line in master.read_text(encoding="utf-8").splitlines() if line.strip()])
        errors = list(canonical["errors"])
        if hashlib.sha256(master.read_bytes()).hexdigest() != master.with_suffix(".lock").read_text(encoding="utf-8").strip():
            errors.append("canonical dataset lock mismatch")
        review = validate_dataset(dataset_dir=ROOT / "evaluation/review_200")
        return {"canonical": canonical, "review_200": review, "errors": errors}
    collect("datasets", datasets)
    def index():
        from src.config.settings import settings
        from src.ingestion.embeddings import resolve_embedding_config
        config = resolve_embedding_config(settings_obj=settings)
        return check_index(settings.chroma_persist_dir, settings.chroma_collection, backend=config.backend, model=config.model)
    collect("index", index)
    if runtime:
        collect("runtime", check_runtime)
    report["ok"] = not any(item.get("errors") for item in report.values())
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runtime", action="store_true", help="also probe local tokenizer, embedding and Ollama models")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--json", action="store_true", dest="as_json")
    args = parser.parse_args(argv)
    report = run_checks(runtime=args.runtime)
    rendered = json.dumps(report, ensure_ascii=False, indent=2)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(rendered + "\n", encoding="utf-8")
    if args.as_json:
        print(rendered)
    else:
        for name, result in report.items():
            if name != "ok":
                print(f"{'FAIL' if result.get('errors') else 'PASS'} {name}")
                for error in result.get("errors", []):
                    print(f"  {error}")
        print("Ready" if report["ok"] else "Fix the errors above before starting the app.")
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
