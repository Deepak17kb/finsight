"""Automatic update: document discovery (no network: fake NSE session, synthetic PDFs) and the update report.

All companies' "documents" here are SYNTHETIC test fixtures, not real filings.
"""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta
from types import SimpleNamespace

import pymupdf
import pytest
import requests

from finsight import update
from finsight.ingest import discover as d

NSE_PDF = "https://nsearchives.nseindia.in/corporate/{}.pdf"
INFY = [r"\binfosys\b"]
TCS = [r"\btata consultancy\b", r"\btcs\b"]


def pdf(pages: list[str]) -> bytes:
    doc = pymupdf.open()
    for t in pages:
        doc.new_page().insert_text((72, 72), t, fontsize=11)
    return doc.tobytes()


def transcript_pdf(company: str, call: str) -> bytes:
    return pdf([f"{company} Limited\nEarnings Conference Call\n{call}\nTranscript", "Moderator: welcome"])


def ann(text: str, when: str, url: str, desc: str = "Analysts/Institutional Investor Meet/Con. Call Updates") -> dict:
    return {"desc": desc, "attchmntText": text, "an_dt": when, "attchmntFile": url}


class FakeSession:
    """Routes NSE API calls to canned JSON and archive links to canned bytes; counts every request."""

    def __init__(self, announcements: dict[tuple[str, int], list], reports: dict[str, list], files: dict[str, bytes],
                 broken: set[str] = frozenset()):
        self.announcements, self.reports, self.files, self.broken = announcements, reports, files, broken
        self.calls: list[str] = []

    def get(self, url, params=None, timeout=None):
        self.calls.append(url)
        sym = (params or {}).get("symbol")
        if sym in self.broken:
            raise requests.ConnectionError("NSE refused the connection")
        if url.endswith("/corporate-announcements"):
            body = json.dumps(self.announcements.get((sym, int(params["from_date"][-4:])), [])).encode()
        elif url.endswith("/annual-reports"):
            body = json.dumps({"data": self.reports.get(sym, [])}).encode()
        elif url in self.files:
            body = self.files[url]
        else:
            return SimpleNamespace(content=b"", raise_for_status=lambda: (_ for _ in ()).throw(
                requests.HTTPError("404 Not Found")))
        return SimpleNamespace(content=body, raise_for_status=lambda: None)


class FakeConn:
    """Stands in for the database in results_dates(): symbol -> [(fiscal_year, quarter, results day)]."""

    def __init__(self, rows: dict[str, list]):
        self.rows = rows

    def execute(self, stmt, params):
        return SimpleNamespace(all=lambda: self.rows.get(params["s"], []))


@pytest.fixture()
def held(tmp_path, monkeypatch):
    """A pdf root holding transcripts up to Q1 FY2027 and the FY2026 annual report, for INFY and TCS."""
    monkeypatch.setattr(d, "CACHE_DIR", tmp_path / "cache")
    monkeypatch.setattr(d, "PAUSE", 0)
    root = tmp_path / "pdfs"
    for sym in ("INFY", "TCS"):
        (root / sym).mkdir(parents=True)
        for name in ("FY2026_Q4_concall_transcript.pdf", "FY2027_Q1_concall_transcript.pdf", "FY2026_annual_report.pdf"):
            (root / sym / name).write_bytes(b"%PDF-1.7 held")
    (root / "_extra" / "INFY").mkdir(parents=True)
    (root / "_extra" / "INFY" / "FY2030_Q4_concall_transcript.pdf").write_bytes(b"ignored")
    return root


def run(held, session, conn, today, tmp_path, symbols=("INFY",)):
    return d.discover(conn, list(symbols), {"INFY": INFY, "TCS": TCS}, session=session, today=today, pdf_root=held,
                      sources_file=tmp_path / "sources.yaml", checked_file=tmp_path / "checked.json")


