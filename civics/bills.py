"""Bills we're following: a short watchlist of state bills, checked every night.

The site's pipeline/bills.yml lists the bills (and, for bills that don't have
a number yet, what to watch for). Each night this script:

  - reads each bill's latest action, sponsor and description from the
    Legislature (Washington's web services; Oregon's OLIS),
  - finds its upcoming committee meetings in tonight's events.json, which
    build.py has just written,
  - writes site/data/bills.json for the "Bills we're following" section of the
    Legislature page, with tonight's changes, and
  - looks through newly filed bills for any that match a watch_for entry.

`python bills.py alert` then posts those changes to GitHub, the same way
alerts.py reports broken calendars: one issue a week, opened on Monday with
the whole list (the weekly digest), and a comment on it each night something
changes. GitHub emails the repository owner for both.

Following a bill takes no side on it: the page shows the Legislature's own
description and actions, nothing of ours.

Never fails the nightly run: if the Legislature doesn't answer, the bill keeps
last night's details and the run says so.
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import yaml

from state import STATE, SITE_ROOT  # noqa: E402  (engine/civics/state.py)

ROOT = SITE_ROOT
WATCHLIST = ROOT / "pipeline" / "bills.yml"
OUT = ROOT / "site" / "data" / "bills.json"
EVENTS = ROOT / "site" / "data" / "events.json"
TZ = ZoneInfo(STATE["timezone"])
LEG = (STATE.get("pages") or {}).get("legislature") or {}
WSL_LEGISLATION = "https://wslwebservices.leg.wa.gov/LegislationService.asmx"
# Newly filed bills read per night for watch_for. The first night of a session
# can bring a few hundred; the rest wait for the next night.
CHECK_PER_NIGHT = 150
ISSUE_PREFIX = "Bills we're following: week of "

# "2SHB 1117", "ESSB 5001", "SHB 1117" and "HB 1117" are one bill: substitutes
# and engrossed versions keep the number. Oregon writes "HB 2001" too.
BILL = re.compile(r"^(?:\d?E?S*)?((?:HB|SB|HJR|SJR|HJM|SJM|HCR|SCR|HR|SR|HM|SM|HJ|SJ|HC|SC)\s*\d+)$")


def bill_key(bill_id: str) -> str:
    """'2SHB 1117' -> 'HB 1117'. Anything else comes back tidied but whole."""
    text = " ".join((bill_id or "").upper().split())
    m = BILL.match(text)
    if not m:
        return text
    return re.sub(r"^([A-Z]+)\s*(\d+)$", r"\1 \2", m.group(1))


def bill_url(bill_id: str, session) -> str:
    """The bill's page, from state.yml pages.legislature.bill_url (the same
    pattern the Legislature page uses: {num}, {year}, {id}, {idns}, {prefix},
    {session})."""
    pattern = LEG.get("bill_url") or ""
    m = re.match(r"^([A-Z]+) (\d+)$", bill_key(bill_id))
    if not pattern or not m:
        return ""
    year = re.match(r"\d{4}", str(session or ""))
    return (pattern.replace("{num}", m.group(2)).replace("{prefix}", m.group(1))
            .replace("{idns}", m.group(1) + m.group(2)).replace("{id}", f"{m.group(1)} {m.group(2)}")
            .replace("{year}", year.group(0) if year else "").replace("{session}", str(session or "")))


def load_watchlist(path=WATCHLIST):
    if not path.exists():
        return None
    cfg = yaml.safe_load(path.read_text()) or {}
    cfg.setdefault("bills", [])
    cfg.setdefault("watch_for", [])
    for b in cfg["bills"]:
        b["id"] = bill_key(str(b["id"]))
    return cfg


# ---------- Washington: the Legislature's web services ----------

def biennium(session) -> str:
    """Washington numbers bills by two-year biennium: 2027 -> '2027-28'."""
    y = int(str(session)[:4])
    start = y if y % 2 else y - 1
    return f"{start}-{(start + 1) % 100:02d}"


def _text(node, name):
    from build import local
    for child in node.iter():
        if local(child.tag) == name:
            return (child.text or "").strip()
    return ""


def parse_wsl_legislation(xml_text: str) -> dict | None:
    """One bill from GetLegislation. The answer lists every version (HB 1117,
    SHB 1117, 2SHB 1117); the one with the latest action is the live one."""
    import xml.etree.ElementTree as ET
    from build import local
    versions = [n for n in ET.fromstring(xml_text).iter() if local(n.tag) == "Legislation"]
    if not versions:
        return None

    def latest(n):
        status = next((c for c in n if local(c.tag) == "CurrentStatus"), None)
        return (_text(status, "ActionDate") if status is not None else "", _text(n, "BillId"))
    live = max(versions, key=latest)
    status = next((c for c in live if local(c.tag) == "CurrentStatus"), None)
    companions = sorted({bill_key(_text(c, "BillId")) for v in versions for c in v.iter()
                         if local(c.tag) == "Companion" and _text(c, "BillId")})
    return {
        "version": _text(live, "BillId"),
        "title": _text(live, "ShortDescription"),
        "long": _text(live, "LongDescription"),
        "sponsor": _text(live, "Sponsor").strip("()"),
        "introduced": _text(live, "IntroducedDate")[:10],
        "action": _text(status, "HistoryLine") if status is not None else "",
        "action_date": (_text(status, "ActionDate") if status is not None else "")[:10],
        "status": _text(status, "Status") if status is not None else "",
        "companions": companions,
        "requested_by": next((w for w in ("Governor", "BudgetCommittee", "Department", "Other")
                              if _text(live, f"RequestedBy{w}").lower() == "true"), ""),
    }


def fetch_wa_bill(bill_id, session):
    from build import get
    num = bill_key(bill_id).split()[-1]
    xml_text = get(f"{WSL_LEGISLATION}/GetLegislation",
                   {"biennium": biennium(session), "billNumber": num}).text
    return parse_wsl_legislation(xml_text)


def parse_wsl_list(xml_text: str) -> list[str]:
    """Bill IDs from GetPreFiledLegislationInfo or GetLegislationIntroducedSince."""
    import xml.etree.ElementTree as ET
    from build import local
    ids = []
    for n in ET.fromstring(xml_text).iter():
        if local(n.tag) == "LegislationInfo":
            bid = _text(n, "BillId")
            if bid and bill_key(bid) not in ids:
                ids.append(bill_key(bid))
    return ids


def wa_new_bills(session):
    """Every bill filed so far for this session: prefiled ones, then those
    introduced since prefiling opened (the first Monday of December)."""
    from build import get
    ids = []
    try:
        ids += parse_wsl_list(get(f"{WSL_LEGISLATION}/GetPreFiledLegislationInfo").text)
    except Exception as exc:
        print(f"[info] bills: prefiled list not read: {exc}", file=sys.stderr)
    year = int(str(session)[:4])
    since = date(year - 1, 12, 1).isoformat() if year % 2 else date(year, 1, 1).isoformat()
    ids += parse_wsl_list(get(f"{WSL_LEGISLATION}/GetLegislationIntroducedSince", {"sinceDate": since}).text)
    return list(dict.fromkeys(ids))


# ---------- Oregon: OLIS ----------

def fetch_or_bill(bill_id, session):
    from build import olis_rows
    prefix, num = bill_key(bill_id).split()
    which = f"SessionKey eq '{session}' and MeasurePrefix eq '{prefix}' and MeasureNumber eq {int(num)}"
    rows = olis_rows("Measures", which)
    if not rows:
        return None
    m = rows[0]
    actions = sorted(olis_rows("MeasureHistoryActions", which), key=lambda a: a.get("ActionDate") or "")
    last = actions[-1] if actions else {}
    return {
        "version": bill_key(bill_id),
        "title": " ".join((m.get("CatchLine") or "").split()),
        "long": " ".join((m.get("MeasureSummary") or "").split())[:600],
        "sponsor": "",
        "introduced": (actions[0].get("ActionDate") or "")[:10] if actions else "",
        "action": " ".join((last.get("ActionText") or "").split()),
        "action_date": (last.get("ActionDate") or "")[:10],
        "status": " ".join((m.get("CurrentLocation") or "").split()),
        "companions": [],
        "requested_by": "",
    }


READERS = {"WA": fetch_wa_bill, "OR": fetch_or_bill}
NEW_BILLS = {"WA": wa_new_bills}


# ---------- upcoming meetings and changes ----------

def upcoming_meetings(events, today):
    """{bill key: [meeting, ...]} from tonight's Legislature events."""
    out = {}
    for e in events:
        if e.get("category") != "legislature" or e.get("cancelled") or e["start"][:10] < today.isoformat():
            continue
        for b in e.get("bills", []):
            out.setdefault(bill_key(b.get("id", "")), []).append({
                "start": e["start"], "committee": e["title"], "kind": b.get("kind", ""),
                "url": e.get("url", ""), "location": e.get("location", ""),
            })
    for rows in out.values():
        rows.sort(key=lambda r: r["start"])
    return out


