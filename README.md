# WeddingRoomFinder: London register office ceremony room comparison

**Live site: [weddingroomfinder.co.uk](https://weddingroomfinder.co.uk)**, a free,
independent comparison of every London register office ceremony room, with each
fee and the dates it's valid, capacity and ceremony days, taken from the
councils' own pages. Looking for fees or rooms? Use the site: this repository is
the code that builds it.

Side-by-side, dated data on ceremony rooms at London's register offices — all
33 local authorities (the 32 boroughs plus the City of London): room capacity,
fees by day, what's included, and booking terms.

This repository contains the **data pipeline** (fetch → extract → review →
publish → refresh) and the models that describe the data. The website is
generated as static HTML from *verified* records only.

> **Reality check on data volume.** There is no single published dataset for
> this. Everything is scraped from 33 council websites, each with its own
> structure, PDFs, and fee-year conventions. Expect the registry and the
> extraction layer to need manual attention in places; the pipeline is built to
> make that visible rather than to paper over it.

---

## Non-negotiable rules

These are enforced in code wherever it is possible to do so, and are the review
criteria for every change.

1. **Never invent or estimate data.** If a field isn't stated on the source page,
   store `null`. Do not infer fees, capacities, or policies.
   _Enforced by: nullable models, `extra="forbid"`, no defaults that masquerade
   as data (`null` never means `false` or `0`)._
2. **Every data point must be traceable.** Store the source URL, the date
   fetched, and a short snippet from the page that supports each extracted fee
   and capacity. The snippet may be a quote or a faithful summary: its meaning
   must be identical to the page's, but the wording need not be exact
   (decided by the project owner on 2026-12-20).
   _Enforced by: `source_url` / `source_snippet` / `fetched_at` required on every
   extracted record; `capacity_source_snippet` for capacity; the snippet must be
   quoted from the page text, or be a summary whose every figure (price,
   capacity, date, time) and most of whose words appear on the page
   (`londonrooms.provenance`), or the record is marked low-confidence. Whether a
   summary keeps the page's meaning is checked by the human approver._
3. **Validity periods matter.** Store `valid_from` and `valid_to` for fees, and
   never show fees without that period.
   _Enforced by: a `FeeEntry` with an `amount_gbp` fails validation without
   `valid_from`; `FeeEntry.validity_period` is the only supported way to render a
   fee period._
4. **Only verified rows are published.** Extraction output is `unverified` until
   a human approves it in the review step.
   _Enforced by: `meta.status` gate; the site generator reads verified records
   only; `status: verified` fails validation unless `verified_by` and
   `verified_at` are set._
5. **Be a polite scraper.** Respect `robots.txt`, rate-limit to at least 2 seconds
   between requests to the same host, send a descriptive user agent, and cache
   raw pages locally so they aren't re-fetched unnecessarily.
   _Enforced by: `Settings.request_delay_seconds` (`ge=2.0`), a descriptive
   `user_agent` containing a contact URL/email, and the `data/raw/` snapshot
   cache._
6. **No legal advice.** Where rules about giving notice or choosing a venue
   matter, show the council's own wording and link to the official GOV.UK page.
   _Enforced by: `NoticeGuidance` stores verbatim council wording; templates link
   `GOV_UK_MARRIAGE_VENUES_URL` / `GOV_UK_GIVE_NOTICE_URL`._
7. **Secrets come from environment variables, never committed.**
   _Enforced by: `ANTHROPIC_API_KEY` read from the environment only; `.env` is
   git-ignored; `.env.example` documents the variables._

---

## Status

| Phase | Scope | State |
| --- | --- | --- |
| 0 | Scaffold: repo layout, models, JSON Schema, tests, README | **done** |
| 1 | Authority registry (`data/authorities.yaml`, 33 authorities) | **done** |
| 2 | `fetch` — snapshot fees/booking pages | **done** |
| 3 | `extract` — Anthropic extraction, validated | **done** |
| 4 | `review` — human approval workflow | **done** |
| 5 | `site` — static site from verified data | **done** |
| 6 | `refresh` — re-fetch, diff, flag `needs_recheck` | **done** |

---

## Repository layout

```
pyproject.toml            packaging, deps, ruff/mypy/pytest config
README.md                 this file
.env.example              documented environment variables (no secrets)
src/londonrooms/
  models.py               pydantic models + validation rules
  provenance.py           snippet checking (quotes and faithful summaries)
  fetching.py             polite HTTP: rate limit, robots.txt, bot/JS detection
  snapshots.py            Phase 2: snapshot store, caching, evidence sidecars
  extraction.py           Phase 3: HTML/PDF text, Anthropic call, validation
  inbox.py                Phase 3 without an API key: Claude Code answers instead
  review.py               Phase 4: approve/reject unverified records
  site.py                 Phase 5: static site generator (verified data only)
  templates/              Jinja2 templates + static/style.css for the site
  refresh.py              Phase 6: re-fetch, diff, flag needs_recheck
  registry.py             authority registry: load, coverage, link checks
  schema_export.py        JSON Schema export (+ --check for CI)
  config.py               environment-driven settings
  constants.py            GOV.UK links, disclaimers
  cli.py                  typer CLI (schema, registry, fetch, extract, review, site, refresh, version)
schemas/                  generated JSON Schema (committed)
tests/                    pytest suite
data/
  authorities.yaml        authority registry (33 authorities)
  registry_check.json     output of the last `registry check` (evidence)
  fetch_report.json       output of the last `fetch` (evidence, committable)
  raw/<authority>/<YYYY-MM-DD>/<kind>-<slug>-<hash>.<ext> + .meta.json
                          (phase 2) page snapshots, git-ignored
  extracted/<authority>.json
                          (phase 3) unverified extraction output + warnings
  extract_inbox/          (phase 3, no API key) request/response files for
                          Claude Code to answer, git-ignored
  verified/<authority>.json
                          (phase 4) human-approved records only
site/                     (phase 5) generated static site, git-ignored
```

## Setup

Python 3.12 is required.

```bash
python -m venv .venv && source .venv/bin/activate      # or: conda create -n londonrooms python=3.12
pip install --require-hashes -r requirements-dev.txt   # the exact versions CI uses
pip install --no-deps --no-build-isolation -e .
cp .env.example .env                                   # then add your Anthropic key
```

To take package updates: `python scripts/lock_requirements.py`, run the tests, commit both
`requirements*.txt` files. It leaves out releases less than 14 days old.

## CLI

```bash
londonrooms version                 # version + configured extraction model
londonrooms schema export           # write schemas/*.schema.json
londonrooms schema export --check   # fail if the committed schemas are stale

londonrooms registry validate       # offline model + 33-authority coverage check
londonrooms registry show           # per-authority URL counts
londonrooms registry show --missing-fees
londonrooms registry check --report data/registry_check.json
                                    # fetch every registry URL politely

londonrooms fetch                   # snapshot every registry URL for today
londonrooms fetch --authority barnet --force
londonrooms fetch --kind fees_page --report data/fetch_report.json
                                    # snapshot only fees pages, with evidence

londonrooms extract --dry-run       # list what would be sent, no API key needed
londonrooms extract --authority sutton --limit 2
londonrooms extract --kind fees_page
                                    # model extraction from stored snapshots

londonrooms facts record            # check data/facts/<council>.yaml (phone, email,
                                    # notice fee, step-free, music, vows: each quoted
                                    # word for word from a stored council page) and
                                    # write them as unverified records for review
londonrooms facts record --authority haringey

londonrooms extract-prepare --authority sutton  # no API key: queue pages for
londonrooms extract-inbox                       # Claude Code to answer instead
                                    # (see "Extracting without an Anthropic API key")

londonrooms review status                      # pending/verified/needs_recheck counts
londonrooms review status --authority sutton
londonrooms review list --authority sutton      # every record awaiting a decision
londonrooms review approve --authority sutton --id <record-id> --by "Jane Doe"
londonrooms review approve --authority sutton --all --by "Jane Doe"
londonrooms review reject --authority sutton --id <record-id> \
    --reason "amount looks wrong" --by "Jane Doe"
                                    # human approval: writes data/verified/<authority>.json

londonrooms site build             # render site/ from data/verified/ only
londonrooms site build --out dist
londonrooms site build --region midlands   # also build a region not yet live, under /midlands/
                                    # Contact form: set LONDONROOMS_CONTACT_FORM_URL
                                    # (e.g. https://api.web3forms.com/submit) and
                                    # LONDONROOMS_CONTACT_FORM_ACCESS_KEY in .env. The
                                    # form service emails the owner; the owner's
                                    # address is never in the repo or on the site.

londonrooms locations sync         # add an unapproved entry to data/locations.yaml
                                    # for every room with no postcode
londonrooms locations status       # pinned rooms + entries awaiting approval
londonrooms locations approve --id <entry-id> --by "Jane Doe" --source-url <url>
londonrooms locations geocode      # postcodes -> coordinates via postcodes.io,
                                    # cached in data/geocode.json (site build stays offline)

londonrooms room-types sync        # propose statutory / ceremony room / venue hire per room
londonrooms room-types status      # proposals, their basis and reason
londonrooms room-types approve --all --by "Jane Doe"   # or --room <room-id>

londonrooms photos fetch           # save a local copy of each room photo into data/photos/
                                    # (manifest: data/photos.json, source URL + sha256 + date);
                                    # site build writes 1600px WebP copies to site/photos/.
                                    # A photo behind bot protection or robots.txt is skipped
                                    # and stays linked to the council's own URL.
                                    # Hosting these copies on the public site was
                                    # decided by the project owner on 2026-12-20;
                                    # every photo keeps a "Photo source" link.

londonrooms refresh                             # re-fetch everything, diff, flag changes
londonrooms refresh --authority sutton --report data/refresh_report.json

pytest
```

---

## Authority registry (Phase 1)

`data/authorities.yaml` lists all 33 London authorities (32 boroughs + the City of
London) with, for each: the registration service page, ceremony **fees** pages,
and booking pages.

Rules applied when building it:

* **A URL is only listed if it was fetched and returned real content.** Nothing is
  guessed or extrapolated from a plausible-looking URL pattern.
* **An empty `fees_page_urls` is a finding.** `notes` then says
  `FEES PAGE NOT FOUND` and explains what exists instead.
* `notes` is prose about *where data lives*. It never contains a fee amount,
  capacity or policy, and never overrides a page.

### Verification results (2026-10-19)

`londonrooms registry check --report data/registry_check.json` fetched all 125
registered URLs (2s per-host delay, robots.txt honoured):

| Outcome | Count |
| --- | --- |
| Readable | 113 |
| Hard failures | 0 |
| Need manual handling | 12 |
| Dubious (readable but no ceremony keywords) | 1 |

Gaps this surfaced, which the pipeline must handle rather than hide:

* **No fees page found: Bexley and the City of London.**
  Bexley's registration service is delivered by Kent County Council and the
  official fee site (`akentishceremony.com`) does not currently resolve
  (DNS failure). The City of London's own page states that the Islington
  Register Office registers marriages for the City, so it publishes no fees of
  its own — Islington's pages cover both.
* **Bot-protected (automated fetches blocked): Barnet, Camden, Enfield.**
  Barnet answers HTTP 200 with an anti-bot interstitial; Camden and Enfield
  answer 403. These need manual handling.
* **JavaScript booking systems: Brent, Hounslow, Islington.** The booking
  portal serves a "system is loading" shell.
* **Non-`.gov.uk` domains for council-run services:** `tietheknot.camden.gov.uk`
  and `loveat.lambeth.gov.uk` (council subdomains), `thevenueatwoodlands.com`
  (Barking and Dagenham's register office venue — **ownership unconfirmed**, see
  its note), `langtons-house.co.uk` (Havering), `mordenparkhouse.com` (Merton),
  `perfectdaysouthwark.co.uk` (Southwark, linked from southwark.gov.uk),
  `adaytoremember.london` (Westminster), `sayidoislington.com` (Islington),
  `kent.zipporah.co.uk` (Bexley's booking, run by Kent CC).
* **Fees split across many pages**, not one per council: Croydon, Islington,
  Kensington and Chelsea, Lambeth, Richmond, Wandsworth and Westminster publish
  per-room prices on room pages.

`data/registry_check.json` is the machine-readable evidence for the run above.


---

## Fetching snapshots (Phase 2)

`londonrooms fetch` walks the registry and stores every page it can read:

```
data/raw/<authority-id>/<YYYY-MM-DD>/<kind>-<slug>-<hash>.<ext>
data/raw/<authority-id>/<YYYY-MM-DD>/<kind>-<slug>-<hash>.<ext>.meta.json
```

* **One body and one sidecar per URL.** The sidecar records the requested URL,
  final URL, fetch timestamp, HTTP status, content type, byte size and SHA-256,
  plus the bot/JS/PDF classification. The hash is what `refresh` (Phase 6)
  diffs against on the next run.
* **Same-day reuse.** A readable snapshot from today is returned from disk and
  not re-fetched; `--force` overrides this. Failed attempts are recorded as
  evidence but retried, so a transient error does not poison the cache.
* **Manual handling is visible, not fatal.** Bot interstitials, JavaScript
  shells, PDFs, unsupported content types and `robots.txt` denials are stored
  (or recorded, when there is no body) and counted separately. Only a genuine
  hard failure makes the command exit non-zero.
* **Bounded runs.** `--authority <id>` (repeatable) and
  `--kind registration_service,fees_page,booking_page` limit a run; `--all`
  shows cache hits too.
* **Evidence report.** `--report data/fetch_report.json` writes every outcome
  and the totals. Unlike `data/raw/`, that report is suitable for committing.

### Live run (2026-11-07)

`londonrooms fetch --report data/fetch_report.json` covered all 125 registry
URLs: **122 fetched** (3 reused from the earlier Sutton smoke test), **0 hard
failures**, and **12 flagged for manual handling** — the same pages Phase 1
identified: Barnet (3), Camden (3) and Enfield (3) bot protection, plus the
JavaScript booking shells for Brent, Hounslow and Islington. They are now
stored as evidence rather than treated as failures. `data/fetch_report.json`
is the machine-readable record of that run.

---

## Extraction (Phase 3)

`londonrooms extract` turns stored snapshots into **unverified** domain records.
It never publishes anything: review (Phase 4) is still required.

### What happens per page

1. The newest snapshot for each selected registry URL is read from `data/raw/`.
   HTML is converted to readable text (scripts, navigation and forms removed);
   PDFs are read with `pypdf`. The 12 bot-protected / JavaScript-shell pages are
   skipped with a warning and remain manual work.
2. The text is sent to Anthropic with an `emit_records` tool whose JSON Schema is
   generated from `PageExtraction`. The model is forced to call that tool and may
   return rooms, fees, booking terms and notice wording for **that page only**.
3. The system prompt forbids inference: absent fields must be `null`, every
   record needs a `source_snippet` (a quote or a faithful summary), day types are kept in the council's
   own wording, and notice wording is recorded without legal interpretation.
4. Drafts are converted to the real models. Record ids are generated locally
   (stable slugs, not model output), provenance comes from the snapshot, and
   every snippet is checked against the page text by
   `londonrooms.provenance.apply_snippet_check`.
5. Invalid records are dropped individually with a warning; one invalid record
   does not discard the rest of the page. Records start at `meta.status=unverified`
   and `extraction_confidence=medium`; a snippet that is not found on the page
   downgrades the record to `low`.

### Fees need explicit dates (or an unambiguous fee year)

A fee amount (or certificate fee) is only written when the page states exact
dates, or an unambiguous two-year fee label (e.g. "2026-27") that the UK
financial-year convention can derive from without inventing anything
(`londonrooms.fee_years`). Anything more ambiguous — a single year, a month
range, or wording naming more than one fee year — is **omitted**, and the
output records a warning naming the wording. Booking-term amendment fees
follow the same rule.

### Output and resumability

```
data/extracted/<authority-id>.json
```

Each file contains `rooms`, `fees`, `booking_terms`, `notice_guidance`, the
snapshots used, token `usage`, `pages_extracted`, `failed_pages` and a
`warnings` list. The command is idempotent: an authority with an existing output
file is skipped unless `--force` is supplied. `--authority`, `--kind` and
`--limit N` keep a pilot run small (and cheap); `--dry-run` lists the snapshots
without needing an API key.

### Live run status (2026-11-08)

`ANTHROPIC_API_KEY` is still not configured in this workspace, so the first
live run used the extract-inbox path below instead: all 113 extractable pages
were answered by Claude Code, authority by authority, and merged with
`londonrooms extract`. The 12 pages Phase 1/2 already flagged (Barnet, Camden,
Enfield bot protection; Brent, Hounslow, Islington booking shells) are still
unread, exactly as expected. `data/extracted/` now holds **290 unverified
records across all 33 authorities** — 105 rooms, 158 fees, 18 booking terms, 9
notices — none of it published yet (project rule 4: `review` is still
required). A number of fees were deliberately left unextracted even where
stated, because `FeeEntry` requires a named room and an exact or fee-year
date: cross-venue registrar-attendance fees, give-notice/certificate/
correction/licensing admin fees, and citizenship/naming/vow-renewal ceremonies
(outside this dataset's marriage/civil-partnership-room scope).

If `ANTHROPIC_API_KEY` is configured instead, the same command calls the API directly:

```bash
londonrooms extract --authority sutton --limit 2
```

Token counts are printed per run and stored in each output file, so a full run's
cost is auditable afterwards.

### Extracting without an Anthropic API key

The Anthropic API is billed per token, separately from a Claude subscription,
so it's not required: `londonrooms extract` falls back to
`londonrooms.inbox.InboxPageExtractor` whenever `ANTHROPIC_API_KEY` isn't set,
reading the same `emit_records`-shaped answer from a request/response file
pair instead of calling the API. The rest of the pipeline — record building, id
generation, snippet verification, merging — is identical either way; only who
produces the raw draft changes.

```bash
londonrooms extract-prepare --authority sutton   # writes data/extract_inbox/*.request.json
# Answer each *.request.json with Claude Code (read system_prompt/user_prompt,
# follow them exactly, write the matching *.response.json alongside it).
londonrooms extract-inbox                        # lists requests still awaiting a response
londonrooms extract --authority sutton           # reads the responses back in, as normal
```

A request file is fully self-contained (system prompt, user prompt with the
page text, and the JSON Schema to answer against), so answering it doesn't
depend on this README or any other context — just the request file itself. A
page with no response yet fails that one page with a clear warning, exactly
like a manual-handling snapshot; it never blocks the rest of the run.

---

## Review (Phase 4)

`londonrooms review` is the only way a record moves from `data/extracted/`
(unverified, model output) to `data/verified/` (project rule 4: only verified
rows are ever published).

* **Approving** a record copies it into `data/verified/<authority-id>.json`
  with `meta.status=verified`, `meta.verified_by` and `meta.verified_at` set.
  The extracted file is never modified by an approval, so re-running `extract`
  cannot silently overwrite a review decision.
* **Rejecting** a record marks it `needs_recheck` in place in the extracted
  file and appends a warning naming the reviewer and the reason, reusing the
  `warnings` list `extract` already writes rather than adding a new field.
* **Pending** means a record's id is in the extracted file but not yet in the
  verified file. `review approve --all` only ever approves pending records; a
  `needs_recheck` record must be approved explicitly by id (typically after
  the extraction is re-run and looks right) so a rejection is never silently
  overridden by a bulk approval.
* Approving (or re-approving) the same id replaces the existing verified
  record rather than duplicating it, so a review pass is idempotent.

```bash
londonrooms review status                          # counts across every authority
londonrooms review list --authority sutton          # what needs a decision, with snippets
londonrooms review approve --authority sutton --id sutton-room-oak-mon-thu --by "Jane Doe"
londonrooms review approve --authority sutton --all --by "Jane Doe"
londonrooms review reject --authority sutton --id sutton-room-oak-mon-thu \
    --reason "fee amount doesn't match the page" --by "Jane Doe"
```

`data/extracted/` now holds a real first extraction run (290 unverified
records across all 33 authorities — see Phase 3 above), but nothing has gone
through `review approve` yet, so `data/verified/` is currently empty.

---

## Data model

Money is a `Decimal` and serialises to a JSON **string** (e.g. `"45.00"`), so
exact values never round-trip through binary floats. Dates are `date`
(`YYYY-MM-DD`); timestamps are timezone-aware (`AwareDatetime`).

Every record carries:

* `meta.status` — `unverified` | `verified` | `needs_recheck`
* `meta.verified_by`, `meta.verified_at` — required once verified
* `meta.extraction_model`, `meta.extraction_confidence` — `low` | `medium` | `high`

### Authority

`id`, `name`, `registration_service_url`, `fees_page_urls[]`,
`booking_page_urls[]`, `notes`.

### Room

`id`, `authority_id`, `room_name`, `building_name`, `address`, `postcode`,
`nearest_station`, `capacity_total`, `capacity_source_snippet`,
`capacity_includes`, `is_simple_ceremony_room`, `step_free_access`,
`music_allowed`, `readings_allowed`, `personal_vows_allowed`,
`photography_rules`, `ceremony_length_minutes`, `bookable_days[]`,
`booking_method`, `notes` — plus provenance (`source_url`, `source_snippet`,
`fetched_at`) and `meta`.

### FeeEntry

`id`, `room_id`, `day_type`, `day_type_normalised`, `amount_gbp`, `time_band`,
`includes`, `certificate_fee_gbp`, `valid_from`, `valid_to` — plus provenance and
`meta`.

* `day_type` is the council's own wording, verbatim (e.g. `"Monday to Thursday"`,
  `"Saturday"`, `"Bank Holidays"`).
* `day_type_normalised` is a list of canonical days (`monday` … `sunday`,
  `bank_holiday`) filled in **only when the mapping is unambiguous**, else `null`.
  It exists purely so the site can build a by-day comparison table.
* Day types vary between councils, so `day_type` is never rewritten to make
  comparisons tidier.

### BookingTerms

`id`, `authority_id`, `deposit_gbp_or_pct`, `balance_due_rule`,
`amendment_fee_gbp`, `cancellation_rules`, `discount_schemes`, and optional
`valid_from` / `valid_to` — plus provenance and `meta`.

### NoticeGuidance

`id`, `room_id`, `exact_venue_wording_required` — plus provenance and `meta`.
Stores the council's wording verbatim. No legal advice is derived from it.

### JSON Schema

`schemas/*.schema.json` are generated from the models (draft 2020-12, validation
mode) and committed. `schemas/bundle.schema.json` contains all models under
`definitions`. Regenerate with `londonrooms schema export`; CI runs
`londonrooms schema export --check` and fails if they are stale.

---

## Assumptions made in Phase 0

Where the brief left room for interpretation, these choices were made. Tell me if
you want any of them changed.

1. **Money as `Decimal` serialised to a JSON string.** Prevents float rounding on
   fees. Consume it as a string and convert.
2. **`null` is not `false`.** All tri-state policy fields (`music_allowed`,
   `step_free_access`, …) are `bool | None`, where `None` = "the page doesn't
   say". The site will render "Not stated" for `None`, never "No".
3. **A fee amount requires `valid_from`.** Rule 3 is read strictly: an amount with
   no stated period is a validation error, not a nullable period. If a council
   publishes a fee with no period, the fee is omitted. Phase 3 also omits a fee
   whose page gives only a fee year (e.g. "2026-27") without exact dates; it
   records the wording in a warning instead of inferring 1 April.
4. **`deposit_gbp_or_pct` is stored as stated text** (e.g. `"£100"`, `"25%"`),
   consistent with the other free-text booking terms, because converting between
   "£100" and "25%" would require inventing the price of the room.
5. **Capacity traceability:** `Room.source_snippet` is required for every room;
   `capacity_source_snippet` is an optional *additional* snippet that specifically
   supports `capacity_total`.
6. **Extracted records require provenance by type.** `Room`, `FeeEntry`,
   `BookingTerms` and `NoticeGuidance` cannot be constructed without
   `source_url`, `source_snippet` and `fetched_at`. `Authority` is hand-authored
   registry data and therefore has no page provenance.
7. **Record ids** are lower-case slugs, enforced by a regex, so diffs between
   refreshes are stable.
8. **Unknown fields are rejected** (`extra="forbid"`) so schema drift fails loudly
   instead of silently dropping data.
9. **`data/raw/` is git-ignored.** Snapshots are large, third-party content, and
   re-fetchable; they are cached locally rather than committed.
10. **Package/CLI name** is `londonrooms` (the working directory is named
    `wedding_rooms_comparator`; the project files live at that directory's root).

---

## Static site generator (Phase 5)

Python + Jinja2, plain static HTML/CSS, no client-side framework — one language
and one schema (the same pydantic models that validate the data), trivial to
gate on verification, and no second dependency tree for a data project. (Astro
was the alternative considered; it remains a cheap swap later since the
generator only ever reads verified JSON, not whatever renders it.)

`londonrooms site build` reads **only** `data/verified/<authority>.json` —
never `data/extracted/` — and re-asserts that every record it finds there is
`meta.status=verified`, failing the build loudly if not (project rule 4 is
enforced twice: once by `review`, once again here).

Pages generated:

* `index.html` — every authority, plus three comparison tables: rooms &
  capacity, fees, and booking terms, each row linking back to its room/
  authority page and the council source page.
* `authorities/<authority-id>/index.html` — one authority's rooms and booking
  terms.
* `rooms/<room-id>/index.html` — one room's full detail, its fees, and any
  notice/venue wording (linked to the official GOV.UK guidance, never
  reworded — project rule 6).

Every page shows the record's `meta.verified_at` date next to its data (never
just "last updated") and links straight to `source_url`, per project rules 2
and 4. Authority names, registration URLs and notes come from the Phase 1
registry, joined in by authority id — the verified files themselves don't
repeat that.

```bash
londonrooms site build             # -> site/
londonrooms site build --out dist
```

`site/` is git-ignored; it is build output, regenerated from `data/verified/`
on demand. `data/extracted/` now holds a real first extraction run (see Phase 3
above), but no record has gone through `review approve` yet, so
`data/verified/` is still empty — `site build` against it fails with "no
verified authority files found", by design.

---

## Refresh (Phase 6)

### The monthly check

`.github/workflows/monthly-check.yml` runs `londonrooms watch` on the 1st of
each month and opens a GitHub issue with what it found. The watch is
**read-only**: it changes no data and never republishes the site. It re-reads
every registry page and every other page a published record cites, and
compares each against `data/watch_baseline.json`:

* **Fee figures**: a £ amount that appeared or disappeared on a page.
* **Sources**: a published record whose snippet matched at the baseline and
  no longer does.
* **Pages to check by hand**: pages that could not be fetched or read (often
  bot protection, which it never tries to get round).

When the issue lists changes, run `londonrooms refresh` for those councils,
review the queue, and then save a new baseline with
`londonrooms watch --update-baseline`. Run it by hand at any time with
`londonrooms watch`, or from the Actions tab ("Run workflow").

Councils change their pages without telling anyone, so `londonrooms refresh`
is how a verified record earns the right to stay published. It is a two-stage
diff, built entirely from evidence the earlier phases already produce — no new
fields, no second copy of the data:

1. **Re-fetch and hash-diff.** Every selected registry URL is re-fetched
   (always, bypassing the same-day cache fetch relies on) and its new SHA-256
   is compared against the snapshot sidecar Phase 2 already wrote. A page
   whose hash — and whose fetchability — hasn't changed is skipped entirely;
   nothing downstream is touched.
2. **Snippet-diff only what changed.** For a URL whose hash did change, every
   *verified* record sourced from that URL has its own `source_snippet` (and
   `capacity_source_snippet`) re-checked against the new page text, using the
   same snippet check Phase 3 uses (`londonrooms.provenance`). A record
   whose snippet still appears is left alone — project rule 2 is about the
   snippet that supports the record, not the whole page staying byte-identical.
   A record whose snippet no longer verifies (or whose page becomes unreadable,
   e.g. a new bot wall or a content-type change) is **demoted**: removed from
   `data/verified/<authority>.json` and marked `needs_recheck` in
   `data/extracted/<authority>.json`, with a reason — exactly what `review
   reject` would do by hand. It reappears in `review list` instead of silently
   staying published or silently disappearing.

```bash
londonrooms refresh                                   # every registry URL
londonrooms refresh --authority sutton --kind fees_page
londonrooms refresh --report data/refresh_report.json  # evidence, committable
```

Running `refresh` again on an unchanged page is a no-op (nothing is flagged
twice); re-running it after a genuinely new extraction+review cycle for a
flagged record clears the `needs_recheck` state the normal way, by approving
it again.

---

## Caching and politeness

Raw pages are cached at
`data/raw/<authority-id>/<YYYY-MM-DD>/<kind>-<slug>-<hash>.<ext>` with a JSON
sidecar (`...<ext>.meta.json`) recording the URL, fetch time, HTTP status,
content type, and a SHA-256 of the body. The filename is derived from the URL,
so it is stable across runs. Re-fetching on the same day is skipped unless
forced. PDFs, JavaScript-rendered pages and bot challenges are stored as raw
evidence and reported as **needs manual handling** rather than silently
failing.

`londonrooms.fetching.PoliteClient` is the shared polite layer:

* **User agent** — `Mozilla/5.0 (compatible; LondonCeremonyRoomCompare/0.1;
  +https://weddingroomfinder.co.uk/about/)`. Browser-*compatible* but explicitly
  self-identifying and carrying a contact URL (the site's About page, which links
  to its contact form; no personal address). This is deliberate: several
  council WAFs (Hammersmith & Fulham among them) answer **404 to unknown user
  agents** while serving the page normally to a browser-shaped agent.
  `LONDONROOMS_USER_AGENT` overrides it.
* **Rate limiting** — at least `request_delay_seconds` (default 2, enforced
  `ge=2.0` by the settings model) between requests to the *same host*.
  `robots.txt` counts as a request to that host and is fetched once per host.
* **robots.txt** — parsed per host and honoured; the check can be bypassed
  explicitly but never silently.
* **No silent failures** — a bot-challenge interstitial, a PDF, an unsupported
  content type or a JavaScript shell is reported with a reason
  (`FetchResult.manual_reason`) instead of being extracted from. A record is
  never built from a challenge page.