# ------------------------------------------------------------------------------------------- filters ---
def test_transcript_filings_keep_earnings_calls_only():
    a = [ann("Infosys has informed the Exchange about Transcript of earnings call", "25-OCT-2026 10:00:00",
             NSE_PDF.format("call")),
         ann("Transcript of the Annual General Meeting", "26-Jun-2026 18:00:00", NSE_PDF.format("agm")),
         ann("Transcript of the AI Day held with analysts", "01-Mar-2026 18:00:00", NSE_PDF.format("aiday")),
         ann("Outcome of Board Meeting", "23-Oct-2026 16:00:00", NSE_PDF.format("board"), desc="Outcome"),
         ann("Transcript of earnings call", "25-Oct-2026 10:00:00", "https://nsearchives.nseindia.in/x.zip"),
         ann("Transcript of earnings call", "not a date", NSE_PDF.format("nodate")),
         ann("Transcript", "20-Oct-2026 09:00:00", NSE_PDF.format("early"), desc="'Earnings Call Transcript'")]
    got = d.transcript_filings(a)
    assert [f.url for f in got] == [NSE_PDF.format("early"), NSE_PDF.format("call")]   # oldest first


def test_filings_after_results_window():
    fs = [d.Filing(NSE_PDF.format(i), datetime(2026, 10, 23) + timedelta(days=k), "") for i, k in
          enumerate([-2, -1, 0, 30, 31])]
    assert [f.url for f in d.filings_after_results(fs, date(2026, 10, 23))] == [NSE_PDF.format(i) for i in (1, 2, 3)]


def test_annual_report_filings_group_by_year_latest_first():
    rows = [{"fromYr": "2025", "toYr": "2026", "broadcast_dttm": "30-MAY-2026 20:04:13", "fileName": NSE_PDF.format("a")},
            {"fromYr": "2025", "toYr": "2026", "broadcast_dttm": "02-JUN-2026 10:00:00", "fileName": NSE_PDF.format("b")},
            {"fromYr": "2024", "toYr": "2025", "broadcast_dttm": "30-MAY-2025 20:00:00", "fileName": NSE_PDF.format("c")},
            {"fromYr": "x", "toYr": None, "broadcast_dttm": "30-MAY-2025 20:00:00", "fileName": NSE_PDF.format("d")},
            {"fromYr": "2025", "toYr": "2026", "broadcast_dttm": "30-MAY-2026 20:04:13", "fileName": "a.zip"}]
    got = d.annual_report_filings(rows)
    assert sorted(got) == [2025, 2026]
    assert [f.url for f in got[2026]] == [NSE_PDF.format("b"), NSE_PDF.format("a")]


def test_newest_held_ignores_extra(held):
    assert d.newest_held("INFY", held) == {"concall_transcript": (2027, 1), "annual_report": (2026, 0)}


def test_only_nse_archive_links_are_allowed():
    assert d.allowed("https://nsearchives.nseindia.in/corporate/x.pdf")
    assert d.allowed("https://www.nseindia.com/a.pdf")
    assert not d.allowed("http://nsearchives.nseindia.in/corporate/x.pdf")
    assert not d.allowed("https://nseindia.in.evil.example/x.pdf")
    assert not d.allowed("https://example.com/nseindia.in/x.pdf")


# -------------------------------------------------------------------------------------------- checks ---
def test_verify_transcript():
    ok = transcript_pdf("Infosys", "October 23, 2026")
    assert d.verify_transcript(ok, INFY, 2027, 2, date(2026, 10, 23)) == ""
    assert "call date" in d.verify_transcript(transcript_pdf("Infosys", "December 2, 2026"), INFY, 2027, 2,
                                              date(2026, 10, 23))
    assert "name the company" in d.verify_transcript(transcript_pdf("Wipro", "October 23, 2026"), INFY, 2027, 2,
                                                     date(2026, 10, 23))
    assert "call transcript" in d.verify_transcript(pdf(["Infosys Limited\nPress release\nOctober 23, 2026"]),
                                                    INFY, 2027, 2, date(2026, 10, 23))
    assert "not return a PDF" in d.verify_transcript(b"<html>blocked</html>", INFY, 2027, 2, date(2026, 10, 23))