def meeting_words(m):
    """'Public hearing, Wed., Jan. 14 at 8 AM, House Community Safety'."""
    start = datetime.fromisoformat(m["start"][:19])
    clock = start.strftime("%-I:%M %p").replace(":00", "")
    kind = m["kind"] or "On the agenda"
    return f"{kind}, {start.strftime('%a., %b.')} {start.day} at {clock}, {m['committee']}"


def changes_for(old: dict | None, new: dict) -> list[str]:
    """What moved since last night, in words, for the alert."""
    if not old:
        return []
    out = []
    if new.get("action") and (new.get("action"), new.get("action_date")) != (old.get("action"), old.get("action_date")):
        out.append(f"{new['action']} ({new.get('action_date')})")
    if new.get("version") and old.get("version") and new["version"] != old["version"]:
        out.append(f"Now {new['version']}")
    before = {(m["start"], m["committee"]) for m in old.get("next", [])}
    for m in new.get("next", []):
        if (m["start"], m["committee"]) not in before:
            out.append(f"Scheduled: {meeting_words(m)}")
    return out


def matches(watch: dict, bill: dict) -> bool:
    """A newly filed bill fits a watch_for entry when its prime sponsor is the
    one named (if any), its description has one of the words (if any), and,
    when the entry has "also", one of those words too."""
    sponsor = (watch.get("sponsor") or "").lower()
    if sponsor and sponsor not in (bill.get("sponsor") or "").lower():
        return False
    text = " ".join([bill.get("title") or "", bill.get("long") or ""]).lower()
    for key in ("words", "also"):
        words = [w.lower() for w in watch.get(key) or []]
        if words and not any(w in text for w in words):
            return False
    return True


