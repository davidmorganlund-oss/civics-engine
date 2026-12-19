"""Build site/data/federal.json and site/data/ics/federal-comments.ics for the
"Have your say in Congress and federal agencies" page (site/federal.html).

Two parts, both from free public sources that need no key:
  - The U.S. House floor schedule ("Bills This Week", docs.house.gov), which the
    Majority Leader's office publishes as XML for this week and, usually by
    Friday, for the next one.
  - Proposed federal rules open for public comment, from the Federal Register
    API (federalregister.gov), for the agencies listed in AGENCIES. Each one
    links to its comment page on Regulations.gov.

The page lists what is scheduled and links official text. It takes no side.

Never fails the nightly run: if a source is down, its last good list is kept.
"""
from __future__ import annotations

import json
import re
import sys
import xml.etree.ElementTree as ET
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from state import STATE as SETTINGS, SITE_ROOT  # noqa: E402  (engine/civics/state.py)

ROOT = SITE_ROOT
OUT = ROOT / "site" / "data" / "federal.json"
ICS = ROOT / "site" / "data" / "ics" / "federal-comments.ics"
SITE = SETTINGS["site"]
UA = f"{SITE}/0.1 (BarNone nonprofit civic calendar; contact via barnoneinc.org)"
TZ = ZoneInfo(SETTINGS["timezone"])
# state.yml federal: {ours: words that mark a rule as about this state, neighbors:
# states that share its rivers, salmon and forests}.
FEDERAL = SETTINGS.get("federal") or {}

HOUSE_XML = "https://docs.house.gov/billsthisweek/{d}/{d}.xml"
HOUSE_PAGE = "https://docs.house.gov/floor/Default.aspx?date={d}"
FR_API = "https://www.federalregister.gov/api/v1/documents.json"

# Topics on the page, in the order the chips show, and the Federal Register
# agency slugs behind each (https://www.federalregister.gov/api/v1/agencies).
# Each department is read once; a rule goes under the first topic that lists
# one of the agencies tagged on it, so the narrower agencies come first (SNAP
# is the Food and Nutrition Service, inside USDA, so it lands under food).
# Agencies are matched by slug or by name, as the API spells either.
AGENCIES = [
    # Renamed the Food and Nutrition Administration in 2026; both names appear.
    ("food", ["food-and-nutrition-service", "Food and Nutrition Service", "Food and Nutrition Administration"]),
    ("health", ["centers-for-medicare-medicaid-services", "health-and-human-services-department"]),
    ("education", ["education-department"]),
    ("housing", ["housing-and-urban-development-department"]),
    ("work", ["labor-department"]),
    ("retirement", ["social-security-administration"]),
    ("veterans", ["veterans-affairs-department"]),
    ("environment", ["environmental-protection-agency", "fish-and-wildlife-service",
                     "national-oceanic-and-atmospheric-administration"]),
    ("lands", ["interior-department", "forest-service"]),
    ("farms", ["agriculture-department"]),
    ("energy", ["energy-department"]),
    ("immigration", ["u-s-citizenship-and-immigration-services"]),
    ("consumers", ["consumer-financial-protection-bureau"]),
]
FR_FIELDS = ["document_number", "title", "abstract", "type", "agencies", "html_url",
             "comment_url", "comments_close_on", "publication_date", "significant", "docket_ids"]
# A comment period rarely runs past 120 days, so rules published longer ago
# than this have closed.
LOOKBACK_DAYS = 180

# Many proposed rules apply to one other state or region only: EPA approving
# Texas's air plan, a marketing order for Florida citrus, Atlantic fisheries.
# Leave those out unless the title also names this state or its region.
STATES = [s for s in ["Alabama", "Alaska", "Arizona", "Arkansas", "California", "Colorado", "Connecticut",
          "Delaware", "Florida", "Georgia", "Hawaii", "Idaho", "Illinois", "Indiana", "Iowa",
          "Kansas", "Kentucky", "Louisiana", "Maine", "Maryland", "Massachusetts", "Michigan",
          "Minnesota", "Mississippi", "Missouri", "Montana", "Nebraska", "Nevada", "New Hampshire",
          "New Jersey", "New Mexico", "New York", "North Carolina", "North Dakota", "Ohio",
          "Oklahoma", "Oregon", "Pennsylvania", "Rhode Island", "South Carolina", "South Dakota",
          "Tennessee", "Texas", "Utah", "Vermont", "Virginia", "Washington", "West Virginia", "Wisconsin",
          "Wyoming", "District of Columbia", "Puerto Rico", "Guam", "Virgin Islands",
          "American Samoa", "Northern Mariana"] if s != SETTINGS["state"]]
