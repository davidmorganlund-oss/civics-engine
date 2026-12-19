"""Portland.gov's Council Clerk event listing (portland_events)."""
import sys
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "civics"))
import build  # noqa: E402

TZ = ZoneInfo("America/Los_Angeles")
SRC = {"id": "portland", "name": "City of Portland", "area": "Portland", "county": "Multnomah",
       "default_category": "council",
       "default_location": "City Hall, Council Chambers, 1221 SW Fourth Avenue, Portland (and online)"}
PAGE = (Path(__file__).parent / "fixtures" / "portland_events.html").read_text()


def events():
    return build.normalize_portland_events(SRC, PAGE, TZ)


def test_recess_is_left_out_and_meetings_have_times():
    ev = events()
    assert [e["title"] for e in ev] == ["Community and Public Safety Committee Meeting", "City Council Meeting",
                                         "City Council Meeting", "2027 Legislative Breakfast"]
    council = ev[1]
    assert council["start"] == "2027-01-06T09:30:00-08:00" and council["end"] == "2027-01-06T12:30:00-08:00"
    assert council["url"] == "https://www.portland.gov/auditor/council-clerk/events/2027/1/6/city-council-meeting"
    assert council["location"].startswith("City Hall, Council Chambers")
    assert not any(e["start"].startswith("2026-12-2") for e in ev)


def test_cancelled_and_tentative():
    ev = events()
    assert ev[0]["cancelled"] is True
    assert ev[2]["cancelled"] is False and "enough business" in ev[2]["note"]
    assert ev[3]["location"] == ""  # no room named in the listing


def test_registered():
    assert build.CONNECTORS["portland_events"] is build.fetch_portland_events
