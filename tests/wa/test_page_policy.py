from pathlib import Path

ENGINE = Path(__file__).resolve().parents[2]


def test_security_policy_lets_google_analytics_send_hits():
    # GA4 sends hits to analytics.google.com and www.google.com; "*.analytics.google.com"
    # doesn't match the bare host, so the sites blocked their own analytics (Dec 2026).
    src = (ENGINE / "pages" / "framework.py").read_text()
    connect = src.split("connect-src", 1)[1].split(";", 1)[0]
    for host in ("https://analytics.google.com", "https://www.google.com", "https://*.google-analytics.com"):
        assert host in connect
    assert "doubleclick" not in src


def test_analytics_turns_off_signals_and_ad_personalization():
    js = (ENGINE / "site" / "analytics.js").read_text()
    assert "allow_google_signals: false" in js and "allow_ad_personalization_signals: false" in js