REGIONS = ["Atlantic", "Gulf of America", "Gulf of Mexico", "Caribbean", "New England",
           "Great Lakes", "Chesapeake", "Arctic", "Pacific Island", "Pacific Remote Islands"]
ELSEWHERE = re.compile(r"\b(" + "|".join(map(re.escape, STATES + REGIONS)) + r")\b")
OURS = re.compile(r"\b(" + "|".join(map(re.escape, FEDERAL.get("ours") or [SETTINGS["state"], "Pacific Northwest"])) + r")\b")
# EPA approvals of one state's air plan: "Air Plan Approval; AK; Fairbanks ...".
POSTAL = re.compile(r";\s*([A-Z]{2})\s*;")
# Regional dockets: EPA Region 10 and Fish and Wildlife Service Region 1 cover
# Washington, Oregon and Idaho. A docket from another region is about that region.
REGIONAL_DOCKET = re.compile(r"^(EPA-R(\d+)|FWS-R(\d+))-")
# Neighboring states that share rivers, salmon and forests with this one.
NEIGHBORS = re.compile(r"\b(" + "|".join(map(re.escape, FEDERAL.get("neighbors") or ["(?!)"])) + r")\b")

# docs.house.gov writes bill numbers as "H.R. 7396"; congress.gov uses these paths.
BILL_TYPES = {
    "H.R.": "house-bill", "H.RES.": "house-resolution", "H.J.RES.": "house-joint-resolution",
    "H.CON.RES.": "house-concurrent-resolution", "S.": "senate-bill", "S.RES.": "senate-resolution",
    "S.J.RES.": "senate-joint-resolution", "S.CON.RES.": "senate-concurrent-resolution",
}
BILL_RE = re.compile(r"^\s*((?:H|S)\.?\s?(?:R\.?|RES\.?|J\.?\s?RES\.?|CON\.?\s?RES\.?)?)\s*(\d+)\s*$", re.I)


def get(url, params=None):
    import requests
    resp = requests.get(url, params=params, headers={"User-Agent": UA}, timeout=45)
    resp.raise_for_status()
    return resp


# ---------- House floor ----------

def monday(day: date) -> date:
    return day - timedelta(days=day.weekday())


def bill_url(legis_num: str, congress: str) -> str:
    """congress.gov page for "H.R. 7396" etc., or "" for anything else
    (amendments, "Senate amendment to H.R. 1", conference reports)."""
    m = BILL_RE.match(legis_num or "")
    if not m or not congress:
        return ""
    kind = re.sub(r"\s+", "", m.group(1)).upper()
    if not kind.endswith("."):
        kind += "."
    kind = kind.replace("HR.", "H.R.").replace("HRES.", "H.RES.").replace("SRES.", "S.RES.")
    path = BILL_TYPES.get(kind)
    return f"https://www.congress.gov/bill/{congress}th-congress/{path}/{m.group(2)}" if path else ""


def clean(text: str) -> str:
    return " ".join((text or "").split())


def category_kind(category: str) -> str:
    """The House's own category names, boiled down to a short key the page explains."""
    c = category.lower()
    if "suspension" in c:
        return "suspension"
    if "rule" in c:
        return "rule"
    return "other"


