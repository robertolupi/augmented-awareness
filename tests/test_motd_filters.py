import datetime
from unittest.mock import MagicMock

import pytest

from aww.cli.motd import get_motd_context
from aww.motd_filters import filter_tasks, journal_questions, split_retro_questions
from aww.obsidian import Level, Page, Vault

TODAY = datetime.date(2026, 12, 25)


@pytest.mark.parametrize(
    "line, expected",
    [
        ("- [ ] call mum", "- [ ] call mum"),
        ("- [ ] call ➕ 2026-12-25 🛫 2026-12-25", "- [ ] call"),
        ("- [ ] pay 📅 2026-12-31", "- [ ] pay (due in 6 days, on Thursday 31 December)"),
        ("- [ ] pay 🗓️ 2026-12-26", "- [ ] pay (due tomorrow)"),
        ("- [ ] pay 📆 2026-12-25", "- [ ] pay (due today)"),
        ("- [ ] pay 📅 2026-12-20", "- [ ] pay (overdue since Sunday 20 December)"),
        ("- [ ] pay ⏫ 📅 2026-12-26", "- [ ] pay (high priority; due tomorrow)"),
        ("- [ ] water 🔁 every week 🆔 a1 ⛔ b2,c3 #home", "- [ ] water #home"),
        # Due by today wins over a later start date.
        ("- [ ] pay 🛫 2026-12-28 📅 2026-12-25", "- [ ] pay (due today)"),
        ("- [ ] bad date 🛫 2026-02-31", "- [ ] bad date"),
        # Finished tasks and other lines are left alone.
        ("- [x] done 📅 2026-12-31 ✅ 2026-12-24", "- [x] done 📅 2026-12-31 ✅ 2026-12-24"),
        ("Plain 📅 2026-12-31 text", "Plain 📅 2026-12-31 text"),
    ],
)
def test_filter_tasks_line(line, expected):
    assert filter_tasks(line, TODAY) == expected


@pytest.mark.parametrize("symbol", ["🛫", "⏳", "⌛", "⏳\ufe0f"])
def test_filter_tasks_drops_future_tasks_with_nested_lines(symbol):
    text = (
        f"- [ ] later {symbol} 2026-12-28\n"
        "  - detail\n"
        "- [ ] now\n"
        "  - [ ] much later 🛫 2027-01-04\n"
        "  - keep me"
    )
    assert filter_tasks(text, TODAY) == (
        "- [ ] now\n  - keep me\n\n"
        "(2 other open tasks are not actionable yet; "
        "the earliest starts on Monday 28 December.)"
    )


def test_journal_questions_under_any_header():
    text = """
### Whatever I called it today
  • *Answered inline?* Yes.
- **Answered below?**

  - [ ] a task as the answer
- *Still open?*
1. __Also open?__

## Next
Unrelated text.
"""
    assert journal_questions(text) == ["Still open?", "Also open?"]


def test_journal_questions_distinguishes_none_from_all_answered():
    assert journal_questions("- should I go?\nWhy *not?*") is None
    assert journal_questions("- *Why?* Because.") == []


def test_split_retro_questions():
    text = "### Reflection\n\n- One? \n- Context. Two?\n\n### Tags\n#a"
    assert split_retro_questions(text) == ("### Tags\n#a", ["One?", "Context. Two?"])
    old = "## 7 Self‑Reflection Questions\n1. **One?**\n## Tags"
    assert split_retro_questions(old) == ("## Tags", ["**One?**"])


def test_split_retro_questions_keeps_reflection_without_questions():
    text = "### Reflection\nA calm day.\n### Tags"
    assert split_retro_questions(text) == (text, [])


@pytest.mark.parametrize(
    "daily, expected",
    [
        ("No questions here.", "=== OPEN QUESTIONS ===\n- From the retro?"),
        ("- *Reworded?* Answer.", None),
        ("- *Reworded?*", "=== OPEN QUESTIONS ===\n- Reworded?"),
    ],
)
def test_motd_context_open_questions(tmp_path, daily, expected):
    (tmp_path / "daily.md").write_text(daily)
    (tmp_path / "retro.md").write_text("Facts.\n### Reflection\n- From the retro?\n")
    vault = MagicMock(spec=Vault)
    vault.page.return_value = Page(tmp_path / "daily.md", Level.daily)
    vault.retrospective_page.return_value = Page(tmp_path / "retro.md", Level.daily)

    context = get_motd_context(
        vault, weekly=False, memory=False, target_date=TODAY
    )

    assert "=== YESTERDAY RETROSPECTIVE ===\nFacts." in context
    found = [part for part in context if part.startswith("=== OPEN QUESTIONS")]
    assert found == ([expected] if expected else [])
