"""Prepare a full source checkout on Windows, macOS or Linux using Python 3.11-3.13.

Existing .env files are preserved. Model downloads require --download-models.
The vector index is rebuilt atomically by the project's existing builder.
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import venv
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def run(arguments: list[str], *, capture: bool = False) -> str:
    result = subprocess.run(
        arguments, cwd=ROOT, check=True, text=True, encoding="utf-8",
        stdout=subprocess.PIPE if capture else None,
    )
    return result.stdout or ""


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--download-models", action="store_true",
                        help="download the configured Ollama and Hugging Face models; requires internet")
    parser.add_argument("--skip-install", action="store_true",
                        help="reuse an already installed .venv; dependencies are still checked")
    args = parser.parse_args(argv)
    if not (3, 11) <= sys.version_info[:2] < (3, 14):
        print("Use Python 3.11 (recommended), 3.12 or 3.13; Python 3.14 is unsupported.", file=sys.stderr)
        return 1

    required = ("app.py", "requirements.lock", "pyproject.toml", ".env.example",
                "data/raw/manifest.json", "models/intent_classifier.json")
    missing = [name for name in required if not (ROOT / name).is_file()]
    if missing:
        print("Download the complete repository. Missing: " + ", ".join(missing), file=sys.stderr)
        return 1

    environment = ROOT / ".venv"
    python = environment / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")
    try:
        if not python.is_file():
            if environment.exists():
                raise RuntimeError(".venv exists but has no usable Python. Rename it and run setup again.")
            if args.skip_install:
                raise RuntimeError("--skip-install requires an existing installed .venv.")
            print("Creating .venv...", flush=True)
            venv.EnvBuilder(with_pip=True).create(environment)
        version = json.loads(run([str(python), "-c", "import json,sys; print(json.dumps(list(sys.version_info[:2])))"], capture=True))
        if not (3, 11) <= tuple(version) < (3, 14):
            raise RuntimeError("The existing .venv uses unsupported Python. Rename it and run setup with Python 3.11.")

        if not args.skip_install:
            print("Installing locked dependencies and this checkout...", flush=True)
            run([str(python), "-m", "pip", "install", "-r", "requirements.lock"])
            run([str(python), "-m", "pip", "install", "-e", ".", "--no-deps"])
        run([str(python), "-m", "pip", "check"])

        dotenv = ROOT / ".env"
        if not dotenv.exists():
            shutil.copyfile(ROOT / ".env.example", dotenv)
            print("Created .env from .env.example. Supabase is optional for guest mode.", flush=True)
        else:
            print("Keeping the existing .env unchanged.", flush=True)

        if args.download_models:
            print("Preparing configured models. Start Ollama before this step; downloads can be large.", flush=True)
            run([str(python), "-c", "\n".join([
                "from ollama import Client",
                "from src.config.settings import settings",
                "from src.ingestion.embeddings import resolve_embedding_config",
                "client = Client(host=settings.ollama_base_url)",
                "client.list()",
                "models = [settings.ollama_model]",
                "config = resolve_embedding_config(settings_obj=settings)",
                "if config.backend == 'ollama': models.append(config.model)",
                "for model in dict.fromkeys(models):",
                "    print('Preparing Ollama model: ' + model, flush=True)",
                "    client.pull(model=model, stream=False)",
            ])])
        preparation = [str(python), "-m", "src.ingestion.prepare_models"]
        if args.download_models:
            preparation.append("--download-huggingface")
        run(preparation)

        print("Building the local vector index. Close running chatbot instances first.", flush=True)
        run([str(python), "-m", "src.ingestion.build_vector_db", "--all-years"])
        run([str(python), "-m", "src.diagnostics", "--runtime", "--output", "reports/setup_health.json"])
        print("Ready. Start the app from the repository root:", flush=True)
        print(f'"{python}" -m streamlit run app.py', flush=True)
        return 0
    except (OSError, RuntimeError, subprocess.CalledProcessError) as exc:
        print(f"Setup stopped: {exc}", file=sys.stderr)
        print("Fix the reported issue, then run setup again. Existing .env is preserved.", file=sys.stderr)
        print("For missing models, start Ollama and add --download-models.", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
