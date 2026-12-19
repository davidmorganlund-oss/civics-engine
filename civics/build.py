"""Civics engine: read each public calendar source for one state, normalize
the events, and write the files that state's site reads.

The state comes from state.yml in the site repository (CIVICS_SITE, or the
current folder). It names the site, its address, its time zones and the
holidays that move a regular meeting. The calendars it reads are listed in that
repository's pipeline/sources.yml. Event times are kept as local wall-clock
times with a time-zone label ("PT", "MT").

Outputs (in site/data/ of the site repository):
  events.json    upcoming events, soonest first
  status.json    per-source health, so a quiet or broken source is visible
  ics/*.ics      subscribable calendars: statewide, the Legislature, one per county
  feeds/*.xml    "what's new" feeds

Run from the site repository:  python <engine>/civics/build.py
"""
from __future__ import annotations

import hashlib
import os
import json
import re
import sys
import threading
import time as stopwatch
from concurrent.futures import ThreadPoolExecutor
from html import unescape as html_unescape
from datetime import date, datetime, time, timedelta
from pathlib import Path
from urllib.parse import urljoin, urlsplit
from zoneinfo import ZoneInfo

import yaml

from state import STATE, SITE_ROOT, state_holidays  # noqa: E402  (engine/civics/state.py)

ROOT = SITE_ROOT
OUT = ROOT / "site" / "data"
CONFIG = ROOT / "pipeline" / "sources.yml"
SITE = STATE["site"]            # "CivicsOR"
DOMAIN = STATE["domain"]        # "civicsor.org"
STATE_NAME = STATE["state"]     # "Oregon"
UA = f"{SITE}/0.1 (BarNone nonprofit civic calendar; contact via barnoneinc.org)"
# Event IDs: CivicsWA has always used sha256, CivicsID and CivicsOR sha1.
# Changing a state's hash would change every ID, so it stays per state.
ID_HASH = getattr(hashlib, STATE.get("id_hash", "sha1"))
TIMEOUT = 45


# ---------- shared helpers ----------

# Sources are read in parallel so a few slow websites can't push the nightly
# run past its time limit. No single website gets more than PER_HOST
# requests at once, so shared platforms (dozens of school districts on one
# provider) are not hammered.
# Sources read at once (state.yml workers). CivicsID reads one at a time: its
# CivicPlus cities stopped answering when eight were read at once (Dec 2026).
WORKERS = int(STATE.get("workers", 8))
PER_HOST = 2


CATEGORY_RULES = [
    ("hearing", r"\bhearing"),
    ("school", r"\bschool\b"),
    ("council", r"council|commission|board|committee|authority|district|agency|panel|work ?session|study session"),
    ("library", r"\blibrary\b"),
]


def categorize(text: str) -> str:
    low = (text or "").lower()
    for cat, pattern in CATEGORY_RULES:
        if re.search(pattern, low):
            return cat
    return "other"


# A note cancels a meeting only when it reads as a cancellation notice
# ("Cancellation Notice", "MEETING CANCELED", "This meeting has been
# cancelled"). A note that merely mentions the word ("Meetings can be
# cancelled or moved", "call to cancel your registration") does not.
NOTE_CANCELS = re.compile(
    r"^\W*(?:[\w']+\s+){0,3}cancel+(?:ed|ation)\b"
    r"|\b(?:has|have) been cancel+ed\b"
    r"|\b(?:is|are|was|were|now) cancel+ed\b", re.I)
NOTE_CONDITIONAL = re.compile(r"\bif\b[^.]{0,60}cancel", re.I)


# Calendar entries that mark a break, not a meeting ("Board of County
# Commissioners Winter Recess", "No Council Meeting", "There will be no BoCC
# Board Briefing Meeting", "The board will not meet"). Nothing to attend, so
# they're handled like cancellations. "Executive session / recess" items on a
# real agenda are titles of meetings that do happen, so they don't count.
NO_MEETING = re.compile(
    r"\b(?:recess|holiday break)\b"
    r"|\bno\s+(?:[\w'&/.-]+\s+){0,5}?(?:meetings?|sessions?)\b"   # "There will be no BoCC Board Briefing Meeting"
    r"|\b(?:will|shall|does|do)\s+not\s+meet\b", re.I)


def is_cancelled(title: str, note: str = "") -> bool:
    if re.search(r"cancel", title or "", re.I):
        return True
    if NO_MEETING.search(title or "") and not re.search(r"executive session", title or "", re.I):
        return True
    note = note or ""
    return bool(NOTE_CANCELS.search(note)) and not NOTE_CONDITIONAL.search(note)


# A field that says only that the meeting is off ("CANCELED", "** Meeting
# Cancelled **"). Metro's Legistar puts that in the location and comment.
CANCEL_ONLY = re.compile(r"^[\s*\-–:()!.]*(?:this\s+)?(?:meeting\s+)?(?:has\s+been\s+|is\s+)?"
                         r"cancel+ed[\s*\-–:()!.]*$", re.I)
# "CANCELED - Council Chamber": a cancellation word in front of the real place.
CANCEL_LEAD = re.compile(r"^[\s*]*(?:meeting\s+)?cancel+ed[\s*]*(?:[:\-–]\s*|\s+(?=\S))", re.I)


_MON = r"(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)[a-z]*\.?"
DATE_IN_TITLE = re.compile(
    r"^(?:\d{4}[./-]\d{1,2}[./-]\d{1,2}|" + _MON + r"\s+\d{1,2},?\s+\d{4})\s+"   # leading 2026.11.10 or December 01, 2026
    r"|\s*(?:[-–@]|\bof|\bon|\bfor)?\s*(?:(?:Mon|Tues|Wednes|Thurs|Fri|Satur|Sun)day,?\s+)?(?:\d{1,2}\s+" + _MON + r"\s+\d{4}|" + _MON + r"\s+\d{1,2},?\s+\d{4})"
    r"(?:\s*@\s*(?:\d{1,2}(?::\d{2})?\s*[ap]\.?m\.?)?)?\s*$"                   # trailing dates, optional time
    r"|\s+\d{1,2}/\d{1,2}/\d{2,4}\s*$", re.I)                              # trailing 11/12/26


def web_url(url) -> str:
    """The address if it is a full web link, otherwise nothing."""
    url = (url or "").strip()
    return url if re.match(r"https?://\S+$", url, re.I) else ""


def strip_leading_symbols(text):
    """Drop emoji and decorative symbols at the start ("📋", "★", "•")."""
    import unicodedata
    i = 0
    while i < len(text) and (unicodedata.category(text[i]) in ("So", "Sk", "Cf", "Mn", "Zs") or text[i] in "*•·"):
        i += 1
    return text[i:]


LEAD_CLOCK = re.compile(r"^\s*(\d{1,2}(?::\d{2})?\s*[ap]\.?m\.?)\s*[-–:]?\s*(?=[^\d\s])", re.I)


def make_event(src, *, title, start, end=None, all_day=False, location="", url="",
               agenda_url="", note="", uid="", category="", area="", cancelled=False):
    # A stable ID for the event: the same inputs must give the same ID every
    # night, or subscribed calendars would fill with copies. (Not a security
    # use. Each state keeps the hash it started with; see state.yml id_hash.)
    fingerprint = f"{src['id']}|{uid or title}|{start.isoformat()}"
    cancelled = cancelled or is_cancelled(title, note)
    # The site shows its own Cancelled tag, so a location or note that only
    # says "cancelled" is dropped, and a leading "Cancelled -" is trimmed off
    # the place.
    if CANCEL_ONLY.match(location or ""):
        location, cancelled = "", True
    elif CANCEL_LEAD.match(location or ""):
        location, cancelled = CANCEL_LEAD.sub("", location), True
    elif NOTE_CANCELS.search(location or "") and not NOTE_CONDITIONAL.search(location):
        # A sentence in the place field that says the meeting is off ("Agenda
        # Review Meeting is canceled. Next meeting January 5"), as Spokane's
        # city calendar writes it: not a place, so it moves to the note.
        if not note:
            note = location
        location, cancelled = "", True
    if CANCEL_ONLY.match(note or ""):
        note = ""
    # Hosts often prefix the title ("Canceled: Board Work Session"); the site
    # shows its own Cancelled tag, so drop the prefix.
    title = re.sub(r"^[\s*]*cancel+ed[\s*]*(?:[:\-–]\s*|\s+(?=\S))", "", title or "", flags=re.I)
    title = re.sub(r"\s*(?:[-–:(,]|\|+)\s*(?:meeting\s+)?cancel+ed\s*\)?\s*$", "", title, flags=re.I)
    # The date and time are shown separately, so drop them from the title:
    # "Council Meeting - 08 Dec 2026 @ 6:00PM", "Workshop of November 16, 2026",
    # "2026.11.10 City Council Meeting", "Civil Service Commission 11/12/26".
    title = DATE_IN_TITLE.sub("", title).strip(" -–,") or title
    # A leading symbol or emoji ("📋Sprague/Lamont School Board Meeting").
    title = strip_leading_symbols(title) or title
    # A note in parentheses that only points to the host's website ("City
    # Council meeting (Verify meetings ... on our website at www.scappoose.gov.)").
    title = re.sub(r"\s*\([^)]*?(?:www\.|https?://|\bwebsite\b)[^)]*\)?\s*$", "", title, flags=re.I) or title
    # An untimed calendar entry whose title starts with its time ("5pm
    # Council meeting - rescheduled from 1/14") is a timed meeting.
    lead = LEAD_CLOCK.match(title) if all_day else None
    if lead and parse_clock(lead.group(1)) and not re.match(r"[-–:\s]*\d", title[lead.end(1):]):
        start = datetime.combine(start.date(), parse_clock(lead.group(1)), start.tzinfo)
        end, all_day, title = None, False, title[lead.end():]
    # 12:01 AM is what some calendars store for "no time given".
    if not all_day and (start.hour, start.minute) == (0, 1):
        start, end, all_day = start.replace(minute=0), None, True
    # Some calendars put HTML or stray separators in the location field.
    location = re.sub(r"<[^>]+>", " ", location or "")
    location = re.sub(r"^[\s\-–,]+|[\s\-–,]+$", "", " ".join(location.split()))
    # Room-booking codes ("ATR_Board_Rm_110") read better with spaces, and a
    # placeholder ("TBD") is no place at all.
    if "_" in location and " " not in location:
        location = location.replace("_", " ")
    if re.fullmatch(r"t\.?b\.?[da]\.?|to be (?:determined|announced)|n/?a|none", location, re.I):
        location = ""
    # Google Calendar room bookings add capacity and equipment to the room's
    # name ("Room 130 (50) [Big screen with HDMI support]"); keep the name.
    location = re.sub(r"\s*\(\d+\)\s*\[[^\]]*\]", "", location)
    # Some feeds give a partial address ("/common/modules/..."), which is not a
    # link anyone can open. Fall back to the host's own page.
    url = web_url(url) or web_url(src.get("homepage", ""))
    return {
        "id": ID_HASH(fingerprint.encode()).hexdigest()[:12],
        "title": " ".join(html_unescape(title or "").split()),
        "host": src["name"],
        "source": src["id"],
        "area": area or src["area"],
        "county": src.get("county", ""),
        **({"counties": list(src["counties"])} if src.get("counties") else {}),
        "tz": STATE["tz_labels"].get(src.get("timezone") or STATE["timezone"], ""),
        "category": category or categorize(title),
        "start": start.isoformat(),
        "end": end.isoformat() if end else None,
        "all_day": all_day,
        "location": " ".join(location.split()),
        "url": url,
        "agenda_url": web_url(agenda_url),
        "note": " ".join((note or "").split()),
        "cancelled": cancelled,
    }


# ---------- robots.txt ----------
# Until November 2026 CivicsOR read only what a site's robots.txt allowed. That
# kept out most of the largest public bodies, whose meeting portals (Granicus,
# PrimeGov, CivicWeb, Google Calendar) disallow every automated reader, feeds
# included. David Lund (BarNone) decided on 2026-11-24 to stop applying the
# rule: these are public meeting notices, read once a night by a reader that
# names itself. Set RESPECT_ROBOTS back to True to restore the old behavior;
# the check below is unchanged. When it is on, every request checks the host's
# robots.txt first (cached per run), and a disallowed address fails with a
# clear message instead of being fetched.
# CivicWeb and Diligent Community portals follow the same rule. (On
# 2026-11-30 they were briefly always checked and shown only as links; David
# reversed that the same night so their meetings and agendas can be shared.)
# Paths are compared without regard to case, because these government sites
# run on servers that ignore case (a rule for /common/modules/icalendar/ is
# meant to cover /common/modules/iCalendar/ too).

# state.yml respect_robots: true (every request), "agendas" (only the agenda
# files and agenda APIs read for highlights, CivicsWA), or false.
RESPECT_ROBOTS = STATE.get("respect_robots", False)
_host_slots: dict = {}
_host_guard = threading.Lock()


def host_slot(url):
    host = urlsplit(url).netloc.lower()
    with _host_guard:
        return _host_slots.setdefault(host, threading.BoundedSemaphore(PER_HOST))


ROBOTS_AGENT = SITE
_robots_cache = {}


_robots_guard = threading.Lock()


class RobotsBlocked(Exception):
    pass


# What a source whose robots.txt asks readers to stay out shows as, from
# state.yml's robots_blocked: "link" (no meetings, the page links to the body's
# own portal, no alert) or "failing" (an error in the upkeep issue).
ROBOTS_AS_LINK = (RobotsBlocked,) if STATE.get("robots_blocked", "link") == "link" else ()


# Rows a reader saw but couldn't read, per source, for tonight's status.json
# and the nightly checks (a reader that skips quietly can lose a meeting
# without anyone noticing).
SKIPPED: dict = {}


def note_skipped(src, reason):
    SKIPPED.setdefault(src["id"], []).append(reason)
    print(f"[warn] {src['id']}: skipped {reason}", file=sys.stderr)


class RobotsUnavailable(Exception):
    """robots.txt couldn't be read (timeout, server error): treated like any
    other outage, so last night's listings stay up, but nothing is fetched."""


def robots_rules(host_url):
    """The parsed robots.txt for a site, or None when every path is allowed."""
    from urllib.parse import urlsplit
    from urllib.robotparser import RobotFileParser
    import requests
    parts = urlsplit(host_url)
    key = f"{parts.scheme}://{parts.netloc}".lower()
    with _robots_guard:
        if key in _robots_cache:
            return _robots_cache[key]
    rules = None
    try:
        try:
            resp = requests.get(key + "/robots.txt", headers={"User-Agent": UA}, timeout=20)
        except (requests.ConnectionError, requests.Timeout):
            stopwatch.sleep(3)  # one more try after a hiccup, as get() does
            resp = requests.get(key + "/robots.txt", headers={"User-Agent": UA}, timeout=20)
        if resp.status_code >= 500:
            rules = f"server error {resp.status_code}"  # RFC 9309: stay out for now
        elif resp.ok and "html" not in resp.headers.get("Content-Type", "").lower():
            rp = RobotFileParser()
            rp.parse(resp.text.lower().splitlines())
            rules = rp
    except requests.RequestException as exc:
        rules = type(exc).__name__
    with _robots_guard:
        _robots_cache[key] = rules
    return rules


def robots_gate(url, robots=False):
    """Check robots.txt when this state's policy says to: on every request
    (respect_robots: true), or with respect_robots: agendas only on the reads
    that pass robots=True (agenda files and agenda APIs)."""
    if RESPECT_ROBOTS is True or (robots and RESPECT_ROBOTS):
        check_robots(url)


def check_robots(url):
    from urllib.parse import urlsplit
    rules = robots_rules(url)
    if rules is None:
        return
    parts = urlsplit(url)
    path = (parts.path or "/") + ("?" + parts.query if parts.query else "")
    if isinstance(rules, str):
        raise RobotsUnavailable(f"couldn't read robots.txt at {parts.netloc} ({rules}), so nothing was fetched")
    if not rules.can_fetch(ROBOTS_AGENT.lower(), path.lower()):
        raise RobotsBlocked(f"robots.txt at {parts.netloc} asks automated readers not to read {parts.path}")


RETRY_STATUS = {429, 500, 502, 503, 504}


def get(url, params=None, tries=3, robots=False):
    """Fetch a page, trying again a couple of times after a server hiccup
    (a 5xx or a timeout), which is usually gone a few seconds later. At most
    PER_HOST requests go to one host at a time, since sources are read in
    parallel. robots: see check_robots."""
    import time
    import requests
    robots_gate(url, robots)
    for attempt in range(tries):
        try:
            with host_slot(url):
                resp = requests.get(url, params=params, headers={"User-Agent": UA}, timeout=TIMEOUT)
        except (requests.ConnectionError, requests.Timeout):
            if attempt == tries - 1:
                raise
        else:
            if resp.status_code not in RETRY_STATUS or attempt == tries - 1:
                resp.raise_for_status()
                return resp
        time.sleep(3 * (attempt + 1))


# ---------- agenda highlights ----------
# For systems that publish agenda items, show the few substantive ones so a
# listing says what is being decided, not just that a meeting exists.

PROCEDURAL = re.compile(
    r"^(call(ed)? to order|roll call|pledge|flag salute|land acknowledg|we, the city|approval of (the )?"
    r"(agenda|minutes|.*minutes$)|approve the (agenda|minutes)|adopt(ion of)? (the )?(agenda|minutes)|"
    r"public comment|citizen comment|adjourn|recess|good of the order|executive session|vote requested|"
    r"hybrid meeting|connecting to|webinar|see attached|this meeting (has been|will be)|properly noticed|"
    r"item no|agenda review|adoption of (the )?(introduction|consent|agenda)|join (the )?(meeting|zoom)|"
    r"the .{0,80}meeting scheduled for|the public can (participate|attend|watch)|excused absences|"
    r"confirm(ation of)? (the )?agenda|minutes of|calendar ?/ ?correspondence|page break|reminder|"
    r"record of hearing|approval of (the )?.*(agenda|minutes)$|(city )?council action updates?|"
    r"(intergovernmental|outside|committee|staff|board|member|commissioner)s?(/[a-z ]+)? (committee )?updates?$|"
    r"administrative items|public access time|issue briefing$|click here|.*potential quorums?|"
    r"(mon|tues|wednes|thurs|fri|satur|sun)day,? [a-z]+\.? \d{1,2}\b)", re.I)
TIME_PREFIX = re.compile(r"^\d{1,2}(:\d{2})?\s*[ap]\.?m\.?(\s*[–-]\s*\d{1,2}(:\d{2})?\s*[ap]\.?m\.?)?\s*[–:-]?\s*", re.I)
# Section headings that only count as procedure when they are the whole item.
HEADING = re.compile(
    r"^((regular |special )?minutes|public (comment|testimony)|announcements?|(staff )?reports?|"
    r"(chair|director|commissioners?|council ?members?|mayor|manager|staff|council)('?s)?( (report|comments|update)s?)?|"
    r"other (topics|business|items)|upcoming|consent (agenda|calendar)|introduction and referral( calendar)?|"
    r"items of interest|correspondence|(unfinished|old|new) business|business items|action items|"
    r"discussion items|public hearings?|work session|study session|introductions?( of members)?|committee discussion|wrap[- ]up|next steps|closing remarks|welcome( and introductions)?)$", re.I)
HIGHLIGHT_WINDOW_DAYS = 21
HIGHLIGHT_COUNT = 3


def clean_item(text: str) -> str:
    import html as htmllib
    text = re.split(r"<br\s*/?>|\r|\n", text or "", maxsplit=1)[0]
    text = htmllib.unescape(re.sub(r"<[^>]+>", " ", text))
    text = " ".join(text.replace("*", " ").split()).strip(" :.-")
    text = TIME_PREFIX.sub("", text)
    if len(text) > 140:
        text = text[:140].rsplit(" ", 1)[0].rstrip(",;:") + "…"
    return text


def pick_highlights(titles):
    picked = []
    for t in titles:
        t = clean_item(t)
        shouting = t.isupper() and len(t.split()) <= 4 and not re.search(r"\d", t)  # an all-caps heading
        if len(t) < 6 or shouting or PROCEDURAL.match(t) or HEADING.match(t) or t in picked:
            continue
        picked.append(t)
    return picked


AGENDA_TEXT_MAX = 1000


def add_highlights(event, titles):
    items = pick_highlights(titles)
    if items:
        event["highlights"] = items[:HIGHLIGHT_COUNT]
        event["highlights_more"] = max(0, len(items) - HIGHLIGHT_COUNT)
        # Every item, for the search box, so a search finds a meeting by
        # anything on its agenda, not only the few shown on the card.
        if len(items) > HIGHLIGHT_COUNT:
            event["agenda_text"] = " · ".join(items)[:AGENDA_TEXT_MAX]


# ---------- agenda PDFs ----------
# Some portals post the agenda only as a PDF: CivicClerk meetings whose items
# are just section headings ("Action Items", "Discussion Items") with the
# real items in the posted agenda file. For soon meetings with nothing else,
# read the first pages of that file and pull out the items.

PDF_AGENDA = re.compile(r"/AgendaCenter/ViewFile/Agenda/|\.pdf(\?|$)|OpenDocument\?.*\.pdf", re.I)


PDF_DAYS = 14          # how far ahead to read agendas
PDF_MAX = 45           # agendas read per night, at most
PDF_SECONDS = 300      # and no more than five minutes on it
PDF_BYTES = 8_000_000  # skip anything bigger: a packet, not an agenda
PDF_PAGES = 4
PDF_READER = 4         # bump when the item rules change, so agendas are read again
ITEM_MARK = re.compile(r"^\s*(?:(?P<mark>[IVX]{1,5}|[A-Za-z]|\d{1,2}(?:\.\d{1,2})?)[.)]|\((?:[A-Za-z]|\d{1,2})\)|[–•*-])\s+(?P<text>\S.*)$")
TIME_ITEM = re.compile(r"^\s*\d{1,2}:\d{2}\s*(?:[ap]\.?m\.?)?\s*[–-]\s*(?P<text>\S.*)$", re.I)
ITEM_TAIL = re.compile(r"\s*[\(\[](?:action(?: item)?|discussion(?:/action)?|information(?:al)?|possible action|decision|motion)[\)\]]\s*$", re.I)
ITEM_HEAD = re.compile(r"^(?:(?:action item|discussion item|information item|for possible action)\s*[:\-–]|discussion/(?:decision|action) (?:regarding|on))\s*", re.I)
# Sections whose items are routine bookkeeping, not decisions to show.
SECTION_SKIP = re.compile(r"consent|minutes|payables|claims|vouchers|indigent|signatures|roll call|public comment|"
                          r"executive session|adjourn|reports?$|announcements|correspondence", re.I)
