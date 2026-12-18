"""The one state this run is for, read from state.yml in the site repository.

The site repository is the folder in CIVICS_SITE, or else the current folder.
Everything that differs between CivicsWA, CivicsID and CivicsOR in the
pipeline lives in that file: the site's name and address, the state's name,
its time zones, and the holidays that move a regular meeting.
"""
from __future__ import annotations

import os
from datetime import date, timedelta
from pathlib import Path

import yaml

SITE_ROOT = Path(os.environ.get("CIVICS_SITE") or Path.cwd()).resolve()
_FILE = SITE_ROOT / "state.yml"
if not _FILE.exists():
    raise SystemExit(f"No state.yml in {SITE_ROOT}. Run from a Civics site repository, or set CIVICS_SITE.")
STATE = yaml.safe_load(_FILE.read_text())


def _nth_weekday(year, month, weekday, n):
    d = date(year, month, 1)
    d += timedelta(days=(weekday - d.weekday()) % 7)
    return d + timedelta(weeks=n - 1)


def _last_weekday(year, month, weekday):
    nxt = date(year + (month == 12), month % 12 + 1, 1)
    d = nxt - timedelta(days=1)
    return d - timedelta(days=(d.weekday() - weekday) % 7)


DAYS = {"mon": 0, "tue": 1, "wed": 2, "thu": 3, "fri": 4, "sat": 5, "sun": 6}


def holiday(rule: str, year: int) -> date:
    """One holiday rule from state.yml:
      "12-25"          a fixed date (month-day)
      "mon 1 3"        the third Monday of January
      "last mon 5"     the last Monday of May
      "thu 11 4"       the fourth Thursday of November
      "thu 11 4 +1"    the day after it
    """
    parts = rule.split()
    shift = 0
    if parts[-1][0] in "+-" and len(parts) > 1:
        shift = int(parts.pop())
    if len(parts) == 1:
        m, d = parts[0].split("-")
        day = date(year, int(m), int(d))
    elif parts[0] == "last":
        day = _last_weekday(year, int(parts[2]), DAYS[parts[1]])
    else:
        day = _nth_weekday(year, int(parts[1]), DAYS[parts[0]], int(parts[2]))
    return day + timedelta(days=shift)


def state_holidays(year: int) -> set:
    """The state's legal holidays that can move or cancel a regular meeting.
    With observe_weekend (Washington, RCW 1.16.050), a fixed-date holiday on
    a Saturday is observed the Friday before, and on a Sunday the Monday after."""
    days = set()
    for r in STATE.get("holidays", []):
        d = holiday(r, year)
        if STATE.get("observe_weekend") and "-" in r.split()[0]:
            d += timedelta(days=-1 if d.weekday() == 5 else 1 if d.weekday() == 6 else 0)
        days.add(d)
    return days
