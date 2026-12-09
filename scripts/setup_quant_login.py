"""Give the Quant Agent's login role (migration 012) a password, kept only in .env.

If .env has no QUANT_DB_PASSWORD, a random one is generated and appended to .env. The password is never printed.
Re-running sets the same password again (idempotent).

Usage:  .venv\Scripts\python.exe scripts\setup_quant_login.py
"""

from __future__ import annotations

import os
import secrets
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from sqlalchemy import text  # noqa: E402

from finsight.config import get_settings  # noqa: E402
from finsight.db import QUANT_LOGIN, get_engine, get_quant_engine  # noqa: E402


def main() -> None:
    get_settings()                                     # loads .env
    pw = os.getenv("QUANT_DB_PASSWORD")
    if not pw:
        pw = secrets.token_urlsafe(24)
        env = ROOT / ".env"
        body = env.read_text(encoding="utf-8")
        sep = "" if body.endswith("\n") else "\n"
        env.write_text(body + f"{sep}\n# Quant Agent's read-only DB login (scripts/setup_quant_login.py)\nQUANT_DB_PASSWORD={pw}\n",
                       encoding="utf-8")
        os.environ["QUANT_DB_PASSWORD"] = pw
        print("generated QUANT_DB_PASSWORD and added it to .env")
    with get_engine().begin() as c:
        # a bound parameter cannot be used in ALTER ROLE; the password is URL-safe base64 or the user's own
        if "'" in pw:
            raise SystemExit("QUANT_DB_PASSWORD must not contain a quote")
        c.execute(text(f"ALTER ROLE {QUANT_LOGIN} PASSWORD '{pw}'"))
    with get_quant_engine().connect() as c:
        who = c.execute(text("SELECT current_user, current_setting('default_transaction_read_only')")).one()
        n = c.execute(text("SELECT count(*) FROM quant.companies")).scalar()
        try:
            c.execute(text("SELECT 1 FROM public.financial_facts LIMIT 1"))
            raise SystemExit("ERROR: the quant login can read public.financial_facts")
        except Exception as e:                         # expected: permission denied
            if "permission denied" not in str(e):
                raise
    print(f"ok: connected as {who[0]} (read only: {who[1]}); quant.companies has {n} rows; public tables denied")


if __name__ == "__main__":
    main()