def test_earnings_call_only_drops_a_media_call_filed_in_the_same_pdf():
    combined = pdf(["To the stock exchanges\nOctober 28, 2026\nSub: Transcripts",
                    "Infosys Limited\nMedia Conference Call\nOctober 23, 2026", "journalist question MEDIAPAGE",
                    "Infosys Limited\nQ2 FY27 Earnings Conference Call\nOctober 23, 2026", "analyst question CALLPAGE"])
    doc = pymupdf.open(stream=d.earnings_call_only(combined), filetype="pdf")
    text = [" ".join(p.get_text().split()) for p in doc]
    assert len(text) == 3 and "Sub: Transcripts" in text[0] and "Earnings" in text[1] and "CALLPAGE" in text[2]
    assert not any("MEDIA" in t.upper() for t in text)
    plain = transcript_pdf("Infosys", "October 23, 2026")
    assert d.earnings_call_only(plain) == plain                      # nothing to cut
    media_only = pdf(["Infosys Limited\nMedia Conference Call\nOctober 23, 2026", "journalist question"])
    assert d.earnings_call_only(media_only) == media_only            # never cut to nothing; the check then decides
    assert d.earnings_call_only(b"not a pdf") == b"not a pdf"


def test_verify_annual_report():
    good = pdf(["Infosys Limited\nIntegrated Annual Report 2026-27"] + ["notes"] * 59)
    assert d.verify_annual_report(good, INFY, 2027) == ""
    assert "too short" in d.verify_annual_report(pdf(["Infosys Limited\nAnnual Report 2026-27"] * 10), INFY, 2027)
    assert "fiscal year" in d.verify_annual_report(
        pdf(["Infosys Limited\nIntegrated Annual Report 2025-26"] + ["notes"] * 59), INFY, 2027)


# ---------------------------------------------------------------------------------------- discover() ---
def test_discover_saves_the_verified_transcript_and_remembers_the_wrong_one(held, tmp_path):
    investor_meet, call = NSE_PDF.format("meet"), NSE_PDF.format("call")
    s = FakeSession({("INFY", 2026): [
        ann("Transcript of investor call", "24-Oct-2026 09:00:00", investor_meet),
        ann("Transcript of earnings call", "25-Oct-2026 10:00:00", call)]},
        {"INFY": []},
        {investor_meet: transcript_pdf("Infosys", "December 2, 2026"),
         call: transcript_pdf("Infosys", "October 23, 2026")})
    conn = FakeConn({"INFY": [(2027, 1, date(2026, 7, 17)), (2027, 2, date(2026, 10, 23))]})
    out = run(held, s, conn, date(2026, 10, 26), tmp_path)
    assert [(o.status, o.fiscal_year, o.fiscal_quarter) for o in out] == [("saved", 2027, 2)]
    saved = held / "INFY" / "FY2027_Q2_concall_transcript.pdf"
    assert saved.read_bytes() == s.files[call]
    assert call in (tmp_path / "sources.yaml").read_text(encoding="utf-8")
    assert investor_meet in json.loads((tmp_path / "checked.json").read_text(encoding="utf-8"))
    # the NSE responses land in the cache that fetch_document_dates.py reads
    assert (d.CACHE_DIR / "nse_announcements" / "INFY_2026.json").exists()


def test_discover_waits_then_asks_and_never_redownloads_a_rejected_file(held, tmp_path):
    meet = NSE_PDF.format("meet")
    s = FakeSession({("INFY", 2026): [ann("Transcript of investor call", "24-Oct-2026 09:00:00", meet)]},
                    {"INFY": []}, {meet: transcript_pdf("Infosys", "December 2, 2026")})
    conn = FakeConn({"INFY": [(2027, 2, date(2026, 10, 23))]})
    first = run(held, s, conn, date(2026, 10, 26), tmp_path)
    assert [o.status for o in first] == ["waiting"]
    later = run(held, s, conn, date(2026, 11, 10), tmp_path)
    assert [o.status for o in later] == ["needs_you"]
    assert "call date" in later[0].reason and later[0].links == [meet]
    assert later[0].path == held / "INFY" / "FY2027_Q2_concall_transcript.pdf"
    assert s.calls.count(meet) == 1
    assert not later[0].path.exists()


def test_discover_needs_you_when_nothing_is_filed(held, tmp_path):
    s = FakeSession({}, {"INFY": []}, {})
    out = run(held, s, FakeConn({"INFY": [(2027, 2, date(2026, 10, 23))]}), date(2026, 11, 10), tmp_path)
    assert [o.status for o in out] == ["needs_you"]
    assert "no transcript was filed" in out[0].reason