def parse_floor(xml: bytes | str) -> dict:
    """One week of the House floor schedule: {week, congress, updated, items}.
    Pass the raw bytes, so the parser reads the file's own UTF-8 encoding
    (requests guesses Latin-1 for this server and garbles dashes and quotes)."""
    root = ET.fromstring(xml)
    congress = root.get("congress-num", "")
    items = []
    for cat in root.iter("category"):
        ctype = clean(cat.get("type", ""))
        for item in cat.iter("floor-item"):
            if item.get("remove-date"):
                continue  # taken off the schedule
            num = clean(item.findtext("legis-num"))
            title = clean(item.findtext("floor-text"))
            if not (num or title):
                continue
            text_url = ""
            for f in item.iter("file"):
                u = f.get("doc-url", "")
                if u.startswith(("http://", "https://")):
                    text_url = u.replace("http://", "https://", 1)
                    # The Clerk's list sometimes points at its internal host,
                    # which has no public DNS; the same files are on docs.house.gov.
                    text_url = text_url.replace("https://docsadmin-clerk.house.gov/", "https://docs.house.gov/", 1)
                    text_url = text_url.replace(" ", "%20")
                    break
            items.append({"bill": num, "title": title, "category": ctype, "kind": category_kind(ctype),
                          "url": bill_url(num, congress), "text_url": text_url})
    return {"week": root.get("week-date", "")[:10], "congress": congress,
            "updated": root.get("update-date", "")[:19], "items": items}


def house_weeks(today: date) -> list[dict]:
    """This week's and next week's House floor schedules, where published."""
    weeks = []
    for start in (monday(today), monday(today) + timedelta(days=7)):
        d = start.strftime("%Y%m%d")
        try:
            week = parse_floor(get(HOUSE_XML.format(d=d)).content)
        except Exception as exc:
            # 404 means no schedule for that week yet, or the House is out.
            print(f"house {start}: {type(exc).__name__}: {exc}"[:200], file=sys.stderr)
            continue
        week["week"] = week["week"] or start.isoformat()
        week["page"] = HOUSE_PAGE.format(d=d)
        weeks.append(week)
    return weeks


# ---------- Federal Register ----------

def elsewhere_only(title: str, docket: str = "") -> bool:
    """True when a rule is about somewhere other than this state: its docket is
    another EPA or Fish and Wildlife region's, or its title names only other places."""
    m = REGIONAL_DOCKET.match(docket or "")
    if m and (m.group(2) not in (None, "10") or m.group(3) not in (None, "1")):
        return True
    if OURS.search(title) or NEIGHBORS.search(title):
        return False
    postal = POSTAL.search(title)
    if postal and postal.group(1) != SETTINGS["abbr"]:
        return True
    return bool(ELSEWHERE.search(title))


def agency_names(doc: dict) -> list[str]:
    names = []
    for a in doc.get("agencies") or []:
        n = clean(a.get("name") or a.get("raw_name") or "")
        if n and n not in names:
            names.append(n)
    return names


DOCKET_ID = re.compile(r"\b[A-Z][A-Z0-9]+(?:[-_][A-Z0-9]+)+\b")


def docket_id(raw: str) -> str:
    """'Docket No. FWS-R2-ES-2026-1651' -> 'FWS-R2-ES-2026-1651'."""
    raw = clean(raw)
    m = DOCKET_ID.search(raw)
    return m.group(0) if m else re.sub(r"^(Docket|Doc\.)\s*(No\.?|ID:?|Number)?:?\s*", "", raw, flags=re.I)


def topic_for(doc: dict, fallback: str = "") -> str:
    tagged = set()
    for a in doc.get("agencies") or []:
        tagged.update(x for x in (a.get("slug"), clean(a.get("name")), clean(a.get("raw_name"))) if x)
    for topic, keys in AGENCIES:
        if tagged.intersection(keys):
            return topic
    return fallback


