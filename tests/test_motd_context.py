import datetime
from unittest.mock import MagicMock, patch

import pytest
from click.testing import CliRunner
from pydantic_ai.messages import ModelRequest, UserPromptPart

from aww.cli import main
from aww.cli.motd import get_motd_agent, get_motd_context, rewrite_yesterday_retrospective
from aww.integrations import (
    CalendarEvent,
    DayflowCard,
    DayflowCategoryTotal,
    DayflowWeeklySummary,
    IntegrationError,
    ReminderItem,
)
from aww.obsidian import Level, Page, Vault
from pydantic_ai.models.test import TestModel

@pytest.fixture
def mock_vault():
    vault = MagicMock(spec=Vault)
    return vault

def test_get_motd_context_with_metrics(mock_vault):
    # Mock daily note with frontmatter
    daily_note = MagicMock(spec=Page)
    daily_note.content.return_value = "Daily note content"
    daily_note.frontmatter.return_value = {
        "stress": 5,
        "mood": "Happy",
        "sleep_score": 85
    }
    
    # Configure vault to return this note
    mock_vault.page.return_value = daily_note
    
    # Mock other pages to return None or empty to simplify
    mock_vault.retrospective_page.return_value = None
    mock_vault.page_by_name.return_value = None

    context = get_motd_context(
        mock_vault, daily=True, yesterday=False, weekly=False, memory=False
    )
    
    # Join context to search for strings
    full_context = "\n".join(context)
    
    assert "=== DAILY NOTES ===" in full_context
    assert "Daily note content" in full_context
    assert "=== TODAY'S METRICS ===" in full_context
    assert "Stress level 5 of 10." in full_context
    assert "Mood: Happy" in full_context
    assert "Sleep Score: 85 of 100." in full_context

def test_get_motd_context_no_metrics(mock_vault):
    # Mock daily note without frontmatter
    daily_note = MagicMock(spec=Page)
    daily_note.content.return_value = "Daily note content"
    daily_note.frontmatter.return_value = {}
    
    mock_vault.page.return_value = daily_note
    mock_vault.retrospective_page.return_value = None
    mock_vault.page_by_name.return_value = None

    context = get_motd_context(
        mock_vault, daily=True, yesterday=False, weekly=False, memory=False
    )
    
    full_context = "\n".join(context)
    
    assert "=== DAILY NOTES ===" in full_context
    assert "=== TODAY'S METRICS ===" not in full_context

def test_get_motd_context_with_weekly_goals(mock_vault):
    # Mock weekly retrospective
    weekly_retro = MagicMock(spec=Page)
    weekly_retro.content.return_value = "Weekly retro content"
    
    # Mock weekly journal note with Weekly Goals section
    weekly_note = MagicMock(spec=Page)
    weekly_note.section.side_effect = lambda title: "Goal 1\nGoal 2" if title == "Weekly Goals" else None
    
    # Configure vault to return these pages
    # mock_vault.page(d, Level.weekly) -> weekly_note
    # mock_vault.retrospective_page(d, Level.weekly) -> weekly_retro
    def side_effect(d, level):
        if level == Level.weekly:
            if mock_vault.retrospective_page.called_with(d, level):
                return weekly_retro
            return weekly_note
        return None

    mock_vault.retrospective_page.side_effect = lambda d, l: weekly_retro if l == Level.weekly else None
    mock_vault.page.side_effect = lambda d, l: weekly_note if l == Level.weekly else None
    mock_vault.page_by_name.return_value = None

    context = get_motd_context(
        mock_vault, daily=False, yesterday=False, weekly=True, memory=False
    )
    
    full_context = "\n".join(context)
    
    assert "=== WEEKLY RETROSPECTIVE ===" in full_context
    assert "Weekly retro content" in full_context
    assert "=== WEEKLY GOALS ===" in full_context
    assert "Goal 1\nGoal 2" in full_context


