"""Build site/data/disasters.json and site/data/ics/disaster-deadlines.ics for the
"Disaster help" page (site/disaster.html).

Federal disaster declarations for the site's state come from OpenFEMA's Disaster
Declarations Summaries (free, no key; one row per county or tribal area). A
declaration with Individual Assistance lets homeowners and renters in the
listed areas apply to FEMA for help with housing, repairs and lost property
until the date FEMA sets (lastIAFilingDate, usually 60 days after the
declaration, sometimes extended). FEMA's data has no Disaster Recovery
Centers or local help, so those are kept by hand in pipeline/disaster_help.yml.

Never fails the nightly run: if OpenFEMA is down, the last good list is kept,
minus anything whose deadline has passed.
"""
from __future__ import annotations

import json
import re
import sys
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import yaml

from state import STATE as SETTINGS, SITE_ROOT  # noqa: E402  (engine/civics/state.py)

ROOT = SITE_ROOT
OUT = ROOT / "site" / "data" / "disasters.json"
ICS = ROOT / "site" / "data" / "ics" / "disaster-deadlines.ics"
HELP = ROOT / "pipeline" / "disaster_help.yml"
SITE = SETTINGS["site"]
UA = f"{SITE}/0.1 (BarNone nonprofit civic calendar; contact via barnoneinc.org)"
TZ = ZoneInfo(SETTINGS["timezone"])

API = "https://www.fema.gov/api/open/v2/DisasterDeclarationsSummaries"
FEMA_PAGE = "https://www.fema.gov/disaster/{n}"
STATE = SETTINGS["abbr"]
# Declarations shown under "Recent declarations": the last year.
RECENT_DAYS = 365
# FEMA sometimes posts a declaration before the application deadline. Treat
# Individual Assistance as open for this long after the declaration until it does.
NO_DEADLINE_DAYS = 90
# DR is a major disaster, EM an emergency. FM (fire management grants) pays
# fire agencies only, so it is left out.
KINDS = {"DR": "Major disaster", "EM": "Emergency"}


def get(url, params=None):
    import requests
    resp = requests.get(url, params=params, headers={"User-Agent": UA}, timeout=60)
    resp.raise_for_status()
    return resp


def day(value) -> str:
    """'2026-12-01T00:00:00.000Z' -> '2026-12-01'; '' for empty."""
    return (value or "")[:10]


SMALL_WORDS = {"and", "or", "of", "the", "in", "on", "for", "to", "a", "an"}


def title_case(raw: str) -> str:
    """FEMA writes titles in capitals: 'SEVERE STORMS, FLOODING, AND LANDSLIDES'."""
    words = " ".join(raw.split()).title().split(" ")
    return " ".join(w.lower() if i and w.lower() in SMALL_WORDS else w for i, w in enumerate(words))


def area_name(raw: str) -> str:
    """OpenFEMA writes 'Spokane (County)'; the page says 'Spokane County'.
    Tribal areas ('Spokane Indian Reservation') stay as written."""
    raw = " ".join((raw or "").split())
    m = re.fullmatch(r"(.+?)\s*\(County\)", raw)
    return f"{m.group(1)} County" if m else raw


def group(rows: list[dict], today: date) -> list[dict]:
    """OpenFEMA rows (one per area) -> one entry per declaration, newest first."""
    by_num: dict[int, dict] = {}
    for r in rows:
        kind = r.get("declarationType", "")
        num = r.get("disasterNumber")
        if kind not in KINDS or not num:
            continue
        d = by_num.setdefault(num, {
            "number": num,
            "id": r.get("femaDeclarationString") or f"{kind}-{num}-{STATE}",
            "kind": kind,
            "title": title_case(r.get("declarationTitle") or ""),
            "incident_type": r.get("incidentType", ""),
            "declared": day(r.get("declarationDate")),
            "incident_begin": day(r.get("incidentBeginDate")),
            "incident_end": day(r.get("incidentEndDate")),
            "ia_deadline": "",
            "ia_areas": [], "pa_areas": [],
            "url": FEMA_PAGE.format(n=num),
        })
        name = area_name(r.get("designatedArea", ""))
        if name.lower() == "statewide":
            name = "Statewide"
        if r.get("ihProgramDeclared") or r.get("iaProgramDeclared"):
            if name and name not in d["ia_areas"]:
                d["ia_areas"].append(name)
            # The deadline is set per area; the latest one is the one to show.
            d["ia_deadline"] = max(d["ia_deadline"], day(r.get("lastIAFilingDate")))
        if r.get("paProgramDeclared") and name and name not in d["pa_areas"]:
            d["pa_areas"].append(name)
    out = []
    for d in by_num.values():
        d["ia_areas"].sort()
        d["pa_areas"].sort()
        d["ia_open"] = bool(d["ia_areas"]) and (
            d["ia_deadline"] >= today.isoformat() if d["ia_deadline"]
            else d["declared"] >= (today - timedelta(days=NO_DEADLINE_DAYS)).isoformat())
        out.append(d)
    out.sort(key=lambda d: (d["declared"], d["number"]), reverse=True)
    return out


