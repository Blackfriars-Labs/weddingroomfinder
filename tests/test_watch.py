"""The monthly watch: read-only comparison of source pages against a baseline."""

from __future__ import annotations

from datetime import date
from pathlib import Path

from conftest import PAGE_TEXT, PAGE_URL

from londonrooms.models import Authority, FeeEntry, Room
from londonrooms.registry import Registry, UrlKind
from londonrooms.review import AuthorityRecords, write_verified
from londonrooms.snapshots import SnapshotMeta, SnapshotStore
from londonrooms.watch import (
    Baseline,
    PageResult,
    WatchedPage,
    WatchedRecord,
    compare,
    ending_fees,
    fee_figures,
    fetch_pages,
    render_markdown,
    watched_pages,
    watched_records,
)

ROOMS_URL = "https://www.example.gov.uk/ceremonies/rooms"
TODAY = date(2027, 1, 1)


def _page(url: str = PAGE_URL) -> WatchedPage:
    return WatchedPage("example-borough", url, UrlKind.FEES_PAGE)


def _record(record_id: str = "fee-1", snippet: str = "Monday to Thursday £180") -> WatchedRecord:
    return WatchedRecord("example-borough", record_id, PAGE_URL, snippet)


def _baseline(figures: list[str], matched: bool = True) -> Baseline:
    return Baseline(taken_on="2026-12-21", figures={PAGE_URL: figures}, matched={"fee-1": matched})


def test_fee_figures_normalise_amounts() -> None:
    text = "From £1,050.00 on Saturdays, £180 midweek, £ 60.50 certificate, £12.00 copy."
    assert fee_figures(text) == {"£1050", "£180", "£60.50", "£12"}
    assert fee_figures("no prices here, 2025") == set()


def test_watched_pages_cover_registry_and_cited_pages(
    tmp_path: Path, authority: Authority, room: Room, fee: FeeEntry
) -> None:
    registry = Registry([authority])
    write_verified(tmp_path, AuthorityRecords("example-borough", rooms=[room], fees=[fee]))
    pages = watched_pages(registry, tmp_path)
    urls = [page.url for page in pages]
    assert PAGE_URL in urls
    # The room is cited from a page outside the registry: it is watched too.
    assert ROOMS_URL in urls and urls.count(ROOMS_URL) == 1
    assert next(p for p in pages if p.url == ROOMS_URL).kind is None
    assert {r.record_id for r in watched_records(registry, tmp_path)} == {room.id, fee.id}


def test_unchanged_page_needs_no_review() -> None:
    results = [PageResult(_page(), PAGE_TEXT)]
    report = compare(results, [_record()], _baseline(sorted(fee_figures(PAGE_TEXT))), TODAY)
    assert not report.needs_review
    assert "Nothing changed" in render_markdown(report, {})


def test_a_new_or_missing_figure_is_flagged() -> None:
    new_text = PAGE_TEXT.replace("£300", "£325")
    report = compare(
        [PageResult(_page(), new_text)],
        [_record()],
        _baseline(["£180", "£220", "£300", "£50"]),
        TODAY,
    )
    assert report.needs_review
    [change] = report.figure_changes
    assert change.added == ["£325"] and change.removed == ["£300"]
    text = render_markdown(report, {"example-borough": "London Borough of Example"})
    assert "London Borough of Example**: new £325; gone £300" in text
    assert "--update-baseline" in text


def test_a_source_that_stops_matching_is_flagged_once() -> None:
    new_text = PAGE_TEXT.replace("Monday to Thursday £180", "Weekdays £195")
    figures = sorted(fee_figures(PAGE_TEXT))
    report = compare([PageResult(_page(), new_text)], [_record()], _baseline(figures), TODAY)
    assert [lost.record_id for lost in report.lost_sources] == ["fee-1"]
    assert report.observed.matched["fee-1"] is False

    # A record that already did not match at the baseline is not reported again.
    again = compare([PageResult(_page(), new_text)], [_record()], report.observed, TODAY)
    assert not again.lost_sources


