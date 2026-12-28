"""The shared page builder for the Civics sites.

Every site's pages are written by its own tools/pages/gen.py, which holds that
state's words (guides, page text, the Spanish versions). This module holds
everything else, so the three sites share one build and one look:

  - the page head (security policy, analytics, share card, icons, fonts)
  - the banner, the navigation and the footer, in English and Spanish
  - the guide and Engage page templates
  - the landmark labels, search tags (canonical, hreflang, structured data),
    the sitemap, robots.txt and the page-not-found page

Settings come from the site's state.yml (name, domain, state) and its
`pages:` block (analytics ID, theme color, extra script hosts, nav).

    from framework import Site
    site = Site()                 # reads state.yml from the site repository
    site.write("about.html", site.page(...))
    site.finish()                 # landmarks, search tags, sitemap, 404
"""
from __future__ import annotations

import hashlib
import html
import json
import os
import re
from pathlib import Path

import yaml

ROOT = Path(os.environ.get("CIVICS_SITE") or Path.cwd()).resolve()
ENGINE = Path(__file__).resolve().parents[1]
# Files every installed copy of the app keeps for offline use, where the site has them.
SHELL = ["/", "/index.html", "/styles.css", "/app.js", "/engage.html", "/legislature.html", "/legislature.js",
         "/reps.html", "/reps.js", "/districts.js", "/privacy.html", "/about.html", "/coverage.html", "/coverage.js",
         "/federal.html", "/federal.js", "/disaster.html", "/disaster.js",
         "/spotlight.js", "/data/calendar.json", "/es/legislature.html", "/local.js", "/es/", "/es/index.html", "/es/reps.html", "/es/engage.html", "/es/about.html",
         "/es/privacy.html", "/fonts/inter-latin-400-normal.woff2", "/fonts/inter-latin-600-normal.woff2",
         "/fonts/source-serif-4-latin-700-normal.woff2", "/fonts/barlow-condensed-latin-500-normal.woff2",
         "/icon-192.png", "/barnone-phoenix.png", "/manifest.webmanifest", "/app-install.js", "/icon-512.png",
         "/apple-touch-icon.png", "/state.js"]

FONTS = ('<link rel="preload" href="{up}fonts/inter-latin-400-normal.woff2" as="font" type="font/woff2" crossorigin>\n'
         '<link rel="preload" href="{up}fonts/source-serif-4-latin-700-normal.woff2" as="font" type="font/woff2" crossorigin>')
REPORT = "admin@barnoneinc.org"

# Navigation. Each entry: key, page, English label, English short label
# (phones), Spanish label, Spanish short label for a page with no Spanish
# version (then marked "en inglés"), and Spanish label when there is one.
# Which entries a site shows, in what order, is state.yml pages.nav; which
# pages have a Spanish version is pages.spanish.
NAV = {
    "calendar": ("index.html", "Community Calendar", "Calendar", "Calendario comunitario", "Calendario"),
    "engage": ("engage.html", "Engage", None, "Participe", None),
    "legislature": ("legislature.html", "Legislature", None, "Legislatura (en inglés)", "Legislatura"),
    "federal": ("federal.html", "Congress", None, "Congreso (en inglés)", "Congreso"),
    # One menu entry for both lawmaking pages: the state Legislature and Congress,
    # with a switch between them at the top of each (bills_switch).
    "bills": ("legislature.html", "Bills & Votes", "Bills", "Leyes y votaciones", "Leyes"),
    "reps": ("reps.html", "My representatives", "My reps", "Mis representantes", "Mis reps"),
}
SPANISH_LABEL = {"legislature.html": "Legislatura", "federal.html": "Congreso"}
BILLS_PAGES = ("legislature", "federal")
# Footer links: key, page, English, Spanish when there's a Spanish page, and
# when there isn't (linked from /es/ too, marked "en inglés").
FOOTER = [
    ("about", "about.html", "About", "Acerca de {site}", "About (en inglés)"),
    ("coverage", "coverage.html", "Coverage", "Cobertura", "Cobertura (en inglés)"),
    ("federal", "federal.html", "Congress", "Congreso", "Congreso (en inglés)"),
    ("disaster", "disaster.html", "Disaster help", "Ayuda en desastres", "Ayuda en desastres (en inglés)"),
    ("privacy", "privacy.html", "Privacy", "Privacidad", "Privacy (en inglés)"),
]
SPANISH = ["index.html", "engage.html", "reps.html", "about.html", "privacy.html"]


