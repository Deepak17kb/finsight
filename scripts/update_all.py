"""Update all FinSight data in one go and say what changed and what needs a person (finsight/update.py).

Usage:
  .venv\\Scripts\\python.exe scripts\\update_all.py                     # run now, notify if anything is new or wrong
  .venv\\Scripts\\python.exe scripts\\update_all.py --skip governance   # steps: prices results governance documents checks
  .venv\\Scripts\\python.exe scripts\\update_all.py --test-notify       # only show a test notification
  .venv\\Scripts\\python.exe scripts\\update_all.py --install-schedule [--at 21:00]   # daily Windows task
  .venv\\Scripts\\python.exe scripts\\update_all.py --remove-schedule
The scheduled task runs this script with pythonw.exe (no window). Report: data/cache/logs/update_<stamp>.md;
the last run's summary is shown by scripts/check_setup.py. Exit code 1 if a step failed or something needs you.
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

from finsight.config import ROOT

TASK = "FinSight daily update"
STEPS = ["prices", "results", "governance", "documents", "checks"]


def _ps(command: str) -> subprocess.CompletedProcess:
    return subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", command],
                          capture_output=True, text=True, encoding="utf-8", errors="replace")


def install_schedule(at: str) -> int:
    pyw = ROOT / ".venv" / "Scripts" / "pythonw.exe"
    script = ROOT / "scripts" / "update_all.py"
    q = lambda s: str(s).replace("'", "''")  # noqa: E731
    cmd = (
        f"$a = New-ScheduledTaskAction -Execute '{q(pyw)}' -Argument '\"{q(script)}\"' -WorkingDirectory '{q(ROOT)}'; "
        f"$t = New-ScheduledTaskTrigger -Daily -At '{at}'; "
        "$s = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries "
        "-ExecutionTimeLimit (New-TimeSpan -Hours 3) -MultipleInstances IgnoreNew; "
        f"Register-ScheduledTask -TaskName '{TASK}' -Action $a -Trigger $t -Settings $s "
        "-Description 'FinSight: prices, results, governance, new documents; notifies what changed or needs you' "
        "-Force | Out-Null; "
        f"(Get-ScheduledTask -TaskName '{TASK}').State")
    p = _ps(cmd)
    if p.returncode != 0:
        print("Could not create the scheduled task:\n" + p.stderr.strip())
        return 1
    print(f"Scheduled task '{TASK}' created: every day at {at} (or at the next start if the laptop was off). "
          f"State: {p.stdout.strip()}.\nRemove it with: .venv\\Scripts\\python.exe scripts\\update_all.py "
          "--remove-schedule")
    return 0


def remove_schedule() -> int:
    p = _ps(f"Unregister-ScheduledTask -TaskName '{TASK}' -Confirm:$false")
    print(f"Scheduled task '{TASK}' removed." if p.returncode == 0 else f"Not removed: {p.stderr.strip()}")
    return p.returncode


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--skip", nargs="*", default=[], choices=STEPS)
    ap.add_argument("--no-notify", action="store_true", help="never show a Windows notification")
    ap.add_argument("--test-notify", action="store_true", help="show a test notification and stop")
    ap.add_argument("--install-schedule", action="store_true")
    ap.add_argument("--at", default="21:00", help="time of day for --install-schedule (HH:MM)")
    ap.add_argument("--remove-schedule", action="store_true")
    args = ap.parse_args()

    from finsight import update

    if args.test_notify:
        ok = update.notify("FinSight", "Test notification: the daily update can reach you.")
        print("notification shown" if ok else "could not show a notification")
        return 0 if ok else 1
    if args.install_schedule:
        return install_schedule(args.at)
    if args.remove_schedule:
        return remove_schedule()

    r = update.run(skip=set(args.skip), notify_when="never" if args.no_notify else "changes")
    print(f"{r.summary()}\nReport: {r.report_file}")
    for x in r.needs_you:
        print(f"  NEEDS YOU: {x}")
    return 0 if r.ok else 1


if __name__ == "__main__":
    if sys.stdout is None:          # pythonw.exe (scheduled task): no console, so keep the output in a log
        log = Path(ROOT / "data" / "cache" / "logs" / "update_all_last_run.log")
        log.parent.mkdir(parents=True, exist_ok=True)
        sys.stdout = sys.stderr = open(log, "w", encoding="utf-8")  # noqa: SIM115
    sys.exit(main())
