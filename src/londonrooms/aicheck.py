"""The monthly AI check (launch plan step 29): ask AI assistants the same
fixed questions each month and record whether their answers link to the
site, name it, or neither.

The owner asks the questions by hand, in a fresh chat with no memory of
earlier ones, and fills in a sheet, ``quest/ai-checks/YYYY-MM.csv``. The
sheets are private (git-ignored); the tally becomes the ``ai_citations``
quest metric.
"""

from __future__ import annotations

import csv
import io
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

import yaml

#: The answers a sheet accepts, and what they mean.
RESULTS: dict[str, str] = {
    "link": "the answer links to weddingroomfinder.co.uk",
    "name": "the answer names WeddingRoomFinder without a link",
    "no": "neither",
}
COLUMNS = ("number", "question", "assistant", "result", "notes")


class AiCheckError(Exception):
    """The questions file or a sheet is missing or malformed."""


@dataclass(frozen=True)
class Questions:
    assistants: list[str]
    questions: list[str]


def load_questions(path: Path) -> Questions:
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise AiCheckError(f"no questions file at {path}") from exc
    except yaml.YAMLError as exc:
        raise AiCheckError(f"{path} is not valid YAML: {exc}") from exc
    assistants = [str(a) for a in (raw or {}).get("assistants") or []]
    questions = [str(q) for q in (raw or {}).get("questions") or []]
    if not assistants or not questions:
        raise AiCheckError(f"{path} needs both 'assistants' and 'questions'")
    return Questions(assistants, questions)


def sheet_path(folder: Path, on: date) -> Path:
    return folder / f"{on:%Y-%m}.csv"


def new_sheet(questions: Questions) -> str:
    """A blank sheet: one row per question and assistant."""
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(COLUMNS)
    for number, question in enumerate(questions.questions, start=1):
        for assistant in questions.assistants:
            writer.writerow([number, question, assistant, "", ""])
    return out.getvalue()


@dataclass
class Tally:
    rows: int = 0
    filled: int = 0
    counts: dict[str, int] = field(default_factory=lambda: dict.fromkeys(RESULTS, 0))
    #: Assistant -> answers that link to or name the site.
    by_assistant: dict[str, int] = field(default_factory=dict)

    @property
    def citations(self) -> int:
        """Answers that link to or name the site."""
        return self.counts["link"] + self.counts["name"]

    @property
    def complete(self) -> bool:
        return self.rows > 0 and self.filled == self.rows


def tally(sheet: str) -> Tally:
    """Count a sheet's results. Raises :class:`AiCheckError` on an unknown result."""
    found = Tally()
    for line, row in enumerate(csv.DictReader(io.StringIO(sheet)), start=2):
        found.rows += 1
        assistant = (row.get("assistant") or "").strip()
        found.by_assistant.setdefault(assistant, 0)
        result = (row.get("result") or "").strip().lower()
        if not result:
            continue
        if result not in RESULTS:
            raise AiCheckError(
                f"line {line}: result {result!r} should be one of: {', '.join(RESULTS)}"
            )
        found.filled += 1
        found.counts[result] += 1
        if result != "no":
            found.by_assistant[assistant] += 1
    return found


def checklist_markdown(questions: Questions) -> str:
    """The AI check's steps, for the monthly GitHub issue."""
    lines = [
        "",
        "## AI check",
        "",
        "Run `londonrooms quest ai-check` locally to create this month's sheet. Then, for each "
        f"assistant ({', '.join(questions.assistants)}), ask each question in a new chat, "
        "with memory off or in a private window, and write in the sheet's `result` column:",
        "",
        *(f"- `{name}`: {meaning}" for name, meaning in RESULTS.items()),
        "",
        "Use `notes` for the sites cited instead. Run `londonrooms quest ai-check` again to "
        "record the score.",
        "",
        *(f"{n}. {q}" for n, q in enumerate(questions.questions, start=1)),
        "",
        "Also record:",
        "",
        "- Visits from AI assistants in the last 30 days: Cloudflare Web Analytics, "
        "Referers (chatgpt.com, perplexity.ai, gemini.google.com, claude.ai, "
        "copilot.microsoft.com), then `londonrooms quest set ai_referrals N`.",
        "- Bing Webmaster Tools, AI Performance: how often Copilot cited the site, and for "
        "which pages.",
        "",
    ]
    return "\n".join(lines)