class Site:
    def __init__(self, root: Path = ROOT):
        self.root = root
        self.state = yaml.safe_load((root / "state.yml").read_text())
        self.cfg = self.state.get("pages") or {}
        self.name = self.state["site"]                       # CivicsID
        self.abbr = self.state["abbr"]                       # ID
        self.place = self.state["state"]                     # Idaho
        self.url = f"https://{self.state['domain']}/"
        self.out = root / "site"
        self.nav = self.cfg.get("nav") or [k for k, *_ in NAV]
        self.footer_links = self.cfg.get("footer") or ["about", "privacy"]
        self.spanish = set(self.cfg.get("spanish") or SPANISH)
        self.written: list[str] = []
        # Pages ask for the stylesheet by version, so a browser's saved copy
        # gives way as soon as the styles change.
        css = (ENGINE / "site" / "base.css").read_bytes() + (root / "tools" / "brand" / "palette.css").read_bytes()
        self.css_version = hashlib.sha1(css).hexdigest()[:8]

    # ---------- the parts of every page ----------
    def head(self, title, up, desc, share=None, lang="en", scripts=""):
        """scripts: extra hosts this page may load scripts from, for its CSP."""
        share = share or title.split(" | ")[0]
        es_card = lang == "es" and (self.out / "share-es.png").exists()
        alt = self.cfg.get("share_alt", {})
        card_alt = alt.get("es" if es_card else "en") or (
            f"{self.name}: Participe, {self.place}." if es_card else f"{self.name}: Get Engaged, {self.place}.")
        ga = self.cfg["analytics"]
        return f'''<!doctype html>
<html lang="{lang}"{f' data-base="{up}"' if up else ""}>
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'self'; script-src 'self' https://www.googletagmanager.com https://geocoding.geo.census.gov{scripts}; style-src 'self' 'unsafe-inline'; img-src 'self' data: https://*.google-analytics.com https://*.googletagmanager.com https://analytics.google.com https://www.google.com; font-src 'self'; connect-src 'self' https://*.google-analytics.com https://*.analytics.google.com https://analytics.google.com https://www.google.com https://*.googletagmanager.com; manifest-src 'self'; worker-src 'self'; object-src 'none'; base-uri 'self'; form-action 'self'; upgrade-insecure-requests">
<meta name="referrer" content="strict-origin-when-cross-origin">
<script async src="https://www.googletagmanager.com/gtag/js?id={ga}"></script>
<script src="{up}analytics.js"></script>
<title>{html.escape(title)}</title>
<meta name="description" content="{html.escape(desc, quote=True)}">
<meta property="og:site_name" content="{self.name}">
<meta property="og:title" content="{html.escape(share, quote=True)}">
<meta property="og:description" content="{html.escape(desc, quote=True)}">
<meta property="og:type" content="website">
<meta property="og:image" content="{self.url}{"share-es.png" if es_card else "share.png"}">
<meta property="og:image:width" content="1200">
<meta property="og:image:height" content="630">
<meta property="og:image:alt" content="{card_alt}">
<meta name="twitter:card" content="summary_large_image">
<meta name="theme-color" content="{self.cfg["theme_color"]}">
<link rel="manifest" href="{up}manifest.webmanifest">
<link rel="icon" href="{up}favicon.ico" sizes="32x32">
<link rel="icon" href="{up}icon-192.png" type="image/png">
<link rel="apple-touch-icon" href="{up}apple-touch-icon.png">
<meta name="apple-mobile-web-app-title" content="{self.name}">
<meta name="apple-mobile-web-app-capable" content="yes">
<meta name="mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-status-bar-style" content="default">
{FONTS.format(up=up)}
<link rel="stylesheet" href="{up}styles.css?v={self.css_version}">
<script src="{up}app-install.js" defer></script>
</head>
<body>'''

    def top(self, up, current, lang="en", alt=None):
        """The notice band, the banner and the navigation. up: the way from this
        page to its language's folder ("" or "../" in English, "" or "../" in
        /es/). alt: this page in the other language."""
        es = lang == "es"
        notice = (f'<aside class="notice" aria-label="Acerca de {self.name}">Un proyecto de BarNone, una organización sin fines de lucro. No está afiliado a ninguna agencia de gobierno.</aside>'
                  if es else f'<aside class="notice" aria-label="About {self.name}">A project of BarNone, a nonprofit. Not affiliated with any government agency.</aside>')
        switch = (f'\n  <a class="lang-switch" href="{alt}" lang="{"en" if es else "es"}" hreflang="{"en" if es else "es"}">{"English" if es else "Español"}</a>'
                  if alt else "")
        links = []
        for key in self.nav:
            href, en, en_s, sp, sp_s = NAV[key]
            has_es = href in self.spanish
            label, short = (sp, sp_s) if es else (en, en_s)
            if es and has_es and key != "bills":
                label, short = SPANISH_LABEL.get(href, sp), (None if href in SPANISH_LABEL else sp_s)
            on = key == current or (key == "bills" and current in BILLS_PAGES)
            cur = ' aria-current="page"' if on else ""
            target = href
            if href == "index.html":  # the calendar by its folder address, the one search engines index
                target = "" if up else "./"
            link = f"{up}{target}"
            extra = ""
            if es and not has_es:  # English-only pages are linked from /es/ one folder up
                link, extra = f"{up}../{href}", ' hreflang="en"'
            if short:  # a shorter label on phones; the full name stays for screen readers
                links.append(f'    <a href="{link}"{extra}{cur} aria-label="{label}"><span class="full">{label}</span><span class="short">{short}</span></a>')
            else:
                links.append(f'    <a href="{link}"{extra}{cur}>{label}</a>')
        return f'''{notice}

<header class="top"><div class="wrap">
  <a class="brand" href="{up or './'}">Civics<span>{self.abbr}</span></a>{switch}
  <nav aria-label="{"Principal" if es else "Main"}">
{chr(10).join(links)}
  </nav>
</div></header>'''

    def footer(self, up, first, lang="en"):
        """up: the way from this page to the site root."""
        es = lang == "es"
        if es:
            by = (f'<p class="by-barnone"><a href="https://barnoneinc.org"><img src="{up}barnone-phoenix.png" alt="" width="28" height="28">'
                  f'<span>Un servicio de <strong>BarNone, Inc.</strong></span></a> Una organización independiente sin fines de lucro. {self.name} no es un sitio '
                  'de gobierno, no está afiliado a ninguna agencia de gobierno y no habla en nombre de ningún cargo público.</p>')
        else:
            by = (f'<p class="by-barnone"><a href="https://barnoneinc.org"><img src="{up}barnone-phoenix.png" alt="" width="28" height="28">'
                  f'<span>A service of <strong>BarNone, Inc.</strong></span></a> An independent nonprofit. {self.name} is not a government website, '
                  'is not affiliated with any government agency, and does not speak for any public office.</p>')
        links = []
        for key, href, en, sp, sp_en in FOOTER:
            if key not in self.footer_links:
                continue
            if es and href in self.spanish:
                links.append(f'<a href="{up}es/{href}">{sp.format(site=self.name)}</a>')
            elif es:
                links.append(f'<a href="{up}{href}" hreflang="en">{sp_en}</a>')
            else:
                links.append(f'<a href="{up}{href}">{en}</a>')
            if key == "privacy":
                links.append(f'<a href="{up}{"es/about.html#accesibilidad" if es else "about.html#accessibility"}">{"Accesibilidad" if es else "Accessibility"}</a>')
        subject = "reportar%20un%20problema" if es else "report%20a%20problem"
        report = "Reportar un problema o una reunión que falta" if es else "Report a problem or a missing meeting"
        links.append(f'<a href="mailto:{REPORT}?subject={self.name}%3A%20{subject}">{report}</a>')
        return f'''<footer><div class="wrap">
  <p>{first}</p>
  {by}
  <p class="footer-links">{" · ".join(links)}</p>
</div></footer>'''

    # ---------- whole pages ----------
    def page(self, path, *, title, desc, body, foot, current="", alt=None, share=None, skip=("#main", "Skip to content"),
             scripts="", tail=""):
        """Write one page. path is relative to site/ ("about.html",
        "es/guides/courts.html"); the ways up to the assets and to the
        language folder follow from it. body is everything between the banner
        and the footer; tail, the script tags after the footer."""
        lang = "es" if path.startswith("es/") else "en"
        if "<!-- opportunities -->" in body:
            self.feature_script("spotlight.js")
            body = body.replace("<!-- opportunities -->", self.opportunities(lang == "es", "../" * path.count("/")))
        depth = path.count("/")
        to_root = "../" * depth
        to_lang = "../" * (depth - 1 if lang == "es" else depth)
        if path == "404.html":
            to_root = to_lang = "/"
        # body arrives wrapped in one newline at each end (written as f"""\n...\n""").
        body = body[1:] if body.startswith("\n") else body
        body = body[:-1] if body.endswith("\n") else body
        text = f'''{self.head(title, to_root, desc, share, lang, scripts)}
<a class="skip" href="{skip[0]}">{skip[1]}</a>
{self.top(to_lang, current, lang, alt)}
{body}
{self.footer(to_root, foot, lang)}{tail}
</body>
</html>
'''
        self.write(path, text)
        return text

    def write(self, path, text):
        target = self.out / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text)
        self.written.append(path)

    def guide(self, slug, g, *, lang="en", title=None, desc=None, alt=None, reviewed=None):
        """One guide page. g: {title, lede, cat, body, sources: [(url, text)]}."""
        es = lang == "es"
        path = f"{'es/' if es else ''}guides/{slug}.html"
        # Sources are mostly English pages, so a Spanish guide marks them hreflang="en".
        mark = ' hreflang="en"' if es else ""
        sources = "\n".join(f'    <li><a href="{html.escape(u, quote=True)}" rel="noopener"{mark}>{html.escape(t)}</a></li>' for u, t in g["sources"])
        up = "../../" if es else "../"
        tail = f'\n<script src="{up}local.js"></script>' if 'class="near-you"' in g["body"] else ""
        reviewed = reviewed or (self.cfg.get("reviewed_es") if es else self.cfg.get("reviewed")) or (
            "Revisado en noviembre de 2026. Esta guía es información general, no asesoría legal. Las reglas cambian, así que revise las fuentes antes de depender de un plazo."
            if es else "Last reviewed November 2026. This guide is general information, not legal advice. Rules change, so check the linked sources before you rely on a deadline.")
        body = f'''

<main class="wrap narrow guide" id="guide">
  <p class="eyebrow"><a href="../engage.html">{"Participe" if es else "Engage"}</a> · {g["cat"]}</p>
  <h1>{html.escape(g["title"])}</h1>
  <p class="lede">{html.escape(g["lede"])}</p>
{g["body"].strip(chr(10))}

  <h2>{"Fuentes" if es else "Sources"}</h2>
  <ul class="sources-list">
{sources}
  </ul>
  <p class="muted">{reviewed}</p>
</main>

'''
        # "short" and "desc" in a guide: a shorter <title> and meta description
        # for guides whose heading or lede runs past what search results show.
        return self.page(path, title=f"{title or g.get('short') or g['title']} | {self.name}", desc=desc or g.get("desc") or g["lede"], share=None if es else g["title"],
                         body=body, current="engage", alt=alt, skip=("#guide", "Ir a la guía" if es else "Skip to guide"),
                         foot="Cada guía cita sus fuentes para que usted pueda verificarlas." if es else "Every guide lists its sources so you can check them yourself.",
                         tail=tail)

    def engage(self, sections, guides, *, lang="en", title, desc, h1, lede, foot, after="", alt=None):
        """The Engage page: sections of links to guides and pages.
        sections: [(heading, [(href, label or None, blurb)])]. Every guide must be listed."""
        es = lang == "es"
        blocks, listed = [], set()
        for i, (heading, items) in enumerate(sections):
            style = ' style="margin-top: 20px"' if i else ""
            rows = []
            for href, label, blurb in items:
                if href.startswith("guides/"):
                    slug = href[7:-5]
                    listed.add(slug)
                    label = label or guides[slug]["title"]
                rows.append(f'    <li><a href="{href}">{html.escape(label)}<span>{html.escape(blurb)}</span></a></li>')
            blocks.append(f'  <h2{style}>{heading}</h2>\n  <ul class="guide-links">\n' + "\n".join(rows) + "\n  </ul>")
        assert listed == set(guides), (listed ^ set(guides))
        body = f'''

<section class="hero plain"><div class="wrap">
  <h1>{h1}</h1>
  <p class="lede">{lede}</p>
</div></section>

<main class="wrap" id="guides" style="padding-block: 32px 64px; display: flex; flex-direction: column; gap: 20px">
{chr(10).join(chr(10) + b if i and not es else b for i, b in enumerate(blocks))}{after}
</main>

'''
        return self.page("es/engage.html" if es else "engage.html", title=title, desc=desc, body=body, foot=foot,
                         current="engage", alt=alt, skip=("#guides", "Ir a las guías" if es else "Skip to guides"))

    # ---------- shared feature pages ----------
    def feature_script(self, name):
        """Copy a shared page script from the engine into site/."""
        (self.out / name).write_text((ENGINE / "site" / name).read_text())

    def coverage(self):
        """The coverage page, in English and Spanish: every calendar the nightly
        run reads, county by county (coverage.js, from data/status.json)."""
        self.feature_script("coverage.js")
        for lang in ("en", "es"):
            es = lang == "es"
            if es:
                hero = ("Qué cubre el calendario", f"Cada calendario público que lee {self.name}, condado por condado, y cuándo lo leímos con éxito por última vez.")
                rows = ('<p id="cov-summary" class="muted js-only">Cargando…</p>', "Esta lista necesita JavaScript, que está desactivado en su navegador.",
                        f'¿No ve su ciudad, su distrito escolar o su biblioteca? Es posible que todavía no publique en internet un calendario que podamos leer. <a href="about.html">Acerca de los listados</a>.</p>\n  <p class="muted">Los nombres de las agencias y de los calendarios aparecen tal como los publica cada una, casi siempre en inglés.')
            else:
                hero = ("What the calendar covers", f"Every public calendar {self.name} reads, county by county, and when we last read it successfully.")
                rows = ('<p id="cov-summary" class="muted js-only">Loading…</p>', "This list needs JavaScript, which is turned off in your browser.",
                        'Don’t see your city, school district or library? It may not publish a calendar online that we can read yet. <a href="about.html">About the listings</a>.')
            body = f'''

<section class="hero plain"><div class="wrap">
  <h1>{hero[0]}</h1>
  <p class="lede">{hero[1]}</p>
</div></section>

<main class="wrap guide-body" id="coverage" style="padding-block: 32px 64px; display: flex; flex-direction: column; gap: 16px; max-width: 760px">
  {rows[0]}
  <div id="cov-list"></div>
  <noscript><p class="muted">{rows[1]}</p></noscript>
  <p class="muted">{rows[2]}</p>
</main>

'''
            up = "../" if es else ""
            self.page("es/coverage.html" if es else "coverage.html", body=body,
                      title=f"{'Cobertura' if es else 'Coverage'} | {self.name}",
                      desc=(f"Cada calendario público que lee {self.name} cada noche, condado por condado, y cuándo se leyó por última vez." if es
                            else f"Every public calendar {self.name} reads each night, county by county, and when each was last read."),
                      alt="../coverage.html" if es else "es/coverage.html", skip=("#coverage", "Ir al contenido" if es else "Skip to content"),
                      foot=("Los calendarios se leen cada noche. Si uno no responde, el sitio sigue mostrando lo que publicó antes." if es
                            else "Calendars are read every night. When one can't be reached, the site keeps showing what it listed before."),
                      tail=f'\n<script src="{up}state.js"></script>\n<script src="{up}coverage.js"></script>')

    def disaster(self):
        """Disaster help, in English and Spanish: federal disaster declarations
        taking applications now (disaster.js, from data/disasters.json, which
        the engine's civics/disasters.py writes). state.yml pages.disaster_help
        lists the state's own help (its 211 line, its insurance regulator):
        {first: [...], then: [...]} in English and the same under first_es,
        then_es, each item an HTML list entry's contents."""
        self.feature_script("disaster.js")
        cfg = self.cfg.get("disaster_help") or {}
        generic = {
            "en": ['<strong>Disaster Distress Helpline</strong>: call or text 1-800-985-5990 to talk with a counselor any time, free. In a mental health crisis, call or text 988.',
                   '<strong>Low-interest disaster loans</strong> for homeowners, renters, businesses and nonprofits come from the <a href="https://www.sba.gov/funding-programs/disaster-assistance" rel="noopener">U.S. Small Business Administration</a>.'],
            "es": ['<strong>Línea de Ayuda para Afectados por Catástrofes</strong>: llame o envíe un mensaje de texto al 1-800-985-5990 (oprima 2 para español) para hablar con un consejero en cualquier momento, gratis. En una crisis de salud mental, llame o envíe un mensaje al 988.',
                   '<strong>Préstamos por desastre a bajo interés</strong> para propietarios, inquilinos, negocios y organizaciones sin fines de lucro, de la <a href="https://www.sba.gov/funding-programs/disaster-assistance" rel="noopener" hreflang="en">Administración de Pequeños Negocios (SBA, en inglés)</a>.'],
        }
        place = self.place
        for lang in ("en", "es"):
            es = lang == "es"
            sfx = "_es" if es else ""
            items = cfg.get("first" + sfx, []) + generic[lang] + cfg.get("then" + sfx, [])
            more = "\n".join(f"        <li>{i}</li>" for i in items)
            body = (ENGINE / "pages" / "templates" / f"disaster{sfx}.html").read_text().format(state=place, more_help=more)
            up = "../" if es else ""
            self.page("es/disaster.html" if es else "disaster.html", body="\n" + body,
                      title=(f"Ayuda por desastres: solicite asistencia de FEMA en {place} | {self.name}" if es
                             else f"Disaster Help: Apply for FEMA Assistance in {place} | {self.name}"),
                      desc=(f"Las declaraciones federales de desastre en {place} que aceptan solicitudes de propietarios e inquilinos, con fechas límite, centros de recuperación y otros lugares donde pedir ayuda." if es
                            else f"Federal disaster declarations in {place} that are taking applications from homeowners and renters, with deadlines, recovery centers and where else to get help."),
                      share=(f"Ayuda por desastres: solicite asistencia de FEMA en {place}" if es else f"Disaster Help: Apply for FEMA Assistance in {place}"),
                      alt="../disaster.html" if es else "es/disaster.html",
                      skip=("#apply", "Ir a la ayuda que puede solicitar" if es else "Skip to disaster aid you can apply for"),
                      foot=("Las declaraciones y fechas límite vienen de los datos públicos de FEMA (OpenFEMA) y se actualizan cada noche. <span id=\"updated\"></span> Los centros de recuperación y los enlaces locales se agregan a mano a partir de anuncios de FEMA y de los gobiernos estatal y locales. FEMA puede extender una fecha límite o agregar condados, así que revise DisasterAssistance.gov antes de actuar." if es
                            else "Declarations and deadlines come from FEMA’s public data (OpenFEMA) and are refreshed every night. <span id=\"updated\"></span> Recovery centers and local links are added by hand from FEMA, state and local government announcements. FEMA can extend a deadline or add counties, so check DisasterAssistance.gov before you act."),
                      tail=f'\n<script src="{up}state.js"></script>\n<script src="{up}disaster.js"></script>')

    def federal(self):
        """The Congress page, in English and Spanish: what the U.S. House votes
        on this week and federal rules open for comment (federal.js, from
        data/federal.json, which the engine's civics/federal.py writes), and the
        state's senators (data/officials.json)."""
        self.feature_script("federal.js")
        place = self.place
        for lang in ("en", "es"):
            es = lang == "es"
            body = self.bills_switch("federal", es) + (ENGINE / "pages" / "templates" / f"federal{'_es' if es else ''}.html").read_text().format(state=place)
            guide = "guides/federal-agencies.html"
            if es and not (self.out / "es" / guide).exists():
                # No Spanish guide yet (CivicsOR): link the English one.
                body = body.replace(f'<a class="link" href="{guide}">Cómo tratar con las agencias federales</a>',
                                    f'<a class="link" href="../{guide}" hreflang="en">Cómo tratar con las agencias federales (en inglés)</a>')
            up = "../" if es else ""
            self.page("es/federal.html" if es else "federal.html", body="\n" + body, current="federal",
                      title=(f"El Congreso y las reglas federales: dé su opinión | {self.name}" if es
                             else f"Congress and Federal Rules: Have Your Say | {self.name}"),
                      desc=(f"Qué votará la Cámara de Representantes de EE. UU., qué reglas federales aceptan comentarios del público y cómo comunicarse con los miembros del Congreso de {place}." if es
                            else f"What the U.S. House is scheduled to vote on, federal rules open for public comment, and how to reach {place}’s members of Congress."),
                      share=("El Congreso y las reglas federales: dé su opinión" if es else "Congress and Federal Rules: Have Your Say"),
                      alt="../federal.html" if es else "es/federal.html",
                      skip=("#votes", "Ir a las votaciones" if es else "Skip to the votes"),
                      foot=(f"El calendario de la Cámara viene de su propia lista “Bills This Week” y las reglas propuestas del Federal Register (Registro Federal); ambos se actualizan cada noche. <span id=\"updated\"></span> {self.name} muestra lo que está programado y enlaza el texto oficial. No tomamos posición sobre proyectos de ley ni reglas. Los calendarios cambian, así que revise la página oficial antes de actuar." if es
                            else f"The House floor schedule comes from the House’s own “Bills This Week” feed and proposed rules from the Federal Register; both are refreshed every night. <span id=\"updated\"></span> {self.name} lists what’s scheduled and links the official text. We don’t take positions on bills or rules. Schedules change, so check the official page before you act."),
                      tail=f'\n<script src="{up}state.js"></script>\n<script src="{up}federal.js"></script>')

    def legislature(self):
        """The Legislature, day by day, in English and Spanish: every committee
        meeting with the bills on its agenda, topic filters and the links to
        weigh in (legislature.js, from the events with category "legislature").
        What differs by state is state.yml pages.legislature."""
        leg = self.cfg["legislature"]
        self.feature_script("legislature.js")
        for lang in ("en", "es"):
            es = lang == "es"
            t = leg["es" if es else "en"]
            up = "../" if es else ""
            en_mark = ' hreflang="en"' if es else ""
            ext = lambda href, text: f'<a class="link" href="{href}" rel="noopener"{en_mark}>{text}</a>'
            terms = "\n".join(f"      <p><strong>{k}.</strong> {v}</p>" for k, v in t["terms"])
            if t.get("testify_steps"):
                how = '      <ol class="tight">\n' + "\n".join(f"        <li>{s}</li>" for s in t["testify_steps"]) + "\n      </ol>"
            else:
                how = f"      <p>{t['testify_text']}</p>"
            guide = "guides/weigh-in-on-a-state-bill.html"
            if es and not (self.out / "es" / guide).exists():
                guide_link = f'<a class="link" href="../{guide}" hreflang="en">Cómo opinar sobre un proyecto de ley (en inglés)</a>'
            else:
                guide_link = f'<a class="link" href="{guide}">{"Cómo opinar sobre un proyecto de ley" if es else "How to weigh in on a bill"}</a>'
            note = f'\n  <p class="small" id="session-note">{t["note"]}</p>' if t.get("note") else ""
            english = ('\n    <p class="small muted">Los nombres de los comités, los títulos de los proyectos de ley y las agendas vienen de la Legislatura y están en inglés.</p>'
                       if es else "")
            body = self.bills_switch("legislature", es) + f'''
<section class="hero"><div class="wrap">
  {"" if "bills" in self.nav else f'<p class="eyebrow light">{t["eyebrow"]}</p>'}
  <h1>{t["h1"]}</h1>
  <p class="lede">{t["lede"]}</p>{note}
</div></section>

<div class="wrap layout">
  <main class="main" id="hearings">
    <section class="following" id="following" aria-labelledby="following-heading" hidden>
      <div class="heading">
        <h2 id="following-heading">{"Proyectos de ley que seguimos" if es else "Bills we’re following"}</h2>
        <span id="following-count"></span>
      </div>
      <p class="muted following-note">{"Seguir un proyecto de ley no significa que lo apoyemos ni que nos opongamos. La descripción y las acciones vienen de la Legislatura, en inglés." if es else "Following a bill doesn’t mean we support or oppose it. Each description and action comes from the Legislature."}</p>
      <div class="list" id="following-list"></div>
    </section>
    <div class="heading">
      <h2 id="day-heading">{"Reuniones de comités" if es else "Committee meetings"}</h2>
      <span id="day-count"></span>
    </div>
    <div class="chips days scroll" role="group" aria-label="{"Elija un día" if es else "Pick a day"}" id="days"></div>
    <div class="find">
      <label for="bill">{"Busque un proyecto de ley o una palabra" if es else "Find a bill or a word"}</label>
      <input id="bill" type="search" placeholder="{"Un número o una palabra en inglés" if es else "A bill number or a word"}: {leg["example"]}, sentencing, rent" autocomplete="off">
    </div>
    <div class="topics-wrap" id="topics-wrap" hidden>
      <p class="topics-label" id="topics-label">{"Siga un tema" if es else "Follow a topic"}</p>
      <div class="chips scroll" role="group" aria-labelledby="topics-label" id="topics"></div>
    </div>{english}
    <div class="list" id="list" aria-live="polite"><p class="empty js-only">{"Cargando las reuniones de comités…" if es else "Loading committee meetings…"}</p></div>
    <noscript><p class="empty">{"Esta lista necesita JavaScript, que está desactivado en su navegador. La Legislatura publica cada reunión de comité en" if es else "This list needs JavaScript, which is turned off in your browser. The Legislature posts every committee meeting at"} <a href="{leg["schedule_url"]}"{en_mark}>{leg["schedule_label"]}</a>{" (en inglés)" if es else ""}.</p></noscript>
  </main>

  <aside class="side">
    <div class="card">
      <h2>{"Qué significan las palabras de la agenda" if es else "What the agenda words mean"}</h2>
{terms}
    </div>
    <div class="card">
      <h2>{t["testify_title"]}</h2>
{how}
      {ext(leg["testify_url"], t["testify_link"])}
      {guide_link}
      <a class="link" href="reps.html">{"Encuentre a sus legisladores" if es else "Find your legislators"}</a>
    </div>
    <div class="card">
      <h2>{"Véalo en vivo" if es else "Watch it live"}</h2>
      <p>{t["watch_text"]}</p>
      {ext(leg["watch_home"], t["watch_link"])}
    </div>
    <div class="card">
      <h2>{"Téngalo en su teléfono" if es else "Get it on your phone"}</h2>
      <p>{"Suscríbase una vez y cada reunión de comité aparecerá en la aplicación de calendario que ya usa." if es else "Subscribe once and every committee meeting shows up in the calendar app you already use."}</p>
      <a class="link" href="{up}data/ics/statewide.ics">{"Suscribirse a las reuniones de comités de la Legislatura" if es else "Subscribe to Legislature committee meetings"}</a>
    </div>
  </aside>
</div>
'''
            foot = (f"Las reuniones de los comités vienen del propio calendario de la Legislatura y se actualizan cada noche. <span id=\"updated\"></span> Los temas se asignan por palabras clave del nombre del comité y de la descripción de cada proyecto de ley, así que son una guía, no una categoría oficial. Las agendas cambian, así que revise la página de la Legislatura antes de ir." if es
                    else "Committee meetings come from the Legislature’s own calendar and are refreshed every night. <span id=\"updated\"></span> Topics are matched by keyword from the committee’s name and each bill’s description, so they’re a guide, not an official category. Agendas change, so check the Legislature’s page before you go.")
            self.page("es/legislature.html" if es else "legislature.html", body=body, current="legislature",
                      title=f"{t['title']} | {self.name}", desc=t["desc"], share=t["title"],
                      alt="../legislature.html" if es else "es/legislature.html",
                      skip=("#hearings", "Ir a las reuniones" if es else "Skip to the meetings"), foot=foot,
                      tail=f'\n<script src="{up}state.js"></script>\n<script src="{up}legislature.js"></script>')

    def opportunities(self, es, up):
        """The "Help & opportunities" box at the top of the homepage sidebar:
        what we pass along from other organizations (state.yml
        pages.opportunities: grants, disaster aid, events), then a standing
        link to the disaster help page. An item with until (an ISO time)
        removes itself once that passes (spotlight.js); one with counties
        steps aside when someone picks a county it doesn't cover (app.js)."""
        sfx = "_es" if es else ""
        items = []
        for o in self.cfg.get("opportunities") or []:
            g = lambda k: o.get(k + sfx) or o.get(k, "")
            attrs = f' data-until="{o["until"]}"' if o.get("until") else ""
            if o.get("counties"):
                attrs += f' data-counties="{",".join(o["counties"])}"'
            outside = o["link"].startswith("http")
            link_attrs = (' rel="noopener"' + (' hreflang="en"' if es else "")) if outside else ""
            href = o["link"]  # a page of ours is linked as is: es/ has its own copy
            items.append(f'''      <li{attrs}>
        <p class="opp-kind">{g("kind")}</p>
        <a class="opp-title" href="{href}"{link_attrs}>{g("title")}</a>
        <p class="opp-text">{g("text")}</p>
      </li>''')
        items.append(f'''      <li>
        <p class="opp-kind">{"Ayuda por desastres" if es else "Disaster help"}</p>
        <a class="opp-title" href="disaster.html">{f"Desastres declarados en {self.place}: fechas límite y dónde pedir ayuda" if es else f"Declared disasters in {self.place}: deadlines and where to get help"}</a>
      </li>''')
        note = ""
        if len(items) > 1:
            note = (f'      <p class="small muted">Lo que compartimos lo ofrecen otras organizaciones, no {self.name}.</p>\n' if es
                    else f'      <p class="small muted">Offered by other organizations, not {self.name}. We pass them along.</p>\n')
        return f'''<div class="card opportunities">
      <h2>{"Ayuda y oportunidades" if es else "Help &amp; opportunities"}</h2>
      <ul class="plain">
{chr(10).join(items)}
      </ul>
{note}    </div>
    <script src="{up}spotlight.js"></script>'''

    def bills_switch(self, which, es):
        """Tabs at the top of both pages under Bills & Votes: the state
        Legislature and Congress, each saying what it covers. The open tab
        joins the page's banner below it. Only with the combined menu entry."""
        if "bills" not in self.nav:
            return ""
        city = ((self.cfg.get("legislature") or {}).get("capitol") or "").split(",")[-1].strip()
        items = (("legislature", "legislature.html",
                  f"Legislatura de {self.place}" if es else f"{self.place} Legislature",
                  f"Leyes estatales · {city}" if es else f"State laws · {city}"),
                 ("federal", "federal.html", "Congreso de EE. UU." if es else "U.S. Congress",
                  "Leyes federales · Washington, D.C." if es else "Federal laws · Washington, D.C."))
        tabs = "".join(
            f'<a href="{href}"{' aria-current="page"' if key == which else ""}><strong>{name}</strong><span>{sub}</span></a>'
            for key, href, name, sub in items)
        label = "Leyes y votaciones" if es else "Bills &amp; Votes"
        return f'\n<nav class="switch" aria-label="{label}"><div class="wrap"><span class="switch-label">{label}</span>{tabs}</div></nav>'

    # ---------- after every page is written ----------
    def assets(self):
        """The shared stylesheet with this state's colors, and the small shared
        scripts: analytics, the install button and the offline service worker."""
        palette = (self.root / "tools" / "brand" / "palette.css").read_text().rstrip("\n")
        base = (ENGINE / "site" / "base.css").read_text()
        assert "/* state palette */" in base
        (self.out / "styles.css").write_text(base.replace("/* state palette */", palette, 1))
        fill = {"{{SITE}}": self.name, "{{ANALYTICS}}": self.cfg["analytics"], "{{PREFIX}}": self.name.lower() + "-"}
        shell = [f for f in SHELL if f in ("/", "/es/") or (self.out / f.lstrip("/")).exists()]
        lines, line = [], "  "
        for i, f in enumerate(shell):
            item = f"'{f}'" + (", " if i < len(shell) - 1 else "")
            if len(line + item) > 110:
                lines.append(line.rstrip())
                line = "  "
            line += item
        fill["{{SHELL}}"] = "[\n" + "\n".join(lines + [line.rstrip()]) + "]"
        # What the shared page scripts need to know about the state.
        state = {"site": self.name, "state": self.place, "abbr": self.abbr, "timezone": self.state["timezone"]}
        leg = self.cfg.get("legislature")
        if leg:
            keys = ("capitol", "session_start", "bill_url", "vote_word", "testify_url", "watch_url", "schedule_label")
            state["legislature"] = {k: leg[k] for k in keys if leg.get(k)}
            for lang, sfx in (("en", ""), ("es", "_es")):
                for k in ("watch", "between", "testify_label"):
                    if leg[lang].get(k):
                        state["legislature"][k + sfx] = leg[lang][k]
        (self.out / "state.js").write_text("/* Written by the page builder from state.yml. */\nwindow.CIVICS = "
                                           + json.dumps(state, ensure_ascii=False) + ";\n")
        for name in ("analytics.js", "app-install.js", "sw.js"):
            text = (ENGINE / "site" / name).read_text()
            for k, v in fill.items():
                text = text.replace(k, v)
            (self.out / name).write_text(text)

    def finish(self, org_description, org_description_es=None):
        self.assets()
        self.landmarks()
        self.search_tags(org_description, org_description_es)
        self.not_found()

    def landmarks(self):
        """Every page's intro band is a named region, so screen reader users can
        jump to it and nothing on the page sits outside a landmark."""
        for page in self.out.rglob("*.html"):
            text = page.read_text()
            label = "Introducción" if '<html lang="es"' in text else "Introduction"
            fixed = re.sub(r'<section class="hero', f'<section aria-label="{label}" class="hero', text)
            if fixed != text:
                page.write_text(fixed)

    def page_url(self, rel):
        rel = rel.replace("\\", "/")
        if rel == "index.html":
            return self.url
        if rel.endswith("/index.html"):
            return self.url + rel[: -len("index.html")]
        return self.url + rel

    def twin(self, rel):
        """The same page in the other language, or None if it isn't translated."""
        other = rel[3:] if rel.startswith("es/") else "es/" + rel
        return other if (self.out / other).exists() else None

    def search_tags(self, org_description, org_description_es=None):
        """Each page names its one true address (canonical), points to its
        translation (hreflang), and the home pages say who runs the site. Then a
        sitemap lists every page, and robots.txt points to it."""
        url = self.url
        org = {
            "@context": "https://schema.org",
            "@graph": [
                {"@type": "WebSite", "@id": url + "#site", "name": self.name,
                 "alternateName": self.cfg.get("alternate_names", [f"Civics {self.abbr}", f"Civics {self.place}"]), "url": url,
                 "inLanguage": ["en", "es"], "publisher": {"@id": "https://barnoneinc.org/#org"},
                 "description": org_description},
                {"@type": "NGO", "@id": "https://barnoneinc.org/#org", "name": "BarNone", "url": "https://barnoneinc.org",
                 "logo": url + "barnone-phoenix.png"},
            ],
        }
        skip = set(self.cfg.get("not_in_sitemap", [])) | {"404.html"}
        pages = sorted(p.relative_to(self.out).as_posix() for p in self.out.rglob("*.html")
                       if p.relative_to(self.out).as_posix() not in skip and not p.name.startswith("google"))
        mark = "<!-- seo -->"
        for rel in pages:
            page = self.out / rel
            text = re.sub(re.escape(mark) + r".*?" + re.escape(mark) + "\n", "", page.read_text(), flags=re.S)
            tags = [f'<link rel="canonical" href="{self.page_url(rel)}">',
                    f'<meta property="og:url" content="{self.page_url(rel)}">']
            other = self.twin(rel)
            if other:
                en, es = (other, rel) if rel.startswith("es/") else (rel, other)
                tags += [f'<link rel="alternate" hreflang="en" href="{self.page_url(en)}">',
                         f'<link rel="alternate" hreflang="es" href="{self.page_url(es)}">',
                         f'<link rel="alternate" hreflang="x-default" href="{self.page_url(en)}">']
            if rel in ("index.html", "es/index.html"):
                data = org
                if rel.startswith("es/") and org_description_es:
                    data = {**org, "@graph": [{**org["@graph"][0], "description": org_description_es}, org["@graph"][1]]}
                tags.append('<script type="application/ld+json">' + json.dumps(data, ensure_ascii=False).replace("</", "<\\/") + "</script>")
            block = mark + "\n" + "\n".join(tags) + "\n" + mark + "\n"
            page.write_text(text.replace("</head>", block + "</head>", 1))
        entries = []
        for rel in pages:
            links = ""
            other = self.twin(rel)
            if other:
                en, es = (other, rel) if rel.startswith("es/") else (rel, other)
                links = "".join(f'\n    <xhtml:link rel="alternate" hreflang="{l}" href="{self.page_url(r)}"/>'
                                for l, r in (("en", en), ("es", es), ("x-default", en)))
            entries.append(f"  <url>\n    <loc>{self.page_url(rel)}</loc>{links}\n  </url>")
        (self.out / "sitemap.xml").write_text(
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9" xmlns:xhtml="http://www.w3.org/1999/xhtml">\n'
            + "\n".join(entries) + "\n</urlset>\n")
        # The per-county feeds and calendar files are for feed readers and
        # calendar apps, not search: many are nearly empty and look alike.
        (self.out / "robots.txt").write_text(f"User-agent: *\nAllow: /\nDisallow: /data/feeds/\nDisallow: /data/ics/\n\nSitemap: {url}sitemap.xml\n")
        print(f"search pieces written: {len(pages)} pages in the sitemap")

    def not_found(self):
        """GitHub Pages serves 404.html for any address that doesn't exist, at
        any depth, so every link in it starts from the site root. Written last
        so it stays out of the sitemap and carries no canonical address."""
        legislature = ('\n    <li><a href="/legislature.html">Bills &amp; Votes</a>: what the Legislature and Congress are deciding, and how to weigh in.</li>'
                       if "bills" in self.nav else
                       '\n    <li><a href="/legislature.html">The Legislature, day by day</a>: committee hearings and how to testify.</li>'
                       if "legislature" in self.nav else "")
        body = f'''
<main class="wrap narrow guide" id="notfound">
  <h1>We can't find that page.</h1>
  <p>The address may be mistyped, or the page may have moved. Here's where most people are headed:</p>
  <ul>
    <li><a href="/">Community Calendar</a>: what your city, county, school board and the Legislature are deciding.</li>
    <li><a href="/engage.html">Engage</a>: plain-language guides to taking part.</li>
    <li><a href="/reps.html">My representatives</a>: who represents you, by address.</li>{legislature}
  </ul>
  <p lang="es">¿Busca la versión en español? Vaya al <a href="/es/" hreflang="es">calendario en español</a>.</p>
  <p class="muted">Followed a link on this site to get here? <a href="mailto:{REPORT}?subject={self.name}%3A%20broken%20link">Tell us</a> and we'll fix it.</p>
</main>
'''
        text = self.page("404.html", title=f"Page not found | {self.name}",
                         desc=f"That page isn't here. Head back to the {self.name} calendar, guides or representatives lookup.",
                         body=body, foot=f"{self.name} is free to use and asks nothing of you.", alt="/es/",
                         skip=("#notfound", "Skip to content"))
        self.write("404.html", text.replace("</head>", '<meta name="robots" content="noindex">\n</head>', 1))
        print("404 page written")