SECTION_FIRST = re.compile(r"business|action|hearing|ordinance|resolution|new|old", re.I)
PDF_SKIP = re.compile(r"^(moment of silence|invocation|prayer|changes to (the )?agenda|amend(ments)? to (the )?agenda|"
                      r"approv\w* .*(minutes|agenda|payables|claims|vouchers|consent)|.*\bminutes$|(approve |sign and approve )?claims|"
                      r"payables|consent (calendar|agenda)|(enter|go) into executive session|executive session|"
                      r"commissioner reports?|approve time records|business and/or administrative matters|"
                      r"read and approve minutes|old business|new business|legal counsel|indigent matters|"
                      r"facts and conclusions|(meeting )?(open|opening)\b.*|open: call to order|"
                      r"(notice|agenda) (pursuant|of)\b.*|.*\b74-20[46]\b.*|.*\bminutes\b.*|.*\brcw 42\.30\b.*|"
                      r"changes (or|and) additions to (the )?agenda|guest welcome|introductions?|action items?\b.*|"
                      r".*\b(approv|modif)\w*\b.*\bagenda\b.*|the purpose of this meeting\b.*|"
                      r"next meeting\b.*|deliberate regarding\b.*|consider (records|preliminary negotiations)\b.*)", re.I)


def pdf_agenda_items(text):
    """The items on a PDF agenda, as plain lines: numbered, lettered or
    bulleted lines, with wrapped lines joined back on. Items in routine
    sections (consent agenda, minutes, vouchers) are left out, and items under
    business, action or hearing headings come first."""
    rows, section = [], ""
    for raw in (text or "").splitlines():
        line = " ".join(raw.split())
        if not line or re.match(r"^page \d+( of \d+)?$", line, re.I):
            continue
        timed = TIME_ITEM.match(line)
        m = timed or ITEM_MARK.match(line)
        if not m:
            # A continuation of the item above, while it's short of a full line.
            # A line with its own label ("Staff contact: ...") is not one.
            if rows and rows[-1][2] and len(rows[-1][1]) < 300 and not rows[-1][1].endswith(")") and ":" not in line:
                rows[-1][1] += " " + line
            continue
        item = m.group("text").strip().lstrip("*").strip()
        words = item.rstrip(":").split()
        if timed:
            section = ""  # a time slot is its own item, not under the heading above
        heading = not timed and (item.endswith(":") and len(words) <= 5) or (len(words) <= 4 and not re.search(r"\d", item)
                   and (item.isupper() or HEADING.match(item.rstrip(":")) or SECTION_SKIP.search(item)
                        or re.match(r"^(\w+ )?(business|items|concerns|matters)$", item, re.I)))
        if heading:
            section = item.rstrip(":")
            rows.append([section, "", False])
            continue
        rows.append([section, item, True])
    out = []
    for section, item, _ in rows:
        if not item or (section and SECTION_SKIP.search(section)):
            continue
        while ITEM_HEAD.match(item):
            item = ITEM_HEAD.sub("", item, count=1)
        item = ITEM_TAIL.sub("", re.sub(r"^\d{1,2}[.)]\s+", "", item)).strip()
        # Sub-points run on with "o" bullets ("Vacancies o Tribal seats o ..."):
        # the item is the part before them.
        item = re.split(r"\s+[o•▪]\s+(?=[A-Z0-9])", item)[0].rstrip(" ;,")
        # "Red Ridge Village: DF Development LLC is requesting..." -> the name.
        head, sep, rest = item.partition(": ")
        if sep and len(head.split()) >= 3 and len(rest) > 60:
            item = head
        if PDF_SKIP.match(item) or re.match(r"^[\w ]+\(\d+\)$", item):
            continue
        out.append((0 if section and SECTION_FIRST.search(section) else 1, item))
    return [item for _, item in sorted(out, key=lambda r: r[0])]


def pdf_highlights(events, old_events, start_day):
    """Agenda items from PDF agendas, for soon meetings that have none yet:
    the agenda link itself when it is a PDF, or the agenda file a portal
    posted (`_agenda_pdf`, CivicClerk). An agenda read on an earlier night is
    reused while its file is unchanged."""
    import io
    import time
    import pypdf
    before = {(e["id"], e.get("agenda_src") or e.get("agenda_url")): e
              for e in old_events if e.get("agenda_read") == PDF_READER}
    deadline, read = time.monotonic() + PDF_SECONDS, 0
    for e in events:
        url = e.get("_agenda_pdf") or e.get("agenda_url") or ""
        if e.get("highlights") or e.get("cancelled") or not (e.get("_agenda_pdf") or PDF_AGENDA.search(url)):
            continue
        if datetime.fromisoformat(e["start"]).date() > start_day + timedelta(days=PDF_DAYS):
            continue
        old = before.get((e["id"], url))
        if old:
            for k in ("highlights", "highlights_more", "agenda_text", "agenda_read", "agenda_src"):
                if k in old:
                    e[k] = old[k]
            continue
        if read >= PDF_MAX or time.monotonic() > deadline:
            continue
        read += 1
        try:
            resp = get(url, robots=True)
            body = resp.content
            if len(body) > PDF_BYTES or not body.startswith(b"%PDF"):
                continue
            pages = pypdf.PdfReader(io.BytesIO(body)).pages[:PDF_PAGES]
            add_highlights(e, pdf_agenda_items("\n".join(pg.extract_text() or "" for pg in pages)))
            e["agenda_read"] = PDF_READER
            if e.get("_agenda_pdf"):
                e["agenda_src"] = url
        except Exception as exc:  # an unreadable agenda just goes without items
            print(f"[info] agenda {url}: {type(exc).__name__}: {exc}"[:300], file=sys.stderr)
    return read


def soon(event, start_day):
    return datetime.fromisoformat(event["start"]).date() <= start_day + timedelta(days=HIGHLIGHT_WINDOW_DAYS)


def legistar_highlights(src, events, start_day):
    for e in events:
        if e["cancelled"] or not soon(e, start_day) or not e.get("_eid"):
            continue
        try:
            items = get(f"https://webapi.legistar.com/v1/{src['client']}/events/{e['_eid']}/eventitems",
                        {"AgendaNote": 1, "MinutesNote": 0, "Attachments": 0}).json()
        except Exception as exc:
            print(f"[info] {src['id']}: no agenda items for {e['_eid']}: {exc}", file=sys.stderr)
            continue
        # When an agenda has items tied to legislative files (bills, resolutions,
        # hearings), those are the decisions; the rest are headings and notices.
        filed = [i for i in items if i.get("EventItemMatterFile")]
        items = sorted(filed or items, key=lambda i: i.get("EventItemAgendaSequence") or 0)
        add_highlights(e, [i.get("EventItemTitle") or "" for i in items
                           if (i.get("EventItemMatterType") or "").lower() != "minutes"])


def civicclerk_highlights(src, events, start_day):
    for e in events:
        if e["cancelled"] or not soon(e, start_day) or not e.get("_agenda"):
            continue
        try:
            meeting = get(f"https://{src['tenant']}.api.civicclerk.com/v1/Meetings/{e['_agenda']}",
                          robots=True).json()
        except Exception as exc:
            print(f"[info] {src['id']}: no agenda for {e['_agenda']}: {exc}", file=sys.stderr)
            continue
        if not meeting.get("agendaIsPublish"):
            continue  # draft agendas are not public yet
        # The portal's files page opens on the posted agenda, with the packet
        # and notice beside it, for a meeting whose agenda file isn't listed.
        if not e.get("agenda_url"):
            e["agenda_url"] = e["url"].replace("/overview", "/files")
        titles = []

        def walk(items, section=""):
            for i in items or []:
                name = i.get("agendaObjectItemName") or ""
                if i.get("isSection"):
                    walk(i.get("childItems"), name)
                    continue
                if re.search(r"report|minutes|consent", section, re.I):
                    continue
                titles.append(name)
                walk(i.get("childItems"), section)

        walk(meeting.get("items"))
        add_highlights(e, titles)


# ---------- connectors ----------

def parse_clock(text: str):
    """'5:30 PM' -> time(17, 30). Returns None when there is no usable time."""
    m = re.match(r"\s*(\d{1,2})(?::(\d{2}))?\s*([AaPp])\.?[Mm]\.?", text or "")
    if not m:
        return None
    hour = int(m.group(1)) % 12 + (12 if m.group(3).lower() == "p" else 0)
    return time(hour, int(m.group(2) or 0))


def normalize_legistar(src, rows, tz):
    events = []
    for r in rows:
        day = datetime.fromisoformat(r["EventDate"]).date()
        clock = parse_clock(r.get("EventTime"))
        start = datetime.combine(day, clock or time(0, 0), tz)
        events.append(make_event(
            src,
            title=r.get("EventBodyName") or "Public meeting",
            start=start,
            all_day=clock is None,
            location=r.get("EventLocation") or "",
            url=r.get("EventInSiteURL") or "",
            agenda_url=r.get("EventAgendaFile") or "",
            note=r.get("EventComment") or "",
            uid=str(r.get("EventId", "")),
        ))
        events[-1]["_eid"] = r.get("EventId")
    return events


def fetch_legistar(src, start_day, end_day, tz):
    flt = (f"EventDate ge datetime'{start_day.isoformat()}' and "
           f"EventDate le datetime'{end_day.isoformat()}'")
    rows = get(f"https://webapi.legistar.com/v1/{src['client']}/events",
               {"$filter": flt, "$orderby": "EventDate"}).json()
    events = normalize_legistar(src, rows, tz)
    legistar_highlights(src, events, start_day)
    return events


# Some CivicClerk portals name events only by date and kind ("November 17,
# 2026, Meeting") and keep the body in the category ("City Council").
CIVICCLERK_LEADING_DATE = re.compile(r"^\s*[A-Z][a-z]+\.? \d{1,2},? \d{4},?\s*[-–:]?\s*")
GENERIC_MEETING = re.compile(
    r"^(?:(?:regular|special|study|work|joint|emergency)\s+)*(?:meeting|session|workshop|hearing)s?$", re.I)
# The portal's own event type, left in the name field: it says nothing about the meeting.
CIVICCLERK_EVENT_TYPE = re.compile(r"^(?:(?:one[- ]time|special|recurring)\s+)?event$", re.I)


def civicclerk_title(r) -> str:
    name = (r.get("eventName") or "").strip()
    body = (r.get("categoryName") or "").strip()
    rest = CIVICCLERK_LEADING_DATE.sub("", name).strip()
    if body and CIVICCLERK_EVENT_TYPE.match(rest) and not CIVICCLERK_EVENT_TYPE.match(body):
        return body
    if body and (not rest or GENERIC_MEETING.match(rest)) and body.lower() not in name.lower():
        return f"{body} {rest}".strip()
    return name or body or "Public meeting"


def normalize_civicclerk(src, rows, tz):
    events = []
    for r in rows:
        if r.get("isDeleted") or r.get("isPublished") is False:
            continue
        # CivicClerk labels its times "Z" but they are local wall-clock times
        # (Lacey's 6 p.m. council meetings come through as 18:00:00Z).
        raw = (r.get("startDateTime") or "")[:19]
        if not raw:
            continue
        start = datetime.fromisoformat(raw).replace(tzinfo=tz)
        loc = r.get("eventLocation") or {}
        place = ", ".join(p for p in [loc.get("address1"), loc.get("address2"), loc.get("city")]
                          if p) if isinstance(loc, dict) else ""
        tenant = src["tenant"]
        events.append(make_event(
            src,
            title=civicclerk_title(r),
            start=start,
            location=place or src.get("default_location", ""),
            url=f"https://{tenant}.portal.civicclerk.com/event/{r['id']}/overview",
            note=r.get("eventDescription") or "",
            uid=str(r["id"]),
        ))
        events[-1]["_agenda"] = r.get("agendaId")
        agenda = next((f for f in r.get("publishedFiles") or []
                       if (f.get("type") or "").lower() == "agenda" and f.get("fileId")), None)
        if agenda:
            # Link the posted agenda itself, and keep the file to read when the
            # portal's items are only section headings.
            events[-1]["agenda_url"] = f"https://{tenant}.portal.civicclerk.com/event/{r['id']}/files/agenda/{agenda['fileId']}"
            events[-1]["_agenda_pdf"] = (f"https://{tenant}.api.civicclerk.com/v1/Meetings/"
                                         f"GetMeetingFileStream(fileId={agenda['fileId']},plainText=false)")
    return events


def fetch_civicclerk(src, start_day, end_day, tz):
    flt = (f"startDateTime ge {start_day.isoformat()}T00:00:00Z and "
           f"startDateTime le {end_day.isoformat()}T23:59:59Z")
    url = f"https://{src['tenant']}.api.civicclerk.com/v1/Events"
    params = {"$filter": flt, "$orderby": "startDateTime asc"}
    rows = []
    for _ in range(20):  # follow paging, with a hard stop
        data = get(url, params).json()
        rows.extend(data.get("value", []))
        url, params = data.get("@odata.nextLink"), None
        if not url:
            break
    events = normalize_civicclerk(src, rows, tz)
    civicclerk_highlights(src, events, start_day)
    return events


def separate_shared_uids(cal):
    """Some feeds give many separate meetings one UID (Bellingham's council
    meetings all share one). Calendar readers treat a repeated UID as edits
    of one event and keep a single copy, so give each its own UID. Repeating
    series (RRULE) and their changed dates (RECURRENCE-ID) are left alone."""
    import collections
    singles = [c for c in cal.walk("VEVENT") if not c.get("RRULE") and not c.get("RECURRENCE-ID")]
    counts = collections.Counter(str(c.get("UID", "")) for c in singles)
    for comp in singles:
        uid = str(comp.get("UID", ""))
        if uid and counts[uid] > 1 and comp.get("DTSTART"):
            del comp["UID"]
            comp.add("UID", f"{uid}#{comp['DTSTART'].to_ical().decode()}")


def normalize_ics(src, ics_text, start_day, end_day, tz):
    import html as htmllib
    import icalendar

    cal = icalendar.Calendar.from_ical(ics_text)
    # The WordPress My Calendar plugin writes "COUNT=0" for a series with no
    # end (Benewah County's commissioners). Read literally that is zero
    # meetings, so drop just the COUNT and keep the rest of the rule: the
    # series then fills the whole window, not only its next meeting.
    # A rule with INTERVAL=0 never moves forward, which hangs the expander, and
    # one that can't even be parsed can't be expanded; set those events aside
    # (counted in status.json) and keep the rest of the feed.
    for comp in list(cal.walk("VEVENT")):
        if comp.get("RRULE") is None:
            continue
        try:
            rules = comp["RRULE"]
            for rule in rules if isinstance(rules, list) else [rules]:
                if [str(c) for c in rule.get("COUNT", [])] == ["0"]:
                    del rule["COUNT"]
                if any(int(str(i)) <= 0 for i in rule.get("INTERVAL", [])):
                    raise ValueError("INTERVAL must be 1 or more")
        except Exception as exc:
            cal.subcomponents.remove(comp)
            note_skipped(src, f"event {str(comp.get('SUMMARY', '')).strip() or str(comp.get('UID', ''))!r}: "
                              f"repeat rule can't be read ({exc})"[:200])
    separate_shared_uids(cal)
    window_start = datetime.combine(start_day, time(0, 0), tz)
    window_end = datetime.combine(end_day, time(23, 59), tz)
    events = []
    for comp in ics_occurrences(src, cal, window_start, window_end):
        raw_start = comp["DTSTART"].dt
        raw_end = comp["DTEND"].dt if comp.get("DTEND") else None
        all_day = not isinstance(raw_start, datetime)

        def local(value):
            if value is None:
                return None
            if not isinstance(value, datetime):
                return datetime.combine(value, time(0, 0), tz)
            return value.astimezone(tz) if value.tzinfo else value.replace(tzinfo=tz)

        title = str(comp.get("SUMMARY", "")).strip()
        if not title or title.lower() in {"busy", "free", "tentative"}:
            continue  # published Outlook calendars can hide titles
        events.append(make_event(
            src,
            title=title,
            start=local(raw_start),
            end=local(raw_end),
            all_day=all_day,
            location=str(comp.get("LOCATION", "")),
            url=htmllib.unescape(str(comp.get("URL", ""))) or src.get("homepage", ""),
            uid=str(comp.get("UID", "")),
        ))
        events[-1]["_uid"] = str(comp.get("UID", ""))
    return events


def ics_occurrences(src, cal, window_start, window_end):
    """Every occurrence in the window. recurring_ical_events reads repeat rules
    that dateutil alone turns down (an UNTIL with no time zone on a zoned
    start is common), so let it expand the feed; only if one event's rule
    still can't be expanded, set that event aside and count it, rather than
    losing the whole feed or quietly showing a series as a single date."""
    import icalendar
    import recurring_ical_events
    try:
        return list(recurring_ical_events.of(cal).between(window_start, window_end))
    except Exception:
        pass
    found = []
    for comp in cal.walk("VEVENT"):
        one = icalendar.Calendar()
        for tzc in cal.walk("VTIMEZONE"):
            one.add_component(tzc)
        one.add_component(comp)
        try:
            found += recurring_ical_events.of(one).between(window_start, window_end)
        except Exception as exc:
            note_skipped(src, f"event {str(comp.get('SUMMARY', '')).strip() or comp.get('UID', '')!r}: "
                              f"repeat rule can't be read ({type(exc).__name__})")
    return found


class NotACalendar(ValueError):
    """A calendar address answered with a web page: usually a bot check."""


def ics_bytes(resp):
    """The body of a calendar feed, or a plain error when the site sent a web
    page instead (Benewah County's host started answering with a bot check on
    Dec. 5, 2026, which surfaced as a baffling parse error)."""
    body = resp.content or b""
    head = body.lstrip().removeprefix(b"\xef\xbb\xbf").lstrip()[:512].lower()
    if head.startswith(b"begin:vcalendar"):
        return body
    # A calendar with something printed before it (a PHP notice, a stray
    # blank line or byte-order mark): start at the calendar itself.
    at = body[:8192].lower().find(b"begin:vcalendar")
    if at > 0 and b"<html" not in body[:at].lower():
        return body[at:]
    if head.startswith((b"<!doctype", b"<html", b"<head", b"<?xml")) or b"<html" in head:
        kind = ("a bot check" if re.search(rb"captcha|challenge|sgcaptcha|cf-chl|are you (a )?human", body[:4096], re.I)
                else "a web page")
        raise NotACalendar(f"the calendar address answered with {kind}, not a calendar feed ({getattr(resp, 'url', '')})")
    raise NotACalendar(f"the calendar address did not answer with a calendar feed ({getattr(resp, 'url', '')})")


def fetch_ics(src, start_day, end_day, tz):
    resp = get(src["url"])
    try:
        body = ics_bytes(resp)
    except NotACalendar:
        # WordPress sites running The Events Calendar ("?ical=1" feeds) sometimes
        # answer the iCal export with a blank page or a web page while the
        # plugin's own events API still answers (Gold Bar, Nov 2026; Lyons,
        # Dec 2026). Read that instead.
        if "ical=1" in src["url"]:
            try:
                return fetch_events_calendar_api(src, start_day, end_day, tz)
            except Exception as exc:
                raise NotACalendar(f"the iCal export answered with no calendar ({getattr(resp, 'url', '')}), "
                                   f"and the events API didn't answer either ({type(exc).__name__})") from exc
        raise
    return normalize_ics(src, body, start_day, end_day, tz)


def fetch_events_calendar_api(src, start_day, end_day, tz):
    """Upcoming events from a WordPress site's The Events Calendar REST API."""
    parts = urlsplit(src["url"])
    api = f"{parts.scheme}://{parts.netloc}/wp-json/tribe/events/v1/events"
    events = []
    for page in range(1, 11):  # 50 a page; a city calendar never needs more
        reply = get(api, params={"start_date": f"{start_day.isoformat()} 00:00:00",
                                 "end_date": f"{end_day.isoformat()} 23:59:59",
                                 "per_page": 50, "page": page})
        data = reply.json()
        events += normalize_events_calendar_api(src, data.get("events") or [], tz)
        if page >= int(data.get("total_pages") or 1):
            break
    return events


def normalize_events_calendar_api(src, items, tz):
    def when(item, local_key, utc_key):
        if item.get(utc_key):
            return datetime.fromisoformat(item[utc_key]).replace(tzinfo=ZoneInfo("UTC")).astimezone(tz)
        if item.get(local_key):
            return datetime.fromisoformat(item[local_key]).replace(tzinfo=tz)
        return None

    events = []
    for item in items:
        start = when(item, "start_date", "utc_start_date")
        title = re.sub(r"<[^>]+>", " ", item.get("title") or "")
        if not start or not title.strip():
            continue
        all_day = bool(item.get("all_day"))
        venue = item.get("venue") if isinstance(item.get("venue"), dict) else {}
        place = ", ".join(x for x in (venue.get("venue"), venue.get("address"), venue.get("city")) if x)
        events.append(make_event(
            src,
            title=title,
            start=start.replace(hour=0, minute=0, second=0) if all_day else start,
            end=None if all_day else when(item, "end_date", "utc_end_date"),
            all_day=all_day,
            location=html_unescape(place),
            url=item.get("url") or "",
            uid=str(item.get("id") or ""),
        ))
    return events


def local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def fields(element) -> dict:
    """Child elements of an XML node as {name: text}; repeated names become lists."""
    out: dict = {}
    for child in element:
        name, text = local(child.tag), (child.text or "").strip()
        if name in out:
            out[name] = (out[name] if isinstance(out[name], list) else [out[name]]) + [text]
        else:
            out[name] = text
    return out


def rss_items(xml_text):
    import xml.etree.ElementTree as ET
    return [el for el in ET.fromstring(xml_text).iter() if local(el.tag) == "item"]


# --- BiblioCommons library events (RSS) ---

CIVIC_TITLE = re.compile(
    r"civic|\bvot(e|er|ers|ing)\b|election|ballot|legislat|city council|town hall|candidate|"
    r"citizenship|naturalization|government|public comment|public hearing|budget hearing|"
    r"board of trustees|community forum|listening session|advocacy", re.I)


def library_event_is_civic(title: str, categories: list) -> bool:
    if "Board Meetings" in categories or CIVIC_TITLE.search(title or ""):
        return True
    return "Friends of the Library" in categories and "meeting" in (title or "").lower()


def normalize_bibliocommons(src, xml_text, tz):
    events = []
    areas = src.get("city_areas", {})
    for item in rss_items(xml_text):
        f = fields(item)
        cats = f.get("category", [])
        cats = cats if isinstance(cats, list) else [cats]
        title = f.get("title", "")
        raw = f.get("start_date_local", "")
        if not raw or not library_event_is_civic(title, cats):
            continue
        all_day = "T" not in raw
        start = datetime.fromisoformat(raw if not all_day else raw + "T00:00").replace(tzinfo=tz)
        end_raw = f.get("end_date_local", "")
        end = datetime.fromisoformat(end_raw).replace(tzinfo=tz) if "T" in end_raw else None
        loc_el = next((c for c in item if local(c.tag) == "location"), None)
        loc = fields(loc_el) if loc_el is not None else {}
        virtual = f.get("is_virtual") == "true"
        place = ", ".join(p for p in [
            # branch_suffix: added to branch names that don't say which system
            # they belong to ("Lacey" -> "Lacey Timberland Library").
            (loc.get("name", "") + src["branch_suffix"])
            if src.get("branch_suffix") and len(loc.get("id", "")) == 2
            and not re.search(r"library|headquarters|TRL", loc.get("name", ""), re.I)
            else loc.get("name", ""),
            " ".join(p for p in [loc.get("number", ""), loc.get("street", "")] if p),
            loc.get("city", "")] if p)
        board = "Board Meetings" in cats or re.search(r"trustees|budget hearing", title, re.I)
        events.append(make_event(
            src, title=title, start=start, end=end, all_day=all_day,
            location=("Online" + (" and " + place if place else "")) if virtual else place,
            url=f.get("link", ""), uid=f.get("guid", "") or f.get("link", ""),
            category=("hearing" if re.search(r"hearing", title, re.I) else "council") if board else "library",
            area="countywide" if board else areas.get(loc.get("city", ""), loc.get("city", "") or "countywide"),
            cancelled=f.get("is_cancelled") == "true",
        ))
    return events