def test_discover_does_not_download_from_other_hosts(held, tmp_path):
    evil = "https://files.example.com/transcript.pdf"
    s = FakeSession({("INFY", 2026): [ann("Transcript of earnings call", "25-Oct-2026 10:00:00", evil)]},
                    {"INFY": []}, {evil: transcript_pdf("Infosys", "October 23, 2026")})
    out = run(held, s, FakeConn({"INFY": [(2027, 2, date(2026, 10, 23))]}), date(2026, 11, 10), tmp_path)
    assert out[0].status == "needs_you" and "not an NSE archive link" in out[0].reason
    assert evil not in s.calls


def test_discover_annual_report(held, tmp_path):
    ar = NSE_PDF.format("ar27")
    rows = [{"fromYr": "2026", "toYr": "2027", "broadcast_dttm": "30-MAY-2027 20:00:00", "fileName": ar}]
    good = pdf(["Infosys Limited\nIntegrated Annual Report 2026-27"] + ["notes"] * 59)
    s = FakeSession({}, {"INFY": rows}, {ar: good})
    out = run(held, s, FakeConn({}), date(2027, 6, 1), tmp_path)
    assert [(o.status, o.doc_type, o.fiscal_year) for o in out] == [("saved", "annual_report", 2027)]
    assert (held / "INFY" / "FY2027_annual_report.pdf").read_bytes() == good


def test_discover_annual_report_overdue(held, tmp_path):
    s = FakeSession({}, {"INFY": []}, {})
    assert run(held, s, FakeConn({}), date(2027, 9, 30), tmp_path) == []
    out = run(held, s, FakeConn({}), date(2027, 10, 1), tmp_path)
    assert [(o.status, o.fiscal_year) for o in out] == [("needs_you", 2027)]
    assert "deadline" in out[0].reason


def test_one_company_failing_does_not_stop_the_others(held, tmp_path):
    call = NSE_PDF.format("call")
    s = FakeSession({("INFY", 2026): [ann("Transcript of earnings call", "25-Oct-2026 10:00:00", call)]},
                    {"INFY": []}, {call: transcript_pdf("Infosys", "October 23, 2026")}, broken={"TCS"})
    conn = FakeConn({"INFY": [(2027, 2, date(2026, 10, 23))], "TCS": [(2027, 2, date(2026, 10, 9))]})
    out = run(held, s, conn, date(2026, 10, 26), tmp_path, symbols=("TCS", "INFY"))
    assert [(o.symbol, o.status) for o in out] == [("TCS", "failed"), ("INFY", "saved")]
    assert "ConnectionError" in out[0].reason and out[0].label == "TCS document check"


# -------------------------------------------------------------------------------------------- update ---
def test_fetch_steps_ask_nse_for_recent_announcements_only():
    gov = [s for s in update.fetch_steps(date(2026, 12, 9)) if s[0] == "governance"][0]
    assert gov[2] == ["--announce-from", "2025"]


def test_step_problem():
    assert update.step_problem(0, "TCS  ok\nINFY ok\n", "") == ""
    assert update.step_problem(0, "TCS ok\nWIPRO        FAILED: ReadTimeout\n", "") == "WIPRO        FAILED: ReadTimeout"
    assert update.step_problem(2, "", "a\nb\nTraceback\nValueError: x\n").startswith("exit code 2: ")


def _snap(**kw):
    base = {"quarters": set(), "years": set(), "prices_to": {}, "documents": set(), "events": set(),
            "shareholding": set(), "flags_open": set()}
    return {**base, **kw}