def build(cfg, previous, events, today, read=None, new_bills=None):
    """bills.json from the watchlist, last night's file and tonight's events.
    read(bill_id, session) and new_bills(session) are the state's readers;
    passed in by the tests."""
    abbr = STATE["abbr"]
    read = read or READERS.get(abbr)
    new_bills = new_bills if new_bills is not None else NEW_BILLS.get(abbr)
    session = cfg.get("session") or LEG.get("session_start", "")[:4]
    before = {b["id"]: b for b in (previous or {}).get("bills", [])}
    meetings = upcoming_meetings(events, today)
    bills, changes, problems = [], [], []
    for item in cfg["bills"]:
        bid = item["id"]
        old = before.get(bid)
        rec = {"id": bid, "url": bill_url(bid, session)}
        try:
            got = read(bid, session) if read else None
            if got is None:
                raise LookupError("the Legislature has no bill by that number yet")
            rec.update(got)
            rec["checked"] = today.isoformat()
        except Exception as exc:
            problems.append(f"{bid}: {exc}")
            if old:  # keep last night's details
                rec.update({k: v for k, v in old.items() if k not in ("next", "changed", "new")})
        rec["next"] = meetings.get(bid, [])[:4]
        moved = changes_for(old, rec)
        rec["changed"] = today.isoformat() if moved else (old or {}).get("changed", "")
        if moved:
            changes.append({"id": bid, "title": rec.get("title", ""), "url": rec["url"], "what": moved})
        bills.append(rec)

    # watch_for: newly filed bills that may be one we're waiting on. Bill
    # numbers already read are kept so each is read once.
    watch = (previous or {}).get("watch", {"read": [], "found": []})
    if cfg["watch_for"] and new_bills and read:
        following = {b["id"] for b in bills}
        try:
            todo = [b for b in new_bills(session) if b not in watch["read"] and b not in following]
        except Exception as exc:
            problems.append(f"newly filed bills: {exc}")
            todo = []
        for bid in todo[:CHECK_PER_NIGHT]:
            try:
                got = read(bid, session)
            except Exception as exc:
                print(f"[info] bills: {bid} not read: {exc}", file=sys.stderr)
                continue
            watch["read"].append(bid)
            for w in cfg["watch_for"]:
                if got and matches(w, got) and bid not in watch["found"]:
                    watch["found"].append(bid)
                    changes.append({"id": bid, "title": got.get("title", ""), "url": bill_url(bid, session),
                                    "what": [f"Newly filed by {got.get('sponsor') or 'unknown'}. It may be the bill "
                                             f"on the watch list as \"{w.get('label', 'watch_for')}\". "
                                             "If it is, add its number to pipeline/bills.yml."]})
    return {
        "generated": datetime.now(TZ).isoformat(timespec="seconds"),
        "date": today.isoformat(),
        "session": str(session),
        "bills": bills,
        "changes": changes,
        "problems": problems,
        "watch": watch,
    }


