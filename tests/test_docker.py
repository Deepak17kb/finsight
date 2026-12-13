"""Static checks on the Docker setup (no Docker needed): the image gets every runtime dependency, and the build
context never contains secrets, raw data or trained models."""
from __future__ import annotations

import re
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _norm(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def _pinned() -> dict[str, str]:
    out = {}
    for line in (ROOT / "docker" / "requirements.txt").read_text(encoding="utf-8").splitlines():
        if line and not line.startswith("#"):
            name, version = line.split("==")
            out[_norm(name)] = version
    return out


def test_requirements_cover_pyproject():
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    wanted = project["dependencies"] + project["optional-dependencies"]["app"]
    names = {_norm(re.split(r"[\[<>=;! ]", d, maxsplit=1)[0]) for d in wanted}
    missing = names - set(_pinned())
    assert not missing, f"docker/requirements.txt is stale; re-run scripts/docker_requirements.py: {missing}"


def test_requirements_exclude_cuda_and_windows_packages():
    bad = [n for n in _pinned() if n == "torch" or n.startswith(("nvidia-", "pywin")) or n == "triton"]
    assert not bad


def _ignored(path: str, rules: list[str]) -> bool:
    """Minimal .dockerignore matcher for the allow-list style used here: '*' then '!dir/' exceptions."""
    ignored = False
    for rule in rules:
        neg = rule.startswith("!")
        pat = rule[1:] if neg else rule
        if pat == "*" or path == pat.rstrip("/") or path.startswith(pat if pat.endswith("/") else pat + "/"):
            ignored = not neg
    return ignored


def test_build_context_has_no_secrets_or_data():
    rules = [r.strip() for r in (ROOT / ".dockerignore").read_text(encoding="utf-8").splitlines()
             if r.strip() and not r.startswith("#") and "**" not in r]
    for path in [".env", "data/pdfs/TCS/FY2026_annual_report.pdf", "data/xbrl/TCS/x.xml", "models/sentiment/model.safetensors",
                 ".venv/Scripts/python.exe", ".git/config", "eval/questions.csv", "notebooks/text_to_sql_qlora.ipynb"]:
        assert _ignored(path, rules), path
    for path in ["finsight/api/app.py", "app/streamlit_app.py", "config/companies.yaml", "docker/requirements.txt",
                 "web/index.html", "web/js/main.js"]:
        assert not _ignored(path, rules), path


def test_dockerfile_copies_no_env_and_runs_offline():
    text = (ROOT / "docker" / "Dockerfile").read_text(encoding="utf-8")
    assert ".env" not in re.findall(r"^COPY .*", text, re.M).__str__()
    assert "HF_HUB_OFFLINE=1" in text and "torch==" in text and "+cpu" in text
