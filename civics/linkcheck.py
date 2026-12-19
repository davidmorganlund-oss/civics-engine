"""Tell a broken outside link from one that only turns automated checkers away.

Many agency sites sit behind a bot check (Cloudflare's "Just a moment...",
Akamai's "Access Denied", a "Robot Challenge Screen") or on a host that drops
connections from cloud servers such as GitHub's runners. People open those
pages fine, so the link checks count them as "works for people", not broken.
We read the answer as it comes and never try to get past the check.

Only these count as broken: 404 or 410, or a host name that no longer exists.
"""
from __future__ import annotations

import re
import socket
from urllib.parse import urlsplit

BOT_CHECK = "bot-check"   # a bot-check page: works for people
DROPPED = "dropped"       # the host answers DNS but drops our connection: works for people
NO_DNS = "DNS"            # the host name no longer exists: broken

_TITLES = re.compile(
    r"<title>\s*(just a moment|attention required|access denied|robot challenge screen"
    r"|please wait|checking your browser|ddos-guard|security check|captcha)",
    re.I)
_BODY = re.compile(r"cf-browser-verification|challenge-platform|_Incapsula_Resource|sucuri"
                   r"|errors\.edgesuite\.net|perimeterx|px-captcha|/cdn-cgi/challenge", re.I)


def bot_check(status: int, headers, body: str = "") -> bool:
    """True when an answer is a bot check rather than the page itself."""
    if status in (200, 404, 410):
        return False
    h = {k.lower(): str(v).lower() for k, v in dict(headers or {}).items()}
    if h.get("cf-mitigated") == "challenge":
        return True
    server = h.get("server", "")
    if status in (202, 401, 403, 429, 503, 520) and (
            "cloudflare" in server or "akamai" in server or "sucuri" in server
            or "x-iinfo" in h or "x-sucuri-id" in h):
        return True
    return bool(_TITLES.search(body or "") or _BODY.search(body or ""))


def host_exists(url: str) -> bool:
    host = urlsplit(url).hostname or ""
    try:
        socket.getaddrinfo(host, 443)
        return True
    except OSError:
        return False


def fetch(url: str, user_agent: str, timeout: int = 20) -> tuple[int, str, str]:
    """(status, note, final url). note is BOT_CHECK, DROPPED, NO_DNS, an
    exception name, or ""."""
    import requests
    try:
        r = requests.get(url, headers={"User-Agent": user_agent}, timeout=timeout,
                         allow_redirects=True, stream=True)
        body = ""
        if r.status_code not in (200, 404, 410):
            try:
                body = next(r.iter_content(16384, decode_unicode=False), b"").decode("utf-8", "replace")
            except Exception:
                body = ""
        r.close()
        return r.status_code, BOT_CHECK if bot_check(r.status_code, r.headers, body) else "", r.url
    except requests.exceptions.SSLError:
        return 0, "SSLError", url
    except requests.exceptions.ConnectionError:
        return 0, DROPPED if host_exists(url) else NO_DNS, url
    except Exception as exc:
        return 0, type(exc).__name__, url


def broken(status: int, note: str) -> bool:
    return status in (404, 410) or (status == 0 and note == NO_DNS)