def fetch_bibliocommons(src, start_day, end_day, tz):
    import time as clock
    base = f"https://gateway.bibliocommons.com/v2/libraries/{src['library']}/rss/events"
    queries = ([{"locations": ",".join(src["locations"])}] if src.get("locations") else []) + \
        [{"q": q} for q in src.get("searches", [])]
    found = {}
    for query in queries:
        for page in range(1, 31):  # 25 events a page, soonest first
            xml_text = get(base, {**query, "page": page}).text
            items = rss_items(xml_text)
            for e in normalize_bibliocommons(src, xml_text, tz):
                found[e["id"]] = e
            starts = [fields(i).get("start_date_local", "")[:10] for i in items]
            if len(items) < 25 or (starts and min(s for s in starts[-5:] if s) > end_day.isoformat()):
                break
            clock.sleep(1)  # be gentle with the library's server
    return list(found.values())


# --- Municode Meetings portal (HTML table of meetings) ---

def normalize_municode(src, html_text, tz):
    import html as htmllib
    events = []
    for row in re.findall(r"<tr\b.*?</tr>", html_text, re.S):
        when = re.search(r'class="date-display-single"[^>]*content="([^"]+)"', row)
        title = re.search(r'views-field-title"[^>]*>(.*?)</td>', row, re.S)
        if not when or not title:
            continue
        start = datetime.fromisoformat(when.group(1)).astimezone(tz)
        agenda = re.search(r'views-field-field-agendas".*?href="([^"]+\.pdf)"', row, re.S)
        detail = re.search(r'views-field-view-node".*?href="([^"]+)"', row, re.S)
        name = htmllib.unescape(re.sub(r"<[^>]+>", " ", title.group(1)))
        url = htmllib.unescape(detail.group(1)) if detail else ""
        events.append(make_event(
            src, title=name, start=start,
            url=(src["url"].rstrip("/") + url) if url.startswith("/") else url,
            agenda_url=htmllib.unescape(agenda.group(1)) if agenda else "",
            uid=url or name,
        ))
    return events


def fetch_municode(src, start_day, end_day, tz):
    return normalize_municode(src, get(src["url"]).text, tz)


# --- WordPress "Modern Events Calendar" RSS (dates in mec:startDate, time in the title) ---

TIME_IN_TITLE = re.compile(r"\b\d{1,2}(?::\d{2})?\s*[ap]\.?m\.?", re.I)
TIME_RANGE = re.compile(r"\b(\d{1,2}(?::\d{2})?)\s*([ap]\.?m\.?)?\s*[–-]\s*\d{1,2}(?::\d{2})?\s*([ap]\.?m\.?)", re.I)
LEADING_DATE = re.compile(r"^[A-Z][a-z]+ \d{1,2}(?:\s*[–-]\s*[A-Z][a-z]+ \d{1,2})?, \d{4}\s*[–-]?\s*")


def normalize_mec_rss(src, xml_text, tz):
    import html as htmllib
    events = []
    for item in rss_items(xml_text):
        f = fields(item)
        day = f.get("startDate", "")
        if not day:
            continue
        raw_title = htmllib.unescape(f.get("title", ""))
        cancelled = bool(re.search(r"cancel", raw_title, re.I))
        title = re.sub(r"^\s*(cancel+ed|updated)\s*:\s*", "", raw_title, flags=re.I)
        title = LEADING_DATE.sub("", title)
        span = TIME_RANGE.search(title)  # "5:00 – 7:00 PM": the start borrows the end's am/pm
        if span:
            clock = parse_clock(f"{span.group(1)} {span.group(2) or span.group(3)}")
        else:
            clock_match = TIME_IN_TITLE.search(title)
            clock = parse_clock(clock_match.group(0)) if clock_match else None
        # drop ": 4:00 PM" or ": 5:00 – 7:00 PM" but keep any trailing note about where it is held
        title = re.sub(r":?\s*\d{1,2}(?::\d{2})?\s*(?:[ap]\.?m\.?)?\s*(?:[–-]\s*\d{1,2}(?::\d{2})?\s*)?[ap]\.?m\.?",
                       "", title, count=1, flags=re.I).strip(" :–-")
        description = htmllib.unescape(f.get("description", ""))
        default_place = src.get("default_location", "")
        events.append(make_event(
            src, title=title or raw_title,
            start=datetime.combine(date.fromisoformat(day), clock or time(0, 0), tz),
            all_day=clock is None,
            location=default_place if default_place and src.get("default_location_marker", "") in description else "",
            url=f.get("link", ""), uid=f.get("guid", "") or f.get("link", ""),
            cancelled=cancelled,
        ))
    return events


def fetch_mec_rss(src, start_day, end_day, tz):
    return normalize_mec_rss(src, get(src["url"]).text, tz)


# --- Granicus govAccess city sites: calendar RSS, with the date and time in the title ---
# e.g. "City Council (11/17/2026 7:00 p.m. - 10:00 p.m.)"

GOVACCESS_TITLE = re.compile(
    r"^(?P<name>.*?)\s*\((?P<day>\d{1,2}/\d{1,2}/\d{4}|[A-Z][a-z]+ \d{1,2}, \d{4})"
    r"(?:\s+(?P<start>\d{1,2}:\d{2}\s*[ap]\.?m\.?)(?:\s*-\s*(?P<end>\d{1,2}:\d{2}\s*[ap]\.?m\.?))?)?"
    r"(?:\s*-\s*[A-Z][a-z]+ \d{1,2}, \d{4})?\)\s*$", re.I)


def govaccess_day(text: str) -> date:
    for fmt in ("%m/%d/%Y", "%B %d, %Y"):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            pass
    raise ValueError(text)


def normalize_govaccess_rss(src, xml_text, tz):
    import html as htmllib
    events = []
    for item in rss_items(xml_text):
        f = fields(item)
        m = GOVACCESS_TITLE.match(htmllib.unescape(f.get("title", "")))
        if not m:
            continue
        day = govaccess_day(m.group("day"))
        start_clock = parse_clock(m.group("start")) if m.group("start") else None
        end_clock = parse_clock(m.group("end")) if m.group("end") else None
        name = m.group("name")
        cancelled = bool(re.search(r"cancel", name, re.I))
        name = re.sub(r"\s*[-–]\s*cancel+ed\s*$", "", name, flags=re.I)
        events.append(make_event(
            src, title=name,
            start=datetime.combine(day, start_clock or time(0, 0), tz),
            end=datetime.combine(day, end_clock, tz) if end_clock else None,
            all_day=start_clock is None,
            url=f.get("link", ""), uid=f.get("link", "") or name,
            cancelled=cancelled,
        ))
    return events


def fetch_govaccess_rss(src, start_day, end_day, tz):
    return normalize_govaccess_rss(src, get(src["url"]).text, tz)


# --- CivicPlus (CivicEngage) county and city sites: one iCal feed per calendar category ---
# Categories are picked by hand in sources.yml; holidays and office closures
# that the sites copy into every category are dropped.

CLOSURE_TITLE = re.compile(r"holiday|clos(ed|ure)|thanksgiving|christmas|new year|day observed|\bday$", re.I)


CIVICPLUS_TITLE = re.compile(r'id="eventTitle_(\d+)"')
CIVICPLUS_CLOCK = re.compile(r"(\d{1,2}):(\d{2})\s*([AP]M)", re.I)
CIVICPLUS_DAY = re.compile(r"([A-Z][a-z]+ \d{1,2}, \d{4})")


def _clock(h, mi, ap):
    return time(int(h) % 12 + (12 if ap.upper() == "PM" else 0), int(mi))


def normalize_civicplus(src, page_html, tz, site, cat):
    """Events from a CivicPlus calendar page (Calendar.aspx?CID=...). Sites use
    two layouts: a list (one <li> per event) and a month grid with a pop-up per
    event. Both carry, per event, a title tagged eventTitle_<id> and a visible
    date line ("December 1, 2026, 5:30 PM - 8:00 PM"), so those are read; the
    schema.org markup some sites add supplies the place."""
    import html as htmllib

    def text(fragment):
        return " ".join(htmllib.unescape(re.sub(r"<[^>]+>", " ", fragment)).replace("\u2009", " ").split())

    marks = [(m.start(), m.group(1)) for m in CIVICPLUS_TITLE.finditer(page_html)]
    blocks = {}
    for i, (pos, eid) in enumerate(marks):
        nxt = next((p for p, e in marks[i + 1:] if e != eid), len(page_html))
        if eid not in blocks:
            blocks[eid] = page_html[pos:nxt]
        elif nxt > pos:
            blocks[eid] += page_html[pos:nxt]
    events = []
    for eid, block in blocks.items():
        head = re.search(r'id="eventTitle_\d+"[^>]*>(.*?)</h3>', block, re.S)
        title = text(head.group(1)) if head else ""
        if not title:
            name = re.search(r'itemprop="name">([^<]*)<', block)
            title = text(name.group(1)) if name else ""
        line = re.search(r'<div class="date">(.*?)</div>', block, re.S)
        line = text(line.group(1)) if line else ""
        day = CIVICPLUS_DAY.search(line)
        if not title or not day:
            continue
        try:
            d = datetime.strptime(day.group(1), "%B %d, %Y").date()
        except ValueError:
            continue
        clocks = CIVICPLUS_CLOCK.findall(line)
        start = datetime.combine(d, _clock(*clocks[0]) if clocks else time(0, 0), tz)
        end = None
        if len(clocks) >= 2 and len(CIVICPLUS_DAY.findall(line)) == 1:
            end = datetime.combine(d, _clock(*clocks[1]), tz)
            if end <= start:
                end = None
        place = re.search(r'itemprop="location".*?itemprop="name">(.*?)</span>', block, re.S)
        location = text(place.group(1)) if place else ""
        if location.lower() in ("event location", "location"):
            location = ""
        if not location:
            shown = re.search(r'class="eventLocation[^"]*">(.*?)</div>\s*</div>', block, re.S)
            location = text(shown.group(1)).lstrip("@ ").strip() if shown else ""
        street = re.search(r'itemprop="streetAddress">([^<]*)<', block)
        street = text(street.group(1)) if street else ""
        if street and not re.match(r"p\.?\s*o\.?\s*box", street, re.I) and street not in location:
            location = f"{location}, {street}" if location else street
        events.append(make_event(
            src, title=title, start=start, end=end, all_day=not clocks, location=location,
            url=f"{site}/Calendar.aspx?EID={eid}", uid=f"civicplus-{eid}",
        ))
    return events


CIVICPLUS_SHORT_CLOCK = re.compile(r"(\d{1,2})(?::(\d{2}))?\s*([ap])", re.I)


def normalize_civicplus_json(src, items, tz, site):
    """Events from CivicPlus's newer calendar (/m/calendar), which loads them
    as JSON from /m/calendar/Home/MonthEvents. The end time is only in the
    display string ("5:30p - 8p")."""
    import html as htmllib
    events = []
    for it in items:
        props = it.get("extendedProps") or {}
        title = " ".join(htmllib.unescape(it.get("title") or "").split())
        try:
            start = datetime.fromisoformat(it["start"])
        except (KeyError, TypeError, ValueError):
            continue
        start = start.replace(tzinfo=tz) if start.tzinfo is None else start.astimezone(tz)
        all_day = bool(it.get("allDay"))
        end = None
        if it.get("end"):
            try:
                end = datetime.fromisoformat(it["end"])
                end = end.replace(tzinfo=tz) if end.tzinfo is None else end.astimezone(tz)
            except ValueError:
                end = None
        elif not all_day:
            clocks = CIVICPLUS_SHORT_CLOCK.findall(props.get("time") or "")
            if len(clocks) >= 2:
                h, mi, ap = clocks[1]
                end = start.replace(hour=int(h) % 12 + (12 if ap.lower() == "p" else 0), minute=int(mi or 0))
        if end is not None and (end <= start or all_day):
            end = None
        link = props.get("navigationUrl") or f"/m/calendar/event/detail/{it.get('id')}"
        events.append(make_event(
            src, title=title, start=start, end=end, all_day=all_day,
            location=" ".join(htmllib.unescape(props.get("location") or "").split()),
            url=urljoin(site + "/", link), uid=f"civicplus-{it.get('id')}",
        ))
    return [e for e in events if e["title"]]


def fetch_civicplus_ics(src, start_day, end_day, tz):
    """CivicPlus sites read through their iCalendar feed (state.yml civicplus:
    ical, CivicsWA). CivicPlus asks automated readers to stay out of that feed
    since October 2026, which matters only where robots.txt is honored."""
    site = src["site"].rstrip("/")
    seen, events = set(), []
    for cat in src["categories"]:
        ics = get(f"{site}/common/modules/iCalendar/iCalendar.aspx", {"catID": cat, "feed": "calendar"}).content
        for e in normalize_ics(src, ics, start_day, end_day, tz):
            if e["id"] in seen or CLOSURE_TITLE.search(e["title"]):
                continue
            seen.add(e["id"])
            if not e["url"] or e["url"] == src.get("homepage", ""):
                e["url"] = src.get("homepage", "") or f"{site}/Calendar.aspx"
            events.append(e)
    return events


def fetch_civicplus(src, start_day, end_day, tz):
    if STATE.get("civicplus") == "ical":
        return fetch_civicplus_ics(src, start_day, end_day, tz)
    """CivicPlus calendar pages. (Since October 2026 CivicPlus sites ask
    automated readers to stay out of their iCalendar feed, so the public
    calendar page itself is read instead.)"""
    site = src["site"].rstrip("/")
    seen, events = set(), []
    for cat in src["categories"]:
        first = get(f"{site}/Calendar.aspx", {"CID": cat, "startDate": start_day.strftime("%m/%d/%Y"),
                                               "endDate": end_day.strftime("%m/%d/%Y")})
        if "/m/calendar" in first.url:
            # The site has moved to CivicPlus's newer calendar, which loads
            # its events as JSON.
            items = get(f"{site}/m/calendar/Home/MonthEvents",
                        {"startDate": start_day.isoformat(), "endDate": end_day.isoformat(), "cat": cat}).json()
            for e in normalize_civicplus_json(src, items, tz, site):
                if e["id"] not in seen and not CLOSURE_TITLE.search(e["title"]):
                    seen.add(e["id"])
                    events.append(e)
            continue
        pages = [first.text]
        if "showDetailsBox" in pages[0]:
            # Month-grid sites show one month per page whatever range is asked
            # for, so read each month in the window.
            month = date(start_day.year, start_day.month, 1)
            while True:
                month = (month + timedelta(days=32)).replace(day=1)
                if month > end_day:
                    break
                pages.append(get(f"{site}/Calendar.aspx", {"CID": cat, "month": month.month,
                                                            "year": month.year}).text)
        found = [e for page in pages for e in normalize_civicplus(src, page, tz, site, cat)]
        for e in found:
            if e["id"] in seen or CLOSURE_TITLE.search(e["title"]):
                continue
            seen.add(e["id"])
            events.append(e)
    try:
        link_agendacenter(events, get(f"{site}/AgendaCenter").text, site)
    except Exception as exc:  # plenty of CivicPlus sites don't use the Agenda Center
        print(f"[info] {src['id']}: Agenda Center not read: {exc}", file=sys.stderr)
    return events


# --- PrimeGov public portals (upcoming meetings list) ---

# CivicPlus sites post agendas in a separate "Agenda Center", not on the
# calendar. Each agenda there carries its meeting date and a name, so a
# calendar meeting is linked when exactly one agenda that day has its name.
AC_NOISE = re.compile(r"\|\|?\s*cancel+ed|\b(agenda|meeting|regular|special|public hearing|the|of|for|city|county)\b", re.I)


def agenda_name(title: str) -> frozenset:
    words = re.sub(r"[^a-z0-9 ]+", " ", AC_NOISE.sub(" ", (title or "").lower().replace("&", " and ")))
    return frozenset(w for w in words.split() if w != "and")


def link_agendacenter(events, page, site):
    import html as htmllib
    by_day = {}
    for day, href, title in AC_ROW.findall(page):
        try:
            d = datetime.strptime(day, "%B %d, %Y").date().isoformat()
        except ValueError:
            continue
        name = agenda_name(htmllib.unescape(re.sub(r"<[^>]+>", "", title)))
        by_day.setdefault(d, []).append((name, site + href))
    for e in events:
        if e.get("agenda_url"):
            continue
        want = agenda_name(e["title"])
        if not want:
            continue
        hits = {url for name, url in by_day.get(e["start"][:10], [])
                if name and (name == want or name <= want or want <= name)}
        if len(hits) == 1:
            e["agenda_url"] = hits.pop()


def normalize_primegov(src, rows, tz):
    tenant = src["tenant"]
    events = []
    for r in rows:
        raw = (r.get("dateTime") or "")[:19]
        if not raw:
            continue
        start = datetime.fromisoformat(raw).replace(tzinfo=tz)  # local wall-clock time
        agenda = ""
        for d in r.get("documentList") or []:
            if d.get("templateName", "").lower().endswith("agenda") and d.get("templateId"):
                agenda = f"https://{tenant}.primegov.com/Portal/Meeting?meetingTemplateId={d['templateId']}"
                break
        events.append(make_event(
            src, title=(r.get("title") or "Public meeting").strip(), start=start,
            location=r.get("location") or "",
            url=f"https://{tenant}.primegov.com/public/portal",
            agenda_url=agenda, uid=str(r.get("id", "")),
        ))
    return events


def fetch_primegov(src, start_day, end_day, tz):
    rows = get(f"https://{src['tenant']}.primegov.com/api/v2/PublicPortal/ListUpcomingMeetings").json()
    return normalize_primegov(src, rows, tz)


# --- CivicWeb (iCompass) portals: the meeting schedule's JSON service ---

def civicweb_site(src):
    """CivicWeb portals live at <tenant>.civicweb.net. Diligent Community
    portals (*.diligent.community, *.community.highbond.com,
    *.community.diligentoneplatform.com) run the same software; give those as
    `site`, e.g. https://skps.diligent.community."""
    return (src.get("site") or src.get("base") or f"https://{src['tenant']}.civicweb.net").rstrip("/")


# Names end with the date in one of several forms: "- Dec 17 2026",
# "- 17 Dec 2026", "- Jan 26, 2027", "- November 16, 2026".
CIVICWEB_DATE = re.compile(r"\s*-\s*(?:\d{1,2} [A-Z][a-z]{2} \d{4}|[A-Z][a-z]+\.? \d{1,2},? \d{4})(?=\s*(?:-|$))")


def normalize_civicweb(src, rows, tz):
    base = civicweb_site(src)
    events = []
    for r in rows:
        raw = r.get("MeetingDateTime") or ""
        if raw:
            start = datetime.strptime(raw[:16], "%Y-%m-%d %H:%M").replace(tzinfo=tz)
        elif r.get("MeetingDate"):
            # Some portals leave the combined field blank and give the day and
            # the clock time separately ("2026-10-29", "01:30 PM").
            clock = parse_clock(r.get("MeetingTime") or "")
            start = datetime.combine(date.fromisoformat(r["MeetingDate"][:10]), clock or time(0, 0), tz)
        else:
            continue
        # Names end with the date ("Planning Commission - Dec 17 2026"); the site shows its own.
        name = CIVICWEB_DATE.sub("", r.get("Name") or "").strip()
        events.append(make_event(
            src, title=name or "Public meeting", start=start,
            location=r.get("MeetingLocation") or "",
            url=f"{base}/Portal/MeetingInformation.aspx?Org=Cal&Id={r.get('Id')}",
            # "Published" means the agenda is posted on the meeting's page.
            agenda_url=f"{base}/Portal/MeetingInformation.aspx?Org=Cal&Id={r.get('Id')}" if r.get("Published") else "",
            uid=str(r.get("Id", "")),
        ))
    return events


def fetch_civicweb(src, start_day, end_day, tz):
    # Read like every other source: robots.txt only when RESPECT_ROBOTS is on.
    url = f"{civicweb_site(src)}/Services/MeetingsService.svc/meetings"
    rows = get(url, {"from": start_day.isoformat(), "to": end_day.isoformat(), "loadmore": "false"}).json()
    return normalize_civicweb(src, rows, tz)


# --- Regular schedules entered by hand ("2nd and 4th Wednesday, 2 p.m.") ---
# For public bodies that publish a standing schedule but no feed. Each event
# says it comes from the regular schedule, so people check before they go.

SPOKANE_ROW = re.compile(
    r'<h5><a href="(?P<href>/citycouncil/meetings/(?P<y>\d{4})/(?P<m>\d{2})/(?P<d>\d{2})/[^"]+)">'
    r'<span[^>]*>(?P<title>[^<]+)</span></a></h5>\s*<p>(?P<info>[^<]*)</p>')


def normalize_spokane_council(src, page, tz):
    import html as htmllib
    base = "https://my.spokanecity.org"
    events = []
    for m in SPOKANE_ROW.finditer(page):
        info = htmllib.unescape(m.group("info")).strip()
        clock = parse_clock(info.replace("noon", "12 p.m."))
        place = info.split(" - ", 1)[1] if " - " in info else ""
        place = re.sub(r"^Watch [\d:]+ - ", "", place).strip().rstrip(".")
        day = date(int(m.group("y")), int(m.group("m")), int(m.group("d")))
        events.append(make_event(
            src, title=htmllib.unescape(m.group("title")).strip(),
            start=datetime.combine(day, clock or time(0, 0), tz), all_day=clock is None,
            location=place, url=base + m.group("href"), uid=m.group("href"),
        ))
    return events


def fetch_spokane_council(src, start_day, end_day, tz):
    return normalize_spokane_council(src, get(src["url"]).text, tz)


WEEKDAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
SCHEDULE_NOTE = ("From the regular meeting schedule the host publishes. Meetings can be cancelled "
                 "or moved, so check the host's page before you go.")
HOLIDAY_NOTE = ("The regular date falls on a holiday, so state law moves the meeting to the next "
                "business day. The host may set a different date.")


def schedule_dates(rule: str, start_day: date, end_day: date, from_day: int = 1):
    """'2nd, 4th Wednesday' or 'last Monday' -> matching dates in the window.

    from_day counts weekdays from that day of the month instead of the 1st, for
    rules like Pomeroy's "first Tuesday following the 3rd day of the month"
    (when: 1st Tuesday, from_day: 4).
    """
    m = re.match(r"\s*(?P<nths>[\w ,and]+?)\s+(?P<wd>monday|tuesday|wednesday|thursday|friday|saturday|sunday)\s*$",
                 rule, re.I)
    if not m:
        raise ValueError(f"bad schedule rule: {rule}")
    weekday = WEEKDAYS.index(m.group("wd").lower())
    wanted = set()
    for word in re.findall(r"1st|2nd|3rd|4th|5th|first|second|third|fourth|fifth|last", m.group("nths").lower()):
        wanted.add({"1st": 1, "first": 1, "2nd": 2, "second": 2, "3rd": 3, "third": 3,
                    "4th": 4, "fourth": 4, "5th": 5, "fifth": 5, "last": -1}[word])
    day = start_day
    while day <= end_day:
        if day.weekday() == weekday and day.day >= from_day:
            nth = (day.day - from_day) // 7 + 1
            last = (day + timedelta(days=7)).month != day.month
            if nth in wanted or (-1 in wanted and last):
                yield day
        day += timedelta(days=1)


