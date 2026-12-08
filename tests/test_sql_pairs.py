"""Rule 5 for the text-to-SQL pairs: no overlap with the eval set; train and dev disjoint; every SQL is safe."""

from __future__ import annotations

import json
import re
import sys
from datetime import date
from pathlib import Path

import pytest
import yaml

from finsight.quant.sql import check_sql

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import make_sql_pairs as M  # noqa: E402

TRAIN, DEV = M.OUT_TRAIN, M.OUT_DEV
pytestmark = pytest.mark.skipif(not TRAIN.exists(), reason="pairs not generated yet")


def load(p: Path) -> list[dict]:
    return [json.loads(line) for line in p.read_text(encoding="utf-8").splitlines() if line.strip()]


def company_years(sql: str, segments: dict[str, str]) -> set[tuple[str, int]]:
    """Every (company, fiscal year) a pair's SQL can touch."""
    syms = re.findall(r"symbol (?:=|IN \([^)]*?)\s*'([A-Z_]+)'", sql) + re.findall(r"'([A-Z_]{2,})'", sql)
    syms = {s for s in syms if s in segments}
    seg = re.search(r"segment = '([^']+)'", sql)
    if not syms:
        syms = {s for s, g in segments.items() if not seg or g == seg.group(1)}
    years = {int(y) for y in re.findall(r"fiscal_year = (\d{4})", sql)}
    if m := re.search(r"fiscal_year BETWEEN (\d{4}) AND (\d{4})", sql):
        years |= set(range(int(m.group(1)), int(m.group(2)) + 1))
    if re.search(r"fiscal_year - 1 AND|fiscal_quarter - 1", sql):         # growth joins read the prior period
        years |= {y - 1 for y in years}
    for d in re.findall(r"'(\d{4}-\d{2}-\d{2})'", sql):
        years.add(M.fy_of(date.fromisoformat(d)))
    if "BETWEEN '" in sql and (m := re.search(r"BETWEEN '(\d{4})-01-01' AND '(\d{4})-12-31'", sql)):
        years |= {int(m.group(1)), int(m.group(1)) + 1}
    return {(s, y) for s in syms for y in years}


def test_pairs_never_touch_an_eval_company_year_or_copy_an_eval_question():
    segments = {c["symbol"]: c["segment"] for c in yaml.safe_load((ROOT / "config" / "companies.yaml").read_text())["companies"]}
    banned = M.banned_company_years()
    evalq = M.eval_questions()
    assert banned and evalq
    for r in load(TRAIN) + load(DEV):
        hit = company_years(r["sql"], segments) & banned
        assert not hit, (r["id"], r["question"], hit)
        assert not M.near_duplicate(r["question"], evalq), r["question"]


def test_train_and_dev_are_disjoint_and_every_sql_is_safe():
    train, dev = load(TRAIN), load(DEV)
    assert len(train) >= 300 and len(dev) >= 100
    assert not {r["sql"] for r in train} & {r["sql"] for r in dev}
    assert not {r["question"] for r in train} & {r["question"] for r in dev}
    for r in train + dev:
        check_sql(r["sql"])


def test_dev_uses_phrasings_never_seen_in_training():
    fam = {f.name: f for f in M.FAMILIES}
    for r in load(DEV):
        heldout = fam[r["family"]].phrasings[-1]
        pattern = re.escape(heldout[0].upper() + heldout[1:])
        pattern = re.sub(r"\\{[a-z0-9]+\\}", ".+", pattern).replace("'s", "'s?")
        assert re.fullmatch(pattern, r["question"]), (r["question"], heldout)
