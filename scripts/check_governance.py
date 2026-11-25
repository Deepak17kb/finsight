"""Governance summary per company + source-conflict flags.

Writes data_quality_flags (flag_type='pledge_sources_disagree') where, for the same
quarter, the company's shareholding-pattern XBRL declares no promoter pledge but
NSE's pledge database (SAST) reports pledged shares. Both values are kept; the
disagreement is surfaced, not resolved.

Usage:  .venv\\Scripts\\python.exe scripts\\check_governance.py
"""

from __future__ import annotations

import json

from sqlalchemy import text

from finsight.db import get_engine

FLAG = "pledge_sources_disagree"

SUMMARY = text("""
WITH sh AS (
    SELECT DISTINCT ON (symbol) symbol, period_end, promoter_pct, promoter_pledged
    FROM shareholding ORDER BY symbol, period_end DESC, known_at DESC),
pl AS (
    SELECT DISTINCT ON (symbol) symbol, as_of, promoter_encumbered_shares, promoter_encumbered_pct_of_promoter
    FROM pledge_snapshots ORDER BY symbol, known_at DESC),
bd AS (
    SELECT DISTINCT ON (symbol) symbol, quarter_end, n_directors, n_independent, board_composition_compliant
    FROM board_snapshots ORDER BY symbol, quarter_end DESC, known_at DESC),
au AS (
    SELECT DISTINCT ON (symbol) symbol, auditor_firm FROM audit_reports
    WHERE consolidated AND auditor_firm IS NOT NULL ORDER BY symbol, period_end DESC, known_at DESC),
ev AS (
    SELECT symbol,
           count(*) FILTER (WHERE event_type = 'auditor_resignation' AND scope = 'company') AS resign_co,
           count(*) FILTER (WHERE event_type = 'auditor_resignation' AND scope = 'subsidiary') AS resign_sub,
           count(*) FILTER (WHERE event_type = 'auditor_firm_changed') AS firm_changes,
           count(*) FILTER (WHERE event_type = 'modified_audit_opinion') AS modified_opinions,
           count(*) FILTER (WHERE event_type = 'exchange_clarification') AS clarifications
    FROM governance_events GROUP BY symbol)
SELECT c.symbol, sh.period_end, sh.promoter_pct, sh.promoter_pledged, pl.promoter_encumbered_shares,
       pl.promoter_encumbered_pct_of_promoter,
       bd.n_directors, bd.n_independent, bd.board_composition_compliant, au.auditor_firm,
       COALESCE(ev.resign_co, 0), COALESCE(ev.resign_sub, 0), COALESCE(ev.firm_changes, 0),
       COALESCE(ev.modified_opinions, 0), COALESCE(ev.clarifications, 0)
FROM companies c
LEFT JOIN sh USING (symbol) LEFT JOIN pl USING (symbol) LEFT JOIN bd USING (symbol)
LEFT JOIN au USING (symbol) LEFT JOIN ev USING (symbol)
ORDER BY c.symbol
""")

# Promoter encumbrance per NSE's pledge database vs the company's own SHP declaration, same quarter.
# (Depository-wide pledges by any holder are NOT compared: they are mostly investors' margin pledges.)
CONFLICTS = text("""
SELECT p.symbol, p.as_of, p.promoter_encumbered_shares, p.promoter_encumbered_pct_of_promoter,
       s.promoter_pledged, s.xbrl_url, p.known_at
FROM pledge_snapshots p
JOIN LATERAL (
    SELECT promoter_pledged, xbrl_url FROM shareholding s
    WHERE s.symbol = p.symbol AND s.period_end = p.as_of ORDER BY known_at DESC LIMIT 1) s ON TRUE
WHERE (p.promoter_encumbered_shares > 0) IS DISTINCT FROM s.promoter_pledged
  AND s.promoter_pledged IS NOT NULL AND p.promoter_encumbered_shares IS NOT NULL
""")


def main() -> None:
    engine = get_engine()
    with engine.begin() as c:
        rows = c.execute(SUMMARY).all()
        conflicts = c.execute(CONFLICTS).mappings().all()
        c.execute(text("DELETE FROM data_quality_flags WHERE flag_type = :t"), {"t": FLAG})
        for r in conflicts:
            c.execute(text("INSERT INTO data_quality_flags (symbol, flag_type, value_a, source_a, ref_a, source_b,"
                           " details, resolved) VALUES (:s, :t, :a, 'nse_pledge_db', 'api/corporate-pledgedata',"
                           " 'shareholding_xbrl', CAST(:d AS jsonb), false)"),
                      {"s": r["symbol"], "t": FLAG, "a": r["promoter_encumbered_shares"], "d": json.dumps({
                          "as_of": str(r["as_of"]), "pledge_db_pct_of_promoter": str(r["promoter_encumbered_pct_of_promoter"]),
                          "shp_declares_promoter_pledge": r["promoter_pledged"], "shp_xbrl": r["xbrl_url"],
                          "note": "Promoter encumbrance per NSE's pledge database disagrees with the company's own "
                                  "shareholding-pattern declaration for the same quarter. Both kept; needs review."})})
    hdr = (f"{'symbol':<11}{'SHP qtr':<11}{'prom%':>6} {'SHP pledge':<11}{'prom. encumb.':>14}{'% of prom':>10}"
           f"{'dirs':>5}{'ind':>4} {'board ok':<9}{'auditor':<34}{'resign':>7}{'sub':>4}{'chg':>4}{'mod':>4}{'clar':>5}")
    print(hdr)
    for r in rows:
        print(f"{r[0]:<11}{str(r[1] or '-'):<11}{str(r[2] if r[2] is not None else '-'):>6} {str(r[3]):<11}"
              f"{str(r[4] if r[4] is not None else '-'):>14}"
              f"{str(r[5] if r[5] is not None else '-'):>10}{str(r[6] or '-'):>5}{str(r[7] or '-'):>4} {str(r[8]):<9}"
              f"{(r[9] or '-')[:33]:<34}{r[10]:>7}{r[11]:>4}{r[12]:>4}{r[13]:>4}{r[14]:>5}")
    print(f"\npledge source conflicts flagged: {len(conflicts)}")
    for r in conflicts:
        print(f"   {r['symbol']:<11} {r['as_of']}: pledge DB promoter encumbered {r['promoter_encumbered_shares']:,} shares"
              f" vs shareholding XBRL promoter_pledged={r['promoter_pledged']}")


if __name__ == "__main__":
    main()