def test_unreadable_pages_are_listed_and_keep_their_baseline() -> None:
    results = [PageResult(_page(), None, "HTTP 403 (bot protection)")]
    report = compare(results, [_record()], _baseline(["£180"]), TODAY)
    assert not report.needs_review
    assert report.observed.figures[PAGE_URL] == ["£180"]
    assert report.observed.matched["fee-1"] is True
    text = render_markdown(report, {})
    assert "1 pages to check by hand" in text
    assert "never tries to get round" in text


def test_without_a_baseline_nothing_is_claimed() -> None:
    report = compare([PageResult(_page(), PAGE_TEXT)], [_record()], Baseline(), TODAY)
    assert not report.needs_review
    text = render_markdown(report, {})
    assert "No baseline yet" in text
    assert "Nothing changed" not in text


def test_baseline_round_trips(tmp_path: Path) -> None:
    path = tmp_path / "baseline.json"
    _baseline(["£180"]).save(path)
    loaded = Baseline.load(path)
    assert loaded.figures == {PAGE_URL: ["£180"]}
    assert loaded.matched == {"fee-1": True}
    assert Baseline.load(tmp_path / "missing.json").taken_on is None


def test_fetch_pages_reports_a_failed_fetch(tmp_path: Path) -> None:
    failed = SnapshotMeta(
        authority_id="example-borough",
        kind=UrlKind.FEES_PAGE,
        url=PAGE_URL,
        final_url=None,
        fetched_at="2027-01-01T06:00:00+00:00",
        status_code=403,
        content_type=None,
        sha256=None,
        size_bytes=0,
        relative_path=None,
        ok=False,
        error=None,
        blocked_by_robots=False,
        blocked_by_bot_protection=True,
        needs_manual_handling=True,
        manual_reason=None,
    )
    [result] = fetch_pages([_page()], SnapshotStore(tmp_path), lambda page: failed, lambda a: a)
    assert result.text is None
    assert result.problem == "HTTP 403 (bot protection)"


def test_a_match_moves_the_confirmed_date_and_a_miss_keeps_the_old_one() -> None:
    figures = sorted(fee_figures(PAGE_TEXT))
    first = compare([PageResult(_page(), PAGE_TEXT)], [_record()], _baseline(figures), TODAY)
    assert first.observed.confirmed == {"fee-1": "2027-01-01"}

    changed = PAGE_TEXT.replace("Monday to Thursday £180", "Weekdays £195")
    later = compare([PageResult(_page(), changed)], [_record()], first.observed, date(2027, 2, 1))
    assert later.observed.confirmed == {"fee-1": "2027-01-01"}


def test_an_old_baseline_without_confirmed_dates_uses_its_own_date(tmp_path: Path) -> None:
    path = tmp_path / "baseline.json"
    path.write_text(
        '{"taken_on": "2026-12-21", "figures": {}, "matched": {"a": true, "b": false}}',
        encoding="utf-8",
    )
    assert Baseline.load(path).confirmed_dates() == {"a": date(2026, 12, 21)}


def test_fees_ending_soon_without_a_successor_are_listed(
    tmp_path: Path, authority: Authority, room: Room, fee: FeeEntry
) -> None:
    registry = Registry([authority])
    # The fixture fee ends on 31 March 2026.
    write_verified(tmp_path, AuthorityRecords("example-borough", rooms=[room], fees=[fee]))
    [ending] = ending_fees(registry, tmp_path, date(2026, 2, 15))
    assert (ending.ends_on, ending.count) == (date(2026, 3, 31), 1)
    assert ending_fees(registry, tmp_path, date(2025, 12, 1)) == []  # too far ahead

    # Once the council publishes next year's fee, nothing is left to warn about.
    successor = fee.model_copy(
        update={"id": "next", "valid_from": date(2026, 4, 1), "valid_to": date(2027, 3, 31)}
    )
    write_verified(
        tmp_path, AuthorityRecords("example-borough", rooms=[room], fees=[fee, successor])
    )
    assert ending_fees(registry, tmp_path, date(2026, 2, 15)) == []

    report = compare([], [], Baseline(taken_on="2026-01-01"), date(2026, 2, 15))
    report.ending = [ending]
    text = render_markdown(report, {"example-borough": "Example"})
    assert "**Example**: 1 fee ends on 2026-03-31" in text
    assert report.needs_review
