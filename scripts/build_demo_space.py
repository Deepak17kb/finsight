"""Stage (and optionally push) the hosted demo as a Hugging Face Docker Space.

    .venv\\Scripts\\python.exe scripts\\build_demo_space.py              # stage into data/cache/hf_space/ and check it
    .venv\\Scripts\\python.exe scripts\\build_demo_space.py --push       # ... then upload to <your HF user>/finsight
    .venv\\Scripts\\python.exe scripts\\build_demo_space.py --push --public

What ships (finsight/demo_data.py): the code, the web UI, the migrations, the company list, the latest red-team
result, and a snapshot of figures, prices and governance data. No PDFs, raw NSE/XBRL files, document chunks, transcripts, models, .env or audit records.
The staged folder is checked for those before anything is uploaded.

--push needs HF_TOKEN (a write token) in .env. The Space is created PRIVATE unless --public is given. Its secrets
(GEMINI_API_KEY, GROQ_API_KEY, LANGFUSE_*) are copied from .env into the Space's secret store, not into files.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from finsight.config import CACHE_DIR, get_settings  # noqa: E402
from finsight.db import get_engine  # noqa: E402
from finsight.demo_data import export  # noqa: E402

STAGE = CACHE_DIR / "hf_space"
SECRETS = ["GEMINI_API_KEY", "GROQ_API_KEY", "LANGFUSE_PUBLIC_KEY", "LANGFUSE_SECRET_KEY", "LANGFUSE_BASE_URL"]
FORBIDDEN_SUFFIXES = {".pdf", ".xml", ".xbrl", ".gguf", ".safetensors", ".bin", ".pt", ".env", ".jsonl"}
MAX_FILE_MB = 8


def stage() -> dict:
    if STAGE.exists():
        shutil.rmtree(STAGE)
    ignore = shutil.ignore_patterns("__pycache__", "*.pyc")
    shutil.copytree(ROOT / "finsight", STAGE / "finsight", ignore=ignore)
    shutil.copytree(ROOT / "web", STAGE / "web", ignore=ignore)
    runs = sorted((ROOT / "eval" / "redteam").glob("*_redteam.json"))
    if runs:                                             # the Red-team tests page; results only, no audit records
        (STAGE / "eval" / "redteam").mkdir(parents=True)
        shutil.copy2(runs[-1], STAGE / "eval" / "redteam" / runs[-1].name)
    shutil.copytree(ROOT / "sql" / "migrations", STAGE / "sql" / "migrations", ignore=ignore)
    (STAGE / "config").mkdir()
    for f in ("companies.yaml", "known_data_issues.yaml", "promoter_rpt.yaml"):     # every config the code reads
        shutil.copy2(ROOT / "config" / f, STAGE / "config" / f)
    for f in (ROOT / "deploy" / "hf_space").iterdir():
        shutil.copy2(f, STAGE / f.name)
    (STAGE / ".gitattributes").write_text("*.sh text eol=lf\n*.gz binary\n", encoding="utf-8")
    manifest = export(get_engine(), STAGE / "demo_data")
    check()
    return manifest


def check() -> None:
    """Refuse to ship anything that must not leave the laptop."""
    bad = []
    for p in STAGE.rglob("*"):
        if not p.is_file():
            continue
        rel = p.relative_to(STAGE).as_posix()
        if p.suffix.lower() in FORBIDDEN_SUFFIXES or p.name.startswith(".env"):
            bad.append(f"{rel}: file type not allowed")
        elif p.stat().st_size > MAX_FILE_MB * 1024 * 1024:
            bad.append(f"{rel}: larger than {MAX_FILE_MB} MB")
    body = "\n".join(p.read_text(encoding="utf-8", errors="ignore") for p in STAGE.rglob("*")
                     if p.is_file() and p.suffix in {".py", ".sh", ".md", ".txt", ".yaml", ".sql", ""})
    for k in SECRETS + ["POSTGRES_PASSWORD", "QUANT_DB_PASSWORD", "HF_TOKEN"]:
        v = os.getenv(k)
        if v and len(v) >= 12 and v in body:
            bad.append(f"the value of {k} appears in a staged file")
    if bad:
        raise SystemExit("refusing to ship:\n  " + "\n  ".join(bad))


def push(space: str | None, public: bool) -> str:
    from huggingface_hub import HfApi

    token = os.getenv("HF_TOKEN")
    if not token:
        raise SystemExit("HF_TOKEN is empty in .env: create a write token at https://huggingface.co/settings/tokens")
    api = HfApi(token=token)
    space = space or f"{api.whoami()['name']}/finsight"
    api.create_repo(space, repo_type="space", space_sdk="docker", private=not public, exist_ok=True)
    for k in SECRETS:
        if os.getenv(k):
            api.add_space_secret(space, k, os.environ[k])
    api.add_space_variable(space, "FINSIGHT_DEMO", "1")
    api.add_space_variable(space, "FINSIGHT_ENV", "demo")
    api.upload_folder(repo_id=space, repo_type="space", folder_path=str(STAGE),
                      commit_message="FinSight demo: code and data snapshot",
                      delete_patterns=["finsight/**", "app/**", "web/**", "eval/**", "sql/**", "demo_data/**"])
    return space


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--push", action="store_true")
    ap.add_argument("--public", action="store_true", help="create the Space public (default: private)")
    ap.add_argument("--space", help="repo id, default <your user>/finsight")
    a = ap.parse_args()
    get_settings()
    m = stage()
    size = sum(p.stat().st_size for p in STAGE.rglob("*") if p.is_file()) / 1e6
    print(json.dumps({t: v["rows"] for t, v in m["tables"].items()}), f"data as of {m['data_as_of']}")
    print(f"staged {STAGE.relative_to(ROOT)} ({size:.1f} MB); checks passed")
    if a.push:
        space = push(a.space, a.public)
        print(f"pushed: https://huggingface.co/spaces/{space} ({'public' if a.public else 'private'}); "
              "the first build takes several minutes")


if __name__ == "__main__":
    main()