DATED_LINK = re.compile(r'<a[^>]+href="([^"]+\.pdf)"[^>]*>\s*([A-Z][a-z]+ \d{1,2},\s*\d{4})\s*</a>')


def dated_agendas(page_html, base):
    """{date: pdf address} from a page that lists agenda packets as dated links
    ("November 3,2026")."""
    from urllib.parse import urljoin
    found = {}
    for href, label in DATED_LINK.findall(page_html):
        try:
            day = datetime.strptime(re.sub(r",\s*", ", ", label), "%B %d, %Y").date()
        except ValueError:
            continue
        found.setdefault(day, urljoin(base, href))
    return found


def link_dated_agendas(events):
    """For scheduled meetings whose host posts agenda packets on one page,
    attach the packet for that date once it is posted."""
    pages = {}
    for e in events:
        page = e.get("_agenda_page")
        if not page:
            continue
        if page not in pages:
            try:
                pages[page] = dated_agendas(get(page).text, page)
            except Exception as exc:
                print(f"[info] {e['source']}: agenda page not read: {exc}", file=sys.stderr)
                pages[page] = {}
        e["agenda_url"] = pages[page].get(datetime.fromisoformat(e["start"]).date(), "")


BOARDDOCS_SNAPSHOT = ROOT / "pipeline" / "boarddocs.json"
BOARDDOCS_MAX_AGE_DAYS = 10
BD_KINDS = [(r"retreat", "Retreat"), (r"special", "Special Meeting"), (r"study", "Study Session"),
            (r"work\s*session", "Work Session"), (r"workshop", "Workshop"), (r"business", "Business Meeting"),
            (r"regular|board meeting|board of directors", "Regular Meeting")]
BD_TIME = re.compile(r"\b(\d{1,2})(?::(\d{2}))?\s*([ap])\.?\s*m\b\.?", re.I)
BD_PLACE = re.compile(r"\b\d+\w?\s+.*\b(?:st|street|ave|avenue|rd|road|way|hwy|highway|blvd|dr|drive|ln|lane)\b"
                      r"|librar|board\s*room|\broom\b|cent(?:er|re)|office|\bhall\b|cafeteria|commons|gym", re.I)
BD_NOT_PLACE = re.compile(r"zoom|webinar|passcode|share|agenda|minutes|clipboard|disabilit|livestream|youtube", re.I)
BD_DATE_LINE = re.compile(r"(?:mon|tues|wednes|thurs|fri|satur|sun)day,?\s+\w+\s+\d{1,2},\s+\d{4}", re.I)
_bd_cache: dict = {}


def boarddocs_snapshot(now=None):
    if "snap" not in _bd_cache:
        snap = None
        try:
            snap = json.loads(BOARDDOCS_SNAPSHOT.read_text())
            age = (now or datetime.now(ZoneInfo("UTC"))) - datetime.fromisoformat(snap["fetched_at"])
            if age > timedelta(days=BOARDDOCS_MAX_AGE_DAYS):
                snap = None
        except (OSError, ValueError, KeyError, TypeError):
            snap = None
        _bd_cache["snap"] = snap
    return _bd_cache["snap"]


def boarddocs_meeting(src, m, tz):
    """One posted BoardDocs meeting as an event, or None if it isn't a meeting."""
    slug = src["boarddocs"]
    name = " ".join(html_unescape(m.get("name") or "").split())
    lines = [" ".join(html_unescape(x).split()) for x in (m.get("header") or "").split("\n")]
    lines = [x for x in lines if x]
    day = datetime.strptime(m["date"], "%Y%m%d").date()
    if re.search(r"graduation|diplomas|commencement", " ".join([name] + lines[:12]), re.I):
        return None  # board members handing out diplomas, not a business meeting
    kind = next((label for pat, label in BD_KINDS if re.search(pat, name, re.I)), "")
    if not kind:
        if not re.search(r"meeting|session", name, re.I):
            return None  # graduations, tours and the like
        kind = "Meeting"
    title = f"School Board {kind}" if kind != "Meeting" else name[:90]
    # The time: in the title ("Regular Meeting - 6:00pm"), else in the header.
    clock = BD_TIME.search(name) or next((t for t in map(BD_TIME.search, lines) if t), None)
    pattern = next((mt for mt in src["meetings"] if kind.split()[0].lower() in mt["title"].lower()), src["meetings"][0])
    if clock:
        hh = int(clock.group(1)) % 12 + (12 if clock.group(3).lower() == "p" else 0)
        mm = int(clock.group(2) or 0)
    else:
        hh, mm = (int(x) for x in pattern["time"].split(":"))
    place = next((x for x in lines if BD_PLACE.search(x) and not BD_NOT_PLACE.search(x)
                  and not BD_DATE_LINE.search(x) and x != name and len(x) < 140), "")
    place = re.sub(r"^(?:location(?: of meeting)?|place)\s*:\s*", "", place, flags=re.I)
    # "Ferndale School District No. 502 School Board Regular Meeting, 5780 Hendrickson Ave, ..."
    place = re.sub(r"^\D[^,]*(?:meeting|session)[^,]*,\s*(?=\d)", "", place, flags=re.I)
    if place.isupper():
        place = place.title()
    return make_event(
        src, title=title, start=datetime.combine(day, time(hh, mm), tz),
        location=place or pattern.get("location", ""),
        url=f"https://go.boarddocs.com/wa/{slug}/Board.nsf/Public",
        uid=f"boarddocs-{m.get('unique') or m['date'] + title}",
        cancelled=bool(re.search(r"cancel+ed|postponed", name, re.I)),
    )


def next_business_day(day):
    """The next day the offices are open: RCW 42.30.070 moves a regular meeting
    that falls on a holiday to the next business day."""
    while day.weekday() >= 5 or day in state_holidays(day.year):
        day += timedelta(days=1)
    return day


def schedule_events(src, start_day, end_day, tz):
    """The meetings a body's published regular schedule gives in the window.

    Each entry in "meetings" has a title and either "when" (a rule: "2nd, 4th
    Wednesday", "last Monday") or "dates" (an adopted list), and optionally:
      time, end           "18:00"; no time makes an all-day listing
      from_day            count weekdays from that day of the month (Pomeroy's
                          "first Tuesday following the 3rd": 1st Tuesday, from_day 4)
      shift_days          move each date (a Monday work session before a
                          Wednesday meeting: shift_days -2)
      until, from         the host has only published its schedule this far,
                          or the rule picks up after a list of posted dates
      skip_months, skip_dates
      holidays            what happens when a date falls on a legal holiday:
                          "skip" or "next_business_day". The default is the
                          state's (state.yml holiday_rule). meets_on_holidays,
                          or skip_holidays: false, keeps the date as it is.
      holiday_moves_to_next_day  "if a holiday falls on a meeting day, it moves
                          to Tuesday"
      monday_holiday_shift  "when a holiday falls on Monday, the meeting is held
                          on Wednesday" (2)
      location, url, note, category, agenda_page
    A source's schedule_note replaces the standard note (one-off events added
    by hand)."""
    events = []
    for mtg in src["meetings"]:
        timed = bool(mtg.get("time"))
        hh, mm = (int(x) for x in mtg["time"].split(":")) if timed else (0, 0)
        end = None
        if mtg.get("end"):
            eh, em = (int(x) for x in mtg["end"].split(":"))
        listed = bool(mtg.get("dates"))
        if listed:  # an adopted list of dates, for bodies whose schedule has exceptions
            days = [d if isinstance(d, date) else date.fromisoformat(str(d)) for d in mtg["dates"]]
            days = [d for d in days if start_day <= d <= end_day]
        else:
            days = list(schedule_dates(mtg["when"], start_day, end_day, int(mtg.get("from_day", 1))))
            if mtg.get("until"):
                last = mtg["until"] if isinstance(mtg["until"], date) else date.fromisoformat(str(mtg["until"]))
                days = [d for d in days if d <= last]
            if mtg.get("from"):
                first = mtg["from"] if isinstance(mtg["from"], date) else date.fromisoformat(str(mtg["from"]))
                days = [d for d in days if d >= first]
        rule = mtg.get("holidays") or STATE.get("holiday_rule", "skip")
        if mtg.get("meets_on_holidays") or mtg.get("skip_holidays", True) is False:
            rule = "keep"
        for day in days:
            if mtg.get("shift_days"):
                day += timedelta(days=int(mtg["shift_days"]))
            if day.month in mtg.get("skip_months", []) or str(day) in [str(d) for d in mtg.get("skip_dates", [])]:
                continue
            moved = False
            if mtg.get("monday_holiday_shift") and day - timedelta(days=day.weekday()) in state_holidays(day.year):
                day, moved = day + timedelta(days=int(mtg["monday_holiday_shift"])), True
            elif mtg.get("holiday_moves_to_next_day"):
                if day in state_holidays(day.year):
                    day += timedelta(days=1)
            elif not listed and rule != "keep" and day in state_holidays(day.year):
                if rule == "skip":
                    # A regular schedule says nothing about holidays, and offices
                    # are closed then, so leave it off rather than guess.
                    continue
                day, moved = next_business_day(day), True  # RCW 42.30.070 and the like
            start = datetime.combine(day, time(hh, mm), tz)
            if mtg.get("end"):
                end = datetime.combine(day, time(eh, em), tz)
            events.append(make_event(
                src, title=mtg["title"], start=start, end=end, all_day=not timed,
                location=mtg.get("location", ""), url=mtg.get("url", ""),
                note=src.get("schedule_note", SCHEDULE_NOTE) + (" " + HOLIDAY_NOTE if moved else "")
                + (" " + mtg["note"] if mtg.get("note") else ""),
                uid=f"{mtg['title']}|{day.isoformat()}", category=mtg.get("category", ""),
            ))
            events[-1]["cancelled"] = False  # the note's wording ("can be cancelled") is not a cancellation
            events[-1]["_scheduled"] = True
            events[-1]["regular"] = True  # shown on the site as "Usually meets", not a confirmed posting
            events[-1]["_agenda_page"] = mtg.get("agenda_page", "")
    link_dated_agendas(events)
    return events


def fetch_schedule(src, start_day, end_day, tz, snapshot=None):
    pattern = schedule_events(src, start_day, end_day, tz)
    snap = snapshot if snapshot is not None else (boarddocs_snapshot() if src.get("boarddocs") else None)
    board = (snap or {}).get("boards", {}).get(src.get("boarddocs") or "") or {}
    if not board.get("ok"):
        return pattern
    fetched = datetime.fromisoformat(snap["fetched_at"]).astimezone(tz).date()
    posted = [m for m in board.get("meetings", []) if m.get("date")]
    horizon = max([fetched] + [datetime.strptime(m["date"], "%Y%m%d").date() for m in posted])
    events = [e for m in posted if start_day <= datetime.strptime(m["date"], "%Y%m%d").date() <= end_day
              for e in [boarddocs_meeting(src, m, tz)] if e]
    return events + [e for e in pattern if datetime.fromisoformat(e["start"]).date() > horizon]


# --- IQM2 (Granicus) meeting portals: the calendar RSS feed ---
# Items are published agendas and minutes, titled like
# "City Council - Agenda - Nov 10, 2026 6:00 PM". A meeting shows up once its
# agenda is posted, so this feed only reaches a week or so ahead.

IQM2_TITLE = re.compile(
    r"^(?P<body>.+?)\s+-\s+(?P<kind>Agenda|Minutes|Agenda Packet|Summary)\s+-\s+"
    r"(?P<day>[A-Z][a-z]{2} \d{1,2}, \d{4})\s+(?P<clock>\d{1,2}:\d{2}\s*[AP]M)\s*$")


def normalize_iqm2_rss(src, xml_text, tz):
    import html as htmllib
    found = {}
    # The feed is not always well-formed XML (bare "&" in titles), so read the
    # items with a pattern instead of an XML parser.
    def tag(block, name):
        m = re.search(rf"<{name}>\s*(?:<!\[CDATA\[)?(.*?)(?:\]\]>)?\s*</{name}>", block, re.S)
        return htmllib.unescape(m.group(1)).strip() if m else ""

    for block in re.findall(r"<item\b.*?</item>", xml_text, re.S):
        m = IQM2_TITLE.match(tag(block, "title"))
        if not m:
            continue
        day = datetime.strptime(m.group("day"), "%b %d, %Y").date()
        start = datetime.combine(day, parse_clock(m.group("clock")), tz)
        link = tag(block, "link")
        e = make_event(src, title=m.group("body"), start=start, url=link, uid=link or m.group("body"))
        # An agenda and its minutes are two items for one meeting; keep one.
        found.setdefault(e["id"], e)
    return list(found.values())


def fetch_iqm2_rss(src, start_day, end_day, tz):
    return normalize_iqm2_rss(src, get(src["url"]).text, tz)


# --- BoardBook Premier public pages (a table of posted meetings, each with an agenda page) ---
# Meetings appear when their agenda is posted, so this reaches a week or so ahead.

IQM2_ROW = re.compile(r'<div class="Row MeetingRow.*?(?=<div class="Row MeetingRow|\Z)', re.S)
IQM2_LINK = re.compile(r'<div class="RowLink"><a href="([^"]*Detail_Meeting\.aspx\?ID=(\d+))" title="([^"]*)"')


def normalize_iqm2_calendar(src, page, start_day, end_day, tz):
    """Rows this can't read are counted in the source's status (note_skipped)
    rather than dropped quietly. A board is kept when its name is one of
    src["boards"] or starts with one ("City Council Special Meeting"); other
    boards are left out on purpose and not counted."""
    import html as htmllib
    boards = [b.lower() for b in src.get("boards", [])]
    events = []
    for row in IQM2_ROW.findall(page):
        link = IQM2_LINK.search(row)
        if not link:
            note_skipped(src, "meeting row without a meeting link")
            continue
        info = htmllib.unescape(link.group(3)).replace("\r\n", "\r")
        lines = [ln.strip() for ln in info.split("\r")]
        when = re.match(r"[A-Z]+DAY, ([A-Z]+ \d{1,2}, \d{4})(?:\s+(\d{1,2}:\d{2}\s*[AP]M))?", (lines[0] if lines else "").upper())
        if not when:
            note_skipped(src, f"meeting {link.group(2)}: no date in {(lines[0] if lines else '')[:60]!r}")
            continue
        fields = dict(ln.split("\t", 1) for ln in lines if "\t" in ln and ln.split("\t", 1)[0].endswith(":"))
        board = fields.get("Board:", "").strip()
        kind = fields.get("Type:", "").strip()
        status = fields.get("Status:", "").strip()
        if boards and not any(board.lower() == b or board.lower().startswith(b + " ") for b in boards):
            continue
        day = datetime.strptime(when.group(1).title(), "%B %d, %Y").date()
        clock = parse_clock(when.group(2).replace(" ", "")) if when.group(2) else None
        if not (start_day <= day <= end_day) or (src.get("until") and day > date.fromisoformat(str(src["until"]))):
            continue
        place = ", ".join(ln for ln in lines[1:] if ln and "\t" not in ln and not ln.endswith(":") and ":" not in ln[:10])
        url = urljoin(src["url"], htmllib.unescape(link.group(1)))
        agenda = re.search(r"<a href='([^']+)'[^>]*>Agenda</a>", row)
        title = board if not kind or kind.lower() == board.lower() else f"{board} {kind}"
        # A meeting with no posted time is still shown, as a day-long listing.
        events.append(make_event(
            src, title=title, start=datetime.combine(day, clock or time(0, 0), tz), all_day=clock is None,
            location=place, url=url, uid=f"iqm2-{link.group(2)}", cancelled=status.lower() in ("cancelled", "canceled"),
            agenda_url=urljoin(src["url"], htmllib.unescape(agenda.group(1))) if agenda else ""))
    return events


def fetch_iqm2_calendar(src, start_day, end_day, tz):
    return normalize_iqm2_calendar(src, get(src["url"]).text, start_day, end_day, tz)


BOARDBOOK = "https://meetings.boardbook.org"
BOARDBOOK_ROW = re.compile(
    r"<tr class=\"[^\"]*row-for-[^\"]*\">\s*<td>\s*<div>\s*(?P<day>[A-Z][a-z]+ \d{1,2}, \d{4})"
    # Usually "December 1, 2026 at 6:30 PM - ..."; some boards write a note
    # first ("December 21, 2026 The doors will open at 6:15pm - ...").
    r"(?: at|[^<\-]{0,80}?\bat) (?P<clock>\d{1,2}:\d{2}\s?[AaPp][Mm])\s*-\s*(?P<title>.*?)</div>(?P<rest>.*?)</tr>", re.S)
BOARDBOOK_ITEM = re.compile(
    r'<tr class="agenda-item-information agenda-item-children-of-(?P<parent>\d+)"\s+data-agendaitemid="(?P<id>\d+)">'
    r'.*?name="hasChildren" value="(?P<kids>true|false)".*?<div class="form-check">(?P<text>.*?)</div>', re.S)
BOARDBOOK_SKIP = re.compile(r"consent|report|executive session|presentation|call to order|pledge|adjourn|"
                            r"public comment|future agenda", re.I)


def boardbook_text(fragment):
    import html as htmllib
    return " ".join(htmllib.unescape(re.sub(r"<[^>]+>", " ", fragment)).split())


def tidy_caps(text):
    """'CITY COUNCIL MEETING' -> 'City Council Meeting'; mixed-case text is left alone."""
    if text != text.upper():
        return text
    small = {"and", "of", "the", "for", "to", "in", "on", "at", "a"}
    words = [w.lower() if w.lower() in small and i else w.capitalize() for i, w in enumerate(text.split())]
    return " ".join(words)


def normalize_boardbook(src, page, tz):
    events = []
    for m in BOARDBOOK_ROW.finditer(page):
        raw = boardbook_text(m.group("title"))
        start = datetime.combine(datetime.strptime(m.group("day"), "%B %d, %Y").date(),
                                 parse_clock(m.group("clock")), tz)
        rest = m.group("rest")
        place = [boardbook_text(x) for x in re.findall(r"<span[^>]*id=[\"']?location[^\"'>]*-(?:description|line1)[\"']?[^>]*>(.*?)</span>", rest, re.S)]
        agenda = re.search(r'href="(/Public/Agenda/\d+\?meeting=(\d+))"', rest)
        e = make_event(
            src, title=tidy_caps(raw), start=start, location=", ".join(p for p in place if p),
            url=(BOARDBOOK + agenda.group(1)) if agenda else f"{BOARDBOOK}/Public/Organization/{src['organization']}",
            uid=agenda.group(2) if agenda else raw, cancelled=is_cancelled(raw),
        )
        e["_agenda"] = (BOARDBOOK + agenda.group(1)) if agenda else ""
        events.append(e)
    return events


def boardbook_items(page):
    """The decisions on a BoardBook agenda: items under hearings and business
    headings, with the numbering and "ACTION ITEM" labels removed. Hearing
    items are marked as such."""
    rows = [(m.group("id"), m.group("parent"), m.group("kids") == "true", boardbook_text(m.group("text")))
            for m in BOARDBOOK_ITEM.finditer(page)]
    sections = {i: text for i, parent, kids, text in rows if parent == "0"}
    out = []
    for i, parent, kids, text in rows:
        heading = sections.get(parent, "")
        if kids or (parent == "0") or BOARDBOOK_SKIP.search(heading):
            continue
        text = re.sub(r"^\d+(\.[A-Za-z0-9]+)*\.?\s*", "", text)
        text = re.sub(r"^\(?ACTION ITEM\)?[:\s-]*", "", text).strip()
        text = re.sub(r"[\s-]*\(?ACTION ITEM\)?$", "", text).strip()
        if not text:
            continue
        out.append(f"Public hearing: {text}" if re.search(r"public hearing", heading, re.I) else text)
    return out


def fetch_boardbook(src, start_day, end_day, tz):
    events = normalize_boardbook(src, get(f"{BOARDBOOK}/Public/Organization/{src['organization']}").text, tz)
    for e in events:
        day = datetime.fromisoformat(e["start"]).date()
        if e["cancelled"] or not e.get("_agenda") or not (start_day <= day) or not soon(e, start_day):
            continue
        try:
            add_highlights(e, boardbook_items(get(e["_agenda"]).text))
        except Exception as exc:
            print(f"[info] {src['id']}: no agenda items for {e['_agenda']}: {exc}", file=sys.stderr)
    return events


# --- LibCal (Springshare) library calendars: the public event list as JSON ---
# Libraries post everything here, from storytime to trustee meetings. With
# civic_only set, only the civic ones are kept: trustee and Friends meetings,
# and titles about voting, government and the like. (The libraries' own
# "Civil/Social" label turned out to cover book clubs and chess, so it is not
# used.) Closures are always dropped.

NOT_A_BOARD = re.compile(r"board ?games?|game board|vision boards?|bulletin board|story ?board|"
                         r"skate ?board|surf ?board|snow ?board|key ?board|dart ?board|board ?walk|"
                         r"charcuterie|cutting board|board ?books?|cardboard|white ?board|chalk ?board", re.I)


def libcal_is_civic(title, categories):
    if NOT_A_BOARD.search(title or ""):
        return bool(CIVIC_TITLE.search(NOT_A_BOARD.sub("", title or "")))
    if re.search(r"\bboards?\b|trustee", categories + " " + title, re.I):
        return True
    if re.search(r"friends of the library", categories + " " + title, re.I) and re.search(r"meeting", title, re.I):
        return True
    return bool(CIVIC_TITLE.search(title or ""))


def normalize_libcal(src, rows, tz):
    import html as htmllib
    only = src.get("only_categories")
    skip = re.compile(src["skip_titles"], re.I) if src.get("skip_titles") else None
    counties = src.get("campus_counties", {})
    seen = {}
    for r in rows:
        title = htmllib.unescape(r.get("title") or "").strip()
        cats = r.get("categories") or ""
        names = [c.strip() for c in cats.split(",")]
        if not title or not r.get("startdt") or re.search(r"clos(ed|ure)", cats + " " + title, re.I):
            continue
        if only is not None and not any(n in only for n in names):
            continue
        if src.get("civic_only") and not libcal_is_civic(title, cats):
            continue
        if skip and skip.search(title):
            continue
        all_day = bool(r.get("all_day"))
        start = datetime.strptime(r["startdt"][:16], "%Y-%m-%d %H:%M").replace(tzinfo=tz)
        end = None
        if not all_day and r.get("enddt") and r["enddt"][:10] == r["startdt"][:10]:
            end = datetime.strptime(r["enddt"][:16], "%Y-%m-%d %H:%M").replace(tzinfo=tz)
        campus = (r.get("campus") or "").strip()
        room = htmllib.unescape(r.get("location") or "").strip()
        building = campus if re.search(r"library", campus, re.I) or not campus else f"{campus} Library"
        board = bool(re.search(r"\bboards?\b|trustee", cats + " " + title, re.I))
        e = make_event(
            src, title=title, start=start, end=end, all_day=all_day,
            location=", ".join(p for p in [building if src.get("civic_only") else "", room] if p)
                     or src.get("default_location", ""),
            url=r.get("url") or "", uid=str(r.get("id", "")),
            category=src.get("default_category") or
                     (("hearing" if re.search(r"hearing", title, re.I) else "council") if board else "library"),
            area=src["area"] if board else src.get("campus_areas", {}).get(campus, src["area"]),
        )
        if counties.get(campus) and not board:
            e["county"] = counties[campus]
        # A district lists one board meeting on several branch calendars; keep the fullest.
        key = (e["title"], e["start"])
        if key not in seen or len(e["location"]) > len(seen[key]["location"]):
            seen[key] = e
    return list(seen.values())