def comment_rows(docs_by_topic: list[tuple[str, list[dict]]], today: date) -> list[dict]:
    """Open comment periods, one row per document, soonest deadline first."""
    seen, rows = set(), []
    for fallback, docs in docs_by_topic:
        for doc in docs:
            num = doc.get("document_number")
            closes = doc.get("comments_close_on") or ""
            title = clean(doc.get("title"))
            if not num or num in seen or not closes or closes < today.isoformat() or not title:
                continue
            docket = docket_id((doc.get("docket_ids") or [""])[0] or "")
            if elsewhere_only(title, docket):
                continue
            topic = topic_for(doc, fallback)
            seen.add(num)
            url = doc.get("html_url") or ""
            rows.append({
                "id": num, "title": title, "topic": topic,
                "agencies": agency_names(doc),
                "abstract": clean(doc.get("abstract"))[:600],
                "closes": closes[:10], "published": (doc.get("publication_date") or "")[:10],
                "comment_url": doc.get("comment_url") or url, "url": url,
                "significant": bool(doc.get("significant")),
                "docket": docket,
            })
    rows.sort(key=lambda r: (r["closes"], r["title"]))
    return rows


def fetch_agency(slug: str, today: date) -> list[dict]:
    params = [("conditions[agencies][]", slug), ("conditions[type][]", "PRORULE"),
              ("conditions[publication_date][gte]", (today - timedelta(days=LOOKBACK_DAYS)).isoformat()),
              ("per_page", "1000"), ("order", "newest")] + [("fields[]", f) for f in FR_FIELDS]
    return get(FR_API, params).json().get("results") or []


def federal_register(today: date) -> tuple[list[dict], list[str]]:
    batches, failed, asked = [], [], set()
    for topic, keys in AGENCIES:
        docs = []
        for slug in keys:
            if " " in slug or slug in asked:
                continue  # a name, kept only for matching
            asked.add(slug)
            try:
                docs += fetch_agency(slug, today)
            except Exception as exc:
                failed.append(slug)
                print(f"[warn] federal register {slug}: {type(exc).__name__}: {exc}"[:300], file=sys.stderr)
        batches.append((topic, docs))
    return comment_rows(batches, today), failed


# ---------- outputs ----------

def ics_escape(text: str) -> str:
    return (text or "").replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")


def write_ics(rows: list[dict], path: Path, stamp: datetime):
    """Each comment deadline as an all-day event on its closing date."""
    utc = ZoneInfo("UTC")
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", f"PRODID:-//{SITE}//Federal comment deadlines//EN",
             f"X-WR-CALNAME:{SITE} federal comment deadlines"]
    for r in rows:
        day = date.fromisoformat(r["closes"])
        agency = r["agencies"][0] if r["agencies"] else "Federal agency"
        lines += ["BEGIN:VEVENT", f"UID:fr-{r['id']}@{SITE.lower()}",
                  f"DTSTAMP:{stamp.astimezone(utc).strftime('%Y%m%dT%H%M%SZ')}",
                  f"DTSTART;VALUE=DATE:{day.strftime('%Y%m%d')}",
                  f"DTEND;VALUE=DATE:{(day + timedelta(days=1)).strftime('%Y%m%d')}",
                  f"SUMMARY:{ics_escape('Comments close: ' + r['title'])}",
                  f"DESCRIPTION:{ics_escape(agency + '. Comment at ' + r['comment_url'])}",
                  f"URL:{r['comment_url']}", "TRANSP:TRANSPARENT", "END:VEVENT"]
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
    data = {"generated": now.isoformat(timespec="seconds"),
            "house": previous.get("house", []),
            "comments": previous.get("comments", []),
            "comments_partial": previous.get("comments_partial", [])}

    weeks = house_weeks(today)
    # An empty result can mean the House is out (no file published) or the site
    # is down; either way, drop last time's weeks once they are over.
    data["house"] = weeks or [w for w in data["house"] if w.get("week", "") >= monday(today).isoformat()]
    print(f"house: {sum(len(w['items']) for w in weeks)} floor items in {len(weeks)} week(s)")

    rows, failed = federal_register(today)
    if rows or not failed:
        data["comments"], data["comments_partial"] = rows, failed
    else:  # every agency failed: keep the last list, minus what has closed
        data["comments"] = [r for r in data["comments"] if r.get("closes", "") >= today.isoformat()]
    print(f"comment periods: {len(data['comments'])} open" + (f" ({len(failed)} agencies failed)" if failed else ""))

    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(data, indent=1))
    write_ics(data["comments"], ICS, now)
    return 0


if __name__ == "__main__":
    sys.exit(main())