def fetch(today: date) -> list[dict]:
    since = (today - timedelta(days=RECENT_DAYS)).isoformat()
    # Also ask for anything whose application window is still open, however
    # old the declaration (FEMA extends deadlines now and then).
    flt = (f"state eq '{STATE}' and (declarationDate ge '{since}T00:00:00.000Z'"
           f" or lastIAFilingDate ge '{today.isoformat()}T00:00:00.000Z')")
    rows, skip = [], 0
    while True:
        page = get(API, {"$filter": flt, "$top": "1000", "$skip": str(skip),
                         "$orderby": "declarationDate desc"}).json()
        batch = page.get("DisasterDeclarationsSummaries") or []
        rows += batch
        if len(batch) < 1000:
            return rows
        skip += 1000


def load_help() -> dict:
    if not HELP.exists():  # optional: a state with no hand-kept help yet
        return {}
    try:
        data = yaml.safe_load(HELP.read_text()) or {}
    except (OSError, yaml.YAMLError) as exc:
        print(f"[warn] {HELP.name}: {exc}", file=sys.stderr)
        return {}
    return data.get("disasters") or {}


def attach_help(decls: list[dict], helpers: dict, today: date):
    """Add hand-kept recovery centers and local links. A center with `until`
    drops off after that day, so the page never sends people to a closed one."""
    for d in decls:
        h = helpers.get(d["number"]) or helpers.get(str(d["number"])) or {}
        if h.get("name"):
            d["name"] = h["name"]
            d["name_es"] = h.get("name_es", "")
        d["centers"] = [c for c in h.get("centers") or []
                        if str(c.get("until") or "9999") >= today.isoformat()]
        for c in d["centers"]:
            c.pop("until", None)
        d["local"] = h.get("local") or []


def ics_escape(text: str) -> str:
    return (text or "").replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")


def write_ics(decls: list[dict], path: Path, stamp: datetime):
    """Each open application deadline as an all-day event on its last day."""
    utc = ZoneInfo("UTC")
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", f"PRODID:-//{SITE}//Disaster aid deadlines//EN",
             f"X-WR-CALNAME:{SITE} disaster aid deadlines"]
    for d in decls:
        if not (d["ia_open"] and d["ia_deadline"]):
            continue
        last = date.fromisoformat(d["ia_deadline"])
        name = d.get("name") or f"{d['title']} ({', '.join(d['ia_areas'])})"
        lines += ["BEGIN:VEVENT", f"UID:fema-{d['number']}-ia@{SITE.lower()}",
                  f"DTSTAMP:{stamp.astimezone(utc).strftime('%Y%m%dT%H%M%SZ')}",
                  f"DTSTART;VALUE=DATE:{last.strftime('%Y%m%d')}",
                  f"DTEND;VALUE=DATE:{(last + timedelta(days=1)).strftime('%Y%m%d')}",
                  f"SUMMARY:{ics_escape('Last day to apply for FEMA help: ' + name)}",
                  f"DESCRIPTION:{ics_escape(d['id'] + '. For ' + ', '.join(d['ia_areas']) + '. Apply at https://www.disasterassistance.gov or call 800-621-3362.')}",
                  "URL:https://www.disasterassistance.gov/", "TRANSP:TRANSPARENT", "END:VEVENT"]
    lines.append("END:VCALENDAR")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\r\n".join(lines) + "\r\n", encoding="utf-8")


def main() -> int:
    now = datetime.now(TZ)
    today = now.date()
    try:
        previous = json.loads(OUT.read_text())
    except Exception:
        previous = {}
    try:
        decls = group(fetch(today), today)
        print(f"disasters: {len(decls)} {SETTINGS['state']} declarations in the last year, "
              f"{sum(d['ia_open'] for d in decls)} taking applications")
    except Exception as exc:
        print(f"[warn] openfema: {type(exc).__name__}: {exc}"[:300], file=sys.stderr)
        decls = previous.get("declarations", [])
        for d in decls:  # keep the last list, but close what has passed
            if d.get("ia_deadline") and d["ia_deadline"] < today.isoformat():
                d["ia_open"] = False
        print(f"disasters: OpenFEMA unavailable, kept {len(decls)} from last time")
    attach_help(decls, load_help(), today)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps({"generated": now.isoformat(timespec="seconds"), "declarations": decls}, indent=1))
    write_ics(decls, ICS, now)
    return 0


if __name__ == "__main__":
    sys.exit(main())
