"""The owner's quest log: scoring, levels, achievements and the quest file."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from londonrooms.quest import (
    QUEST_XP,
    Chapter,
    Quest,
    QuestError,
    State,
    Stats,
    broken_quests,
    level_for,
    load_quests,
    mark_done,
    next_fee_year,
    rank,
    render,
    score,
    skill_xp,
    tally_chapters,
)

QUEST_FILE = """\
# comment kept
chapters:
  - name: One
    quests:
      - {step: 1, title: "First", done: 2026-12-20, file: present.txt}
      - {step: 2, title: "Second", done: null}
  - name: Two
    quests:
      - {step: 3, title: "Third", done: null, url: "https://example.org/"}
"""


def _write_quests(tmp_path: Path) -> Path:
    path = tmp_path / "quests.yaml"
    path.write_text(QUEST_FILE, encoding="utf-8")
    (tmp_path / "present.txt").write_text("x", encoding="utf-8")
    return path


def _stats(**kwargs: object) -> Stats:
    base: dict[str, object] = {
        "today": date(2026, 12, 21),
        "councils_total": 33,
        "councils_covered": 33,
        "rooms": 100,
        "rooms_with_capacity": 90,
        "fees": 200,
        "fees_valid_today": 180,
        "review_queue": 0,
        "last_refresh": date(2026, 12, 20),
    }
    base.update(kwargs)
    return Stats(**base)  # type: ignore[arg-type]


def test_load_quests_reads_chapters_and_dates(tmp_path: Path) -> None:
    chapters = load_quests(_write_quests(tmp_path))
    assert [c.name for c in chapters] == ["One", "Two"]
    assert chapters[0].quests[0].done == date(2026, 12, 20)
    assert chapters[0].quests[1].done is None
    assert chapters[1].quests[0].url == "https://example.org/"


def test_mark_done_writes_the_date_and_keeps_comments(tmp_path: Path) -> None:
    path = _write_quests(tmp_path)
    quest = mark_done(path, 2, date(2026, 12, 22))
    assert quest.done == date(2026, 12, 22)
    text = path.read_text(encoding="utf-8")
    assert "# comment kept" in text
    assert '{step: 2, title: "Second", done: 2026-12-22}' in text
    with pytest.raises(QuestError):
        mark_done(path, 99, date(2026, 12, 22))


def test_a_done_quest_whose_check_fails_is_broken(tmp_path: Path) -> None:
    chapters = load_quests(_write_quests(tmp_path))
    assert broken_quests(chapters, tmp_path) == {}
    (tmp_path / "present.txt").unlink()
    assert broken_quests(chapters, tmp_path) == {1: "present.txt is missing"}

    done_url = [Chapter("C", [Quest(5, "Live", date(2026, 12, 20), url="https://x.test/")])]
    assert broken_quests(done_url, tmp_path) == {}  # URLs only with --live
    assert 5 in broken_quests(done_url, tmp_path, lambda url: 500)
    assert broken_quests(done_url, tmp_path, lambda url: 200) == {}


def test_broken_quests_earn_no_xp(tmp_path: Path) -> None:
    chapters = load_quests(_write_quests(tmp_path))
    stats = _stats()
    tally_chapters(stats, chapters, {})
    assert stats.quests_done == 1
    assert skill_xp(stats)["Craft"] == QUEST_XP
    tally_chapters(stats, chapters, {1: "missing"})
    assert stats.quests_done == 0
    assert skill_xp(stats)["Craft"] == 0


def test_levels_take_longer_as_they_rise() -> None:
    assert level_for(0) == (0, 0, 100)
    assert level_for(99) == (0, 99, 100)
    assert level_for(100) == (1, 0, 200)
    assert level_for(300) == (2, 0, 300)
    assert rank(0) == "Wandering Guest"
    assert rank(99) == "Grand Registrar"


def test_xp_comes_from_real_numbers() -> None:
    fresh = skill_xp(_stats())
    stale = skill_xp(_stats(last_refresh=date(2026, 6, 1)))
    queue = skill_xp(_stats(review_queue=4))
    assert fresh["Data"] == 10 * 33 + 2 * 100 + 90 + 180
    assert stale["Trust"] < fresh["Trust"]
    assert queue["Trust"] < fresh["Trust"]
    assert fresh["Reach"] == 0


def test_reach_uses_the_best_value_ever_recorded() -> None:
    state = State()
    assert state.record("search_clicks", 10, date(2026, 12, 1))
    assert not state.record("search_clicks", 4, date(2026, 12, 29))
    assert state.best() == {"search_clicks": 10}
    report = score(_stats(), state)
    assert report.skills["Reach"] == 50
    with pytest.raises(QuestError):
        state.record("followers", 3, date(2026, 12, 1))
    with pytest.raises(QuestError):
        state.record("backlinks", -1, date(2026, 12, 1))


def test_achievements_unlock_once_and_stay(tmp_path: Path) -> None:
    state = State()
    first = score(_stats(), state)
    assert "clean-desk" in {a.id for a in first.newly_earned}
    assert state.unlocked["clean-desk"] == "2026-12-21"

    # Earned achievements stay earned when the number later dips.
    second = score(_stats(review_queue=5, today=date(2026, 12, 30)), state)
    assert not second.newly_earned
    assert "clean-desk" in {a.id for a, _ in second.earned}

    path = tmp_path / "state.json"
    state.save(path)
    assert State.load(path).unlocked == state.unlocked


def test_fee_year_survivor_needs_a_refresh_after_an_april_after_launch() -> None:
    def earned(stats: Stats) -> bool:
        return "fee-year-survivor" in {a.id for a in score(stats, State()).newly_earned}

    assert not earned(_stats(fees_valid_today=200))  # December 2026: no April yet
    assert not earned(
        _stats(today=date(2027, 5, 1), last_refresh=date(2027, 3, 1), fees_valid_today=200)
    )
    assert earned(
        _stats(today=date(2027, 5, 1), last_refresh=date(2027, 4, 20), fees_valid_today=200)
    )


def test_render_shows_progress_since_last_time(tmp_path: Path) -> None:
    chapters = load_quests(_write_quests(tmp_path))
    state = State()
    stats = _stats()
    tally_chapters(stats, chapters, {})
    score(stats, state)

    later = _stats(rooms=200, today=date(2027, 1, 5))
    tally_chapters(later, chapters, {})
    text = "\n".join(render(score(later, state)))
    assert "XP since 2026-12-21" in text
    assert "step 2: Second" in text
    assert "April fee-year raid: 2027-04-01" in text
    assert "Monthly refresh: defeated 16 days ago" in text


def test_next_fee_year() -> None:
    assert next_fee_year(date(2026, 12, 20)) == date(2027, 4, 1)
    assert next_fee_year(date(2027, 3, 31)) == date(2027, 4, 1)
    assert next_fee_year(date(2027, 4, 1)) == date(2028, 4, 1)


def test_the_real_quest_file_loads() -> None:
    chapters = load_quests(Path(__file__).resolve().parents[1] / "quest" / "quests.yaml")
    steps = [q.step for c in chapters for q in c.quests]
    assert steps == list(range(1, 28))
