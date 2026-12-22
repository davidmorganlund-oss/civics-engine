import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "civics"))
import bills  # noqa: E402

FIXTURES = Path(__file__).parent / "fixtures"
# CivicsWA's own pattern (state.yml pages.legislature.bill_url).
bills.LEG["bill_url"] = "https://app.leg.wa.gov/billsummary?BillNumber={num}&Year={year}"


def test_bill_key_joins_versions():
    assert bills.bill_key("2SHB 1117") == "HB 1117"
    assert bills.bill_key("ESSB 5001") == "SB 5001"
    assert bills.bill_key("SB 5001") == "SB 5001"
    assert bills.bill_key("shb1117") == "HB 1117"
    assert bills.bill_key("HJR 4201") == "HJR 4201"
    assert bills.bill_key("Initiative 2117") == "INITIATIVE 2117"


def test_biennium_and_url():
    assert bills.biennium(2027) == "2027-28"
    assert bills.biennium("2028") == "2027-28"
    assert bills.bill_url("SHB 1117", 2027) == "https://app.leg.wa.gov/billsummary?BillNumber=1117&Year=2027"


def test_parse_picks_latest_version():
    b = bills.parse_wsl_legislation((FIXTURES / "wsl_legislation.xml").read_text())
    assert b["version"] == "SHB 1117"
    assert b["sponsor"] == "Peterson"
    assert b["action_date"] == "2027-01-29" and b["action"].startswith("CSPS - Majority")
    assert b["companions"] == ["SB 5140"]
    assert b["requested_by"] == "Department"


def test_parse_list():
    assert bills.parse_wsl_list((FIXTURES / "wsl_prefiled.xml").read_text()) == ["HB 1117", "HB 1122", "SB 5013"]


EVENTS = [
    {"category": "legislature", "start": "2027-01-14T08:00:00", "title": "House Community Safety",
     "url": "https://app.leg.wa.gov/committeeschedules/Home/Agenda/1", "cancelled": False,
     "bills": [{"id": "HB 1117", "kind": "Public Hearing"}]},
    {"category": "legislature", "start": "2027-01-15T08:00:00", "title": "House Community Safety",
     "cancelled": True, "bills": [{"id": "HB 1117", "kind": "Executive Session"}]},
    {"category": "legislature", "start": "2027-01-05T08:00:00", "title": "Past meeting",
     "cancelled": False, "bills": [{"id": "HB 1117", "kind": "Work Session"}]},
]


def reader(status):
    def read(bid, session):
        if bid == "HB 1117":
            return {"version": "HB 1117", "title": "DOC disciplinary procedures", "long": "", "sponsor": "Peterson",
                    "introduced": "2027-01-11", "action": status[0], "action_date": status[1], "status": "",
                    "companions": [], "requested_by": ""}
        if bid == "HB 1150":
            return {"title": "Civic engagement", "long": "Concerning civic engagement for people in custody.",
                    "sponsor": "Farivar"}
        if bid == "HB 1151":
            return {"title": "Fishing licenses", "long": "", "sponsor": "Farivar"}
        return None
    return read


CFG = {"session": 2027, "bills": [{"id": "HB 1117"}, {"id": "HB 9999"}],
       "watch_for": [{"label": "ACE", "sponsor": "Farivar", "words": ["civic engagement"]}]}


def test_first_night_has_no_changes_and_finds_meetings():
    data = bills.build(CFG, None, EVENTS, date(2027, 1, 12), read=reader(("First reading", "2027-01-11")),
                       new_bills=lambda s: [])
    hb = data["bills"][0]
    assert [m["start"] for m in hb["next"]] == ["2027-01-14T08:00:00"]  # cancelled and past left out
    assert data["changes"] == []
    assert data["problems"] == ["HB 9999: the Legislature has no bill by that number yet"]


def test_changes_and_watch_for():
    first = bills.build(CFG, None, [], date(2027, 1, 12), read=reader(("First reading", "2027-01-11")),
                        new_bills=lambda s: [])
    second = bills.build(CFG, first, EVENTS, date(2027, 1, 13), read=reader(("First reading", "2027-01-11")),
                         new_bills=lambda s: ["HB 1117", "HB 1150", "HB 1151"])
    by_id = {c["id"]: c for c in second["changes"]}
    assert by_id["HB 1117"]["what"] == ["Scheduled: Public Hearing, Thu., Jan. 14 at 8 AM, House Community Safety"]
    assert "HB 1150" in by_id and "HB 1151" not in by_id
    assert second["watch"]["read"] == ["HB 1150", "HB 1151"]  # a bill we follow isn't read twice
    # The next night, the same match isn't reported again.
    third = bills.build(CFG, second, EVENTS, date(2027, 1, 14), read=reader(("Public hearing", "2027-01-14")),
                        new_bills=lambda s: ["HB 1150"])
    assert [c["id"] for c in third["changes"]] == ["HB 1117"]
    assert third["changes"][0]["what"] == ["Public hearing (2027-01-14)"]
    assert third["bills"][0]["changed"] == "2027-01-14"


def test_failed_read_keeps_last_details():
    first = bills.build(CFG, None, [], date(2027, 1, 12), read=reader(("First reading", "2027-01-11")),
                        new_bills=lambda s: [])

    def broken(bid, session):
        raise TimeoutError("timed out")
    second = bills.build(CFG, first, [], date(2027, 1, 13), read=broken, new_bills=lambda s: [])
    assert second["bills"][0]["action"] == "First reading"
    assert second["changes"] == []
    assert "HB 1117: timed out" in second["problems"]


def test_digest_and_comment_text():
    data = bills.build(CFG, None, EVENTS, date(2027, 1, 12), read=reader(("First reading", "2027-01-11")),
                       new_bills=lambda s: [])
    text = bills.digest(data)
    assert "**[HB 1117](https://app.leg.wa.gov/billsummary?BillNumber=1117&Year=2027)**" in text
    assert "Public Hearing, Thu., Jan. 14 at 8 AM" in text
    assert bills.quiet("@someone") != "@someone"
    assert bills.week_of(date(2027, 1, 14)) == date(2027, 1, 11)


def test_matches_needs_both_word_lists():
    w = {"words": ["civic engagement", "voting"], "also": ["custody", "incarcerat"]}
    assert bills.matches(w, {"title": "Voting", "long": "Concerning voting for people in custody."})
    assert not bills.matches(w, {"title": "Voting", "long": "Concerning voting by mail."})
    assert not bills.matches({"sponsor": "Farivar"}, {"sponsor": "Walsh"})
