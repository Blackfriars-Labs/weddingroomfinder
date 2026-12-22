"""The owner's quest log: project progress as a game, scored from real numbers.

Nothing here earns points for activity alone. XP comes from things that can be
checked: verified rooms and fees in ``data/verified/``, the review queue, the
date of the last refresh, quests whose checks still pass, and audience numbers
the owner records from Search Console and analytics.

Two files live in ``quest/``:

* ``quests.yaml`` (committed): the launch plan as chapters of quests.
* ``state.json`` (git-ignored, private): the audience numbers recorded so far,
  achievements with the date they unlocked, and the last score shown, so each
  run can say what changed since.

This is a private tool. Nothing from it appears on the public site.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

import yaml

if TYPE_CHECKING:
    from londonrooms.registry import Registry

#: Skill trees, in display order.
SKILLS = ("Data", "Trust", "Reach", "Craft")

#: Audience numbers the owner records with ``londonrooms quest set``. XP uses
#: the best value ever recorded, so a quiet month never takes XP away.
METRICS: dict[str, str] = {
    "search_clicks": "clicks from Google in the last 28 days (Search Console)",
    "search_impressions": "times shown in Google in the last 28 days (Search Console)",
    "visitors": "visitors in the last 30 days (analytics)",
    "backlinks": "other sites linking to the site",
    "council_replies": "register offices that replied",
    "mentions": "posts, articles or lists that mention the site",
    "ai_citations": "AI answers that link to or name the site, in the monthly AI check",
    "ai_referrals": "visits from AI assistants in the last 30 days (analytics referrers)",
}

#: Overall rank by level.
RANKS = (
    "Wandering Guest",
    "Ring Bearer",
    "Usher",
    "Witness",
    "Registrar's Apprentice",
    "Deputy Registrar",
    "Superintendent Registrar",
    "Keeper of the Register",
    "Master of Ceremonies",
    "London Legend",
    "Grand Registrar",
)

#: The day the site went live: the fee-year raid counts from the first April after.
LAUNCHED = date(2026, 12, 20)
#: Days after which the monthly refresh is due again.
REFRESH_DUE_DAYS = 31
#: XP per completed quest, and the bonus for clearing a whole chapter.
QUEST_XP = 50
CHAPTER_BONUS_XP = 100

_SKILL_BASE = 50
_OVERALL_BASE = 150


class QuestError(Exception):
    """The quest file is missing or malformed, or a request cannot be met."""


# --------------------------------------------------------------------------- #
# Quests
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class Quest:
    step: int
    title: str
    done: date | None
    file: str | None = None
    url: str | None = None
    status: int = 200


@dataclass(frozen=True)
class Chapter:
    name: str
    quests: list[Quest]

    @property
    def cleared(self) -> bool:
        return all(quest.done for quest in self.quests)


def load_quests(path: Path) -> list[Chapter]:
    try:
        payload = yaml.safe_load(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise QuestError(f"no quest file at {path}") from exc
    chapters = []
    try:
        for chapter in payload["chapters"]:
            quests = []
            for item in chapter["quests"]:
                done = item.get("done")
                if done is not None and not isinstance(done, date):
                    raise QuestError(f"step {item['step']}: done must be a date or null")
                quests.append(
                    Quest(
                        step=int(item["step"]),
                        title=str(item["title"]),
                        done=done,
                        file=item.get("file"),
                        url=item.get("url"),
                        status=int(item.get("status", 200)),
                    )
                )
            chapters.append(Chapter(name=str(chapter["name"]), quests=quests))
    except (KeyError, TypeError) as exc:
        raise QuestError(f"{path}: malformed quest file ({exc})") from exc
    return chapters


def mark_done(path: Path, step: int, on: date) -> Quest:
    """Write ``on`` as the done date of ``step`` in the quest file, keeping the
    rest of the file (and its comments) as it is."""
    text = path.read_text(encoding="utf-8")
    pattern = re.compile(rf"(\{{step: {step},.*?done: )(null|\d{{4}}-\d{{2}}-\d{{2}})")
    matches = pattern.findall(text)
    if len(matches) != 1:
        raise QuestError(f"no quest with step {step} in {path}")
    path.write_text(pattern.sub(rf"\g<1>{on.isoformat()}", text), encoding="utf-8")
    return next(q for c in load_quests(path) for q in c.quests if q.step == step)


def broken_quests(
    chapters: list[Chapter], root: Path, url_status: Callable[[str], int] | None = None
) -> dict[int, str]:
    """Done quests whose check fails, with the reason. URLs are only checked
    when ``url_status`` is given (``--live``)."""
    broken = {}
    for quest in (q for c in chapters for q in c.quests if q.done):
        if quest.file and not (root / quest.file).exists():
            broken[quest.step] = f"{quest.file} is missing"
        elif quest.url and url_status is not None:
            status = url_status(quest.url)
            if status != quest.status:
                broken[quest.step] = f"{quest.url} answered {status}, expected {quest.status}"
    return broken


# --------------------------------------------------------------------------- #
# Stats
# --------------------------------------------------------------------------- #


@dataclass
class Stats:
    """Everything the score is made from."""

    today: date
    councils_total: int = 0
    councils_covered: int = 0
    rooms: int = 0
    rooms_with_capacity: int = 0
    fees: int = 0
    fees_valid_today: int = 0
    review_queue: int = 0
    last_refresh: date | None = None
    quests_done: int = 0
    quests_total: int = 0
    chapters_cleared: int = 0
    chapters: list[Chapter] = field(default_factory=list)
    broken: dict[int, str] = field(default_factory=dict)
    #: Best value ever recorded for each audience metric.
    best: dict[str, int] = field(default_factory=dict)

    @property
    def days_since_refresh(self) -> int | None:
        return None if self.last_refresh is None else (self.today - self.last_refresh).days

    def metric(self, name: str) -> int:
        return self.best.get(name, 0)


def last_refresh_date(report: Path) -> date | None:
    try:
        payload = json.loads(report.read_text(encoding="utf-8"))
        return datetime.fromisoformat(payload["refreshed_at"]).date()
    except (FileNotFoundError, KeyError, ValueError):
        return None


def collect_stats(
    registry: Registry,
    verified_dir: Path,
    extracted_dir: Path,
    refresh_report: Path,
    today: date,
) -> Stats:
    """Count what is published and what is waiting for review."""
    from londonrooms.guides import qualifying_fees
    from londonrooms.review import ReviewError, load_verified, summarize

    ids = sorted(registry.ids)
    stats = Stats(today=today, councils_total=len(ids))
    with_rooms = set()
    for authority_id in ids:
        records = load_verified(verified_dir, authority_id)
        if records.rooms:
            with_rooms.add(authority_id)
        stats.rooms += len(records.rooms)
        stats.rooms_with_capacity += sum(1 for r in records.rooms if r.capacity_total)
        stats.fees += len(records.fees)
        stats.fees_valid_today += len(qualifying_fees(records.fees, today))
        if (extracted_dir / f"{authority_id}.json").exists():
            try:
                summary = summarize(extracted_dir, verified_dir, authority_id)
            except ReviewError:
                continue
            stats.review_queue += summary.pending + summary.needs_recheck
    # A council whose ceremonies another council holds (City of London, by
    # Islington) is covered when that council's rooms are.
    stats.councils_covered = sum(
        1 for a in registry.authorities if a.id in with_rooms or a.served_by in with_rooms
    )
    stats.last_refresh = last_refresh_date(refresh_report)
    return stats


def tally_chapters(stats: Stats, chapters: list[Chapter], broken: dict[int, str]) -> None:
    stats.chapters = chapters
    stats.broken = broken
    quests = [q for c in chapters for q in c.quests]
    stats.quests_total = len(quests)
    stats.quests_done = sum(1 for q in quests if q.done and q.step not in broken)
    stats.chapters_cleared = sum(
        1 for c in chapters if c.cleared and not any(q.step in broken for q in c.quests)
    )


# --------------------------------------------------------------------------- #
# Scoring
# --------------------------------------------------------------------------- #


def skill_xp(stats: Stats) -> dict[str, int]:
    """XP per skill tree. Every term is a checkable number."""
    valid_share = stats.fees_valid_today / stats.fees if stats.fees else 0.0
    days = stats.days_since_refresh
    freshness = (
        0
        if days is None
        else 150
        if days <= REFRESH_DUE_DAYS
        else 50
        if days <= 3 * REFRESH_DUE_DAYS
        else 0
    )
    return {
        "Data": (
            10 * stats.councils_covered
            + 2 * stats.rooms
            + stats.rooms_with_capacity
            + stats.fees_valid_today
        ),
        "Trust": (
            freshness
            + (150 if stats.review_queue == 0 and stats.rooms else 0)
            + round(300 * valid_share)
        ),
        "Reach": (
            5 * stats.metric("search_clicks")
            + stats.metric("search_impressions") // 10
            + stats.metric("visitors") // 2
            + 50 * stats.metric("backlinks")
            + 40 * stats.metric("council_replies")
            + 30 * stats.metric("mentions")
            + 40 * stats.metric("ai_citations")
            + 2 * stats.metric("ai_referrals")
        ),
        "Craft": QUEST_XP * stats.quests_done + CHAPTER_BONUS_XP * stats.chapters_cleared,
    }


def level_for(xp: int, base: int = _SKILL_BASE) -> tuple[int, int, int]:
    """(level, XP into this level, XP this level needs). Level ``n`` starts at
    ``base * n * (n + 1)`` XP, so each level takes a little longer."""
    level = 0
    while base * (level + 1) * (level + 2) <= xp:
        level += 1
    start = base * level * (level + 1)
    end = base * (level + 1) * (level + 2)
    return level, xp - start, end - start


def overall_level(total_xp: int) -> tuple[int, int, int]:
    return level_for(total_xp, _OVERALL_BASE)


def rank(level: int) -> str:
    return RANKS[min(level, len(RANKS) - 1)]


# --------------------------------------------------------------------------- #
# Achievements
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class Achievement:
    id: str
    title: str
    goal: str
    earned: Callable[[Stats], bool]


def _step_done(step: int) -> Callable[[Stats], bool]:
    return lambda s: any(
        q.step == step and q.done and step not in s.broken for c in s.chapters for q in c.quests
    )


def _fee_year_survivor(s: Stats) -> bool:
    april = date(s.today.year, 4, 1)
    return (
        LAUNCHED < april <= s.today
        and s.last_refresh is not None
        and s.last_refresh >= april
        and s.fees > 0
        and s.fees_valid_today / s.fees >= 0.9
        and s.days_since_refresh is not None
        and s.days_since_refresh <= REFRESH_DUE_DAYS
    )


ACHIEVEMENTS: tuple[Achievement, ...] = (
    Achievement("doors-open", "Doors Open", "the site is live on its own domain", _step_done(12)),
    Achievement("on-the-map", "On the Map", "sitemap submitted to Google", _step_done(17)),
    Achievement("hundred-rooms", "A Hundred Rooms", "100 verified rooms", lambda s: s.rooms >= 100),
    Achievement(
        "every-council",
        "Every Council",
        "rooms from all London councils",
        lambda s: s.councils_total > 0 and s.councils_covered == s.councils_total,
    ),
    Achievement(
        "every-room-measured",
        "Every Room Measured",
        "a capacity for every room",
        lambda s: s.rooms > 0 and s.rooms_with_capacity == s.rooms,
    ),
    Achievement(
        "clean-desk",
        "Clean Desk",
        "nothing waiting in the review queue",
        lambda s: s.rooms > 0 and s.review_queue == 0,
    ),
    Achievement(
        "fresh",
        "Fresh as a Daisy",
        f"refreshed in the last {REFRESH_DUE_DAYS} days",
        lambda s: s.days_since_refresh is not None and s.days_since_refresh <= REFRESH_DUE_DAYS,
    ),
    Achievement(
        "fee-year-survivor",
        "Fee-Year Survivor",
        "refreshed after an April fee change, with 90% of fees valid",
        _fee_year_survivor,
    ),
    Achievement(
        "first-click",
        "First Click",
        "a visitor from Google",
        lambda s: s.metric("search_clicks") >= 1,
    ),
    Achievement(
        "hundred-clicks",
        "Hundred Clicks",
        "100 Google clicks in 28 days",
        lambda s: s.metric("search_clicks") >= 100,
    ),
    Achievement(
        "thousand-visitors",
        "Full House",
        "1,000 visitors in 30 days",
        lambda s: s.metric("visitors") >= 1000,
    ),
    Achievement(
        "first-link", "First Link", "another site links here", lambda s: s.metric("backlinks") >= 1
    ),
    Achievement(
        "ten-links", "Well Connected", "10 sites link here", lambda s: s.metric("backlinks") >= 10
    ),
    Achievement(
        "council-reply",
        "Official Business",
        "a register office replied",
        lambda s: s.metric("council_replies") >= 1,
    ),
    Achievement(
        "in-the-news",
        "In the News",
        "the site is mentioned somewhere",
        lambda s: s.metric("mentions") >= 1,
    ),
    Achievement(
        "machine-mentioned",
        "Heard by the Machines",
        "an AI assistant's answer links to or names the site",
        lambda s: s.metric("ai_citations") >= 1,
    ),
    Achievement(
        "oracle",
        "The Oracle's Source",
        "10 AI answers in one monthly check cite the site",
        lambda s: s.metric("ai_citations") >= 10,
    ),
    Achievement(
        "sent-by-a-robot",
        "Sent by a Robot",
        "a visitor arrived from an AI assistant",
        lambda s: s.metric("ai_referrals") >= 1,
    ),
)


def _chapter_cleared(name: str) -> Callable[[Stats], bool]:
    return lambda s: any(
        c.name == name and c.cleared and not any(q.step in s.broken for q in c.quests)
        for c in s.chapters
    )


def chapter_achievements(chapters: Iterable[Chapter]) -> list[Achievement]:
    return [
        Achievement(
            f"chapter-{number}",
            f"Chapter {number} cleared: {chapter.name}",
            f"finish every quest in {chapter.name}",
            _chapter_cleared(chapter.name),
        )
        for number, chapter in enumerate(chapters, start=1)
    ]


# --------------------------------------------------------------------------- #
# Private state
# --------------------------------------------------------------------------- #


@dataclass
class State:
    #: Every recorded audience number: {"metric", "value", "on"}.
    metrics: list[dict[str, Any]] = field(default_factory=list)
    #: Achievement id -> date first earned. Once earned, kept.
    unlocked: dict[str, str] = field(default_factory=dict)
    #: The score at the last run: {"on", "total", "skills": {...}}.
    last_seen: dict[str, Any] | None = None

    @classmethod
    def load(cls, path: Path) -> State:
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return cls()
        return cls(
            metrics=list(payload.get("metrics", [])),
            unlocked=dict(payload.get("unlocked", {})),
            last_seen=payload.get("last_seen"),
        )

    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = {"metrics": self.metrics, "unlocked": self.unlocked, "last_seen": self.last_seen}
        path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")

    def best(self) -> dict[str, int]:
        best: dict[str, int] = {}
        for entry in self.metrics:
            name, value = str(entry["metric"]), int(entry["value"])
            best[name] = max(best.get(name, 0), value)
        return best

    def record(self, name: str, value: int, on: date) -> bool:
        """Record a metric. True when it beats the best so far."""
        if name not in METRICS:
            raise QuestError(f"unknown metric {name!r}; choose one of: {', '.join(METRICS)}")
        if value < 0:
            raise QuestError("a metric cannot be negative")
        previous = self.best().get(name)
        self.metrics.append({"metric": name, "value": value, "on": on.isoformat()})
        return previous is None or value > previous


# --------------------------------------------------------------------------- #
# Report
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class Report:
    stats: Stats
    skills: dict[str, int]
    total: int
    earned: list[tuple[Achievement, str]]
    newly_earned: list[Achievement]
    locked: list[Achievement]
    previous: dict[str, Any] | None


def score(stats: Stats, state: State) -> Report:
    """Score the stats, unlock achievements in ``state`` and remember this
    score as the last one seen."""
    stats.best = state.best()
    skills = skill_xp(stats)
    total = sum(skills.values())
    all_achievements = list(ACHIEVEMENTS) + chapter_achievements(stats.chapters)
    newly = []
    for achievement in all_achievements:
        if achievement.id not in state.unlocked and achievement.earned(stats):
            state.unlocked[achievement.id] = stats.today.isoformat()
            newly.append(achievement)
    earned = [(a, state.unlocked[a.id]) for a in all_achievements if a.id in state.unlocked]
    locked = [a for a in all_achievements if a.id not in state.unlocked]
    previous = state.last_seen
    state.last_seen = {"on": stats.today.isoformat(), "total": total, "skills": skills}
    return Report(stats, skills, total, earned, newly, locked, previous)


def _bar(done: int, needed: int, width: int = 20) -> str:
    filled = 0 if needed <= 0 else min(width, done * width // needed)
    return "█" * filled + "░" * (width - filled)


def next_quest(chapters: list[Chapter]) -> tuple[Chapter, Quest] | None:
    for chapter in chapters:
        for quest in chapter.quests:
            if not quest.done:
                return chapter, quest
    return None


def next_fee_year(today: date) -> date:
    april = date(today.year, 4, 1)
    return april if today < april else date(today.year + 1, 4, 1)


def render(report: Report) -> list[str]:
    """The status screen, as lines of Rich markup."""
    stats = report.stats
    level, into, needed = overall_level(report.total)
    previous = report.previous or {}
    lines = [
        "[bold]WeddingRoomFinder quest log[/bold]",
        "",
        f"[bold magenta]Level {level} · {rank(level)}[/bold magenta]   {report.total:,} XP",
        f"{_bar(into, needed, 30)}  {needed - into:,} XP to level {level + 1}",
    ]
    if previous:
        gained = report.total - int(previous.get("total", 0))
        prev_level = overall_level(int(previous.get("total", 0)))[0]
        if gained:
            sign = "+" if gained > 0 else ""
            lines.append(f"{sign}{gained:,} XP since {previous.get('on')}")
        if level > prev_level:
            lines.append(f"[bold yellow]LEVEL UP! You are now {rank(level)}.[/bold yellow]")

    lines += ["", "[bold]Skills[/bold]"]
    prev_skills = previous.get("skills", {})
    for skill in SKILLS:
        xp = report.skills[skill]
        s_level, s_into, s_needed = level_for(xp)
        delta = xp - int(prev_skills.get(skill, xp))
        note = (
            f"  [green]+{delta}[/green]" if delta > 0 else f"  [red]{delta}[/red]" if delta else ""
        )
        lines.append(f"  {skill:6} Lv {s_level:<2} {_bar(s_into, s_needed)} {xp:>6,} XP{note}")

    lines += [
        "",
        "[bold]Data[/bold]  "
        f"{stats.councils_covered}/{stats.councils_total} councils · {stats.rooms} rooms "
        f"({stats.rooms_with_capacity} with capacity) · "
        f"{stats.fees_valid_today}/{stats.fees} fees valid today",
    ]

    lines += ["", "[bold]Chapters[/bold]"]
    for number, chapter in enumerate(stats.chapters, start=1):
        done = sum(1 for q in chapter.quests if q.done and q.step not in stats.broken)
        mark = "[green]✔[/green]" if done == len(chapter.quests) else " "
        lines.append(
            f"  {mark} {number}. {chapter.name:21} {_bar(done, len(chapter.quests), 10)} "
            f"{done}/{len(chapter.quests)}"
        )
    for step, reason in sorted(stats.broken.items()):
        lines.append(f"  [red]⚠ step {step} is broken: {reason}[/red]")

    upcoming = next_quest(stats.chapters)
    lines.append("")
    if upcoming:
        chapter, quest = upcoming
        lines.append(
            f"[bold]Next quest[/bold]  step {quest.step}: {quest.title} "
            f"({chapter.name}, +{QUEST_XP} XP)"
        )
    else:
        lines.append("[bold]Every quest is done.[/bold] Keep the bosses at bay.")

    lines += ["", "[bold]Bosses[/bold]"]
    days = stats.days_since_refresh
    if days is None:
        lines.append("  Monthly refresh: never fought. Run `londonrooms refresh`.")
    elif days <= REFRESH_DUE_DAYS:
        lines.append(
            f"  Monthly refresh: defeated {days} day{'s' if days != 1 else ''} ago, "
            f"back in {REFRESH_DUE_DAYS - days} days"
        )
    else:
        lines.append(f"  [red]Monthly refresh: overdue by {days - REFRESH_DUE_DAYS} days[/red]")
    if stats.review_queue:
        lines.append(f"  [yellow]Review queue: {stats.review_queue} records waiting[/yellow]")
    april = next_fee_year(stats.today)
    lines.append(
        f"  April fee-year raid: {april.isoformat()}, in {(april - stats.today).days} days"
    )

    lines += [
        "",
        f"[bold]Achievements[/bold]  {len(report.earned)}/"
        f"{len(report.earned) + len(report.locked)}",
    ]
    newly = {a.id for a in report.newly_earned}
    for achievement, on in report.earned:
        new = "  [bold yellow]NEW![/bold yellow]" if achievement.id in newly else ""
        lines.append(f"  [yellow]★[/yellow] {achievement.title} [dim]({on})[/dim]{new}")
    for achievement in report.locked[:5]:
        lines.append(f"  [dim]☆ {achievement.title}: {achievement.goal}[/dim]")
    if len(report.locked) > 5:
        lines.append(f"  [dim]… and {len(report.locked) - 5} more to find[/dim]")
    return lines
