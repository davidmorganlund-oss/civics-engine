import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "civics"))
import disasters  # noqa: E402


def row(area, num=4959, kind="DR", ih=True, pa=True, last="2027-01-30T00:00:00.000Z", declared="2026-12-01T00:00:00.000Z"):
    return {"disasterNumber": num, "declarationType": kind, "femaDeclarationString": f"{kind}-{num}-WA",
            "declarationTitle": "WILDFIRES", "incidentType": "Fire", "declarationDate": declared,
            "incidentBeginDate": "2026-07-23T00:00:00.000Z", "incidentEndDate": "2026-08-25T00:00:00.000Z",
            "designatedArea": area, "ihProgramDeclared": ih, "iaProgramDeclared": False,
            "paProgramDeclared": pa, "lastIAFilingDate": last if ih else None}


def test_area_names():
    assert disasters.area_name("Spokane (County)") == "Spokane County"
    assert disasters.area_name("Spokane Indian Reservation") == "Spokane Indian Reservation"


def test_group_open_declaration():
    rows = [row("Spokane (County)"), row("Stevens (County)"), row("Spokane Indian Reservation"),
            row("Whitman (County)", ih=False), row("Okanogan (County)")]
    [d] = disasters.group(rows, date(2026, 12, 9))
    assert d["id"] == "DR-4959-WA" and d["title"] == "Wildfires"
    assert d["ia_areas"] == ["Okanogan County", "Spokane County", "Spokane Indian Reservation", "Stevens County"]
    assert "Whitman County" in d["pa_areas"] and "Whitman County" not in d["ia_areas"]
    assert d["ia_deadline"] == "2027-01-30" and d["ia_open"]
    assert d["incident_begin"] == "2026-07-23" and d["url"] == "https://www.fema.gov/disaster/4959"


def test_group_closed_pa_only_and_skips_fire_grants():
    rows = [row("Spokane (County)", num=4900, last="2026-03-01T00:00:00.000Z", declared="2026-01-01T00:00:00.000Z"),
            row("Chelan (County)", num=4901, ih=False),
            row("Chelan (County)", num=5555, kind="FM", ih=False)]
    decls = disasters.group(rows, date(2026, 12, 9))
    assert [d["number"] for d in decls] == [4901, 4900]
    assert not any(d["ia_open"] for d in decls)


def test_no_deadline_yet_counts_as_open_for_a_while():
    d = disasters.group([row("Spokane (County)", last=None)], date(2026, 12, 9))[0]
    assert d["ia_open"] and d["ia_deadline"] == ""
    d = disasters.group([row("Spokane (County)", last=None)], date(2027, 6, 1))[0]
    assert not d["ia_open"]


def test_help_attached_and_closed_centers_dropped():
    d = disasters.group([row("Spokane (County)")], date(2026, 12, 9))[0]
    helpers = {4959: {"name": "Wildfires", "centers": [{"name": "A", "until": "2026-12-01"}, {"name": "B"}],
                      "local": [{"title": "City", "url": "https://example.org"}]}}
    disasters.attach_help([d], helpers, date(2026, 12, 9))
    assert d["name"] == "Wildfires" and [c["name"] for c in d["centers"]] == ["B"]
    assert d["local"][0]["title"] == "City"


def test_help_file_loads():
    helpers = disasters.load_help()
    assert 4959 in helpers and helpers[4959]["centers"]


def test_title_case():
    assert disasters.title_case("SEVERE STORMS, FLOODING, LANDSLIDES, AND MUDSLIDES") == "Severe Storms, Flooding, Landslides, and Mudslides"