def test_get_motd_context_ignores_configured_headers(mock_vault, tmp_path):
    daily_file = tmp_path / "daily.md"
    daily_file.write_text("""# Daily

## Gratitude
- Coffee

## Log
Did things.
""")
    daily_note = Page(daily_file)

    mock_vault.page.return_value = daily_note
    mock_vault.retrospective_page.return_value = None
    mock_vault.page_by_name.return_value = None

    context = get_motd_context(
        mock_vault,
        daily=True,
        yesterday=False,
        weekly=False,
        memory=False,
        ignored_headers=["Gratitude"],
    )

    full_context = "\n".join(context)

    assert "=== DAILY NOTES ===" in full_context
    assert "Did things." in full_context
    assert "Gratitude" not in full_context
    assert "Coffee" not in full_context


def test_rewrite_yesterday_retrospective_uses_llm_prompt():
    with pytest.MonkeyPatch.context() as mp:
        mock_agent = MagicMock()
        mock_response = MagicMock()
        mock_response.output = "Yesterday I had a hospital appointment."
        mock_agent.return_value.run_sync.return_value = mock_response
        mp.setattr("aww.cli.motd.Agent", mock_agent)

        rewritten = rewrite_yesterday_retrospective(
            "Today I have a hospital appointment.", MagicMock()
        )

    assert rewritten == "Yesterday I had a hospital appointment."
    mock_agent.return_value.run_sync.assert_called_once_with(
        ["Today I have a hospital appointment."]
    )


def test_get_motd_context_rewrites_yesterday_retrospective(mock_vault):
    yesterday_retro = MagicMock(spec=Page)
    yesterday_retro.content.return_value = "Today I have a hospital appointment."

    mock_vault.retrospective_page.side_effect = (
        lambda d, level: yesterday_retro if level == Level.daily else None
    )
    mock_vault.page.return_value = None
    mock_vault.page_by_name.return_value = None

    llm_model = MagicMock()
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(
            "aww.cli.motd.rewrite_yesterday_retrospective",
            lambda content, model: "Yesterday I had a hospital appointment.",
        )
        context = get_motd_context(
            mock_vault,
            llm_model=llm_model,
            daily=False,
            yesterday=True,
            weekly=False,
            memory=False,
        )

    full_context = "\n".join(context)

    assert "=== YESTERDAY RETROSPECTIVE ===" in full_context
    assert "Yesterday I had a hospital appointment." in full_context
    assert "Today I have a hospital appointment." not in full_context


def test_motd_debug_prints_message_history(mock_vault):
    runner = CliRunner()
    mock_model = MagicMock()

    with patch("aww.cli.motd.get_motd_context", return_value=["Context 1"]):
        with patch("aww.cli.motd.Agent") as mock_agent_cls:
            mock_response = MagicMock()
            mock_response.output = "MOTD output"
            mock_response.all_messages.return_value = [
                ModelRequest(parts=[UserPromptPart(content="Context 1")])
            ]
            mock_agent_cls.return_value.run_sync.return_value = mock_response

            result = runner.invoke(
                main,
                ["motd", "--debug", "--plain-text"],
                obj={"vault": mock_vault, "llm_model": mock_model},
            )

    assert result.exit_code == 0
    assert '"content": "Context 1"' in result.output
    assert "MOTD output" in result.output


def test_get_motd_agent_without_follow_links():
    agent = get_motd_agent(TestModel(), "prompt", follow_links=False)
    assert "read_pages_tool" not in agent._function_toolset.tools


def test_get_motd_agent_with_follow_links():
    agent = get_motd_agent(TestModel(), "prompt", follow_links=True)
    assert "read_pages_tool" in agent._function_toolset.tools
    system_prompts = agent._system_prompts
    assert any("wiki links" in p for p in system_prompts)


