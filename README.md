# Civics engine

The shared code behind BarNone's three civic calendar sites:
[CivicsWA](https://civicswa.org), [CivicsID](https://civicsid.org) and
[CivicsOR](https://civicsor.org). A project of BarNone, an independent
nonprofit. Not affiliated with any government agency.

Each site's repository keeps only what is particular to its state:

- `state.yml`: the site's name and address, the state, its time zones and
  the holidays that move a regular meeting
- `pipeline/sources.yml`: the calendars it reads
- its guides, pages and state-only readers (legislators, local officials)

Everything else lives here, so a fix made once reaches all three sites.

## What's here

- `civics/build.py`: reads every calendar in a site's `sources.yml`, eight at a
  time (50-some platforms: Legistar, CivicClerk, CivicPlus, BoardBook, iCalendar and more),
  and writes the events, status, subscribable calendars and "what's new" feeds
- `civics/alerts.py`: opens and closes the GitHub issues for failing, quiet or
  out-of-date calendars
- `civics/bills.py`: "Bills we're following". Reads the site's `pipeline/bills.yml`,
  checks each bill with the Legislature every night (Washington now; Oregon's
  reader is written but no Oregon list exists yet; Idaho has none), writes
  `site/data/bills.json` for the Legislature page, and with `alert` posts what
  moved to a weekly GitHub issue
- `civics/checks.py`: nightly data checks and the Monday link check
- `civics/state.py`: loads the site's `state.yml`
- `pages/framework.py`: the shared page builder. Each site's `tools/pages/gen.py`
  holds its words and calls it for the page head, banner, navigation, footer,
  guide and Engage templates, search tags, sitemap and page-not-found page
- `site/`: the shared stylesheet (`base.css`, with each site's
  `tools/brand/palette.css` put in) and the shared scripts (analytics, install
  button, offline service worker)

## Settings in state.yml

    site, domain, state, abbr, slug   names and addresses
    timezone, tz_labels                the state's time zones and their labels
    holidays                           legal holidays ("12-25", "mon 1 3", "last mon 5", "thu 11 4 +1")
    observe_weekend                    a fixed-date holiday on a weekend moves to Friday or Monday
    holiday_rule                       a regular meeting on a holiday: "skip" or "next_business_day"
    respect_robots                     check robots.txt: true (every request), "agendas", or false
    robots_blocked                     a blocked source shows as "link" or "failing"
    id_hash                            "sha1" or "sha256"; never change it for a live site
    civicplus                          "page" (the calendar page) or "ical" (the iCalendar feed)
    quiet_days                         days a source can list nothing before it is flagged
    workers                            sources read at once (8 by default)
    slim_calendar                      also write calendar.json, a smaller copy of events.json
    legacy_ics                         older calendar addresses to keep writing

## How a site uses it

Each site's nightly workflow checks this repository out into `engine/`. The
site's `pipeline/build.py`, `alerts.py` and `checks.py` are short shims that
load the engine's copies, so `python pipeline/build.py` works as before.

To work on a site locally, clone this repository into the site's `engine/`
folder (it's in `.gitignore`), or set `CIVICS_ENGINE` to wherever it is.

## Changing the engine

A push here changes all three sites on their next nightly run. Run the tests
for every state first:

    pip install -r requirements.txt
    CIVICS_STATE=or python -m pytest -q tests/or
    CIVICS_STATE=id python -m pytest -q tests/id
    CIVICS_STATE=wa python -m pytest -q tests/wa

## Status (December 2026)

Moving the three sites onto the engine, one at a time:

1. CivicsOR: on the engine (branch `shared-engine` in its repository)
2. CivicsID: on the engine (branch `shared-engine`); its connectors are merged in
3. CivicsWA: on the engine (branch `shared-engine`); its connectors, parallel
   reading and BoardDocs snapshot are merged in
4. Switch each site's main branch over, one at a time
5. Shared pages: the page builder and site scripts, with colors per state, and
   WA's Congress, disaster-help and coverage pages for all three