def fetch_libcal(src, start_day, end_day, tz):
    import time as clock
    rows = []
    for page in range(1, 41):  # 20 events a page, soonest first
        data = get(f"https://{src['host']}/ajax/calendar/list",
                   {"c": src.get("calendar", -1), "date": "0000-00-00", "perpage": 20, "page": page,
                    "audience": "", "cats": "", "camps": "", "inc": 0}).json()
        batch = data.get("results") or []
        rows.extend(batch)
        if len(batch) < 20 or batch[-1].get("startdt", "")[:10] > end_day.isoformat():
            break
        clock.sleep(0.5)  # be gentle with the library's server
    return normalize_libcal(src, rows, tz)


# --- Library sites on WordPress "Modern Events Calendar": the events feed, page by page ---
# The time is in mec:startHour ("10:30 am" or "All Day"). Kept to civic programs, like LibCal.

def normalize_mec_library(src, xml_text, tz):
    import html as htmllib
    events = []
    for block in re.findall(r"<item>.*?</item>", xml_text, re.S):
        def tag(name):
            m = re.search(rf"<{name}>\s*(?:<!\[CDATA\[)?(.*?)(?:\]\]>)?\s*</{name}>", block, re.S)
            return htmllib.unescape(htmllib.unescape(m.group(1))).strip() if m else ""
        title, day, cats = tag("title"), tag("mec:startDate"), tag("mec:category")
        if not title or not day or re.search(r"\bclosed\b|closure", title, re.I):
            continue
        if not libcal_is_civic(title, cats):
            continue
        clock_ = parse_clock(tag("mec:startHour"))
        end_clock = parse_clock(tag("mec:endHour"))
        d = date.fromisoformat(day)
        branch = re.match(r"^([A-Z][A-Za-z .']+?)\s+[–-]\s+(.+)$", title)
        area = src["area"]
        if branch and branch.group(1) in src.get("branches", []):
            area, title = branch.group(1), branch.group(2)
        board = bool(re.search(r"\bboards?\b|trustee", title, re.I))
        events.append(make_event(
            src, title=title, start=datetime.combine(d, clock_ or time(0, 0), tz),
            end=datetime.combine(d, end_clock, tz) if clock_ and end_clock and tag("mec:endDate") == day else None,
            all_day=clock_ is None, location=tag("mec:location"),
            url=tag("link"), uid=tag("link") or title,
            category=("hearing" if re.search(r"hearing", title, re.I) else "council") if board else "library",
            area=src["area"] if board else area,
        ))
    return events


def fetch_mec_library(src, start_day, end_day, tz):
    import time as clock
    found = {}
    for page in range(1, 16):  # 10 events a page, soonest first
        xml_text = get(src["url"], {"paged": page}).text
        days = re.findall(r"<mec:startDate>(\d{4}-\d{2}-\d{2})</mec:startDate>", xml_text)
        for e in normalize_mec_library(src, xml_text, tz):
            found[e["id"]] = e
        if len(days) < 10 or max(days) > end_day.isoformat():
            break
        clock.sleep(0.5)
    return list(found.values())



# --- The Events Calendar (WordPress) REST API ---

def normalize_tribe(src, rows, tz):
    import html as htmllib
    wanted = set(src.get("categories", []))
    events = []
    for r in rows:
        cats = [c.get("name", "") for c in r.get("categories") or []]
        if wanted and not wanted.intersection(cats):
            continue
        title = htmllib.unescape(r.get("title") or "").strip()
        if src.get("civic_only") and not libcal_is_civic(title, " ".join(cats)):
            continue  # library calendars: board meetings and civic programs only
        all_day = bool(r.get("all_day"))
        start = datetime.strptime(r["start_date"][:16], "%Y-%m-%d %H:%M").replace(tzinfo=tz)
        end = datetime.strptime(r["end_date"][:16], "%Y-%m-%d %H:%M").replace(tzinfo=tz) if r.get("end_date") and not all_day else None
        if end and end.date() != start.date():
            end = None
        venue = r.get("venue") if isinstance(r.get("venue"), dict) else {}
        place = ", ".join(p for p in [htmllib.unescape(venue.get("venue", "") or ""), venue.get("address", "")] if p)
        title = re.sub(r"\s*\(action items?\)\s*$", "", title, flags=re.I)
        events.append(make_event(src, title=title, start=start, end=end, all_day=all_day, location=place,
                                 url=r.get("url", ""), uid=str(r.get("id", "")),
                                 note=""))
    return events


def fetch_tribe(src, start_day, end_day, tz):
    rows, url = [], src["site"].rstrip("/") + "/wp-json/tribe/events/v1/events"
    params = {"per_page": 50, "start_date": start_day.isoformat(), "end_date": end_day.isoformat()}
    for _ in range(10):
        data = get(url, params).json()
        rows.extend(data.get("events", []))
        url, params = data.get("next_rest_url"), None
        if not url:
            break
    return normalize_tribe(src, rows, tz)


# --- evoGov county sites (Bonner, Cassia, Valley): the meetings list as JSON ---

def href_of(fragment, base):
    from urllib.parse import urljoin
    m = re.search(r'href=\\?"([^"\\]+)', fragment or "")
    return urljoin(base, m.group(1)) if m else ""


def normalize_evo(src, rows, tz):
    import html as htmllib
    base = src["site"].rstrip("/") + "/"
    events = []
    for r in rows:
        m = re.match(r"(\d{2}/\d{2}/\d{4})(?:\s*@\s*(\d{1,2}:\d{2}\s*[AP]M))?", r.get("start_date") or "")
        if not m:
            continue
        day = datetime.strptime(m.group(1), "%m/%d/%Y").date()
        clock = None if r.get("is_all_day") else parse_clock(m.group(2) or "")
        place = ", ".join(p for p in [r.get("location") or "", r.get("location_street_address_1") or "",
                                      r.get("location_city") or ""] if p.strip())
        e = make_event(
            src, title=htmllib.unescape(r.get("title") or "").strip(),
            start=datetime.combine(day, clock or time(0, 0), tz), all_day=clock is None,
            location=place, url=href_of(r.get("detail_link"), base),
            agenda_url=href_of((r.get("agenda_links") or [""])[0], base), uid=str(r.get("id", "")),
            note=htmllib.unescape(re.sub(r"<[^>]+>", " ", r.get("description") or "")),
        )
        events.append(e)
    return events


def fetch_evo(src, start_day, end_day, tz):
    rows = get(src["site"].rstrip("/") + "/meetings/get_list",
               {"selected_calendar_ids": ",".join(str(c) for c in src["calendars"]),
                "start_date": start_day.strftime("%m/%d/%Y"), "end_date": end_day.strftime("%m/%d/%Y"),
                "search": "", "sort_order": "date_start", "current_webpage": "meeting"}).json()
    return normalize_evo(src, rows, tz)


# --- Revize county and city sites: the calendar plugin's JSON ---

def normalize_revize(src, rows, tz):
    import html as htmllib
    wanted = src.get("calendars")
    events = []
    for r in rows:
        if wanted and r.get("primary_calendar_name") not in wanted:
            continue
        raw = r.get("start") or ""
        if not raw:
            continue
        all_day = "T" not in raw
        start = datetime.fromisoformat(raw[:19] if not all_day else raw[:10] + "T00:00").replace(tzinfo=tz)
        end_raw = r.get("end") or ""
        end = datetime.fromisoformat(end_raw[:19]).replace(tzinfo=tz) if "T" in end_raw and end_raw[:10] == raw[:10] else None
        url = r.get("url") or ""
        if re.search(r"goo\.gl/maps|google\.com/maps", url):
            url = ""
        events.append(make_event(src, title=htmllib.unescape(r.get("title") or "").strip(), start=start, end=end,
                                 all_day=all_day, location=htmllib.unescape(r.get("location") or ""),
                                 url=url, uid=str(r.get("id", "")) + "|" + raw))
    return events


def fetch_revize(src, start_day, end_day, tz):
    rows = get(src["site"].rstrip("/") + "/_assets_/plugins/revizeCalendar/calendar_data_handler.php",
               {"webspace": src["webspace"], "relative_revize_url": f"//{src['cms']}.revize.com", "protocol": "https:"}).json()
    return normalize_revize(src, rows, tz)


# --- CivicPlus Agenda Center: agendas as they are posted (no meeting time) ---

AC_ROW = re.compile(r'aria-label="Agenda for ([A-Z][a-z]+ \d{1,2}, \d{4})".*?href="(/AgendaCenter/ViewFile/Agenda/[^"]+)"[^>]*>\s*(.*?)\s*</a>', re.S)


def normalize_agendacenter(src, page, tz):
    import html as htmllib
    base = src["site"].rstrip("/")
    panel = src.get("agenda_category", src.get("category"))
    m = re.search(rf'id="category-panel-{panel}"(.*?)(?:id="category-panel-\d+"|$)', page, re.S)
    if not m:
        raise ValueError(f"agenda category {panel} not found")
    clock = parse_clock(src.get("time", "")) if src.get("time") else None
    events = []
    for day, href, title in AC_ROW.findall(m.group(1)):
        d = datetime.strptime(day, "%B %d, %Y").date()
        title = htmllib.unescape(re.sub(r"<[^>]+>", "", title)).strip() or src.get("title", "Commissioners meeting")
        events.append(make_event(src, title=title, start=datetime.combine(d, clock or time(0, 0), tz), all_day=clock is None,
                                 location=src.get("default_location", ""), url=base + "/AgendaCenter",
                                 agenda_url=base + href, uid=href))
    return events


def fetch_agendacenter(src, start_day, end_day, tz):
    return normalize_agendacenter(src, get(src["site"].rstrip("/") + "/AgendaCenter").text, tz)


# --- Canyon County Commissioners' agenda: one page per day ---

CANYON_BLOCK = re.compile(r'Start Time</div>\s*<div class="cell-data">\s*([^<]+)</div>.*?End Time</div>.*?<div class="cell-header">\s*(.*?)\s*</div>\s*<div class="cell-data">\s*(?:<pre>(.*?)</pre>)?', re.S)


def normalize_canyon_day(src, page, day, tz):
    import html as htmllib
    items = []
    for clock, header, body in CANYON_BLOCK.findall(page):
        header = htmllib.unescape(re.sub(r"<[^>]+>", "", header)).strip().rstrip(":")
        if re.match(r"ministerial", header, re.I):
            continue
        items.append((parse_clock(clock), header))
    if not items:
        return []
    first = min(c for c, _ in items if c) if any(c for c, _ in items) else None
    e = make_event(src, title="Board of County Commissioners", start=datetime.combine(day, first or time(0, 0), tz),
                   all_day=first is None, location=src.get("default_location", ""),
                   url=f"{src['site'].rstrip('/')}/Agenda/Index?date={day.isoformat()}", uid=day.isoformat(),
                   category="council")
    add_highlights(e, [h for _, h in items])
    return [e]


def fetch_canyon_agenda(src, start_day, end_day, tz):
    import time as clock
    events = []
    for i in range(src.get("days_ahead", 21)):
        day = start_day + timedelta(days=i)
        if day.weekday() >= 5:
            continue
        events += normalize_canyon_day(src, get(f"{src['site'].rstrip('/')}/Agenda/Index", {"date": day.isoformat()}).text, day, tz)
        clock.sleep(0.5)
    return events


# --- Joomla JEvents "latest events" RSS: titles like "16 Nov 2026 09:00 : Commissioners Meeting" ---

def normalize_jevents(src, xml_text, tz):
    import html as htmllib
    events = []
    for block in re.findall(r"<item>.*?</item>", xml_text, re.S):
        t = re.search(r"<title>(.*?)</title>", block, re.S)
        link = re.search(r"<link>(.*?)</link>", block, re.S)
        m = re.match(r"\s*(\d{1,2} [A-Z][a-z]{2} \d{4})(?:\s+(\d{1,2}:\d{2}))?\s*:\s*(.+)", htmllib.unescape(t.group(1)) if t else "")
        if not m or CLOSURE_TITLE.search(m.group(3)):
            continue
        d = datetime.strptime(m.group(1), "%d %b %Y").date()
        hh, mm = (int(x) for x in m.group(2).split(":")) if m.group(2) else (0, 0)
        events.append(make_event(src, title=m.group(3).strip(), start=datetime.combine(d, time(hh, mm), tz),
                                 all_day=not m.group(2), url=link.group(1).strip() if link else "",
                                 location=src.get("default_location", ""), uid=link.group(1).strip() if link else m.group(3)))
    return events


def fetch_jevents(src, start_day, end_day, tz):
    return normalize_jevents(src, get(src["url"]).text, tz)



# --- CivicPlus "HCMS" (Drupal) county sites: the Upcoming Meetings table ---

def normalize_drupal_meetings(src, page, tz):
    import html as htmllib
    from urllib.parse import urljoin
    events = []
    for row in re.findall(r"<tr>\s*<td headers=\"view-field-smart-date.*?</tr>", page, re.S):
        cells = {k: v for k, v in re.findall(r'headers="view-([\w-]+)-table-column"[^>]*>(.*?)</td>', row, re.S)}
        text = lambda h: " ".join(htmllib.unescape(re.sub(r"<[^>]+>", " ", re.sub(r'<strong class="tablesaw-cell-label".*?</strong>', "", h or "", flags=re.S))).split())
        when = text(cells.get("field-smart-date"))
        m = re.match(r"([A-Z][a-z]{2} \d{1,2}, \d{4})(?:\s*\|\s*(.+))?", when)
        if not m:
            continue
        d = datetime.strptime(m.group(1), "%b %d, %Y").date()
        clock = parse_clock(m.group(2) or "")
        view = re.search(r'href="([^"]+)"', cells.get("view-node", ""))
        agenda = re.search(r'href="([^"]+)"', cells.get("nothing-1", ""))
        events.append(make_event(src, title=text(cells.get("title")) or "Public meeting",
                                 start=datetime.combine(d, clock or time(0, 0), tz), all_day=clock is None,
                                 url=urljoin(src["site"], view.group(1)) if view else src.get("homepage", ""),
                                 agenda_url=htmllib.unescape(agenda.group(1)) if agenda else "",
                                 location=src.get("default_location", ""), uid=view.group(1) if view else when))
    return events


def fetch_drupal_meetings(src, start_day, end_day, tz):
    return normalize_drupal_meetings(src, get(src["site"].rstrip("/") + "/meetings").text, tz)



# --- Portland.gov event listings (the Council Clerk's calendar) ---
# portland.gov/auditor/council-clerk/events lists each council, committee,
# work session and executive session as its own dated page
# (/events/2027/1/6/city-council-meeting), twenty to a page, with the clock
# times in the listing. Holiday breaks show as a "Council Recess" item and
# called-off meetings carry "(Cancelled)" in the title.

PDX_EVENT = re.compile(r'<a[^>]+href="(?P<href>(?:https://www\.portland\.gov)?/[\w/-]*?/events/(?P<y>\d{4})/(?P<m>\d{1,2})/(?P<d>\d{1,2})/[\w-]+)"[^>]*>(?P<title>.*?)</a>', re.S)
PDX_CLOCK = re.compile(r"\b(\d{1,2}:\d{2}\s*[ap]\.?m\.?)", re.I)


def normalize_portland_events(src, page, tz):
    import html as htmllib
    base = "https://www.portland.gov"
    found = list(PDX_EVENT.finditer(page))
    events, seen = [], set()
    for i, m in enumerate(found):
        title = " ".join(htmllib.unescape(re.sub(r"<[^>]+>", " ", m.group("title"))).split())
        href = m.group("href")
        if not title or href in seen:
            continue  # an image link to the same page, or a repeat
        seen.add(href)
        if re.search(r"\brecess\b", title, re.I) and not re.search(r"executive session", title, re.I):
            continue  # a holiday break, not a meeting
        chunk = page[m.end(): found[i + 1].start() if i + 1 < len(found) else len(page)]
        text = " ".join(htmllib.unescape(re.sub(r"<[^>]+>", " ", chunk)).split())
        day = date(int(m.group("y")), int(m.group("m")), int(m.group("d")))
        clocks = [parse_clock(c) for c in PDX_CLOCK.findall(text)]
        clocks = [c for c in clocks if c]
        start = datetime.combine(day, clocks[0] if clocks else time(0, 0), tz)
        end = datetime.combine(day, clocks[1], tz) if len(clocks) > 1 and clocks[1] > clocks[0] else None
        # The listing names the room; the source gives its full address.
        place = src.get("default_location", "") if "City Council Chambers" in text else ""
        tentative = re.search(r"\(tentative\)", title, re.I)
        title = re.sub(r"\s*\(tentative\)\s*", " ", title, flags=re.I).strip()
        note = "Held only if there is enough business; check the agenda the Friday before." if tentative else ""
        events.append(make_event(src, title=title, start=start, end=end, all_day=not clocks,
                                 location=place, url=href if href.startswith("http") else base + href,
                                 note=note, uid=href))
    return events


def fetch_portland_events(src, start_day, end_day, tz):
    url = src.get("url", "https://www.portland.gov/auditor/council-clerk/events")
    events, seen = [], set()
    for n in range(int(src.get("pages", 4))):
        page = get(url, {"page": n} if n else None).text
        batch = [e for e in normalize_portland_events(src, page, tz) if e["id"] not in seen]
        if not batch:
            break
        seen.update(e["id"] for e in batch)
        events += batch
        if max(e["start"][:10] for e in batch) > end_day.isoformat():
            break  # the listing runs in date order, so the rest is past the window
    return events

# --- Metro (Portland region): oregonmetro.gov events, plus Legistar ---
#
# Metro posts every public meeting (the Council, JPACT and MPAC, and its
# advisory and oversight committees such as TPAC, MTAC and the supportive
# housing oversight committee) as a dated event on oregonmetro.gov/events.
# Legistar carries only the Council, JPACT and MPAC, and only once an agenda
# is set, so in December 2026 it showed nothing while Metro's own site listed
# JPACT on Jan. 21 and a dozen committee meetings. This reader takes the
# website's Meetings list and keeps a Legistar copy wherever one exists,
# since that copy has the agenda.

METRO_EVENT = re.compile(r'<a[^>]+href="(?P<href>(?:https://www\.oregonmetro\.gov)?/events/(?P<slug>[\w-]+))"[^>]*>(?P<title>.*?)</a>', re.S)
METRO_DAY = re.compile(r"\b(Jan|Feb|March|April|May|June|July|Aug|Sept?|Oct|Nov|Dec)[a-z]*\.?\s+(\d{1,2}),\s+(\d{4})")
METRO_MONTHS = {"jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6, "jul": 7, "aug": 8,
                "sep": 9, "oct": 10, "nov": 11, "dec": 12}
# "9 a.m. to noon", "7:30 to 9:30 a.m.", "3 to 5 p.m.", "11 a.m. to 1 p.m."
METRO_SPAN = re.compile(r"\b(\d{1,2})(?::(\d{2}))?\s*([ap])?\.?m?\.?\s+to\s+(?:(noon)|(\d{1,2})(?::(\d{2}))?\s*([ap])\.?m\.?)", re.I)
METRO_SKIP_WORDS = {"meeting", "meetings", "committee", "metro", "and", "the", "of", "on", "a", "for"}


def metro_span(day, text, tz):
    m = METRO_SPAN.search(text)
    if not m:
        return None, None
    if m.group(4):
        end_h, end_m, end_ap = 12, 0, "p"
    else:
        end_h, end_m, end_ap = int(m.group(5)), int(m.group(6) or 0), m.group(7).lower()
    end_hour = end_h % 12 + (12 if end_ap == "p" else 0)
    start_h, start_m = int(m.group(1)), int(m.group(2) or 0)
    if m.group(3):
        start_hour = start_h % 12 + (12 if m.group(3).lower() == "p" else 0)
    else:
        # The start shares the end's a.m./p.m. unless that would put it after
        # the end ("11 to 1 p.m." starts at 11 a.m.).
        start_hour = start_h % 12 + (12 if end_ap == "p" else 0)
        if (start_hour, start_m) >= (end_hour, end_m):
            start_hour -= 12
    if not (0 <= start_hour < 24):
        return None, None
    start = datetime.combine(day, time(start_hour, start_m), tz)
    end = datetime.combine(day, time(end_hour, end_m), tz)
    return start, (end if end > start else None)


def normalize_metro_events(src, page, tz):
    """One event per item on oregonmetro.gov's events list. An item's date,
    time, "canceled" mark and type come before its title link, and its
    format and place after it."""
    import html as htmllib
    base = "https://www.oregonmetro.gov"
    found = [m for m in METRO_EVENT.finditer(page) if m.group("slug") != "past"]
    strip = lambda s: " ".join(htmllib.unescape(re.sub(r"<[^>]+>", " ", s)).split())
    events, seen = [], set()
    for i, m in enumerate(found):
        title, href = strip(m.group("title")), m.group("href")
        if not title or href in seen:
            continue
        seen.add(href)
        before = strip(page[found[i - 1].end() if i else 0: m.start()])
        after = strip(page[m.end(): found[i + 1].start() if i + 1 < len(found) else len(page)])
        # The words before this link that belong to this item: everything
        # after the previous item's place, which ends at this item's badge
        # or date.
        mark = re.search(r"(?:\b(?:canceled|cancelled|registration required|postponed)\b\s*)*" + METRO_DAY.pattern, before, re.I)
        own = before[mark.start():] if mark else before
        if src.get("meetings_only", True) and not re.search(r"\bMeetings\b", own):
            continue
        d = METRO_DAY.search(own)
        if not d:
            continue
        day = date(int(d.group(3)), METRO_MONTHS[d.group(1)[:3].lower()], int(d.group(2)))
        start, end = metro_span(day, own[d.end():], tz)
        nxt = METRO_DAY.search(after)
        place_text = after[: nxt.start()] if nxt else after
        place_text = re.sub(r"\b(?:canceled|cancelled|registration required|postponed)\b", "", place_text, flags=re.I)
        place_text = re.sub(r"^\s*(?:Online and in person|In person|Online)\s*", "", place_text).strip()
        online = re.search(r"\bOnline\b", after[: nxt.start()] if nxt else after) is not None
        place = src.get("default_location", "") if place_text == "Metro Regional Center" else place_text
        note = "Online" if online and not place else ("Online and in person" if online else "")
        events.append(make_event(
            src, title=title, start=start or datetime.combine(day, time(0, 0), tz), end=end,
            all_day=start is None, location=place, note=note,
            url=href if href.startswith("http") else base + href, uid=href,
            cancelled=bool(re.search(r"\bcancell?ed\b", own, re.I))))
    return events


