from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest
from typer.testing import CliRunner

from londonrooms.aicheck import (
    AiCheckError,
    checklist_markdown,
    load_questions,
    new_sheet,
    sheet_path,
    tally,
)
from londonrooms.cli import app

QUESTIONS = Path(__file__).resolve().parents[1] / "quest" / "ai_questions.yaml"


def test_the_project_asks_ten_questions_of_four_assistants() -> None:
    questions = load_questions(QUESTIONS)
    assert len(questions.questions) == 10
    assert questions.assistants == ["ChatGPT", "Gemini", "Claude", "Perplexity"]


def test_a_new_sheet_has_a_row_per_question_and_assistant() -> None:
    questions = load_questions(QUESTIONS)
    found = tally(new_sheet(questions))
    assert found.rows == 40 and found.filled == 0 and not found.complete
    assert sheet_path(Path("x"), date(2027, 1, 3)) == Path("x/2027-01.csv")


def test_tally_counts_links_and_names_as_citations() -> None:
    sheet = (
        "number,question,assistant,result,notes\n"
        "1,Q,ChatGPT,link,\n"
        "1,Q,Gemini,Name,\n"
        "1,Q,Claude,no,hitched.co.uk\n"
    )
    found = tally(sheet)
    assert found.complete and found.citations == 2
    assert found.by_assistant == {"ChatGPT": 1, "Gemini": 1, "Claude": 0}
    with pytest.raises(AiCheckError, match="line 2"):
        tally("number,question,assistant,result,notes\n1,Q,ChatGPT,maybe,\n")


def test_the_checklist_lists_every_question_for_the_monthly_issue() -> None:
    text = checklist_markdown(load_questions(QUESTIONS))
    assert "## AI check" in text and "10. Is there a website" in text
    assert "ai_referrals" in text and "AI Performance" in text


def test_ai_check_creates_the_sheet_then_records_the_score(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    quest_dir = tmp_path / "quest"
    quest_dir.mkdir()
    (quest_dir / "ai_questions.yaml").write_text(
        "assistants: [ChatGPT, Claude]\nquestions: ['How much?']\n", encoding="utf-8"
    )
    from londonrooms.config import Settings

    settings = Settings(quest_dir=quest_dir)
    monkeypatch.setattr("londonrooms.cli.get_settings", lambda: settings)
    runner = CliRunner()

    first = runner.invoke(app, ["quest", "ai-check"])
    assert first.exit_code == 0, first.output
    sheet = next((quest_dir / "ai-checks").glob("*.csv"))
    assert "created" in first.output

    assert "0 of 2" in runner.invoke(app, ["quest", "ai-check"]).output
    sheet.write_text(
        "number,question,assistant,result,notes\n"
        "1,How much?,ChatGPT,link,\n"
        "1,How much?,Claude,no,\n",
        encoding="utf-8",
    )
    done = runner.invoke(app, ["quest", "ai-check"])
    assert done.exit_code == 0, done.output
    assert "1 of 2 answers cite the site" in done.output
    assert '"ai_citations"' in (quest_dir / "state.json").read_text(encoding="utf-8")
