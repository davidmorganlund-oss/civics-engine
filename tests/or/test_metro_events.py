"""Metro's events list on oregonmetro.gov (metro_events), merged with Legistar."""
import sys
from datetime import date, time, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "civics"))
import build  # noqa: E402

TZ = ZoneInfo("America/Los_Angeles")
SRC = {"id": "metro", "name": "Metro (regional government)", "area": "countywide", "county": "Multnomah",
       "default_category": "council", "client": "oregonmetro",
       "default_location": "Metro Regional Center, 600 NE Grand Ave., Portland"}
PAGE = (Path(__file__).parent / "fixtures" / "metro_events.html").read_text()


def events():
    return build.normalize_metro_events(SRC, PAGE, TZ)


def test_meetings_only_with_times_and_places():
    ev = events()
    titles = [e["title"] for e in ev]
    assert "Winter photography and waterfowl class" not in titles
    assert len(ev) == 6
    tpac = ev[0]
    assert tpac["start"] == "2027-01-08T09:00:00-08:00" and tpac["end"] == "2027-01-08T12:00:00-08:00"
    assert tpac["url"] == "https://www.oregonmetro.gov/events/transportation-policy-alternatives-committee-meeting-2027-01-08"
    assert tpac["location"] == "" and not tpac["cancelled"]
    tod = ev[1]
    assert tod["start"] == "2027-01-12T15:00:00-08:00" and tod["end"] == "2027-01-12T17:00:00-08:00"
    assert tod["location"] == SRC["default_location"] and not tod["cancelled"]
    zoo = next(e for e in ev if e["title"].startswith("Oregon Zoo"))
    assert zoo["location"] == "Oregon Zoo"


def test_canceled_mark_and_slug_without_date():
    ev = events()
    assert ev[2]["cancelled"] and ev[2]["start"] == "2027-01-13T13:00:00-08:00"
    assert ev[2]["end"] == "2027-01-13T14:30:00-08:00"
    shs = ev[3]
    assert shs["start"] == "2027-01-20T09:00:00-08:00" and shs["end"] == "2027-01-20T10:00:00-08:00"
    assert not shs["cancelled"]
    jpact = ev[-1]
    assert jpact["start"] == "2027-01-21T07:30:00-08:00" and jpact["end"] == "2027-01-21T09:30:00-08:00"


def test_time_spans():
    d = date(2027, 1, 5)
    clock = lambda s: tuple(x.time() if x else None for x in build.metro_span(d, s, TZ))
    assert clock("11 to 1 p.m.") == (time(11), time(13))
    assert clock("11 a.m. to 1 p.m.") == (time(11), time(13))
    assert clock("5 to 6:30 p.m.") == (time(17), time(18, 30))
    assert clock("All Day") == (None, None)


def test_legistar_copy_wins_and_others_stay(monkeypatch):
    legistar = [build.make_event(SRC, title="Joint Policy Advisory Committee on Transportation",
                                 start=datetime(2027, 1, 21, 7, 30, tzinfo=TZ),
                                 agenda_url="https://oregonmetro.legistar.com/View.ashx?M=A&ID=1")]
    monkeypatch.setattr(build, "get", lambda url, params=None: type("R", (), {"text": PAGE if not (params or {}).get("page") else ""})())
    monkeypatch.setattr(build, "fetch_legistar", lambda *a: legistar)
    ev = build.fetch_metro_events(SRC, date(2027, 1, 1), date(2027, 2, 28), TZ)
    jp = [e for e in ev if "Transportation" in e["title"] and e["start"].startswith("2027-01-21")]
    assert len(jp) == 1 and jp[0]["agenda_url"]
    assert len(ev) == 6


def test_legistar_down_keeps_the_website_list(monkeypatch):
    def boom(*a):
        raise RuntimeError("403")
    monkeypatch.setattr(build, "get", lambda url, params=None: type("R", (), {"text": PAGE if not (params or {}).get("page") else ""})())
    monkeypatch.setattr(build, "fetch_legistar", boom)
    assert len(build.fetch_metro_events(SRC, date(2027, 1, 1), date(2027, 2, 28), TZ)) == 6


def test_website_down_keeps_legistar(monkeypatch):
    legistar = [build.make_event(SRC, title="Metro Council", start=datetime(2027, 1, 7, 14, 0, tzinfo=TZ))]
    def boom(*a, **k):
        raise RuntimeError("timeout")
    monkeypatch.setattr(build, "get", boom)
    monkeypatch.setattr(build, "fetch_legistar", lambda *a: legistar)
    assert [e["title"] for e in build.fetch_metro_events(SRC, date(2027, 1, 1), date(2027, 2, 28), TZ)] == ["Metro Council"]
