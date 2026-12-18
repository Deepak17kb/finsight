"""Stage (and optionally push) the hosted demo as a Hugging Face Docker Space.

    .venv\\Scripts\\python.exe scripts\\build_demo_space.py              # stage into data/cache/hf_space/ and check it
    .venv\\Scripts\\python.exe scripts\\build_demo_space.py --push       # ... then upload to <your HF user>/finsight
    .venv\\Scripts\\python.exe scripts\\build_demo_space.py --push --public

What ships (finsight/demo_data.py): the code, the web UI, the migrations, the company list, the latest red-team
result, and a snapshot of figures, prices and governance data. No PDFs, raw NSE/XBRL files, document chunks, transcripts, models, .env or audit records.
The staged folder is checked for those before anything is uploaded.

--github OWNER/REPO pushes the staged folder to a PRIVATE GitHub repo (created with `gh` if missing) for Render,
which builds it from render.yaml. Hugging Face now needs a PRO plan for Docker Spaces, so Render is the free host.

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
        def _writable(func, path, _exc):  # git marks its objects read-only on Windows
            os.chmod(path, 0o700)
            func(path)
        shutil.rmtree(STAGE, onerror=_writable)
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


def add_site(api_url: str) -> None:
    """The web UI as static GitHub Pages files in docs/, pointed at the hosted demo API."""
    shutil.copytree(ROOT / "web", STAGE / "docs")
    index = STAGE / "docs" / "index.html"
    html = index.read_text(encoding="utf-8")
    meta = '<meta name="finsight-api" content="">'
    assert meta in html, "web/index.html lost its finsight-api meta tag"
    (STAGE / "docs" / ".nojekyll").write_text("", encoding="utf-8")
    # Ready-made answers for the read-only pages, computed by the demo's own code from the staged demo data, so the
    # site opens without waiting for the hosted API (which sleeps when idle).
    import subprocess

    snap = STAGE / "docs" / "snap"
    subprocess.run([sys.executable, str(ROOT / "scripts" / "site_snapshot.py"), str(STAGE / "demo_data"), str(snap)],
                   check=True)
    files = json.loads((snap / "index.json").read_text(encoding="utf-8"))["files"]
    # The list goes into the page (no extra request before the first answer), and Home's answers are fetched at once,
    # alongside the styles and code, instead of after them.
    home = [f for f in ("health.json", "companies.json", "market.json", "market_results_limit_6.json",
                        "market_race.json", "trust.json", "redteam_latest.json") if f in files]
    head = (f'<meta name="finsight-api" content="{api_url.rstrip("/")}">\n'
            '  <meta name="finsight-snap" content="snap/">\n'
            f'  <script type="application/json" id="finsight-snap-index">{json.dumps(files)}</script>\n'
            + "".join(f'  <link rel="preload" href="snap/{f}" as="fetch" crossorigin>\n' for f in home))
    index.write_text(html.replace(meta, head.rstrip("\n")), encoding="utf-8")
    check()


def push_github(repo: str) -> None:
    import subprocess

    def run(*cmd: str, check: bool = True) -> subprocess.CompletedProcess:
        return subprocess.run(cmd, cwd=STAGE, check=check, capture_output=True, text=True)

    if run("gh", "repo", "view", repo, check=False).returncode != 0:
        run("gh", "repo", "create", repo, "--private", "--description", "FinSight hosted demo (built by FinSight's "
            "scripts/build_demo_space.py; figures, prices and governance only)")
    run("git", "init", "-q", "-b", "main")
    run("git", "add", "-A")
    run("git", "-c", "user.name=FinSight build", "-c", "user.email=build@finsight.invalid", "commit", "-q", "-m",
        "FinSight demo: code and data snapshot")
    run("git", "push", "-q", "-f", f"https://github.com/{repo}.git", "main")


def warm_site(repo: str, timeout: int = 600) -> int:
    """After GitHub Pages deploys the new copy, request every file once so the nearest cache already holds it.

    The first request for a file after a publish goes back to GitHub's origin (measured 0.7-4 s for a 3 KB answer);
    later ones are served from the cache. Waits until the live snap/index.json carries this build's stamp."""
    import time
    import urllib.request
    from concurrent.futures import ThreadPoolExecutor

    owner, name = repo.split("/")
    base = f"https://{owner.lower()}.github.io/{name}/"
    docs = STAGE / "docs"
    built = json.loads((docs / "snap" / "index.json").read_text(encoding="utf-8"))["built"]

    def get(path: str) -> bytes | None:
        try:
            req = urllib.request.Request(base + path, headers={"User-Agent": "finsight-publish"})
            with urllib.request.urlopen(req, timeout=60) as r:
                return r.read()
        except Exception:
            return None

    deadline = time.time() + timeout
    while time.time() < deadline:
        live = get(f"snap/index.json?check={int(time.time())}")
        if live and json.loads(live).get("built") == built:
            break
        time.sleep(15)
    else:
        return 0
    files = [f.relative_to(docs).as_posix() for f in docs.rglob("*") if f.is_file() and f.name != ".nojekyll"]
    files = ["" if f == "index.html" else f for f in files]           # the site is opened at its folder URL
    with ThreadPoolExecutor(8) as pool:
        return sum(r is not None for r in pool.map(get, files))


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--push", action="store_true")
    ap.add_argument("--public", action="store_true", help="create the Space public (default: private)")
    ap.add_argument("--space", help="repo id, default <your user>/finsight")
    ap.add_argument("--github", metavar="OWNER/REPO", help="push the staged folder to this GitHub repo")
    ap.add_argument("--site-api", metavar="URL", help="also stage the web UI in docs/ for GitHub Pages, calling this API")
    a = ap.parse_args()
    get_settings()
    m = stage()
    if a.site_api:
        add_site(a.site_api)
        check()
    size = sum(p.stat().st_size for p in STAGE.rglob("*") if p.is_file()) / 1e6
    print(json.dumps({t: v["rows"] for t, v in m["tables"].items()}), f"data as of {m['data_as_of']}")
    print(f"staged {STAGE.relative_to(ROOT)} ({size:.1f} MB); checks passed")
    if a.github:
        push_github(a.github)
        print(f"pushed to https://github.com/{a.github}; Render builds it from render.yaml")
        if a.site_api:
            n = warm_site(a.github)
            print(f"site cache warmed: {n} files" if n else "site not live within 10 minutes; cache not warmed")
    if a.push:
        space = push(a.space, a.public)
        print(f"pushed: https://huggingface.co/spaces/{space} ({'public' if a.public else 'private'}); "
              "the first build takes several minutes")


if __name__ == "__main__":
    main()
