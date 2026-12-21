"""The monthly watch: a read-only check of every page the site's facts come from.

Unlike ``londonrooms refresh``, the watch changes nothing: it never touches
``data/verified/`` or the published site. It re-fetches politely (robots.txt
respected, the usual delay, no way round bot protection) every registry page
and every page a published record cites, and compares each page against the
baseline saved after the last review (``data/watch_baseline.json``):

* **Fee figures**: the £ amounts on a page. A figure that appears or
  disappears is the clearest sign that fees changed.
* **Sources**: whether each published record's snippet can still be found on
  its page (as a quote or a faithful summary). A record that matched at the
  baseline and no longer does needs a look.
* **Unreadable pages**: pages that could not be fetched or read are listed
  to check by hand; nothing is guessed.

The result is a Markdown report for the owner (the scheduled GitHub workflow
posts it as an issue) and, with ``--update-baseline``, a new baseline once
the owner has reviewed the changes.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from londonrooms.extraction import ExtractionError, document_from_snapshot
from londonrooms.provenance import check_snippet
from londonrooms.registry import Registry, UrlKind
from londonrooms.review import RECORD_KINDS, load_verified
from londonrooms.snapshots import SnapshotMeta, SnapshotStore, select_urls

#: £ amounts as councils write them: £425, £1,050, £ 60.00.
_POUNDS = re.compile(r"£\s?(\d{1,3}(?:,\d{3})+|\d+)(?:\.(\d{2}))?")


def fee_figures(text: str) -> set[str]:
    """The £ amounts on a page, normalised (``£1,050.00`` -> ``£1050``)."""
    figures = set()
    for pounds, pence in _POUNDS.findall(text):
        value = pounds.replace(",", "")
        figures.add(f"£{value}.{pence}" if pence and pence != "00" else f"£{value}")
    return figures


def _key(url: str) -> str:
    return url.rstrip("/")


@dataclass(frozen=True)
class WatchedPage:
    authority_id: str
    url: str
    #: The registry kind, or None for a page only a published record cites.
    kind: UrlKind | None


@dataclass(frozen=True)
class WatchedRecord:
    authority_id: str
    record_id: str
    url: str
    snippet: str


def watched_pages(registry: Registry, verified_dir: Path) -> list[WatchedPage]:
    """Every registry page, then every other page a published record cites."""
    pages = [WatchedPage(a, url, kind) for a, kind, url in select_urls(registry)]
    seen = {_key(page.url) for page in pages}
    for record in watched_records(registry, verified_dir):
        if _key(record.url) not in seen:
            seen.add(_key(record.url))
            pages.append(WatchedPage(record.authority_id, record.url, None))
    return pages


def watched_records(registry: Registry, verified_dir: Path) -> list[WatchedRecord]:
    records = []
    for authority_id in sorted(registry.ids):
        verified = load_verified(verified_dir, authority_id)
        for kind in RECORD_KINDS:
            for record in verified.records(kind):
                records.append(
                    WatchedRecord(
                        authority_id, record.id, str(record.source_url), record.source_snippet
                    )
                )
    return records


@dataclass
class PageResult:
    page: WatchedPage
    text: str | None
    problem: str | None = None


@dataclass
class Baseline:
    """What every page and record looked like after the last review."""

    taken_on: str | None = None
    #: page url -> sorted £ amounts.
    figures: dict[str, list[str]] = field(default_factory=dict)
    #: record id -> whether its snippet was found.
    matched: dict[str, bool] = field(default_factory=dict)
    #: record id -> the last day its snippet was found on its page. The site
    #: shows it as "checked against the council's page on ...".
    confirmed: dict[str, str] = field(default_factory=dict)

    @classmethod
    def load(cls, path: Path) -> Baseline:
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return cls()
        taken_on = payload.get("taken_on")
        matched = {k: bool(v) for k, v in payload.get("matched", {}).items()}
        confirmed = dict(payload.get("confirmed", {}))
        if "confirmed" not in payload and taken_on:
            confirmed = {k: taken_on for k, found in matched.items() if found}
        return cls(
            taken_on=taken_on,
            figures={k: list(v) for k, v in payload.get("figures", {}).items()},
            matched=matched,
            confirmed=confirmed,
        )

    def confirmed_dates(self) -> dict[str, date]:
        return {k: date.fromisoformat(v) for k, v in self.confirmed.items()}

    def save(self, path: Path) -> None:
        payload = {
            "taken_on": self.taken_on,
            "figures": dict(sorted(self.figures.items())),
            "matched": dict(sorted(self.matched.items())),
            "confirmed": dict(sorted(self.confirmed.items())),
        }
        path.write_text(json.dumps(payload, indent=1) + "\n", encoding="utf-8")


@dataclass(frozen=True)
class FigureChange:
    authority_id: str
    url: str
    added: list[str]
    removed: list[str]


@dataclass(frozen=True)
class LostSource:
    authority_id: str
    record_id: str
    url: str


@dataclass(frozen=True)
class EndingFees:
    """Published fees of one council that end soon with nothing after them."""

    authority_id: str
    ends_on: date
    count: int


#: Fees ending within this many days are listed, so the February and March
#: checks warn about the April fee-year change.
ENDING_WITHIN_DAYS = 60


def ending_fees(
    registry: Registry, verified_dir: Path, today: date, within: int = ENDING_WITHIN_DAYS
) -> list[EndingFees]:
    """Fees whose validity ends within ``within`` days, for which the council
    has not yet published a fee that starts after the end."""
    found: dict[tuple[str, date], int] = {}
    for authority_id in sorted(registry.ids):
        records = load_verified(verified_dir, authority_id)
        groups: dict[str, list[Any]] = {}
        for fee in records.fees:
            groups.setdefault(f"room:{fee.room_id}", []).append(fee)
        for venue_fee in records.approved_venue_fees:
            groups.setdefault("approved-venues", []).append(venue_fee)
        for fact in records.council_facts:
            if fact.amount_gbp is not None:
                groups.setdefault(f"fact:{fact.fact}", []).append(fact)
        for fees in groups.values():
            for fee in fees:
                end = fee.valid_to
                if end is None or not today <= end <= today + timedelta(days=within):
                    continue
                if any(f.valid_from is not None and f.valid_from > end for f in fees):
                    continue
                found[(authority_id, end)] = found.get((authority_id, end), 0) + 1
    return [EndingFees(a, end, n) for (a, end), n in sorted(found.items())]


@dataclass
class WatchReport:
    checked_on: date
    baseline_on: str | None
    pages: int = 0
    records: int = 0
    figure_changes: list[FigureChange] = field(default_factory=list)
    lost_sources: list[LostSource] = field(default_factory=list)
    unreadable: list[PageResult] = field(default_factory=list)
    new_pages: int = 0
    ending: list[EndingFees] = field(default_factory=list)
    #: What this run saw, ready to become the next baseline.
    observed: Baseline = field(default_factory=Baseline)

    @property
    def needs_review(self) -> bool:
        return bool(self.figure_changes or self.lost_sources or self.ending)


def fetch_pages(
    pages: Iterable[WatchedPage],
    store: SnapshotStore,
    fetch: Callable[[WatchedPage], SnapshotMeta],
    authority_name: Callable[[str], str],
) -> list[PageResult]:
    """Fetch each page with ``fetch`` and read its text."""
    results = []
    for page in pages:
        meta = fetch(page)
        problem = meta.problem
        if problem is not None:
            results.append(PageResult(page, None, problem))
            continue
        try:
            document = document_from_snapshot(
                store, meta, authority_name=authority_name(page.authority_id)
            )
        except ExtractionError as exc:
            results.append(PageResult(page, None, str(exc)))
            continue
        results.append(PageResult(page, document.text))
    return results


def compare(
    results: list[PageResult],
    records: list[WatchedRecord],
    baseline: Baseline,
    today: date,
) -> WatchReport:
    report = WatchReport(checked_on=today, baseline_on=baseline.taken_on)
    report.pages = len(results)
    report.records = len(records)
    observed = Baseline(taken_on=today.isoformat())
    texts: dict[str, str | None] = {}

    for result in results:
        key = _key(result.page.url)
        texts[key] = result.text
        if result.text is None:
            report.unreadable.append(result)
            if key in baseline.figures:
                observed.figures[key] = baseline.figures[key]
            continue
        figures = sorted(fee_figures(result.text))
        observed.figures[key] = figures
        if key not in baseline.figures:
            report.new_pages += 1
            continue
        before = set(baseline.figures[key])
        added, removed = sorted(set(figures) - before), sorted(before - set(figures))
        if added or removed:
            report.figure_changes.append(
                FigureChange(result.page.authority_id, result.page.url, added, removed)
            )

    lost: dict[str, LostSource] = {}
    for record in records:
        text = texts.get(_key(record.url))
        if text is None:
            if record.record_id in baseline.matched:
                observed.matched[record.record_id] = baseline.matched[record.record_id]
            if record.record_id in baseline.confirmed:
                observed.confirmed[record.record_id] = baseline.confirmed[record.record_id]
            continue
        found = check_snippet(record.snippet, text).found
        observed.matched[record.record_id] = found
        if found:
            observed.confirmed[record.record_id] = today.isoformat()
        elif record.record_id in baseline.confirmed:
            observed.confirmed[record.record_id] = baseline.confirmed[record.record_id]
        if not found and baseline.matched.get(record.record_id):
            lost[record.record_id] = LostSource(record.authority_id, record.record_id, record.url)
    report.lost_sources = list(lost.values())
    report.observed = observed
    return report


def render_markdown(report: WatchReport, site_names: dict[str, str]) -> str:
    """The report as Markdown, for a GitHub issue."""

    def name(authority_id: str) -> str:
        return site_names.get(authority_id, authority_id)

    since = f", against the baseline of {report.baseline_on}" if report.baseline_on else ""
    lines = [
        f"Monthly check of {report.pages} council pages and {report.records} published "
        f"facts on {report.checked_on.isoformat()}{since}.",
        "",
    ]
    if report.baseline_on is None:
        lines.append(
            "**No baseline yet**, so nothing to compare. Save one with "
            "`londonrooms watch --update-baseline`."
        )
        lines.append("")
    elif not report.needs_review and not report.unreadable:
        lines += [
            "**Nothing changed.** No fee figure moved and every source still matches.",
            "",
        ]
    if report.figure_changes:
        lines += [f"## Fee figures changed on {len(report.figure_changes)} pages", ""]
        for change in sorted(report.figure_changes, key=lambda c: (name(c.authority_id), c.url)):
            parts = []
            if change.added:
                parts.append("new " + ", ".join(change.added))
            if change.removed:
                parts.append("gone " + ", ".join(change.removed))
            lines.append(f"- **{name(change.authority_id)}**: {'; '.join(parts)}  \n  {change.url}")
        lines.append("")
    if report.lost_sources:
        lines += [f"## {len(report.lost_sources)} published facts no longer match their page", ""]
        for lost in sorted(report.lost_sources, key=lambda s: (name(s.authority_id), s.record_id)):
            lines.append(f"- **{name(lost.authority_id)}**: `{lost.record_id}`  \n  {lost.url}")
        lines.append("")
    if report.ending:
        lines += [
            f"## Fees ending in the next {ENDING_WITHIN_DAYS} days",
            "",
            "No later fee is published for these yet. Councils usually publish the next "
            "year's fees in February or March, before they change on 1 April.",
            "",
        ]
        for ending in sorted(report.ending, key=lambda e: (e.ends_on, name(e.authority_id))):
            plural = "fee ends" if ending.count == 1 else "fees end"
            lines.append(
                f"- **{name(ending.authority_id)}**: {ending.count} {plural} on "
                f"{ending.ends_on.isoformat()}"
            )
        lines.append("")
    if report.unreadable:
        lines += [f"## {len(report.unreadable)} pages to check by hand", ""]
        lines.append(
            "These could not be fetched or read automatically (often bot protection, "
            "which the check never tries to get round). Save them by hand if they matter."
        )
        lines.append("")
        for result in sorted(
            report.unreadable, key=lambda r: (name(r.page.authority_id), r.page.url)
        ):
            lines.append(
                f"- **{name(result.page.authority_id)}**: {result.page.url} ({result.problem})"
            )
        lines.append("")
    if report.new_pages and report.baseline_on is not None:
        lines += [f"{report.new_pages} pages are new since the baseline.", ""]
    if report.needs_review:
        lines += [
            "## Next",
            "",
            "Ask Claude to run `londonrooms refresh` for these councils and go through the "
            "review queue with you. After the review, `londonrooms watch --update-baseline` "
            "records the new state.",
        ]
    return "\n".join(lines) + "\n"


def report_json(report: WatchReport) -> dict[str, Any]:
    return {
        "checked_on": report.checked_on.isoformat(),
        "baseline_on": report.baseline_on,
        "pages": report.pages,
        "records": report.records,
        "needs_review": report.needs_review,
        "figure_changes": [vars(c) for c in report.figure_changes],
        "lost_sources": [vars(s) for s in report.lost_sources],
        "ending": [
            {"authority_id": e.authority_id, "ends_on": e.ends_on.isoformat(), "count": e.count}
            for e in report.ending
        ],
        "unreadable": [
            {"authority_id": r.page.authority_id, "url": r.page.url, "problem": r.problem}
            for r in report.unreadable
        ],
    }