def test_changes_lists_only_what_is_new():
    ev = ("TCS", date(2026, 11, 2), "auditor_appointment", "Appointment of auditor", "u1")
    before = _snap(quarters={("TCS", 2027, 2)}, prices_to={"TCS": date(2026, 12, 8)}, events={ev})
    after = _snap(quarters={("TCS", 2027, 2), ("TCS", 2027, 3)}, prices_to={"TCS": date(2026, 12, 9)},
                  events={ev, ("INFY", date(2026, 12, 9), "auditor_resignation", "Resignation", "u2")},
                  documents={"data/pdfs/TCS/FY2027_Q3_concall_transcript.pdf"},
                  flags_open={("xbrl_quarters_vs_annual", "TCS", "revenue", 2027, None, "{}")})
    c = update.changes(before, after)
    assert c["New quarterly results"] == ["TCS Q3 FY2027"]
    assert c["New governance events"] == ["INFY 2026-12-09 auditor_resignation: Resignation"]
    assert c["New documents"] == ["data/pdfs/TCS/FY2027_Q3_concall_transcript.pdf"]
    assert c["Prices"] == ["daily prices now run to 2026-12-09 (were to 2026-12-08)"]
    assert len(c["New data-quality flags (please look)"]) == 1
    assert "New annual results" not in c and "New shareholding quarters" not in c
    assert update.changes(after, after) == {}


def test_long_lists_are_summarised_per_company():
    backfill = {("TCS", date(2016 + i // 4, 3 * (i % 4) + 1, 1)) for i in range(20)} | {("INFY", date(2026, 9, 30))}
    c = update.changes(_snap(), _snap(shareholding=backfill))
    assert c["New shareholding quarters"] == ["INFY 2026-09-30", "TCS: 20 (2016-01-01 to 2020-10-01)"]


def test_should_notify_does_not_nag_daily():
    now = datetime(2026, 12, 9, 21, 0)
    quiet = update.Report(started="x")
    assert not update.should_notify(quiet, None, "changes", now)
    assert update.should_notify(quiet, None, "always", now)
    news = update.Report(started="x", new={"Prices": ["..."]})
    assert update.should_notify(news, None, "changes", now) and not update.should_notify(news, None, "never", now)
    failed = update.Report(started="x", steps=[update.StepResult("results", False, 1.0, "exit code 1")])
    assert update.should_notify(failed, None, "changes", now)
    ask = update.Report(started="x", needs_you=["INFY Q3 FY2027 transcript: ..."])
    assert update.should_notify(ask, {"needs_you": []}, "changes", now)                     # new request
    recent = {"needs_you": ask.needs_you, "last_notified": "2026-12-05 21:00:00"}
    assert not update.should_notify(ask, recent, "changes", now)                            # same, told 4 days ago
    old = {"needs_you": ask.needs_you, "last_notified": "2026-12-01 21:00:00"}
    assert update.should_notify(ask, old, "changes", now)                                   # weekly reminder


def test_needs_you_text_says_where_to_save(tmp_path):
    o = d.Outcome("INFY", "concall_transcript", 2027, 3, "needs_you",
                  update.ROOT / "data" / "pdfs" / "INFY" / "FY2027_Q3_concall_transcript.pdf",
                  "no transcript was filed on NSE.", [NSE_PDF.format("x")])
    t = update.needs_you_text(o)
    assert "`data/pdfs/INFY/FY2027_Q3_concall_transcript.pdf`" in t and NSE_PDF.format("x") in t


def test_report_and_status(tmp_path, monkeypatch):
    monkeypatch.setattr(update, "LOG_DIR", tmp_path)
    monkeypatch.setattr(update, "STATUS_FILE", tmp_path / "status.json")
    r = update.Report(started="2026-12-09 21:00:00", new={"Prices": ["daily prices now run to 2026-12-09"]},
                      needs_you=["do this"], steps=[update.StepResult("prices", True, 3.0)])
    text = update.write_report(r, "stamp").read_text(encoding="utf-8")
    assert "## Needs you" in text and "## Prices" in text and "| prices | yes |" in text
    update.save_status(r, last_notified="2026-12-09 21:05:00")
    st = update.load_status()
    assert st["summary"] == "1 new, 1 need you" and st["ok"] is False and st["last_notified"]
    assert update.is_stale({"started": "2026-12-01 21:00:00"}) and not update.is_stale(
        {"started": datetime.now().isoformat(sep=" ")})


def test_snapshot_runs_on_the_schema(conn):
    s = update.snapshot(conn)
    assert set(s) == {"quarters", "years", "prices_to", "documents", "events", "shareholding", "flags_open"}