def main():
    cfg = load_watchlist()
    if cfg is None:
        print("No pipeline/bills.yml: no bills to follow.")
        return 0
    if STATE["abbr"] not in READERS:
        print(f"[warn] bills: no bill reader for {STATE['abbr']} yet", file=sys.stderr)
        return 0
    previous = json.loads(OUT.read_text()) if OUT.exists() else None
    events = json.loads(EVENTS.read_text()).get("events", []) if EVENTS.exists() else []
    data = build(cfg, previous, events, datetime.now(TZ).date())
    OUT.write_text(json.dumps(data, indent=1, ensure_ascii=False) + "\n")
    for b in data["bills"]:
        print(f"{b['id']:9} {b.get('action_date', ''):10} {b.get('action', '')[:70]}")
    for c in data["changes"]:
        print(f"changed: {c['id']}: {'; '.join(c['what'])}")
    for p in data["problems"]:
        print(f"[warn] bills: {p}", file=sys.stderr)
    return 0


# ---------- alerts: one GitHub issue a week ----------

def quiet(text):
    """Text from the Legislature; keep a stray '@name' from pinging anyone."""
    return re.sub(r"@(?=[A-Za-z0-9])", "@\u2060", text or "")


def week_of(day: date) -> date:
    return day - timedelta(days=day.weekday())


def digest(data) -> str:
    lines = [f"Every bill on `pipeline/bills.yml`, as the Legislature had it on {data['date']}. "
             "A comment is added here each night one of them moves. A new issue opens each Monday.", ""]
    for b in data["bills"]:
        title = quiet(b.get("title") or "not filed yet")
        lines.append(f"- **[{b['id']}]({b['url']})**, {title}" + (f" ({quiet(b['sponsor'])})" if b.get("sponsor") else ""))
        if b.get("action"):
            lines.append(f"  - Latest: {quiet(b['action'])} ({b.get('action_date', '')})")
        for m in b.get("next", []):
            lines.append(f"  - {quiet(meeting_words(m))}")
    if data.get("problems"):
        lines += ["", "Not read tonight: " + "; ".join(quiet(p) for p in data["problems"])]
    return "\n".join(lines)


def change_comment(data) -> str:
    lines = [f"**{data['date']}**", ""]
    for c in data["changes"]:
        lines.append(f"- **[{c['id']}]({c['url']})** {quiet(c['title'])}")
        lines += [f"  - {quiet(w)}" for w in c["what"]]
    return "\n".join(lines)


def gh(*args):
    return subprocess.run(["gh", *args], check=True, capture_output=True, text=True).stdout


def alert():
    if not OUT.exists():
        return 0
    data = json.loads(OUT.read_text())
    today = date.fromisoformat(data["date"])
    title = ISSUE_PREFIX + week_of(today).strftime("%b. %-d, %Y")
    open_issues = json.loads(gh("issue", "list", "--state", "open", "--limit", "100",
                                "--search", f'in:title "{ISSUE_PREFIX}"', "--json", "number,title"))
    ours = [i for i in open_issues if i["title"].startswith(ISSUE_PREFIX)]
    this_week = next((i for i in ours if i["title"] == title), None)
    if this_week is None and (today.weekday() == 0 or data["changes"]):
        url = gh("issue", "create", "--title", title, "--body", digest(data)).strip()
        print(f"opened {url}")
        number = url.rsplit("/", 1)[-1]
        for old in ours:  # last week's is done
            gh("issue", "close", str(old["number"]), "--comment", f"Replaced by #{number}.")
        if data["changes"]:
            gh("issue", "comment", number, "--body", change_comment(data))
    elif this_week and data["changes"]:
        gh("issue", "comment", str(this_week["number"]), "--body", change_comment(data))
    return 0


if __name__ == "__main__":
    sys.exit(alert() if sys.argv[1:] == ["alert"] else main())
