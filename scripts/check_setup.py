"""One-shot environment check: Python, GPU, Docker/Postgres, schema, Ollama, config.

Usage:  .venv\\Scripts\\python.exe scripts\\check_setup.py
Exit code 0 only if every required check passes.
"""

from __future__ import annotations

import json
import sys
import urllib.request
from collections.abc import Callable
from pathlib import Path

from finsight.config import ROOT, get_settings, load_universe

Result = tuple[bool, str]
checks: list[tuple[str, bool, Callable[[], Result]]] = []  # (name, required, fn)


def check(name: str, required: bool = True):
    def deco(fn: Callable[[], Result]):
        checks.append((name, required, fn))
        return fn
    return deco


@check("Python 3.11")
def _python() -> Result:
    v = sys.version_info
    return (v[:2] == (3, 11), f"{v.major}.{v.minor}.{v.micro} at {sys.executable}")


@check(".env present")
def _env() -> Result:
    if not (ROOT / ".env").exists():
        return False, "missing: copy .env.example to .env"
    get_settings()
    return True, "ok"


@check("PyTorch + CUDA", required=False)
def _torch() -> Result:
    try:
        import torch
    except ImportError:
        return False, "torch not installed (see CLAUDE.md §2 for the CUDA install command)"
    if not torch.cuda.is_available():
        return False, f"torch {torch.__version__} installed but CUDA not available"
    return True, f"torch {torch.__version__}, {torch.cuda.get_device_name(0)}"


@check("Postgres reachable + pgvector")
def _postgres() -> Result:
    from sqlalchemy import text

    from finsight.db import get_engine

    try:
        with get_engine().connect() as c:
            ver = c.execute(text("SHOW server_version")).scalar_one()
            vec = c.execute(text("SELECT extversion FROM pg_extension WHERE extname = 'vector'")).scalar_one_or_none()
    except Exception as e:
        return False, f"cannot connect ({type(e).__name__}). Is Docker Desktop running? Try: docker compose up -d"
    return (vec is not None, f"Postgres {ver}, pgvector {vec or 'NOT installed - run migrations'}")


@check("Migrations applied")
def _migrations() -> Result:
    from sqlalchemy import text

    from finsight.config import MIGRATIONS_DIR
    from finsight.db import get_engine

    files = sorted(p.name for p in MIGRATIONS_DIR.glob("[0-9][0-9][0-9]_*.sql"))
    try:
        with get_engine().connect() as c:
            done = set(c.execute(text("SELECT filename FROM schema_migrations")).scalars())
    except Exception:
        return False, "schema_migrations missing - run: python -m finsight.migrate"
    pending = [f for f in files if f not in done]
    return (not pending, f"{len(done)}/{len(files)} applied" + (f"; pending: {pending}" if pending else ""))


@check("Data loaded", required=False)
def _data() -> Result:
    from sqlalchemy import text

    from finsight.db import get_engine

    try:
        with get_engine().connect() as c:
            n_co = c.execute(text("SELECT count(*) FROM companies")).scalar_one()
            n_px = c.execute(text("SELECT count(DISTINCT symbol) FROM prices")).scalar_one()
            n_facts = c.execute(text("SELECT count(*) FROM financial_facts")).scalar_one()
    except Exception as e:
        return False, f"cannot read tables ({type(e).__name__})"
    return (n_co > 0 and n_px > 0, f"{n_co} companies, prices for {n_px} symbols, {n_facts} financial facts")


@check("Data quality flags", required=False)
def _dq() -> Result:
    from sqlalchemy import text

    from finsight.db import get_engine

    try:
        with get_engine().connect() as c:
            rows = c.execute(text("SELECT flag_type, count(*) FILTER (WHERE NOT resolved), count(*) "
                                  "FROM data_quality_flags GROUP BY 1 ORDER BY 1")).all()
    except Exception as e:
        return False, f"cannot read flags ({type(e).__name__})"
    open_total = sum(r[1] for r in rows)
    detail = ", ".join(f"{t}: {o} open/{n}" for t, o, n in rows) or "none"
    return (open_total == 0, f"{open_total} open; {detail}")


@check("Ollama + model", required=False)
def _ollama() -> Result:
    s = get_settings()
    try:
        with urllib.request.urlopen(f"{s.ollama_host}/api/tags", timeout=5) as r:
            models = [m["name"] for m in json.load(r)["models"]]
    except Exception as e:
        return False, f"Ollama not reachable at {s.ollama_host} ({type(e).__name__})"
    return (s.ollama_model in models, f"wanted {s.ollama_model}; installed: {', '.join(models) or 'none'}")


@check("Automatic update", required=False)
def _update() -> Result:
    from finsight.update import is_stale, load_status

    st = load_status()
    if not st:
        return False, "never run: scripts/update_all.py (and --install-schedule for a daily run)"
    msg = f"last run {st['started']}: {st['summary']}"
    if st.get("needs_you"):
        msg += f". Needs you: {st['needs_you'][0][:120]}" + (f" (+{len(st['needs_you']) - 1} more)"
                                                           if len(st["needs_you"]) > 1 else "")
    if is_stale(st):
        msg += ". STALE: no run for more than 3 days (is the scheduled task installed?)"
    return (st.get("ok", False) and not is_stale(st), msg + f". Report: {Path(st['report_file']).name}")


@check("companies.yaml")
def _companies() -> Result:
    u = load_universe()
    segs = sorted({c.segment for c in u.companies})
    unconfirmed = [c.symbol for c in u.companies if not c.confirmed]
    msg = f"{len(u.companies)} companies, segments: {', '.join(segs)}"
    if unconfirmed:
        msg += f"; TODO confirm: {', '.join(unconfirmed)}"
    return (len(u.companies) >= 14 and len(segs) == 3, msg)


def main() -> int:
    failed_required = False
    for name, required, fn in checks:
        try:
            ok, msg = fn()
        except Exception as e:
            ok, msg = False, f"{type(e).__name__}: {e}"
        mark = "OK  " if ok else ("FAIL" if required else "WARN")
        failed_required |= (not ok and required)
        print(f"[{mark}] {name:<30} {msg}")
    return 1 if failed_required else 0


if __name__ == "__main__":
    sys.exit(main())
