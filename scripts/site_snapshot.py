"""Ready-made answers for the public site's read-only pages, so they open without waiting for the hosted API.

The hosted demo API sleeps when idle (Render free tier) and a cold start takes about a minute. Its read-only GET
answers only change when the demo data does, so this script computes them once per publish and the site reads them
from GitHub Pages first (web/js/lib.js, meta ``finsight-snap``). Questions (/ask) and anything with an "As of" date
still go to the API.

The answers come from the demo server's own code: the demo data is loaded into a scratch database (``finsight_snap``,
dropped afterwards) and the API runs in-process with FINSIGHT_DEMO=1, so the files equal what the hosted API serves.

    python scripts/site_snapshot.py DEMO_DATA_DIR OUT_DIR
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from urllib.parse import urlencode

SNAP_DB = "finsight_snap"
RESULT_LIMITS = (6, 8, 10)                       # the Overview feed asks for 6, the Ask page for 10 (8 is the default)
COMPANY_SCREENS = ("revenue", "operating_margin", "revenue_yoy")   # the Companies page's card figures


def snap_name(path: str, query: str = "") -> str:
    """The file name for one GET; web/js/lib.js snapName() builds the same name from the same URL."""
    import re

    return re.sub(r"[^A-Za-z0-9.-]+", "_", (path + (f"?{query}" if query else "")).lstrip("/")) + ".json"


def capture(out: Path) -> list[str]:
    """Run inside the child process (FINSIGHT_DEMO=1, POSTGRES_DB=finsight_snap)."""
    from fastapi.testclient import TestClient

    import finsight.api.app as appmod

    appmod.CACHE_DIR = Path(tempfile.mkdtemp(prefix="finsight-snap-cache-"))
    client = TestClient(appmod.app)                 # no `with`: the start-up warm-up thread is not needed here
    out.mkdir(parents=True, exist_ok=True)
    files: list[str] = []

    def get(path: str, params: dict | None = None, optional: bool = False):
        params = params or {}
        r = client.get(path, params=params)
        if optional and r.status_code == 404:
            return None
        r.raise_for_status()
        name = snap_name(path, urlencode(params))
        (out / name).write_bytes(r.content)
        files.append(name)
        return r.json()

    health = get("/health")
    assert health.get("demo") is True, "the snapshot must come from the demo server's code"
    companies = get("/companies")
    get("/market")
    for n in RESULT_LIMITS:
        get("/market/results", {"limit": n})
    get("/market/race")
    get("/trust")
    get("/redteam/latest", optional=True)
    base = get("/screener")
    for m in COMPANY_SCREENS:
        get("/screener", {"metric": m})
    for m in base["metrics"]:
        for p in base["periods"]:
            if m == "roe" and not p["key"].startswith("annual"):
                continue                            # the Screener page offers ROE for years only
            get("/screener", {"metric": m, "period": p["key"]})
    for c in companies:
        get(f"/companies/{c['symbol']}")
    (out / "index.json").write_text(json.dumps({"built": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                                                "data_as_of": health.get("prices_through"),
                                                "files": sorted(files)}), encoding="utf-8")
    return files


def build(demo_data: Path, out: Path) -> int:
    """Load the demo data into a scratch database, capture the answers in a demo-mode child process, drop it."""
    from sqlalchemy import create_engine, text

    from finsight.config import get_settings
    from finsight.demo_data import load

    settings = get_settings()
    admin = create_engine(settings.database_url("postgres"), isolation_level="AUTOCOMMIT")
    try:
        with admin.connect() as c:
            c.execute(text(f"DROP DATABASE IF EXISTS {SNAP_DB} WITH (FORCE)"))
            c.execute(text(f"CREATE DATABASE {SNAP_DB}"))
        eng = create_engine(settings.database_url(SNAP_DB), future=True)
        load(eng, demo_data)
        eng.dispose()
        env = {**os.environ, "FINSIGHT_DEMO": "1", "POSTGRES_DB": SNAP_DB, "FINSIGHT_TRACING": "0",
               "CUDA_VISIBLE_DEVICES": "", "PYTHONIOENCODING": "utf-8"}
        subprocess.run([sys.executable, __file__, "--capture", str(out)], env=env, check=True)
    finally:
        with admin.connect() as c:
            c.execute(text(f"DROP DATABASE IF EXISTS {SNAP_DB} WITH (FORCE)"))
        admin.dispose()
    return len(json.loads((out / "index.json").read_text(encoding="utf-8"))["files"])


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--capture":
        capture(Path(sys.argv[2]))
    elif len(sys.argv) == 3:
        t0 = time.time()
        n = build(Path(sys.argv[1]), Path(sys.argv[2]))
        print(f"site snapshot: {n} answers in {time.time() - t0:.0f} s -> {sys.argv[2]}")
    else:
        raise SystemExit(__doc__)
