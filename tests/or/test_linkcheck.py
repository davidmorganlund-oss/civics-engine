"""Bot-check pages and dropped connections work for people: not broken links."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "civics"))
import linkcheck  # noqa: E402


def test_cloudflare_challenge():
    body = "<!DOCTYPE html><html><head><title>Just a moment...</title>"
    assert linkcheck.bot_check(403, {"Server": "cloudflare", "cf-ray": "x"}, body)
    assert linkcheck.bot_check(403, {"cf-mitigated": "challenge"}, "")
    assert linkcheck.bot_check(403, {"Server": "cloudflare"}, "<title>Attention Required! | Cloudflare</title>")


def test_akamai_and_others():
    assert linkcheck.bot_check(403, {"Server": "AkamaiGHost"}, "<HTML><HEAD><TITLE>Access Denied</TITLE>")
    assert linkcheck.bot_check(202, {"Server": "nginx"}, "<title>Robot Challenge Screen</title>")


def test_real_answers_are_not_bot_checks():
    assert not linkcheck.bot_check(404, {"Server": "cloudflare"}, "<title>Just a moment...</title>")
    assert not linkcheck.bot_check(200, {"Server": "cloudflare"}, "")
    assert not linkcheck.bot_check(403, {"Server": "nginx"}, "<title>403 Forbidden</title>")
    assert not linkcheck.bot_check(502, {"Server": "nginx"}, "<title>502 Bad Gateway</title>")


def test_only_clear_failures_are_broken():
    assert linkcheck.broken(404, "")
    assert linkcheck.broken(410, "")
    assert linkcheck.broken(0, linkcheck.NO_DNS)
    assert not linkcheck.broken(403, linkcheck.BOT_CHECK)
    assert not linkcheck.broken(0, linkcheck.DROPPED)
    assert not linkcheck.broken(0, "SSLError")
    assert not linkcheck.broken(503, "")


def test_fetch_sorts_failures(monkeypatch):
    import requests

    def refuse(*a, **k):
        raise requests.exceptions.ConnectionError("Remote end closed connection without response")
    monkeypatch.setattr(requests, "get", refuse)
    monkeypatch.setattr(linkcheck, "host_exists", lambda url: True)
    assert linkcheck.fetch("https://example.org/", "test")[:2] == (0, linkcheck.DROPPED)
    monkeypatch.setattr(linkcheck, "host_exists", lambda url: False)
    assert linkcheck.fetch("https://gone.example/", "test")[:2] == (0, linkcheck.NO_DNS)
