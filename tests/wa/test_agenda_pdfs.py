"""The agenda readers for posted agenda PDFs (CivicClerk portals whose items
are only section headings), with robots.txt honored and a nightly cap."""
import sys
from datetime import date
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "civics"))
import build  # noqa: E402

TZ = ZoneInfo("America/Los_Angeles")
TODAY = date(2026, 11, 29)


def tiny_pdf(lines):
    """A one-page PDF with these lines of text, built by hand."""
    def esc(t):
        return t.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    body = "BT /F1 11 Tf 14 TL 50 760 Td " + " ".join(f"({esc(t)}) Tj T*" for t in lines) + " ET"
    objs = ["<< /Type /Catalog /Pages 2 0 R >>",
            "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R "
            "/Resources << /Font << /F1 5 0 R >> >> >>",
            f"<< /Length {len(body)} >>\nstream\n{body}\nendstream",
            "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    out, offsets = b"%PDF-1.4\n", []
    for i, o in enumerate(objs, 1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n{o}\nendobj\n".encode("latin-1")
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode()
    out += "".join(f"{o:010d} 00000 n \n" for o in offsets).encode()
    out += f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return out


AGENDA = ["CLALLAM COUNTY MARINE RESOURCES COMMITTEE", "AGENDA",
          "1. Call to Order and Welcome/Introductions", "2. Roll Call", "3. Public Comment",
          "4. REQUEST FOR MODIFICATIONS/APPROVAL OF AGENDA",
          "5. Action Items",
          "a. Approve the October meeting minutes",
          "b. Adopt the 2027 MRC work plan and budget",
          "6. Discussion Items",
          "a. Dungeness Bay shellfish closure update from the",
          "Department of Health",
          "b. Kelp monitoring results for the Strait of Juan de Fuca",
          "7. Information Items", "a. Derelict vessel removal grant",
          "8. Position Vacancies o Tribal government representatives o Healthcare Provider",
          "9. 2027 Proposed Budget Summary;", "10. Other Concerns", "11. Public Comment", "12. Adjourn"]


class Resp:
    def __init__(self, content):
        self.content = content


def event(n, **kw):
    e = {"id": f"e{n}", "start": "2026-12-03T18:00:00-08:00", "cancelled": False,
         "agenda_url": f"https://clallamcowa.portal.civicclerk.com/event/{n}/files/agenda/7{n}",
         "_agenda_pdf": f"https://clallamcowa.api.civicclerk.com/v1/Meetings/GetMeetingFileStream(fileId=7{n},plainText=false)"}
    e.update(kw)
    return e


def test_civicclerk_keeps_the_agenda_file_to_read():
    src = {"id": "clallam", "name": "Clallam County", "area": "Clallam", "tenant": "clallamcowa"}
    rows = [{"id": 3639, "eventName": "Marine Resources Committee", "startDateTime": "2026-12-03T18:00:00Z",
             "agendaId": 5176, "publishedFiles": [{"fileId": 7685, "type": "Agenda"}]},
            {"id": 3640, "eventName": "Parks Board", "startDateTime": "2026-12-04T18:00:00Z", "publishedFiles": []}]
    a, b = build.normalize_civicclerk(src, rows, TZ)
    assert a["_agenda_pdf"] == ("https://clallamcowa.api.civicclerk.com/v1/Meetings/"
                                "GetMeetingFileStream(fileId=7685,plainText=false)")
    assert "_agenda_pdf" not in b


def test_pdf_items_skip_procedure_and_lead_with_actions():
    items = build.pick_highlights(build.pdf_agenda_items("\n".join(AGENDA)))
    assert items[:3] == ["Adopt the 2027 MRC work plan and budget",
                         "Dungeness Bay shellfish closure update from the Department of Health",
                         "Kelp monitoring results for the Strait of Juan de Fuca"]
    assert "Derelict vessel removal grant" in items
    assert "Position Vacancies" in items and "2027 Proposed Budget Summary" in items
    assert not any("agenda" in i.lower() for i in items)
    assert not any("minutes" in i.lower() or "roll call" in i.lower() or "adjourn" in i.lower() for i in items)


def test_pdf_highlights_read_reuse_and_cap(monkeypatch):
    fetched = []

    def fake_get(url, params=None, robots=False, **kw):
        assert robots, "agenda files are read only after a robots.txt check"
        fetched.append(url)
        return Resp(tiny_pdf(AGENDA))

    monkeypatch.setattr(build, "get", fake_get)
    monkeypatch.setattr(build, "PDF_MAX", 2)
    fresh = event(1)
    kept = event(2)
    old = {"id": "e2", "agenda_read": build.PDF_READER, "agenda_src": kept["_agenda_pdf"],
           "highlights": ["From last night"], "highlights_more": 0}
    changed = event(3)  # read last night, but the posted file has changed since
    old3 = {"id": "e3", "agenda_read": build.PDF_READER, "agenda_src": "https://old/file", "highlights": ["Stale"]}
    has_items = event(4, highlights=["From the portal's items"])
    far = event(5, start="2027-01-20T18:00:00-08:00")
    over_cap = event(6)
    events = [fresh, kept, changed, has_items, far, over_cap]
    assert build.pdf_highlights(events, [old, old3], TODAY) == 2
    assert fresh["highlights"][0] == "Adopt the 2027 MRC work plan and budget"
    assert fresh["highlights_more"] == 3 and "Derelict vessel" in fresh["agenda_text"]
    assert fresh["agenda_src"] == fresh["_agenda_pdf"]
    assert kept["highlights"] == ["From last night"]
    assert changed["highlights"][0] != "Stale"
    assert has_items["highlights"] == ["From the portal's items"]
    assert "highlights" not in far and "highlights" not in over_cap
    assert fetched == [fresh["_agenda_pdf"], changed["_agenda_pdf"]]


def test_pdf_highlights_skip_what_is_not_a_pdf_or_is_off_limits(monkeypatch):
    def fake_get(url, params=None, robots=False, **kw):
        if "fileId=71" in url:
            raise build.RobotsBlocked("robots.txt asks automated readers not to read it")
        return Resp(b"<html>Sign in</html>")

    monkeypatch.setattr(build, "get", fake_get)
    blocked, html = event(1), event(2)
    build.pdf_highlights([blocked, html], [], TODAY)
    assert "highlights" not in blocked and "agenda_read" not in blocked
    assert "highlights" not in html and "agenda_read" not in html


def test_robots_disallow_is_honored(monkeypatch):
    from urllib.robotparser import RobotFileParser
    shut = RobotFileParser()
    shut.parse(["user-agent: googlebot", "allow: /", "user-agent: *", "disallow: /"])
    open_ = RobotFileParser()
    open_.parse(["user-agent: *", "allow: /"])
    rules = {"stalbans.civicweb.net": shut, "clallamcowa.api.civicclerk.com": open_}
    monkeypatch.setattr(build, "robots_rules", lambda url: rules[build.urlsplit(url).netloc])
    build.check_robots("https://clallamcowa.api.civicclerk.com/v1/Meetings/5176")
    try:
        build.check_robots("https://stalbans.civicweb.net/Portal/MeetingInformation.aspx?Id=1")
    except build.RobotsBlocked:
        pass
    else:
        raise AssertionError("a host that disallows all bots must be skipped")


def test_site_file_leaves_out_the_reader_bookkeeping():
    e = {"id": "x", "source": "s", "start": "2026-12-03T18:00:00-08:00", "agenda_read": 1, "agenda_src": "u",
         "highlights": ["A"]}
    (slim,) = build.slim_events([e])
    assert "agenda_read" not in slim and "agenda_src" not in slim and slim["highlights"] == ["A"]