def metro_same_meeting(a, b):
    """A website event and a Legistar event are the same meeting when they
    start at the same minute and share a word of the body's name."""
    if a["start"] != b["start"]:
        return False
    words = lambda e: set(re.findall(r"[a-z]+", e["title"].lower())) - METRO_SKIP_WORDS
    wa, wb = words(a), words(b)
    if "jpact" in wa | wb or "mpac" in wa | wb:
        acr = {"jpact": {"joint", "policy", "transportation"}, "mpac": {"policy", "advisory"}}
        for k, v in acr.items():
            if k in wa: wa |= v
            if k in wb: wb |= v
    return bool(wa & wb)


def fetch_metro_events(src, start_day, end_day, tz):
    url = src.get("url", "https://www.oregonmetro.gov/events")
    params = dict(src.get("params") or {"type[226]": "226"})
    site, seen, site_error = [], set(), None
    try:
        for n in range(int(src.get("pages", 8))):
            page = get(url, {**params, **({"page": n} if n else {})}).text
            batch = [e for e in normalize_metro_events(src, page, tz) if e["id"] not in seen]
            if not batch:
                break
            seen.update(e["id"] for e in batch)
            site += batch
            if max(e["start"][:10] for e in batch) > end_day.isoformat():
                break  # the list runs in date order
    except Exception as exc:
        site_error = exc
    site = [e for e in site if start_day.isoformat() <= e["start"][:10] <= end_day.isoformat()]
    legistar, legistar_error = [], None
    if src.get("client"):
        try:
            legistar = fetch_legistar(src, start_day, end_day, tz)
        except Exception as exc:
            legistar_error = exc
    # Either list stands on its own; only both failing is a failure.
    if site_error and (legistar_error or not src.get("client")):
        raise site_error
    for name, exc in (("website", site_error), ("Legistar", legistar_error)):
        if exc:
            print(f"[info] {src['id']}: {name} not read: {exc}", file=sys.stderr)
    kept = [e for e in site if not any(metro_same_meeting(e, l) for l in legistar)]
    return sorted(legistar + kept, key=lambda e: e["start"])


# --- Agendas posted as Word-made PDFs on a list page (Gem County) ---

PDF_DAY = re.compile(r"DATE:\s*(?:Monday|Tuesday|Wednesday|Thursday|Friday|Saturday),\s*([A-Z][a-z]+ \d{1,2}, \d{4})")
PDF_ITEM = re.compile(r"^\s*(\d{1,2}(?::\d{2})?\s*[AP]\.?M\.?|NOON)\s+(.+)$", re.M)
ROUTINE = re.compile(r"^(administrative time|lunch|review agenda|prosecuting attorney matters|public walk-in|"
                     r"consent agenda|minutes|expense claims approval|commissioner room discussion)$", re.I)


def sentence_case(text):
    words = text.split()
    out = [w if re.search(r"\d", w) else w.lower() for w in words]
    return (out[0][:1].upper() + out[0][1:] + " " + " ".join(out[1:])).strip() if out else ""


def normalize_pdf_agenda(src, text, pdf_url, start_day, end_day, tz):
    text = re.sub(r"\s*[–-]\s*ACTION\s+ITEM", "", text)
    days = list(PDF_DAY.finditer(text))
    events = []
    for i, m in enumerate(days):
        d = datetime.strptime(m.group(1), "%B %d, %Y").date()
        if not (start_day <= d <= end_day):
            continue
        body = text[m.end(): days[i + 1].start() if i + 1 < len(days) else len(text)]
        body = body.split("OTHER MEETINGS:")[0]
        items = [(clk, " ".join(what.split())) for clk, what in PDF_ITEM.findall(body)]
        real = [(clk, what) for clk, what in items if not ROUTINE.match(what.strip())]
        if not real:
            continue  # a day of administrative time only
        clock = parse_clock(items[0][0]) or time(9, 0)
        ev = make_event(src, title=src.get("meeting_title", "Board of County Commissioners"),
                        start=datetime.combine(d, clock, tz), url=pdf_url, agenda_url=pdf_url,
                        location=src.get("default_location", ""), category="council", uid=pdf_url + m.group(1))
        add_highlights(ev, [sentence_case(w) for _, w in real])
        events.append(ev)
    return events


def fetch_pdf_agendas(src, start_day, end_day, tz):
    import html as htmllib
    import io
    from urllib.parse import urljoin, quote
    import pypdf
    page = get(src["list_url"]).text
    links = [htmllib.unescape(h) for h in re.findall(r'href\s*=\s*"\s*([^"]+?\.pdf)(?:\?[^"]*)?"', page, re.I)
             if re.search(src.get("link_match", "Agenda"), h, re.I)]
    events = []
    for href in links[: src.get("recent", 3)]:
        # Revize pages set <base> to the site root, so bare file names live there.
        base = re.search(r"""<base[^>]*href=["']([^"']+)""", page, re.I)
        url = urljoin(base.group(1) if base else urljoin(src["list_url"], "/"), quote(href, safe="/:"))
        reader = pypdf.PdfReader(io.BytesIO(get(url).content))
        text = "\n".join(pg.extract_text() or "" for pg in reader.pages)
        events += normalize_pdf_agenda(src, text, url, start_day, end_day, tz)
    return events


# --- Daily agenda PDFs listed on one page (Twin Falls County) ---

DAILY_AGENDA_LINK = re.compile(r'href="([^"]*/(?:Monday|Tuesday|Wednesday|Thursday|Friday)-(\d{1,2})\.(\d{1,2})\.(\d{2})[^"/]*\.pdf)"', re.I)
AGENDA_CLOCK = re.compile(r"^\s*(\d{1,2}):(\d{2})\s*([ap])\.?m\.?", re.I)


def normalize_daily_agenda(src, text, day, url, tz):
    """One commissioners' agenda for one day. Many days only list commissioners
    attending other groups' meetings; a meeting is listed only when the agenda
    has action items (marked **), which are the county's own business."""
    items, first = [], None
    for raw in text.splitlines():
        line = " ".join(raw.split())
        if "**" not in line or re.search(r"Items marked with|^\*\*ACTION ITEM\*\*$|called\.\s*\*\*ACTION ITEM", line, re.I):
            continue
        clock = AGENDA_CLOCK.match(line)
        if clock and first is None:
            first = _clock(clock.group(1), clock.group(2), clock.group(3) + "m")
        item = AGENDA_CLOCK.sub("", line).replace("**", "").strip(" .-")
        if item:
            items.append(item)
    if not items:
        return []
    ev = make_event(src, title=src.get("meeting_title", "Board of County Commissioners"),
                    start=datetime.combine(day, first or time(0, 0), tz), all_day=first is None,
                    location=src.get("default_location", ""), url=src.get("homepage", url), agenda_url=url,
                    uid=f"agenda-{day.isoformat()}")
    ev["highlights"] = items[:6]
    return [ev]


def fetch_daily_agendas(src, start_day, end_day, tz):
    import io
    import pypdf
    page = get(src["list_url"]).text
    events, seen = [], set()
    for href, mo, dy, yr in DAILY_AGENDA_LINK.findall(page):
        try:
            day = date(2000 + int(yr), int(mo), int(dy))
        except ValueError:
            continue
        if not start_day <= day <= end_day or day in seen:
            continue
        seen.add(day)
        url = urljoin(src["list_url"], href)
        reader = pypdf.PdfReader(io.BytesIO(get(url).content))
        text = "\n".join(pg.extract_text() or "" for pg in reader.pages)
        events += normalize_daily_agenda(src, text, day, url, tz)
    return events


# --- Tyler Meeting Manager calendars (Bonneville County) ---

def normalize_tyler_mm(src, items, tz):
    """Meetings from a Tyler Meeting Manager calendar. Only the meeting types the
    source lists are kept (a county may also post closures and notices of a
    commissioner attending someone else's meeting). Types listed under
    agenda_only show up only once an agenda is posted, which keeps a daily
    "administrative business" placeholder off the calendar."""
    import html as htmllib
    keep = {int(t) for t in src.get("meeting_types", [])}
    agenda_only = {int(t) for t in src.get("agenda_only", [])}
    page = src.get("homepage", "")
    events = []
    for m in items:
        kind = m.get("meetingTypeId")
        if keep and kind not in keep:
            continue
        topics = [t for t in (m.get("agendaItemTitles") or []) if t]
        if kind in agenda_only and not topics:
            continue
        try:
            day = datetime.strptime((m.get("actualStartDate") or "")[:10], "%Y-%m-%d").date()
        except ValueError:
            continue
        def clock(value):
            mt = re.match(r"\s*(\d{1,2}):(\d{2})\s*([AP]M)", value or "", re.I)
            return _clock(*mt.groups()) if mt else None
        st, en = clock(m.get("startTime")), clock(m.get("endTime"))
        start = datetime.combine(day, st or time(0, 0), tz)
        end = datetime.combine(day, en, tz) if st and en and en > st else None
        title = " ".join(htmllib.unescape(m.get("meetingTitle") or m.get("meetingTypeName") or "").split())
        if m.get("canceled"):
            title += " - CANCELLED"
        ev = make_event(src, title=title, start=start, end=end, all_day=st is None,
                        location=" ".join((m.get("location") or "").split()) or src.get("default_location", ""),
                        url=page, uid=f"tyler-{m.get('id')}")
        if topics:
            ev["highlights"] = [" ".join(htmllib.unescape(t).split()) for t in topics[:6]]
        events.append(ev)
    return events


def fetch_tyler_mm(src, start_day, end_day, tz):
    import requests
    url = src["api"].rstrip("/") + "/meetingInformation/getMeetingInformationByDate"
    robots_gate(url)
    resp = requests.post(url, json={"startDate": start_day.strftime("%m/%d/%Y"), "endDate": end_day.strftime("%m/%d/%Y"),
                                    "meetingTypeIds": []}, headers={"User-Agent": UA}, timeout=TIMEOUT)
    resp.raise_for_status()
    return normalize_tyler_mm(src, resp.json(), tz)


# --- "Next meeting" notice on a county page (Lewis County, DNN) ---