def test_get_motd_context_with_calendar_and_reminders(mock_vault):
    tz = datetime.timezone.utc
    cal_provider = MagicMock()
    cal_provider.get_events.return_value = [
        CalendarEvent(
            title="Dentist",
            start=datetime.datetime(2026, 12, 6, 10, 0, tzinfo=tz),
            end=datetime.datetime(2026, 12, 6, 11, 0, tzinfo=tz),
            calendar_name="Personal",
            notes="Bring insurance card",
        )
    ]
    rem_provider = MagicMock()
    rem_provider.get_reminders.return_value = [
        ReminderItem(
            title="Buy milk",
            due_date=None,
            list_name="Shopping",
        )
    ]

    context = get_motd_context(
        mock_vault,
        daily=False,
        yesterday=False,
        weekly=False,
        memory=False,
        calendar_provider=cal_provider,
        reminders_provider=rem_provider,
        target_date=datetime.date(2026, 12, 6),
    )

    full_context = "\n".join(context)
    assert "=== TODAY'S CALENDAR ===" in full_context
    assert "10:00–11:00: Dentist [Personal]" in full_context
    assert "Bring insurance card" in full_context
    assert "=== TODAY'S REMINDERS ===" in full_context
    assert "- Buy milk [Shopping]" in full_context


def test_get_motd_context_degrades_gracefully_on_integration_error(mock_vault, capsys):
    cal_provider = MagicMock()
    cal_provider.get_events.side_effect = IntegrationError("Calendar denied")
    rem_provider = MagicMock()
    rem_provider.get_reminders.side_effect = IntegrationError("Reminders denied")

    context = get_motd_context(
        mock_vault,
        daily=False,
        yesterday=False,
        weekly=False,
        memory=False,
        calendar_provider=cal_provider,
        reminders_provider=rem_provider,
    )

    assert context == []
    captured = capsys.readouterr()
    assert "Calendar denied" in captured.err
    assert "Reminders denied" in captured.err


def test_motd_cli_calendar_and_reminders_flags_pass_providers(
    mock_vault, tmp_path, monkeypatch
):
    cfg = tmp_path / "aww.toml"
    cfg.write_text(
        """
model = "local"

[calendar]
provider = "macos"

[reminders]
provider = "macos"
"""
    )
    monkeypatch.setenv("AWW_CONFIG_FILE", str(cfg))

    runner = CliRunner()
    mock_model = MagicMock()

    with patch("aww.cli.motd.get_motd_context", return_value=["Context"]) as mock_ctx:
        with patch("aww.cli.motd.Agent") as mock_agent_cls:
            mock_response = MagicMock()
            mock_response.output = "MOTD output"
            mock_agent_cls.return_value.run_sync.return_value = mock_response

            result = runner.invoke(
                main,
                ["motd", "-c", "-r", "--plain-text"],
                obj={"vault": mock_vault, "llm_model": mock_model},
            )

    assert result.exit_code == 0
    kwargs = mock_ctx.call_args.kwargs
    assert kwargs["calendar_provider"] is not None
    assert kwargs["reminders_provider"] is not None


def test_motd_cli_warns_when_calendar_flag_passed_without_provider(mock_vault):
    runner = CliRunner()
    mock_model = MagicMock()

    with patch("aww.cli.motd.get_motd_context", return_value=["Context"]) as mock_ctx:
        with patch("aww.cli.motd.Agent") as mock_agent_cls:
            mock_response = MagicMock()
            mock_response.output = "MOTD output"
            mock_agent_cls.return_value.run_sync.return_value = mock_response

            result = runner.invoke(
                main,
                ["motd", "-c", "-r", "--plain-text"],
                obj={"vault": mock_vault, "llm_model": mock_model},
            )

    assert result.exit_code == 0
    assert "no calendar provider is configured" in result.output
    assert "no reminders provider is configured" in result.output
    kwargs = mock_ctx.call_args.kwargs
    assert kwargs["calendar_provider"] is None
    assert kwargs["reminders_provider"] is None


