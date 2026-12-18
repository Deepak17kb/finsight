"""The single-page web UI in web/, served by the API at /ui/ (no database needed for these checks)."""

from __future__ import annotations

import re
from pathlib import Path

from fastapi.testclient import TestClient

from finsight.api import app as api

ROOT = Path(__file__).resolve().parents[1]
WEB = ROOT / "web"
client = TestClient(api.app)


def test_root_redirects_to_the_ui():
    r = client.get("/", follow_redirects=False)
    assert r.status_code in (302, 307)
    assert r.headers["location"] == "/ui/"


def test_ui_files_are_served_with_module_safe_types_and_revalidated():
    page = client.get("/ui/")
    assert page.status_code == 200
    assert page.headers["content-type"].startswith("text/html")
    assert 'id="view"' in page.text and 'src="js/main.js"' in page.text
    assert page.headers["cache-control"] == "no-cache"
    js = client.get("/ui/js/main.js")
    assert js.status_code == 200 and js.headers["content-type"].startswith("text/javascript")
    css = client.get("/ui/css/app.css")
    assert css.status_code == 200 and css.headers["content-type"].startswith("text/css")


def test_ui_mount_stays_inside_web():
    for path in ("/ui/../.env", "/ui/%2e%2e/.env", "/ui/..%2f.env", "/ui/%2e%2e/finsight/api/app.py"):
        assert client.get(path).status_code == 404, path


def test_every_page_module_has_a_route_and_imports_resolve():
    main = (WEB / "js" / "main.js").read_text(encoding="utf-8")
    pages = sorted(p.stem for p in (WEB / "js" / "pages").glob("*.js"))
    for name in pages:
        assert f'import("./pages/{name}.js")' in main, name
    # every named import points at a name the target module exports
    for f in WEB.rglob("*.js"):
        src = f.read_text(encoding="utf-8")
        for names, target in re.findall(r'import\s*\{([^}]*)\}\s*from\s*"([^"]+)"', src):
            tgt = (f.parent / target).resolve().read_text(encoding="utf-8")
            exported = set(re.findall(r"export\s+(?:async\s+)?(?:function\*?|const|let|class)\s+([A-Za-z_$][\w$]*)", tgt))
            for n in (x.strip().split(" as ")[0] for x in names.split(",")):
                if n:
                    assert n in exported, f"{f.name} imports {n} from {target}"


def test_ui_makes_no_outside_requests_and_runs_no_strings_as_code():
    for f in [*WEB.rglob("*.js"), *WEB.rglob("*.css"), *WEB.rglob("*.html")]:
        src = f.read_text(encoding="utf-8")
        urls = re.findall(r"https?://[^\s\"'`)]+", src)
        outside = [u for u in urls if not u.startswith(("http://www.w3.org/", "http://localhost"))]
        assert not outside, f"{f.name} references {outside}"
        assert not re.search(r"\beval\(|new Function\(|document\.write\(", src), f.name


def test_tour_targets_exist_and_the_ui_has_one_style():
    html = (WEB / "index.html").read_text(encoding="utf-8")
    main = (WEB / "js" / "main.js").read_text(encoding="utf-8")
    tour = (WEB / "js" / "tour.js").read_text(encoding="utf-8")
    sels = re.findall(r"""sel: (?:"([^"]+)"|'([^']+)')""", tour)
    assert len(sels) >= 6
    for a, b in sels:
        sel = a or b
        if m := re.fullmatch(r'#nav \[data-id="(\w+)"\]', sel):        # a menu item: a visible route
            line = next(ln for ln in main.splitlines() if f'id: "{m[1]}"' in ln)
            assert "hidden: true" not in line, sel
        elif sel.startswith("#"):
            assert f'id="{sel[1:]}"' in html, sel
        else:
            assert f'class="{sel[1:]}' in html, sel
    assert 'data-accent="ledger"' in html and "accent-pop" not in html     # one style; no colour-theme picker


def test_site_snapshot_names_match_the_browser():
    """scripts/site_snapshot.py writes the ready-made answers under the names web/js/lib.js looks for."""
    import importlib.util
    from urllib.parse import urlencode

    spec = importlib.util.spec_from_file_location("site_snapshot", ROOT / "scripts" / "site_snapshot.py")
    snap = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(snap)
    assert snap.snap_name("/companies/INFY") == "companies_INFY.json"
    assert snap.snap_name("/market/results", urlencode({"limit": 6})) == "market_results_limit_6.json"
    assert snap.snap_name("/screener", urlencode({"metric": "roe", "period": "annual:2026"})) \
        == "screener_metric_roe_period_annual_3A2026.json"
    lib = (ROOT / "web" / "js" / "lib.js").read_text(encoding="utf-8")
    assert '.replace(/^\\//, "").replace(/[^A-Za-z0-9.-]+/g, "_") + ".json"' in lib   # the same rule in the browser
    assert '!q.has("as_of")' in lib                                                     # dated views always ask the API
