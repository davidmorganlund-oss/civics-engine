import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "civics"))
import federal  # noqa: E402

FIXTURES = Path(__file__).parent / "fixtures"


def test_bill_urls():
    base = "https://www.congress.gov/bill/119th-congress/"
    assert federal.bill_url("H.R. 7396", "119") == base + "house-bill/7396"
    assert federal.bill_url("H.Res. 88", "119") == base + "house-resolution/88"
    assert federal.bill_url("H.J.Res. 12", "119") == base + "house-joint-resolution/12"
    assert federal.bill_url("S. 1234", "119") == base + "senate-bill/1234"
    assert federal.bill_url("S. Con. Res. 3", "119") == base + "senate-concurrent-resolution/3"
    assert federal.bill_url("Senate amendment to H.R. 1", "119") == ""


def test_parse_floor_skips_removed_items():
    week = federal.parse_floor((FIXTURES / "house_floor.xml").read_bytes())
    assert week["week"] == "2026-06-22" and week["congress"] == "119"
    assert [i["bill"] for i in week["items"]] == ["H.R. 7396", "H.J.Res. 12"]
    first = week["items"][0]
    assert first["title"] == "Native American Entrepreneurial Opportunity Act, as amended"
    assert first["kind"] == "suspension" and first["text_url"].startswith("https://")
    assert week["items"][1]["kind"] == "rule"


def test_elsewhere_only():
    assert federal.elsewhere_only("Air Plan Approval; Texas; Regional Haze")
    assert federal.elsewhere_only("Fisheries of the South Atlantic; Snapper-Grouper")
    assert not federal.elsewhere_only("Air Plan Approval; Washington; Spokane")
    assert not federal.elsewhere_only("Supplemental Nutrition Assistance Program: Work Requirements")
    assert not federal.elsewhere_only("Columbia River Salmon; Oregon and Washington")
    assert not federal.elsewhere_only("Wolves in Idaho and Montana")


def test_comment_rows_dedupe_filter_and_sort():
    docs = [
        {"document_number": "A", "title": "SNAP: Standard Utility Allowances", "comments_close_on": "2026-12-20",
         "agencies": [{"name": "Food and Nutrition Service"}, {"name": "Agriculture Department"}],
         "comment_url": "https://www.regulations.gov/commenton/FNS-1", "html_url": "https://fr/A"},
        {"document_number": "B", "title": "Closed already", "comments_close_on": "2026-12-01", "html_url": "https://fr/B"},
        {"document_number": "C", "title": "Marketing Order; Florida Avocados", "comments_close_on": "2026-12-30"},
        {"document_number": "D", "title": "Organic Standards", "comments_close_on": "2026-12-15", "html_url": "https://fr/D",
         "significant": True},
    ]
    rows = federal.comment_rows([("food", docs[:1]), ("farms", docs)], date(2026, 12, 9))
    assert [r["id"] for r in rows] == ["D", "A"]
    assert rows[1]["topic"] == "food" and rows[1]["comment_url"].startswith("https://www.regulations.gov/")
    assert rows[0]["comment_url"] == "https://fr/D" and rows[0]["significant"]


def test_regional_dockets_and_postal_codes():
    assert federal.elsewhere_only("Air Plan Approval; AK; Fairbanks PM2.5", "EPA-R10-OAR-2026-8551")
    assert not federal.elsewhere_only("Air Plan Approval; WA; Spokane", "EPA-R10-OAR-2026-1")
    assert federal.elsewhere_only("Endangered Species Status for Rio Grande Shiner", "FWS-R2-ES-2026-2278")
    assert not federal.elsewhere_only("Threatened Species Status for Streaked Horned Lark", "FWS-R1-ES-2026-3862")
    assert not federal.elsewhere_only("Reducing Complexity in Management of Leather Waste", "EPA-HQ-OLEM-2026-2773")


def test_topic_from_tagged_agencies():
    snap = {"agencies": [{"slug": "agriculture-department", "name": "Agriculture Department"},
                         {"name": "Food and Nutrition Service", "slug": None}]}
    assert federal.topic_for(snap, "farms") == "food"
    assert federal.topic_for({"agencies": [{"slug": "agriculture-department"}]}) == "farms"


def test_docket_ids():
    assert federal.docket_id("Docket No. FWS-R2-ES-2026-1651") == "FWS-R2-ES-2026-1651"
    assert federal.docket_id("DOL Docket No. ETA-2026-0133") == "ETA-2026-0133"
    assert federal.docket_id("Doc. No. AMS-FGIS-26-0265") == "AMS-FGIS-26-0265"
    assert federal.docket_id("Docket No. 261113-0006") == "261113-0006"
    assert federal.elsewhere_only("Species Status for Rio Grande Shiner", federal.docket_id("Docket No. FWS-R2-ES-2026-2278"))