def test_get_motd_context_with_dayflow(mock_vault):
    tz = datetime.timezone.utc
    mock_vault.page.return_value = None
    mock_vault.retrospective_page.return_value = None
    mock_vault.page_by_name.return_value = None

    dayflow_provider = MagicMock()
    dayflow_provider.get_timeline.side_effect = lambda d: [
        DayflowCard(
            title=f"Work on {d.isoformat()}",
            start=datetime.datetime(d.year, d.month, d.day, 10, 0, tzinfo=tz),
            end=datetime.datetime(d.year, d.month, d.day, 10, 30, tzinfo=tz),
            duration_minutes=30,
            category="Coding",
            summary="Made progress.",
        )
    ]
    dayflow_provider.get_weekly.return_value = DayflowWeeklySummary(
        week_start=datetime.datetime(2026, 12, 21, 4, 0, tzinfo=tz),
        week_end=datetime.datetime(2026, 12, 28, 4, 0, tzinfo=tz),
        tracked_minutes=90,
        focus_minutes=75,
        categories=(DayflowCategoryTotal(name="Coding", minutes=90, share=1.0),),
    )

    context = get_motd_context(
        mock_vault,
        daily=False,
        yesterday=True,
        weekly=True,
        memory=False,
        dayflow_provider=dayflow_provider,
        target_date=datetime.date(2026, 12, 25),
    )

    full_context = "\n".join(context)
    assert "=== TODAY'S DAYFLOW ===" in full_context
    assert "Work on 2026-12-25" in full_context
    assert "=== YESTERDAY'S DAYFLOW ===" in full_context
    assert "Work on 2026-12-24" in full_context
    assert "=== WEEKLY DAYFLOW ===" in full_context
    assert "Tracked: 1h 30m (Focus: 1h 15m)" in full_context


def test_motd_cli_dayflow_flag_passes_provider(mock_vault, tmp_path, monkeypatch):
    cfg = tmp_path / "aww.toml"
    cfg.write_text(
        f"""
model = "local"
vault_path = "{tmp_path}"

[dayflow]
provider = "cli"
"""
    )
    monkeypatch.setenv("AWW_CONFIG_FILE", str(cfg))

    runner = CliRunner()
    mock_model = MagicMock()

    with patch("aww.cli.motd.get_motd_context", return_value=["Context"]) as mock_ctx:
        with patch("aww.cli.motd.Agent") as mock_agent_cls:
            mock_response = MagicMock()
            mock_response.output = "MOTD output"
            mock_agent_cls.return_value.run_sync.return_value = mock_response

            result = runner.invoke(
                main,
                ["motd", "--dayflow", "--plain-text"],
                obj={"vault": mock_vault, "llm_model": mock_model},
            )

    assert result.exit_code == 0
    assert mock_ctx.call_args.kwargs["dayflow_provider"] is not None


def test_motd_cli_warns_when_dayflow_flag_passed_without_provider(
    mock_vault, tmp_path, monkeypatch
):
    cfg = tmp_path / "aww.toml"
    cfg.write_text(f'model = "local"\nvault_path = "{tmp_path}"\n')
    monkeypatch.setenv("AWW_CONFIG_FILE", str(cfg))

    runner = CliRunner()
    mock_model = MagicMock()

    with patch("aww.cli.motd.get_motd_context", return_value=["Context"]) as mock_ctx:
        with patch("aww.cli.motd.Agent") as mock_agent_cls:
            mock_response = MagicMock()
            mock_response.output = "MOTD output"
            mock_agent_cls.return_value.run_sync.return_value = mock_response

            result = runner.invoke(
                main,
                ["motd", "--dayflow", "--plain-text"],
                obj={"vault": mock_vault, "llm_model": mock_model},
            )

    assert result.exit_code == 0
    assert "no dayflow provider is configured" in result.output
    assert mock_ctx.call_args.kwargs["dayflow_provider"] is None
