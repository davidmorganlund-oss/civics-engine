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

- `civics/build.py`: reads every calendar in a site's `sources.yml` (40-some
  platforms: Legistar, CivicClerk, CivicPlus, BoardBook, iCalendar and more),
  and writes the events, status, subscribable calendars and "what's new" feeds
- `civics/alerts.py`: opens and closes the GitHub issues for failing, quiet or
  out-of-date calendars
- `civics/checks.py`: nightly data checks and the Monday link check
- `civics/state.py`: loads the site's `state.yml`

## Settings in state.yml

    site, domain, state, abbr, slug   names and addresses
    timezone, tz_labels                the state's time zones and their labels
    holidays                           legal holidays that move a regular meeting
    respect_robots                     read robots.txt before every request (true/false)
    robots_blocked                     a blocked source shows as "link" or "failing"
- `tests/<state>/`: connector tests, run once per state (`CIVICS_STATE=or`)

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

## Status (December 2026)

Moving the three sites onto the engine, one at a time:

1. CivicsOR: on the engine (branch `shared-engine` in its repository)
2. CivicsID: on the engine (branch `shared-engine`); its connectors are merged in
3. CivicsWA: after that, with its Congress, disaster-help and coverage pages
4. Shared pages: the page builder and site scripts, with colors per state