def normalize_next_meeting(src, page, page_url, tz):
    import html as htmllib
    text = " ".join(htmllib.unescape(re.sub(r"<[^>]+>", " ", re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", page, flags=re.S | re.I))).split())
    events = []
    for m in re.finditer(r"(?:Monday|Tuesday|Wednesday|Thursday|Friday),\s*([A-Z][a-z]+ \d{1,2}, \d{4})\s*-\s*([A-Z][A-Za-z ]{3,60}?)(?=\s+(?:Agenda|Public|Lewis|BOARD|Notices|$))", text):
        d = datetime.strptime(m.group(1), "%B %d, %Y").date()
        kind = m.group(2).strip()
        ev = make_event(src, title=f"{src.get('meeting_title', 'Board of County Commissioners')} ({kind})",
                        start=datetime.combine(d, time(0, 0), tz), all_day=True, url=page_url,
                        location=src.get("default_location", ""), category="council", uid=m.group(1) + kind)
        if "coming soon" not in text.lower():
            ev["agenda_url"] = page_url
        events.append(ev)
    return events


def fetch_next_meeting(src, start_day, end_day, tz):
    return [e for e in normalize_next_meeting(src, get(src["page"]).text, src["page"], tz)
            if start_day.isoformat() <= e["start"][:10] <= end_day.isoformat()]



# --- Ada County commissioners: daily agenda PDFs in the county file browser ---

ADA_FILE = re.compile(r'"filterPath":\s*"([^"]*)",\s*"hasChild":\s*\w+,\s*"id":\s*"\d+",\s*"isFile":\s*true,\s*"name":\s*"([^"]+\.pdf)"')
ADA_ITEM = re.compile(r"(\d{1,2}:\d{2}\s*[AP]M)\s*•\s*(.*?)(?=\d{1,2}:\d{2}\s*[AP]M\s*•|V\.\s*ADJOURNMENT|$)", re.S)
ADA_SEPARATE = {"open business": "Open_Business", "emergency medical": "EMS_Dist", "public hearing": "Public_Hearing"}


def ada_doc_url(src, path):
    from urllib.parse import urlencode
    return src["browse"].split("?")[0] + "Home/OpenDocument?" + urlencode({"papp": src["papp"], "doc": path, "puid": "null"})


def normalize_ada_daily(src, text, day, files, tz):
    """files: {name: url} for the same date. Lists only items the agenda marks with * (public, streamed)."""
    flat = " ".join(text.split())
    events = []
    for clock, body in ADA_ITEM.findall(flat):
        if "*" not in body:
            continue
        title = re.sub(r"\(see separate agenda\)|\*", "", body)
        title = " ".join(title.split()).strip(" -–")
        hearing = title.lower().startswith("public hearing")
        if hearing:
            title = "Public Hearing"
        key = next((v for k, v in ADA_SEPARATE.items() if k in title.lower()), None)
        agenda = next((u for n, u in files.items() if key and key.lower() in n.lower() and "audio" not in n.lower()), "")
        ev = make_event(src, title=f"Board of County Commissioners: {title}" if not title.lower().startswith("board") else title,
                        start=datetime.combine(day, parse_clock(clock), tz), url=agenda or src["homepage"], agenda_url=agenda,
                        location=src["hearing_location"] if hearing else src.get("default_location", ""),
                        category="council", uid=f"{day}{title}")
        ev["_agenda_doc"] = agenda
        events.append(ev)
    return events


HEARING_ITEM = re.compile(r"(?:^|\s)\d{1,2}\.\s+[\w-]+(?:\s*-\s*[\w-]+)*,\s*[^:]{2,80}:\s*(.+?\.)", re.S)


def fetch_ada_agendas(src, start_day, end_day, tz):
    import html as htmllib
    import io
    import pypdf
    page = get(src["browse"]).text
    by_day = {}
    for folder, name in ADA_FILE.findall(page):
        m = re.match(r"(\d{2})-(\d{2})-(\d{2})_", name)
        if not m:
            continue
        d = date(2000 + int(m.group(3)), int(m.group(1)), int(m.group(2)))
        if start_day <= d <= end_day:
            path = htmllib.unescape(folder).replace("\\\\", "\\") + name
            by_day.setdefault(d, {})[name] = ada_doc_url(src, path)
    pdf_text = lambda u: "\n".join(pg.extract_text() or "" for pg in pypdf.PdfReader(io.BytesIO(get(u).content)).pages)
    events = []
    for d, files in sorted(by_day.items()):
        daily = next((u for n, u in files.items() if "_daily" in n.lower()), None)
        if not daily:
            continue
        for ev in normalize_ada_daily(src, pdf_text(daily), d, files, tz):
            doc = ev.pop("_agenda_doc")
            if doc and "public_hearing" in doc.lower():
                items = [" ".join(x.split()) for x in HEARING_ITEM.findall(" ".join(pdf_text(doc).split()))]
                add_highlights(ev, items)
            events.append(ev)
    return events



# --- eScribe meeting portals ---

ESCRIBE_ITEM = re.compile(r'class="AgendaItemTitle[^"]*"[^>]*>([\s\S]{0,600}?)</div>')


def escribe_items(page):
    import html as htmllib
    cells = [" ".join(htmllib.unescape(re.sub(r"<[^>]+>", " ", c)).split()) for c in ESCRIBE_ITEM.findall(page)]
    return [cells[i + 1] for i in range(len(cells) - 1) if re.fullmatch(r"\d+\.\d+(\.\d+)?", cells[i])]


def normalize_escribe(src, rows, tz):
    import html as htmllib
    from urllib.parse import urljoin
    skip = re.compile(src["skip_meetings"], re.I) if src.get("skip_meetings") else None
    events = []
    for r in rows:
        name = htmllib.unescape(r.get("MeetingName") or "").strip()
        if skip and skip.search(name):
            continue
        start = datetime.strptime(r["StartDate"][:16], "%Y/%m/%d %H:%M").replace(tzinfo=tz)
        end = datetime.strptime(r["EndDate"][:16], "%Y/%m/%d %H:%M").replace(tzinfo=tz) if r.get("EndDate") else None
        docs = r.get("MeetingDocumentLink") or []
        agenda = next((d["Url"] for d in docs if d.get("Type") == "Agenda" and d.get("Format") == "HTML"), "") or \
            next((d["Url"] for d in docs if d.get("Type") in ("Agenda", "AgendaCover")), "")
        cancelled = any("cancel" in (d.get("Title") or "").lower() for d in docs)
        ev = make_event(src, title=name, start=start, end=end if end and end > start else None,
                        location=r.get("Location") or "", url=r.get("Url") or (urljoin(src["site"], agenda) if agenda else src.get("homepage", src["site"])),
                        agenda_url=urljoin(src["site"], agenda) if agenda else "", uid=r.get("ID", ""), cancelled=cancelled)
        ev["_escribe_agenda"] = urljoin(src["site"], agenda) if "Meeting.aspx" in agenda else ""
        events.append(ev)
    return events


def fetch_escribe(src, start_day, end_day, tz):
    import requests
    robots_gate(src["site"].rstrip("/") + "/MeetingsCalendarView.aspx/GetCalendarMeetings")
    resp = requests.post(src["site"].rstrip("/") + "/MeetingsCalendarView.aspx/GetCalendarMeetings",
                         json={"calendarStartDate": start_day.isoformat(), "calendarEndDate": end_day.isoformat()},
                         headers={"User-Agent": UA}, timeout=TIMEOUT)
    resp.raise_for_status()
    events = normalize_escribe(src, resp.json().get("d", []), tz)
    for ev in events:
        page = ev.pop("_escribe_agenda")
        if page and soon(ev, start_day) and not ev["cancelled"]:
            try:
                add_highlights(ev, escribe_items(get(page).text))
            except Exception as exc:
                print(f"[info] {src['id']}: agenda not read: {exc}", file=sys.stderr)
    return events



# --- Simbli (eBOARDsolutions) school board meeting listings ---

SIMBLI_ROW = re.compile(r"(\d{2}/\d{2}/\d{4})\s*-\s*(\d{1,2}:\d{2}\s*[AP]M)\s+(.+?)\s+(?:Published|UnPublished)\s")


def normalize_simbli(src, page, start_day, end_day, tz):
    import html as htmllib
    text = " ".join(htmllib.unescape(re.sub(r"<[^>]+>", " ", re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", page, flags=re.S | re.I))).split())
    skip = re.compile(src.get("skip_titles", r"notice of (a )?quorum"), re.I)
    events, seen = [], set()
    for day_s, clock, title in SIMBLI_ROW.findall(text):
        d = datetime.strptime(day_s, "%m/%d/%Y").date()
        if not (start_day <= d <= end_day) or skip.search(title) or (day_s, title) in seen:
            continue
        seen.add((day_s, title))
        events.append(make_event(src, title=title.strip(), start=datetime.combine(d, parse_clock(clock), tz),
                                 url=src["listing"], location=src.get("default_location", ""), category="school",
                                 uid=day_s + title))
    return events


def fetch_simbli(src, start_day, end_day, tz):
    return normalize_simbli(src, get(src["listing"]).text, start_day, end_day, tz)



# --- A "meeting notice" page listing the next meetings as Date/Time/Location blocks ---

NOTICE_BLOCK = re.compile(r"([A-Z][A-Z &/-]{4,60}?)\s+Date:\s*([A-Z][a-z]+ \d{1,2}, \d{4})\s+Time:\s*(\d{1,2}:\d{2}\s*[AP]\.?M\.?)\s+Location:\s*(.{3,120}?)\s+Agenda")


def normalize_notice_page(src, page, tz):
    import html as htmllib
    from urllib.parse import urljoin
    body = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", page, flags=re.S | re.I)
    text = " ".join(htmllib.unescape(re.sub(r"<[^>]+>", " ", body)).split())
    agendas = [urljoin(src["page"], htmllib.unescape(h)) for h, label in re.findall(r'href="([^"]+)"[^>]*>\s*(?:<[^>]+>\s*)*([^<]{2,40})<', body)
               if label.strip().lower() == "agenda"]
    events = []
    for i, (kind, day, clock, place) in enumerate(NOTICE_BLOCK.findall(text)):
        d = datetime.strptime(day, "%B %d, %Y").date()
        title = f"{src.get('meeting_title', 'Board of Trustees')}: {kind.strip().title()}"
        events.append(make_event(src, title=title, start=datetime.combine(d, parse_clock(clock), tz), url=src["page"],
                                 agenda_url=agendas[i] if i < len(agendas) else "", location=place.strip(),
                                 category=source_category(src), uid=day + kind))
    return events


def fetch_notice_page(src, start_day, end_day, tz):
    return [e for e in normalize_notice_page(src, get(src["page"]).text, tz)
            if start_day.isoformat() <= e["start"][:10] <= end_day.isoformat()]



# --- Oregon Legislature: its public OData service (OLIS) ---
# CommitteeMeetings gives each meeting's committee, time, room and agenda;
# CommitteeAgendaItems gives what's on it (bills and informational items);
# Committees gives the committee's full name. Everything here is public data
# the Legislature publishes for reuse.

OLIS_API = "https://api.oregonlegislature.gov/odata/odataservice.svc"
OLIS = "https://olis.oregonlegislature.gov/liz"


def olis_rows(entity, flt):
    rows, url, params = [], f"{OLIS_API}/{entity}", {"$format": "json", "$filter": flt}
    for _ in range(20):  # follow paging, with a hard stop
        data = get(url, params).json()
        rows.extend(data.get("value", []))
        url, params = data.get("odata.nextLink") or data.get("@odata.nextLink"), None
        if not url:
            break
        if not url.startswith("http"):
            url = f"{OLIS_API}/{url}"
    return rows


def committee_title(c, code):
    if not c:
        return f"Legislative committee {code}"
    kind = " ".join((c.get("CommitteeType") or "").split())
    name = " ".join((c.get("CommitteeName") or "").split())
    if kind and not kind.lower().endswith((" on", " of")):
        kind += ":"
    return " ".join(p for p in [kind, name] if p).replace(" On ", " on ") or code


# Notes the Legislature prints on most agendas; they aren't what's being decided.
OLIS_BOILERPLATE = re.compile(r"^(invited speakers? only|public testimony( will be)? (accepted|taken)|"
                              r"for information about language access|meeting materials|subject to change|"
                              r"times? (are|is) approximate)", re.I)


def olis_item(i):
    """One agenda line: 'HB 2001: Public Hearing' or the item's own words."""
    import html as htmllib
    note = " ".join(htmllib.unescape(re.sub(r"<[^>]+>", " ", i.get("Comments") or "")).split())
    if i.get("MeasurePrefix") and i.get("MeasureNumber"):
        bill = f"{i['MeasurePrefix'].strip()} {i['MeasureNumber']}"
        kind = (i.get("MeetingType") or "").strip()
        return f"{bill}: {kind}" + (f" ({note[:120]})" if note and len(note) < 120 else "")
    if i.get("ExecutiveAppointee"):
        return f"Appointment: {i['ExecutiveAppointee']}" + (f", {i['BoardName']}" if i.get("BoardName") else "")
    return "" if OLIS_BOILERPLATE.search(note) else note


def normalize_oregon_legislature(src, meetings, committees, items, tz):
    events = []
    for m in meetings:
        raw = (m.get("MeetingDate") or "")[:19]
        if not raw:
            continue
        start = datetime.fromisoformat(raw).replace(tzinfo=tz)
        code, session = m.get("CommitteeCode", ""), m.get("SessionKey", "")
        mine = sorted((i for i in items if i.get("CommitteCode", i.get("CommitteeCode")) == code
                       and (i.get("MeetingDate") or "")[:16] == raw[:16]), key=lambda i: i.get("PrintOrder") or 0)
        status = (m.get("MeetingStatus") or "")
        location = " ".join((m.get("Location") or "").split())
        if re.fullmatch(r"[HS]R [A-Z0-9]+", location):
            location = f"Oregon State Capitol, Hearing Room {location[3:]}"
        events.append(make_event(
            src, title=committee_title(committees.get((session, code)), code), start=start,
            location=location,
            url=f"{OLIS}/{session}/Committees/{code}/Overview",
            agenda_url=m.get("AgendaUrl") or "",
            uid=m.get("MeetingGuid") or f"{code}|{raw}",
            cancelled=bool(re.search(r"cancel", status, re.I)),
        ))
        events[-1]["_items"] = [t for t in (olis_item(i) for i in mine) if t and not BILL_LINE.match(t)]
        bills, seen = [], set()
        for i in mine:
            if i.get("MeasurePrefix") and i.get("MeasureNumber"):
                bid = f"{i['MeasurePrefix'].strip()} {i['MeasureNumber']}"
                if bid not in seen:
                    seen.add(bid)
                    bills.append({"id": bid, "kind": " ".join((i.get("MeetingType") or "").split()), "session": session})
        if bills:
            events[-1]["bills"] = bills
    return events


BILL_LINE = re.compile(r"^[A-Z]{2,4} \d+: ")


def olis_catchlines(bills):
    """Each bill's one-line description (OLIS 'CatchLine'), read a few at a time."""
    out, keys = {}, sorted({(b["session"], b["id"]) for b in bills})
    for n in range(0, len(keys), 12):
        chunk = keys[n:n + 12]
        flt = " or ".join(f"(SessionKey eq '{s}' and MeasurePrefix eq '{i.split()[0]}' and MeasureNumber eq {i.split()[1]})"
                          for s, i in chunk)
        for r in olis_rows("Measures", flt):
            out[(r.get("SessionKey"), f"{(r.get('MeasurePrefix') or '').strip()} {r.get('MeasureNumber')}")] = \
                " ".join((r.get("CatchLine") or "").split())
    return out


def fetch_oregon_legislature(src, start_day, end_day, tz):
    window = (f"MeetingDate ge datetime'{start_day.isoformat()}T00:00:00' and "
              f"MeetingDate le datetime'{end_day.isoformat()}T23:59:59'")
    meetings = olis_rows("CommitteeMeetings", window)
    sessions = sorted({m.get("SessionKey") for m in meetings if m.get("SessionKey")})
    committees = {}
    for key in sessions:
        for c in olis_rows("Committees", f"SessionKey eq '{key}'"):
            committees[(key, c.get("CommitteeCode"))] = c
    try:
        items = olis_rows("CommitteeAgendaItems", window)
    except Exception as exc:
        print(f"[info] {src['id']}: agenda items not read: {exc}", file=sys.stderr)
        items = []
    events = normalize_oregon_legislature(src, meetings, committees, items, tz)
    every = [b for e in events for b in e.get("bills", [])]
    if every:
        try:
            about = olis_catchlines(every)
        except Exception as exc:
            print(f"[info] {src['id']}: bill descriptions not read: {exc}", file=sys.stderr)
            about = {}
        for b in every:
            b["about"] = about.get((b["session"], b["id"]), "")
    for e in events:
        if soon(e, start_day):
            add_highlights(e, e["_items"])
        tag_legislature(e)
    return events


WSL = "https://wslwebservices.leg.wa.gov/CommitteeMeetingService.asmx"


def wsl_text(node, name):
    for child in node.iter():
        if local(child.tag) == name:
            return (child.text or "").strip()
    return ""


def normalize_wsl_meetings(src, xml_text, tz):
    import xml.etree.ElementTree as ET
    events = []
    for m in ET.fromstring(xml_text).iter():
        if local(m.tag) != "CommitteeMeeting":
            continue
        names = []
        for c in m.iter():
            if local(c.tag) != "Committee":
                continue
            name, agency = wsl_text(c, "Name"), wsl_text(c, "Agency")
            names.append(f"{agency} {name}" if agency in ("House", "Senate") and not name.startswith(agency) else name)
        raw = wsl_text(m, "Date")
        if not raw:
            continue
        start = datetime.fromisoformat(raw[:19]).replace(tzinfo=tz)
        agenda = wsl_text(m, "AgendaId")
        room, building = wsl_text(m, "Room"), wsl_text(m, "Building")
        # Committees sometimes meet away from the Capitol (a convention center,
        # a community college). Only add "Olympia" for Capitol campus buildings.
        on_campus = not building or re.search(r"cherberg|o'brien|o.brien|legislative building|pritchard|newhouse|capitol", building, re.I)
        place = ", ".join(p for p in [room, building, "Olympia" if on_campus else ""] if p)
        title = " and ".join(n for n in names if n) or "Legislative committee meeting"
        if wsl_text(m, "CommitteeType") and wsl_text(m, "CommitteeType") != "Full Committee":
            title += f" ({wsl_text(m, 'CommitteeType')})"
        e = make_event(
            src, title=title, start=start, location=place,
            url=f"https://app.leg.wa.gov/committeeschedules/Home/Agenda/{agenda}" if agenda else src["homepage"],
            note=wsl_text(m, "Notes"), uid=agenda or title,
            category="legislature", cancelled=wsl_text(m, "Cancelled").lower() == "true",
        )
        e["_agenda"] = agenda
        events.append(e)
    return events


def wsl_items(xml_text):
    """Agenda items as 'Public hearing: HB 1234 – Concerning ...' or plain work-session topics."""
    import xml.etree.ElementTree as ET
    out, hearing, bills = [], False, []
    for i in ET.fromstring(xml_text).iter():
        if local(i.tag) != "CommitteeMeetingItem":
            continue
        desc = wsl_text(i, "ItemDescription").rstrip(".")
        bill = wsl_text(i, "BillId")
        kind = wsl_text(i, "HearingTypeDescription")
        hearing = hearing or kind.lower().startswith("public hearing")
        text = f"{bill} – {desc}" if bill else desc
        if kind and kind.lower() not in ("work session", "agenda", "other"):
            text = f"{kind}: {text}"
        out.append(text)
        if bill and not any(b["id"] == bill for b in bills):
            bills.append({"id": bill, "about": desc[:160], "kind": kind})
    return out, hearing, bills


TOPIC_WORDS = [
    ("justice", r"crim|justice|judiciary|public safety|community safety|sentenc|prison|\bjails?\b|correction|police|law enforcement|firearm|weapon|offender|felon|incarcerat|\bcourts?\b|judge|judicial|juvenile|parole|probation|reentry|\bbail\b|prosecut|public defense|victim|impaired driving|controlled substance|restitution|community custody|clemency|pardon|detention|warrant|legal financial obligation"),
    ("housing", r"housing|homeless|tenant|landlord|\brent|evict|zoning|dwelling|mobile home|manufactured home|condominium|residential"),
    ("education", r"school|student|teacher|educat|college|universit|tuition|early learning|child care|childcare|apprentice|higher ed|postsecondary"),
    ("health", r"health|medical|hospital|behavioral|\bmental|substance use|opioid|fentanyl|medicaid|pharma|prescription|nurs|physician|long-term care|long term care|dental|disease|vaccin|overdose"),
    ("elections", r"election|ballot|\bvot|campaign|redistrict|initiative|referend|public records|open public meeting|state government|ethics|lobby|secretary of state|civic"),
    ("environment", r"environment|climate|energy|electric|utilit|carbon|emission|pollut|water|salmon|wildlife|\bfish|forest|wildfire|solar|nuclear|data center|recycl|waste|agricultur|\bfarm|livestock|pesticide|natural resource|orca|shoreline|parks?\b"),
    ("transportation", r"transport|highway|\broads?\b|vehicle|driver|transit|ferr|\brail|bicycl|traffic|\btoll|aviation|airport|freight"),
    ("budget", r"\btax|budget|appropriat|revenue|fiscal|\bbonds?\b|\blevy|levies|capital budget|ways (?:&|and) means|(?<!campaign )finance|pension|retire"),
    ("labor", r"worker|employ|wage|labor|union|collective bargain|paid leave|paid family|unemployment|workplace|overtime"),
    ("families", r"child|famil|foster|human services|food assistance|disabilit|senior|aging|veteran|domestic violence|public assistance|poverty"),
    ("tribes", r"tribe|tribal|\bindian|native american|indigenous"),
    ("business", r"consumer|business|commerce|insurance|\bbank|financial|privacy|artificial intelligence|technology|broadband|cannabis|liquor|gambling|\bdata\b|trade|economic development|small business"),
    ("local", r"\bcount(?:y|ies)\b|\bcit(?:y|ies)\b|municipal|port district|special district|local government|annexation"),
]
TOPIC_RE = [(k, re.compile(r, re.I)) for k, r in TOPIC_WORDS]
# Committees that weigh the cost of nearly everything shouldn't tag every
# bill they hear as a budget bill.
FISCAL_COMMITTEE = re.compile(r"appropriations|ways (?:&|and) means|\bfinance\b|capital budget", re.I)


def topics_for(text):
    return [k for k, r in TOPIC_RE if r.search(text or "")]


def tag_legislature(e):
    """Topic keys on the meeting and on each of its bills."""
    committee = re.sub(r"\(.*?\)", "", e["title"])
    from_committee = topics_for(committee)
    found = list(from_committee)
    for b in e.get("bills", []):
        own = topics_for(b.get("about", ""))
        b["topics"] = own or ([] if FISCAL_COMMITTEE.search(committee) else from_committee)
        found += b["topics"]
    for h in e.get("highlights", []):
        found += topics_for(h)
    keys = [k for k, _ in TOPIC_WORDS]
    e["topics"] = sorted(set(found), key=keys.index)
    return e



# --- Granicus agenda feeds and Apptegy school sites (ported from CivicsWA) ---

def fetch_wsl_committees(src, start_day, end_day, tz):
    xml_text = get(f"{WSL}/GetCommitteeMeetings",
                   {"beginDate": start_day.isoformat(), "endDate": end_day.isoformat()}).text
    events = normalize_wsl_meetings(src, xml_text, tz)
    for e in events:
        if e["cancelled"] or not soon(e, start_day) or not e.get("_agenda"):
            continue
        try:
            items, hearing, bills = wsl_items(get(f"{WSL}/GetCommitteeMeetingItems", {"agendaId": e["_agenda"]}).text)
        except Exception as exc:
            print(f"[info] legislature: no items for {e['_agenda']}: {exc}", file=sys.stderr)
            continue
        add_highlights(e, items)
        if bills:
            # Every bill on the agenda, so people can search for theirs.
            e["bills"] = bills[:40]
        if hearing:
            e["note"] = ("This meeting includes a public hearing. You can sign in, send written "
                         "testimony or sign up to testify remotely through the Legislature's "
                         "Committee Sign-In page.")
    for e in events:
        tag_legislature(e)
    return events


GRANICUS_TITLE = re.compile(r"^(?P<name>.*?)\s*[-–]\s*(?P<date>[A-Z][a-z]{2,8}\.? \d{1,2},? \d{4})(?:\s+(?P<clock>\d{1,2}:\d{2}\s*[AaPp]\.?[Mm]\.?))?\s*$")


def granicus_parts(item, tz):
    """Granicus writes pubDate's hour on a 12-hour clock with no AM or PM
    (a 5:30 p.m. meeting reads 05:30), so prefer <gran:pubDateParts>, whose
    yr/mo/day/hr/min attributes are the meeting's local 24-hour time."""
    for child in item:
        if local(child.tag) == "pubDateParts":
            a = child.attrib
            try:
                return datetime(int(a["yr"]), int(a["mo"]), int(a["day"]),
                                int(a.get("hr", 0)), int(a.get("min", 0)), tzinfo=tz)
            except (KeyError, ValueError):
                return None
    return None


def normalize_granicus(src, xml_text, tz):
    import html as htmllib
    from email.utils import parsedate_to_datetime
    events = []
    for item in rss_items(xml_text):
        f = fields(item)
        title = htmllib.unescape(f.get("title", "")).strip()
        m = GRANICUS_TITLE.match(title)
        when = granicus_parts(item, tz)
        if when is None and f.get("pubDate"):
            try:
                when = parsedate_to_datetime(f["pubDate"]).astimezone(tz)
            except (TypeError, ValueError):
                when = None
        if m:
            day = datetime.strptime(m.group("date").replace(".", "").replace(",", ""), "%b %d %Y" if len(m.group("date").split()[0].rstrip(".")) == 3 else "%B %d %Y").date()
            clock = parse_clock(m.group("clock")) if m.group("clock") else (when.time() if when and when.date() == day and when.time() != time(0, 0) else None)
            name = m.group("name")
        elif when:
            day, clock, name = when.date(), (when.time() if when.time() != time(0, 0) else None), title
        else:
            continue
        events.append(make_event(
            src, title=name, start=datetime.combine(day, clock or time(0, 0), tz), all_day=clock is None,
            url=f.get("link", ""), uid=f.get("guid") or f.get("link") or title,
        ))
    return events


def fetch_granicus(src, start_day, end_day, tz):
    xml_text = get(f"https://{src['tenant']}.granicus.com/ViewPublisherRSS.php",
                   {"view_id": src["view_id"], "mode": "agendas"}).text
    return [e for e in normalize_granicus(src, xml_text, tz)
            if start_day <= datetime.fromisoformat(e["start"]).date() <= end_day]


# --- Apptegy (Thrillshare) school district sites ---
# District calendars mix school events with board meetings, so sources keep
# only the titles their "include" pattern matches.

def normalize_apptegy(src, payload, tz):
    events = []
    for r in payload.get("events") or []:
        try:
            start = datetime.strptime(r["formatted_start"], "%Y-%m-%d %H:%M:%S").replace(tzinfo=tz)
            end = datetime.strptime(r["formatted_end"], "%Y-%m-%d %H:%M:%S").replace(tzinfo=tz) if r.get("formatted_end") else None
        except (KeyError, TypeError, ValueError):
            continue
        all_day = bool(r.get("all_day"))
        events.append(make_event(
            src, title=r.get("title") or "", start=start, end=None if all_day or end == start else end,
            all_day=all_day, location=r.get("venue") or r.get("address") or "",
            url=src.get("homepage", ""), uid=f"apptegy-{r.get('id')}-{r.get('formatted_start')}",
        ))
    return events


def fetch_apptegy(src, start_day, end_day, tz):
    events, seen = [], set()
    for page in range(1, 9):
        payload = get(f"https://thrillshare-cmsv2.services.thrillshare.com/api/v4/o/{src['org']}/cms/events",
                      {"locale": "en", "page_no": page}).json()
        batch = normalize_apptegy(src, payload, tz)
        if not batch:
            break
        for e in batch:
            day = datetime.fromisoformat(e["start"]).date()
            if e["id"] not in seen and start_day <= day <= end_day:
                seen.add(e["id"])
                events.append(e)
        if datetime.fromisoformat(batch[-1]["start"]).date() > end_day:
            break
    return events


LEG_ARTICLE = re.compile(r"<article id='mc_calendar_\d+_(\d+)-calendar.*?</article>", re.S)
LEG_BILL = re.compile(r"^\s*((?:H|S|HCR|SCR|HJM|SJM|HJR|SJR|HR|SR|RS)\s?\d{1,5}[A-Z]?(?:aa+)?)\s+(.{6,160}?)\s*$", re.M)


def legislature_links(page):
    import html as htmllib
    out = {}
    for m in LEG_ARTICLE.finditer(page):
        block = m.group(0)
        agenda = re.search(r'href="([^"]+\.pdf)"[^>]*>\s*Agenda', block)
        info = re.search(r'href="([^"]+)"[^>]*>\s*Committee Information', block)
        out[m.group(1)] = (htmllib.unescape(agenda.group(1)) if agenda else "", htmllib.unescape(info.group(1)) if info else "")
    return out


def legislature_bills(text):
    """Bill lines from a committee agenda: 'H 12  Relating to ...' -> 'H 12: Relating to ...'."""
    out = []
    for num, desc in LEG_BILL.findall(text):
        item = f"{' '.join(num.split())}: {' '.join(desc.split())}"
        if item not in out:
            out.append(item)
    return out


# Standing-committee agendas. In November 2026 the Legislature took down its
# My Calendar feed and moved committees to an All-in-One Event Calendar whose
# views and export feed robots.txt asks automated readers to leave alone. The
# agenda PDFs each committee posts (linked from /sessioninfo/agenda/) are open
# to readers, so during the session those are read instead: one PDF per
# committee, holding its next meeting.

LEG_AGENDA_LINK = re.compile(r'href\s*=\s*"([^"]*/standingcommittees/[^"/]+\.pdf)"', re.I)
LEG_DAY = re.compile(r"(?:Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday),?\s+"
                     r"((?:January|February|March|April|May|June|July|August|September|October|November|December)"
                     r"\s+\d{1,2},\s*\d{4})")
LEG_COMMITTEE = re.compile(r"^\s*((?:SENATE|HOUSE|JOINT)\b[^\n]*?COMMITTEE)\s*$", re.M)
LEG_CLOCK = re.compile(r"\b(\d{1,2}:\d{2}\s*[AP]\.?\s?M\.?)([^\n]*)", re.I)
LEG_ROOM = re.compile(r"^\s*((?:Room|Rm\.?)\s+[^\n]{1,40}|[^\n]{0,40}Auditorium[^\n]{0,30})\s*$", re.M | re.I)
LEG_SMALL = {"and", "of", "the", "on", "for", "to", "&"}


def leg_title(name):
    words = " ".join(name.split()).lower().split(" ")
    return " ".join(w if (i and w in LEG_SMALL) else "-".join(p[:1].upper() + p[1:] for p in w.split("-"))
                    for i, w in enumerate(words))


def normalize_legislature_agenda(src, pages, pdf_url, start_day, end_day, tz):
    """One committee's agenda PDF (its pages' text) -> meetings in the window.
    Each page carries the committee header, so meetings are read page by page
    and merged by date; a meeting with no time and no bills ("Subject to call
    of the Chair") is left out."""
    meetings = {}
    for text in pages:
        header = re.split(r"SUBJECT\s+DESCRIPTION", text, maxsplit=1)[0]
        day = LEG_DAY.search(header)
        if not day:
            continue
        d = datetime.strptime(re.sub(r"\s*,\s*", ",", " ".join(day.group(1).split())), "%B %d,%Y").date()
        m = meetings.setdefault(d, {"bills": [], "name": "", "clock": None, "when": "", "room": "", "cancelled": False})
        name = LEG_COMMITTEE.search(header)
        if name and not m["name"]:
            m["name"] = leg_title(name.group(1))
        clock = LEG_CLOCK.search(header)
        if clock and m["clock"] is None:
            m["clock"] = parse_clock(clock.group(1).replace(" ", ""))
            m["when"] = " ".join(clock.group(2).split()).strip(" ,-")
        room = LEG_ROOM.search(header)
        if room and not m["room"]:
            m["room"] = " ".join(room.group(1).split())
        m["cancelled"] = m["cancelled"] or bool(re.search(r"will not meet|cancel+ed", header, re.I))
        m["bills"] += [b for b in legislature_bills(text) if b not in m["bills"]]
    events = []
    code = re.sub(r"\.pdf$", "", pdf_url.rsplit("/", 1)[-1], flags=re.I)
    for d, m in sorted(meetings.items()):
        if not (start_day <= d <= end_day) or (m["clock"] is None and not m["bills"]):
            continue
        place = ", ".join(p for p in (m["room"], "Idaho State Capitol, Boise") if p)
        ev = make_event(src, title=m["name"] or f"Legislative committee ({code})",
                        start=datetime.combine(d, m["clock"] or time(0, 0), tz), all_day=m["clock"] is None,
                        location=place, url=pdf_url, agenda_url=pdf_url, uid=f"{code}-{d.isoformat()}",
                        note=m["when"], cancelled=m["cancelled"])
        add_highlights(ev, m["bills"])
        events.append(ev)
    return events


def fetch_legislature_agendas(src, start_day, end_day, tz):
    import html as htmllib
    import io
    import pypdf
    page = get(src["agendas"]).text
    links = []
    for href in LEG_AGENDA_LINK.findall(page):
        url = urljoin(src["agendas"], htmllib.unescape(href).strip())
        if url not in links:
            links.append(url)
    events = []
    for url in links:
        try:
            reader = pypdf.PdfReader(io.BytesIO(get(url).content))
            pages = [pg.extract_text() or "" for pg in reader.pages]
        except Exception as exc:
            print(f"[info] {src['id']}: agenda {url} not read: {exc}", file=sys.stderr)
            continue
        events += normalize_legislature_agenda(src, pages, url, start_day, end_day, tz)
    return events


def fetch_legislature(src, start_day, end_day, tz):
    """Standing-committee agendas, plus the old calendar feed if it comes back.
    Fails only when neither can be read."""
    events = []
    if src.get("agendas"):
        events = fetch_legislature_agendas(src, start_day, end_day, tz)
    if src.get("url"):
        try:
            feed = fetch_legislature_feed(src, start_day, end_day, tz)
        except Exception as exc:
            if not src.get("agendas"):
                raise
            print(f"[info] {src['id']}: calendar feed not read: {exc}", file=sys.stderr)
        else:
            have = {(e["title"].lower(), e["start"][:10]) for e in events}
            events += [e for e in feed if (e["title"].lower(), e["start"][:10]) not in have]
    return events


def fetch_legislature_feed(src, start_day, end_day, tz):
    import io
    events = normalize_ics(src, ics_bytes(get(src["url"])), start_day, end_day, tz)
    links = {}
    months = sorted({(d.year, d.month) for d in (start_day, start_day + timedelta(days=31), end_day)})
    for y, mo in months:
        try:
            links.update(legislature_links(get(f"{src['calendar']}?yr={y}&month={mo}").text))
        except Exception as exc:
            print(f"[info] {src['id']}: calendar page {y}-{mo} not read: {exc}", file=sys.stderr)
    for e in events:
        agenda, info = links.get(e.pop("_uid", "").split("-")[0], ("", ""))
        if info:
            e["url"] = info
        if agenda:
            e["agenda_url"] = agenda
            if soon(e, start_day):
                try:
                    import pypdf
                    text = "\n".join(pg.extract_text() or "" for pg in pypdf.PdfReader(io.BytesIO(get(agenda).content)).pages)
                    add_highlights(e, legislature_bills(text))
                except Exception as exc:
                    print(f"[info] {src['id']}: agenda not read: {exc}", file=sys.stderr)
    return events


CONNECTORS = {"legistar": fetch_legistar, "civicclerk": fetch_civicclerk, "ics": fetch_ics,
              "bibliocommons": fetch_bibliocommons, "municode": fetch_municode, "mec_rss": fetch_mec_rss,
              "govaccess_rss": fetch_govaccess_rss, "civicplus": fetch_civicplus, "tyler_mm": fetch_tyler_mm, "daily_agendas": fetch_daily_agendas,
              "primegov": fetch_primegov, "civicweb": fetch_civicweb,
              "schedule": fetch_schedule, "iqm2_rss": fetch_iqm2_rss, "iqm2_calendar": fetch_iqm2_calendar, "boardbook": fetch_boardbook,
              "libcal": fetch_libcal, "mec_library": fetch_mec_library, "tribe": fetch_tribe,
              "evo": fetch_evo, "revize": fetch_revize, "agendacenter": fetch_agendacenter,
              "canyon_agenda": fetch_canyon_agenda, "jevents": fetch_jevents,
              "drupal_meetings": fetch_drupal_meetings, "pdf_agendas": fetch_pdf_agendas,
              "portland_events": fetch_portland_events, "metro_events": fetch_metro_events,
              "next_meeting": fetch_next_meeting, "ada_agendas": fetch_ada_agendas,
              "escribe": fetch_escribe, "simbli": fetch_simbli,
              "notice_page": fetch_notice_page, "oregon_legislature": fetch_oregon_legislature,
              "granicus": fetch_granicus, "apptegy": fetch_apptegy,
              "legislature": fetch_legislature, "spokane_council": fetch_spokane_council,
              "wsl_committees": fetch_wsl_committees}


# ---------- outputs ----------

CONTROL_CHARS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def safe_link(url, base=""):
    """A full http(s) address, or "" for anything else (javascript:, mailto:,
    data:, junk). Relative paths are resolved against the host's site."""
    url = CONTROL_CHARS.sub("", (url or "").strip())
    if not url:
        return ""
    if base and not re.match(r"[a-z][a-z0-9+.-]*:", url, re.I):
        url = urljoin(base.rstrip("/") + "/", url)
    if not re.match(r"https?://[^\s\"'<>]+$", url, re.I):
        return ""
    return url


def clean_event(e, src):
    """Sanitize one event in place before it's written anywhere. Event text
    comes from dozens of outside sites, so nothing is trusted as-is."""
    base = src.get("site") or src.get("homepage") or ""
    for key in ("url", "agenda_url"):
        if key in e:
            e[key] = safe_link(e[key], base)
    for key, value in list(e.items()):
        if isinstance(value, str) and key not in ("url", "agenda_url"):
            e[key] = CONTROL_CHARS.sub("", value)
        elif key == "highlights" and isinstance(value, list):
            e[key] = [CONTROL_CHARS.sub("", str(h)) for h in value]
    if not e.get("url"):
        e["url"] = safe_link(src.get("homepage", "")) or safe_link(base)


def ics_escape(text: str) -> str:
    return (text or "").replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\r\n", "\n").replace("\r", "\n").replace("\n", "\\n")


def ics_fold(line: str) -> str:
    """RFC 5545 says lines over 75 bytes are folded onto continuation lines."""
    out, cur = [], b""
    for ch in line:
        b = ch.encode("utf-8")
        if len(cur) + len(b) > (75 if not out else 74):
            out.append(cur.decode("utf-8"))
            cur = b""
        cur += b
    out.append(cur.decode("utf-8"))
    return "\r\n ".join(out)



# --- "What's new" feeds (Atom), one per county plus the Legislature ---
# Each entry is a change worth hearing about: a meeting newly on the calendar,
# an agenda newly posted, or a cancellation. data/seen.json remembers what was
# already announced, so feed readers and email services only see real news.

def carry_over_seen(events, old_events, seen):
    """When a connector changes how it identifies meetings, the same meeting
    gets a new id. Match it to last night's listing (same source, start and
    name) and keep its history, so the feeds don't announce it as new."""
    def fingerprint(e):
        return (e["source"], e["start"], " ".join(e["title"].lower().split()))
    old_ids = {fingerprint(e): e["id"] for e in old_events}
    for e in events:
        old = old_ids.get(fingerprint(e))
        if e["id"] not in seen and old and old in seen:
            seen[e["id"]] = dict(seen[old])


def update_seen(events, seen, today, baseline=False):
    """baseline=True (first run): record what's already on the calendar as old
    news, dated 0000-00-00, so it never shows up in the feeds."""
    news = []
    stamp = "0000-00-00" if baseline else today
    for e in events:
        if e.get("regular"):
            continue  # "usually meets" placeholders aren't news
        rec = seen.setdefault(e["id"], {"first": stamp})
        if rec["first"] == stamp and "listed" not in rec:
            rec["listed"] = stamp
            news.append(("new", stamp, e))
        if e.get("agenda_url") and "agenda" not in rec:
            rec["agenda"] = stamp
            news.append(("agenda", stamp, e))
        if e.get("cancelled") and "cancelled" not in rec:
            rec["cancelled"] = stamp
            news.append(("cancelled", stamp, e))
    return news


def write_feed(path, title, items, site, stamp):
    from xml.sax.saxutils import escape

    def x(text):  # safe in element text and in double-quoted attributes
        return escape(CONTROL_CHARS.sub("", str(text)), {'"': "&quot;"})
    label = {"new": "New meeting", "agenda": "Agenda posted", "cancelled": "Cancelled"}
    entries = []
    for kind, day, e in items[:200]:
        when = e["start"][:10] + ("" if e.get("all_day") else " " + e["start"][11:16])
        link = safe_link(e.get("agenda_url") if kind == "agenda" else "") or safe_link(e.get("url")) or site
        summary = f"{e['host']} · {when} ({e.get('tz', '')})" + (f" · {e['location']}" if e.get("location") else "")
        if e.get("highlights"):
            summary += " · On the agenda: " + "; ".join(e["highlights"][:4])
        entries.append(f"""  <entry>
    <id>tag:{DOMAIN},2026:{e['id']}:{kind}</id>
    <title>{x(label[kind] + ': ' + e['title'] + ' (' + when + ')')}</title>
    <updated>{day}T12:00:00Z</updated>
    <link href="{x(link)}"/>
    <summary>{x(summary)}</summary>
  </entry>""")
    path.write_text(f"""<?xml version="1.0" encoding="utf-8"?>
<feed xmlns="http://www.w3.org/2005/Atom">
  <title>{x(title)}</title>
  <subtitle>New meetings, newly posted agendas and cancellations, from {SITE}</subtitle>
  <id>{x(site)}</id>
  <link href="{x(site)}"/>
  <updated>{stamp}</updated>
  <author><name>{SITE} (BarNone)</name></author>
{chr(10).join(entries)}
</feed>
""")


# Fields the calendar pages fill back in when they are left out (app.js and
# hearings.js, unpack()). Keep the two lists in step.
SLIM_DEFAULTS = {"agenda_url": "", "note": "", "location": "", "url": "", "cancelled": False, "all_day": False}


def slim_events(events: list[dict]) -> list[dict]:
    """The events as the calendar pages need them, for site/data/calendar.json.
    Drops `source` (only the pipeline reads it), fields at their default value,
    and an `end` equal to `start`. The pages restore all of these on load, so
    what visitors see is unchanged."""
    out = []
    for e in events:
        slim = {k: v for k, v in e.items()
                if k not in ("source", "agenda_read", "agenda_src") and not (k in SLIM_DEFAULTS and v == SLIM_DEFAULTS[k])}
        if slim.get("end") is not None and slim.get("end") == slim.get("start"):
            del slim["end"]
        out.append(slim)
    return out


def write_ics(events, path: Path, stamp: datetime, name: str = STATE_NAME):
    utc = ZoneInfo("UTC")
    fmt = "%Y%m%dT%H%M%SZ"
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", f"PRODID:-//{SITE}//Public meetings//EN",
             f"X-WR-CALNAME:{SITE} {name}"]
    for e in events:
        start = datetime.fromisoformat(e["start"])
        lines += ["BEGIN:VEVENT", f"UID:{e['id']}@{SITE.lower()}", f"DTSTAMP:{stamp.astimezone(utc).strftime(fmt)}"]
        if e["all_day"]:
            lines += [f"DTSTART;VALUE=DATE:{start.strftime('%Y%m%d')}"]
        else:
            end = datetime.fromisoformat(e["end"]) if e["end"] else start + timedelta(hours=1)
            lines += [f"DTSTART:{start.astimezone(utc).strftime(fmt)}",
                      f"DTEND:{end.astimezone(utc).strftime(fmt)}"]
        summary = ("CANCELLED: " if e["cancelled"] else "") + f"{e['title']} ({e['host']})"
        lines += [f"SUMMARY:{ics_escape(summary)}", f"LOCATION:{ics_escape(e['location'])}"]
        if safe_link(e.get("url")):
            lines.append(f"URL:{safe_link(e['url'])}")
        if e["cancelled"]:
            lines.append("STATUS:CANCELLED")
        lines.append("END:VEVENT")
    lines.append("END:VCALENDAR")
    path.write_text("\r\n".join(ics_fold(l) for l in lines) + "\r\n", encoding="utf-8")


def merge_duplicates(events):
    """Hosts sometimes post the same meeting twice (two calendar entries for
    one council meeting). Keep one per title and start time, preferring a
    cancellation notice, then the copy with an agenda, agenda items and a place."""
    def detail(e):
        # A cancellation is posted on purpose, so when one copy says cancelled
        # and its twin doesn't, the cancelled copy is the one to believe.
        return (e["cancelled"], bool(e.get("agenda_url")), len(e.get("highlights") or []),
                len(e.get("bills") or []), bool(e.get("location")), len(e.get("note") or ""))
    best, order = {}, []
    for e in events:
        # The same words in another order are the same meeting: a joint meeting
        # is often posted once per body ("Arts Council and Parks Commission
        # Joint Meeting", "Parks Commission and Arts Council Joint Meeting").
        words = frozenset(re.findall(r"[a-z0-9]+", e["title"].lower())) - {"and", "the", "of", "a"}
        key = (words or e["title"].lower(), e["start"])
        if key not in best:
            order.append(key)
            best[key] = e
        elif detail(e) > detail(best[key]):
            best[key] = e
    kept = [best[k] for k in order]
    # An all-day copy of a meeting the host also lists with a time that day
    # (a placeholder entry) adds nothing.
    timed = {(frozenset(re.findall(r"[a-z0-9]+", e["title"].lower())), e["start"][:10]) for e in kept if not e["all_day"]}
    return [e for e in kept if not (e["all_day"] and
            (frozenset(re.findall(r"[a-z0-9]+", e["title"].lower())), e["start"][:10]) in timed)]


def source_category(src):
    """A source's "category" setting as an event category. Agenda Center
    sources use "category" for the CivicPlus category number (category: 2),
    which is not a category of meeting, so a number is ignored here."""
    c = src.get("category")
    return c if isinstance(c, str) and c.strip() and not c.strip().isdigit() else ""


def apply_source_rules(src, events):
    """Per-source tidying set in sources.yml.

    include / exclude: keep only, or drop, events whose titles match a pattern
      (a district calendar that also carries school holidays and concerts).
    category: file everything from this source under one category (a school
      board's "Regular Meeting" doesn't say "school"); hearings stay hearings.
    drop_uncategorized: leave out anything that doesn't read as a meeting or
      hearing (office closures, conferences, staff events on a shared calendar).
    default_category: for feeds that only carry meetings, file the ones whose
      names don't say so under this category.
    force_category: file everything from this source under one category
      (the Legislature's own calendar).
    """
    if src.get("include"):
        keep = re.compile(src["include"], re.I)
        events = [e for e in events if keep.search(e["title"])]
    if src.get("exclude"):
        drop = re.compile(src["exclude"], re.I)
        events = [e for e in events if not drop.search(e["title"])]
    if src.get("force_category"):
        for e in events:
            e["category"] = src["force_category"]
    if source_category(src):
        for e in events:
            if e["category"] != "hearing":
                e["category"] = source_category(src)
    if src.get("default_category"):
        for e in events:
            if e["category"] == "other":
                e["category"] = src["default_category"]
    if src.get("drop_uncategorized"):
        events = [e for e in events if e["category"] != "other"]
    # time_checked: listings whose odd start time a person has looked at. The
    # host's own time stays, with a caution added for visitors, and the nightly
    # odd-hour check stops flagging it. Each entry: {url: <listing page>, note: ...}
    checked = {c["url"]: c.get("note", "") for c in src.get("time_checked", [])}
    for e in events:
        if e.get("url") in checked:
            e["time_checked"] = True
            e["note"] = " ".join(x for x in (checked[e["url"]], e.get("note", "")) if x)
    return events


def with_regular_schedule(src, posted, start_day, end_day, tz):
    """Fill in a body's published regular schedule behind what it has posted.

    Some boards post each meeting only a week or so ahead (BoardBook), but
    publish the whole year's dates. A source can carry both: its feed, and a
    "regular_schedule" list written like a schedule source's "meetings". A
    scheduled date shows as "Usually meets" until the body posts anything for
    that day; then the posting, with its agenda, takes its place.
    """
    if not src.get("regular_schedule"):
        return posted
    taken = {e["start"][:10] for e in posted}
    usual = fetch_schedule({**src, "meetings": src["regular_schedule"]}, start_day, end_day, tz)
    usual = apply_source_rules({k: v for k, v in src.items() if k in ("category", "force_category", "default_category")}, usual)
    return posted + [e for e in usual if e["start"][:10] not in taken]


def county_slug(county: str) -> str:
    return re.sub(r"[^a-z]+", "-", county.lower()).strip("-")


LATE_HOUR, EARLY_HOUR = 22, 6  # 10 PM and 6 AM, the source's local time


def suspicious_times(events) -> list:
    """Meetings that start between 10 PM and 6 AM local time. Public bodies
    almost never meet then, so it usually means a time zone or AM/PM slip in
    the source. They stay on the calendar; status.json lists them for a look."""
    out = []
    for e in events:
        if e.get("all_day") or e.get("time_checked"):
            continue
        hour = int(e["start"][11:13])
        if hour >= LATE_HOUR or hour < EARLY_HOUR:
            out.append({"source": e["source"], "title": e["title"], "start": e["start"]})
    return out


def streak_since(previous_date: str, active: bool, today: str) -> str:
    """The day a streak (say, a source answering with no meetings) began:
    carried over from last night while it lasts, cleared when it ends."""
    return (previous_date or today) if active else ""


def load_previous_status() -> dict:
    try:
        return {s["id"]: s for s in json.loads((OUT / "status.json").read_text())["sources"]}
    except Exception:
        return {}


def main() -> int:
    cfg = yaml.safe_load(CONFIG.read_text())
    default_tz = cfg["timezone"]
    now = datetime.now(ZoneInfo(default_tz))
    start_day, end_day = now.date(), now.date() + timedelta(days=cfg["window_days"])
    previous = load_previous_status()
    try:
        old_events = json.loads((OUT / "events.json").read_text())["events"]
    except Exception:
        old_events = []

    def read(src):
        before = previous.get(src["id"], {})
        status = {"id": src["id"], "name": src["name"], "homepage": src.get("homepage", ""),
                  "county": src["county"], "area": src.get("area", ""),
                  "checked": now.isoformat(timespec="seconds")}
        # A person's note on why the list is short or empty ("The 2027 meeting
        # dates aren't posted yet"), shown on the coverage page.
        for key in ("coverage_note", "coverage_note_es"):
            if src.get(key):
                status[key] = " ".join(str(src[key]).split())
        tz = ZoneInfo(src["timezone"])
        SKIPPED.pop(src["id"], None)
        began = stopwatch.monotonic()
        try:
            found = CONNECTORS[src["type"]](src, start_day, end_day, tz)
            found = [e for e in found if start_day <= datetime.fromisoformat(e["start"]).date() <= end_day]
            found = merge_duplicates(apply_source_rules(src, found))
            found = with_regular_schedule(src, found, start_day, end_day, tz)
            status.update(ok=True, count=len(found), last_success=status["checked"], error="", failing_since="")
            # A source that answers but lists nothing is suspicious, not fine.
            status["state"] = "ok" if found else "quiet"
            # When it went quiet and when it last listed anything, so a calendar
            # that silently stops listing gets a person's attention (alerts.py)
            # instead of looking healthy forever.
            status["quiet_since"] = streak_since(before.get("quiet_since", ""), not found, now.date().isoformat())
            status["last_listed"] = now.date().isoformat() if found else before.get("last_listed", "")
            if src.get("quiet_ok"):
                status["quiet_ok"] = True
        except ROBOTS_AS_LINK as exc:
            # The site asks automated readers to stay out. List none of its
            # meetings and let the pages link to its own agenda portal instead.
            # Not an outage, so no alert.
            found = []
            status.update(ok=True, count=0, state="link", quiet_since="", failing_since="",
                          last_success="", last_listed="", error=str(exc)[:300])
        except Exception as exc:  # one bad source must not sink the rest
            # Keep showing what we had, so a one-night outage doesn't blank a city.
            # Not when the site's robots.txt now asks us to stay out, though:
            # then we stop showing what we can no longer check.
            found = [] if isinstance(exc, RobotsBlocked) else [
                e for e in old_events if e["source"] == src["id"]
                and datetime.fromisoformat(e["start"]).date() >= start_day]
            status.update(ok=False, count=len(found), state="failing",
                          quiet_since=before.get("quiet_since", ""),
                          last_listed=before.get("last_listed", ""),
                          failing_since=before.get("failing_since") or now.date().isoformat(),
                          last_success=before.get("last_success", ""),
                          error=f"{type(exc).__name__}: {exc}"[:300])
            print(f"[warn] {src['id']}: {status['error']}", file=sys.stderr)
        if SKIPPED.get(src["id"]):
            status["skipped"] = len(SKIPPED[src["id"]])
            status["skipped_examples"] = SKIPPED[src["id"]][:3]
        # How long each source took, so a slow one is easy to spot.
        status["seconds"] = round(stopwatch.monotonic() - began, 1)
        return found, status

    # Sources are read WORKERS at a time (and at most PER_HOST per host, in
    # get()); results stay in sources.yml order.
    for src in cfg["sources"]:
        src.setdefault("timezone", default_tz)
    all_events, statuses = [], []
    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        for found, status in pool.map(read, cfg["sources"]):
            all_events.extend(found)
            statuses.append(status)

    # Clean-ups the nightly checks pointed at:
    # - a feed that lists the same meeting twice (same source, start and name)
    # - meetings "at midnight", which in these feeds means no time was given
    # - office closures ("Closed for Thanksgiving"), which some calendars mix in
    closure = re.compile(r"^\s*(office(s)?\s+)?closed\b|\boffices? closed\b|\bclosed for\b", re.I)
    # - links that aren't full web addresses, and stray control characters,
    #   which break the feeds and calendar files (see clean_event)
    by_id = {src["id"]: src for src in cfg["sources"]}
    seen, cleaned = set(), []
    for e in all_events:
        clean_event(e, by_id.get(e["source"], {}))
        if not e["title"] or closure.search(e["title"]):
            continue
        key =(e["source"], e["start"], " ".join(e["title"].lower().split()))
        if key in seen:
            continue
        seen.add(key)
        if not e.get("all_day") and e["start"][11:16] == "00:00":
            e["all_day"] = True
        cleaned.append(e)
    all_events = cleaned

    # A regular-schedule source can name the feeds it stands in for ("yield_to").
    # On any day one of those feeds lists a meeting, the placeholder is dropped.
    real_days = {}
    for e in all_events:
        if not e.get("_scheduled"):
            real_days.setdefault(e["source"], set()).add(e["start"][:10])
    all_events = [e for e in all_events if not (e.get("_scheduled") and any(
        e["start"][:10] in real_days.get(other, set()) for other in by_id.get(e["source"], {}).get("yield_to", [])))]

    read = pdf_highlights(all_events, old_events, start_day)
    print(f"[info] read {read} agenda PDFs", file=sys.stderr)
    for e in all_events:
        clean_event(e, by_id.get(e["source"], {}))
        for k in [k for k in e if k.startswith("_")]:
            del e[k]
    unique = {e["id"]: e for e in all_events}
    events = sorted(unique.values(), key=lambda e: (e["start"], e["host"], e["title"]))

    OUT.mkdir(parents=True, exist_ok=True)
    stamp = now.isoformat(timespec="seconds")
    (OUT / "events.json").write_text(json.dumps({"generated": stamp, "events": events}, indent=1))
    if STATE.get("slim_calendar"):
        # A smaller copy for pages that load every meeting at once (CivicsWA).
        (OUT / "calendar.json").write_text(json.dumps({"generated": stamp, "events": slim_events(events)},
                                                      separators=(",", ":"), ensure_ascii=False))
    (OUT / "status.json").write_text(json.dumps({"generated": stamp, "sources": statuses,
                                                 "suspicious_times": suspicious_times(events)}, indent=1))
    # One subscribable calendar per county, one for the Legislature
    # (statewide.ics) and one with everything (<state slug>.ics).
    (OUT / "ics").mkdir(exist_ok=True)
    write_ics(events, OUT / "ics" / f"{STATE['slug']}.ics", now, STATE_NAME)
    for county in sorted({e["county"] for e in events} | {s["county"] for s in statuses}):
        # Regional bodies (Metro) list every county they serve in "counties".
        mine = [e for e in events if e["county"] == county or county in e.get("counties", [])]
        label = f"{STATE_NAME} Legislature" if county == "Statewide" else f"{county} County"
        write_ics(mine, OUT / "ics" / f"{county_slug(county)}.ics", now, label)
    # Older calendar addresses that existing subscriptions still use
    # (CivicsWA's data/thurston.ics).
    for name, county in (STATE.get("legacy_ics") or {}).items():
        write_ics([e for e in events if e["county"] == county], OUT / name, now, f"{county} County")

    # What's-new feeds. News from the last 30 days, newest first.
    seen_path = OUT / "seen.json"
    try:
        seen = json.loads(seen_path.read_text())
    except Exception:
        seen = {}
    first_run = not seen
    carry_over_seen(events, old_events, seen)
    today_s = now.date().isoformat()
    update_seen(events, seen, today_s, baseline=first_run)
    cutoff = (now.date() - timedelta(days=30)).isoformat()
    live = {e["id"]: e for e in events}
    seen = {k: v for k, v in seen.items() if k in live or max(v.values()) >= cutoff}
    seen_path.write_text(json.dumps(seen, indent=0, sort_keys=True))
    news = []
    for eid, rec in seen.items():
        e = live.get(eid)
        if not e:
            continue
        for kind in ("listed", "agenda", "cancelled"):
            if kind in rec and rec[kind] >= cutoff:
                news.append(("new" if kind == "listed" else kind, rec[kind], e))
    news.sort(key=lambda n: (n[1], n[2]["start"]), reverse=True)
    (OUT / "feeds").mkdir(exist_ok=True)
    write_feed(OUT / "feeds" / f"{STATE['slug']}.xml", f"{SITE}: what's new across {STATE_NAME}", news, f"https://{DOMAIN}/", stamp)
    for county in sorted({e["county"] for e in events}):
        label = f"the {STATE_NAME} Legislature" if county == "Statewide" else f"{county} County"
        write_feed(OUT / "feeds" / f"{county_slug(county)}.xml", f"{SITE}: what's new in {label}",
                   [n for n in news if n[2]["county"] == county or county in n[2].get("counties", [])],
                   f"https://{DOMAIN}/", stamp)

    for s in statuses:
        print(f"{s['state']:8} {s['count']:4} {s['seconds']:6.1f}s  {s['name']}")
    print(f"total {len(events)} events through {end_day}")
    # Fail the run only when every source failed, so the nightly job goes red.
    return 1 if statuses and not any(s["ok"] for s in statuses) else 0


if __name__ == "__main__":
    sys.exit(main())
