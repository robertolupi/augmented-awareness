from __future__ import annotations

import asyncio
import datetime
import json
import subprocess
from unittest.mock import MagicMock, patch

import pytest
from click.testing import CliRunner
from pydantic_ai.messages import ModelResponse, TextPart, UserPromptPart
from pydantic_ai.models.function import FunctionModel

from aww import retro
from aww.cli import main
from aww.config import DayflowCLIConfig, NoDayflowConfig, Settings
from aww.integrations import (
    DayflowCard,
    DayflowCategoryTotal,
    DayflowWeeklySummary,
    IntegrationError,
    create_dayflow_provider,
    format_dayflow_timeline,
    format_dayflow_weekly,
)
from aww.integrations.dayflow import DayflowCLIProvider
from aww.obsidian import Level
from aww.retro_gen import RecursiveGenerator
from aww.test_retro import tmp_vault  # noqa: F401


# --- Config & Factory tests ---


def test_default_settings_use_no_dayflow_provider(tmp_path, monkeypatch):
    cfg = tmp_path / "empty.toml"
    cfg.write_text('model = "local"\n')
    monkeypatch.setenv("AWW_CONFIG_FILE", str(cfg))

    settings = Settings()
    assert isinstance(settings.dayflow, NoDayflowConfig)
    assert create_dayflow_provider(settings.dayflow) is None


def test_toml_loads_dayflow_cli_config(tmp_path, monkeypatch):
    cfg = tmp_path / "aww.toml"
    cfg.write_text(
        """
model = "local"

[dayflow]
provider = "cli"
cli_path = "/opt/homebrew/bin/dayflow"
exclude_categories = ["Idle", "Distraction"]
detailed = true
include_apps = true
timeout_seconds = 30.0
"""
    )
    monkeypatch.setenv("AWW_CONFIG_FILE", str(cfg))
    settings = Settings()

    assert isinstance(settings.dayflow, DayflowCLIConfig)
    assert settings.dayflow.cli_path == "/opt/homebrew/bin/dayflow"
    assert settings.dayflow.exclude_categories == ["Idle", "Distraction"]
    assert settings.dayflow.detailed is True
    assert settings.dayflow.include_apps is True
    assert settings.dayflow.timeout_seconds == 30.0
    assert isinstance(create_dayflow_provider(settings.dayflow), DayflowCLIProvider)


# --- Provider tests ---


def _completed(stdout: str, returncode: int = 0, stderr: str = ""):
    return subprocess.CompletedProcess(
        args=["dayflow"], returncode=returncode, stdout=stdout, stderr=stderr
    )


def test_dayflow_cli_provider_get_timeline_parses_and_filters():
    payload = {
        "cards": [
            {
                "record_id": 2,
                "start": "2026-12-24T19:29:00+01:00",
                "end": "2026-12-24T19:40:00+01:00",
                "duration_minutes": 11,
                "category": "Idle",
                "title": "Idle desktop",
                "summary": "Walked away.",
                "apps": ["finder"],
            },
            {
                "record_id": 1,
                "start": "2026-12-24T18:59:00+01:00",
                "end": "2026-12-24T19:29:00+01:00",
                "duration_minutes": 30,
                "category": "Coding / Debugging",
                "title": "Debugged timeline",
                "summary": "Tuned local   model\nsettings.",
                "apps": ["lmstudio.ai", "iterm2"],
            },
        ],
        "date": "2026-12-24",
        "schema_version": 1,
    }

    provider = DayflowCLIProvider(
        DayflowCLIConfig(
            exclude_categories=["idle"],
            detailed=True,
            include_apps=True,
        )
    )
    with patch("subprocess.run", return_value=_completed(json.dumps(payload))) as mock_run:
        cards = provider.get_timeline(datetime.date(2026, 12, 24))

    mock_run.assert_called_once()
    cmd = mock_run.call_args.args[0]
    assert cmd == ["dayflow", "timeline", "2026-12-24", "--detailed", "--json"]

    assert len(cards) == 1
    assert cards[0].title == "Debugged timeline"
    assert cards[0].category == "Coding / Debugging"
    assert cards[0].duration_minutes == 30
    assert cards[0].summary == "Tuned local model settings."
    assert cards[0].apps == ("lmstudio.ai", "iterm2")


def test_dayflow_cli_provider_omits_apps_by_default():
    payload = {
        "cards": [
            {
                "start": "2026-12-24T18:59:00+01:00",
                "end": "2026-12-24T19:29:00+01:00",
                "duration_minutes": 30,
                "category": "Research",
                "title": "Reading",
                "summary": "Read papers.",
                "apps": ["arxiv.org"],
            }
        ]
    }
    provider = DayflowCLIProvider(DayflowCLIConfig())
    with patch("subprocess.run", return_value=_completed(json.dumps(payload))) as mock_run:
        cards = provider.get_timeline(datetime.date(2026, 12, 24))

    assert mock_run.call_args.args[0] == [
        "dayflow",
        "timeline",
        "2026-12-24",
        "--summary",
        "--json",
    ]
    assert cards[0].apps == ()


def test_dayflow_cli_provider_not_found_returns_empty():
    err = {"error": {"code": "not_found", "message": "No data"}, "schema_version": 1}
    provider = DayflowCLIProvider(DayflowCLIConfig())
    with patch("subprocess.run", return_value=_completed(json.dumps(err), returncode=3)):
        assert provider.get_timeline(datetime.date(2026, 12, 24)) == []
        assert provider.get_weekly(datetime.date(2026, 12, 24)) is None


def test_dayflow_cli_provider_errors_raise_integration_error():
    provider = DayflowCLIProvider(DayflowCLIConfig())

    with patch("subprocess.run", side_effect=FileNotFoundError):
        with pytest.raises(IntegrationError, match="not found"):
            provider.get_timeline(datetime.date(2026, 12, 24))

    with patch(
        "subprocess.run",
        side_effect=subprocess.TimeoutExpired(cmd=["dayflow"], timeout=15.0),
    ):
        with pytest.raises(IntegrationError, match="Timed out"):
            provider.get_timeline(datetime.date(2026, 12, 24))

    no_data = {"error": {"code": "no_data", "message": "No Dayflow data found."}}
    with patch(
        "subprocess.run", return_value=_completed(json.dumps(no_data), returncode=2)
    ):
        with pytest.raises(IntegrationError, match="No Dayflow data found"):
            provider.get_timeline(datetime.date(2026, 12, 24))


def test_dayflow_cli_provider_get_weekly():
    payload = {
        "categories": [
            {"minutes": 90, "name": "Coding / Debugging", "share": 0.6},
            {"minutes": 45, "name": "Research", "share": 0.3},
            {"minutes": 15, "name": "Idle", "share": 0.1},
        ],
        "focus_minutes": 135,
        "tracked_minutes": 150,
        "week_start": "2026-12-21T04:00:00+01:00",
        "week_end": "2026-12-28T04:00:00+01:00",
        "schema_version": 1,
    }
    provider = DayflowCLIProvider(DayflowCLIConfig(exclude_categories=["Idle"]))
    with patch("subprocess.run", return_value=_completed(json.dumps(payload))) as mock_run:
        weekly = provider.get_weekly(datetime.date(2026, 12, 24))

    assert mock_run.call_args.args[0] == ["dayflow", "weekly", "2026-12-24", "--json"]
    assert weekly is not None
    assert weekly.tracked_minutes == 150
    assert weekly.focus_minutes == 135
    assert [c.name for c in weekly.categories] == ["Coding / Debugging", "Research"]


# --- Formatter tests ---


def test_format_dayflow_timeline():
    assert format_dayflow_timeline([]) == ""
    tz = datetime.timezone.utc
    cards = [
        DayflowCard(
            title="Deep coding",
            start=datetime.datetime(2026, 12, 24, 9, 0, tzinfo=tz),
            end=datetime.datetime(2026, 12, 24, 10, 30, tzinfo=tz),
            duration_minutes=90,
            category="Coding",
            summary="Implemented Dayflow integration.",
            apps=("cursor", "iterm2"),
        )
    ]
    out = format_dayflow_timeline(cards)
    assert "- 09:00–10:30 (1h 30m) [Coding]: Deep coding" in out
    assert "  - Apps: cursor, iterm2" in out
    assert "  - Summary: Implemented Dayflow integration." in out


def test_format_dayflow_weekly():
    assert format_dayflow_weekly(None) == ""
    tz = datetime.timezone.utc
    weekly = DayflowWeeklySummary(
        week_start=datetime.datetime(2026, 12, 21, 4, 0, tzinfo=tz),
        week_end=datetime.datetime(2026, 12, 28, 4, 0, tzinfo=tz),
        tracked_minutes=99,
        focus_minutes=88,
        categories=(
            DayflowCategoryTotal(name="Coding", minutes=60, share=0.606),
            DayflowCategoryTotal(name="Research", minutes=39, share=0.394),
        ),
    )
    out = format_dayflow_weekly(weekly)
    assert "- Tracked: 1h 39m (Focus: 1h 28m)" in out
    assert "- Coding: 1h (61%)" in out
    assert "- Research: 39m (39%)" in out


# --- Retro integration tests ---


def test_recursive_generator_includes_dayflow_daily_and_weekly(tmp_vault):
    day = datetime.date(2025, 1, 1)
    journal_page = tmp_vault.page(day, Level.daily)
    journal_page.path.parent.mkdir(parents=True, exist_ok=True)
    # Only template headers (normally sparse) — Dayflow should clear sparse!
    journal_page.path.write_text("# 2025-01-01\n## Journal and events\n")

    tz = datetime.timezone.utc
    dayflow_provider = MagicMock()
    dayflow_provider.get_timeline.return_value = [
        DayflowCard(
            title="Built Dayflow integration",
            start=datetime.datetime(2025, 1, 1, 10, 0, tzinfo=tz),
            end=datetime.datetime(2025, 1, 1, 11, 0, tzinfo=tz),
            duration_minutes=60,
            category="Coding",
            summary="Wired up CLI and tests.",
        )
    ]
    dayflow_provider.get_weekly.return_value = DayflowWeeklySummary(
        week_start=datetime.datetime(2024, 12, 30, 4, 0, tzinfo=tz),
        week_end=datetime.datetime(2025, 1, 6, 4, 0, tzinfo=tz),
        tracked_minutes=120,
        focus_minutes=100,
        categories=(DayflowCategoryTotal(name="Coding", minutes=120, share=1.0),),
    )

    seen_prompts: list[str] = []

    def fake_model(messages, info):
        for m in messages:
            for p in getattr(m, "parts", []):
                if isinstance(p, UserPromptPart):
                    seen_prompts.append(str(p.content))
        return ModelResponse(parts=[TextPart("### What happened\nSummary.")])

    sel = retro.Selection(tmp_vault, day, Level.weekly)
    gen = RecursiveGenerator(
        FunctionModel(fake_model), sel, dayflow_provider=dayflow_provider
    )
    asyncio.run(
        gen.run(
            context_levels=[Level.daily],
            cache_policies=[
                retro.NoRootCachePolicy(),
                retro.NoLevelsCachePolicy([Level.daily, Level.weekly]),
            ],
        )
    )

    daily_prompts = [p for p in seen_prompts if "=== DAYFLOW ACTIVITY ===" in p]
    weekly_prompts = [p for p in seen_prompts if "=== DAYFLOW WEEKLY SUMMARY ===" in p]
    assert len(daily_prompts) == 1
    assert "Built Dayflow integration" in daily_prompts[0]
    assert "no journal prose" not in daily_prompts[0]
    assert len(weekly_prompts) == 1
    assert "Tracked: 2h (Focus: 1h 40m)" in weekly_prompts[0]


def test_retro_cli_dayflow_flag_passes_provider(tmp_vault, tmp_path, monkeypatch):
    cfg = tmp_path / "aww.toml"
    cfg.write_text(
        f"""
model = "local"
vault_path = "{tmp_vault.path}"

[dayflow]
provider = "cli"
"""
    )
    monkeypatch.setenv("AWW_CONFIG_FILE", str(cfg))
    monkeypatch.setenv("AWW_VAULT_PATH", str(tmp_vault.path))

    day = datetime.date(2025, 1, 1)
    journal_page = tmp_vault.page(day, Level.daily)
    journal_page.path.parent.mkdir(parents=True, exist_ok=True)
    journal_page.path.write_text("# 2025-01-01\nDid work.\n")

    runner = CliRunner()
    mock_model = MagicMock()

    with patch("aww.cli.retro.retro_gen.RecursiveGenerator") as mock_gen_cls:
        mock_gen_cls.return_value.run.return_value = None
        async def _fake_run(**kwargs):
            return None
        mock_gen_cls.return_value.run.side_effect = _fake_run

        result = runner.invoke(
            main,
            ["retro", "daily", "-d", "2025-01-01", "--dayflow"],
            obj={"vault": tmp_vault, "llm_model": mock_model},
        )

    assert result.exit_code == 0
    assert mock_gen_cls.call_args.kwargs["dayflow_provider"] is not None


def test_retro_cli_warns_when_dayflow_flag_passed_without_provider(
    tmp_vault, tmp_path, monkeypatch
):
    cfg = tmp_path / "aww.toml"
    cfg.write_text(f'model = "local"\nvault_path = "{tmp_vault.path}"\n')
    monkeypatch.setenv("AWW_CONFIG_FILE", str(cfg))
    monkeypatch.setenv("AWW_VAULT_PATH", str(tmp_vault.path))

    day = datetime.date(2025, 1, 1)
    journal_page = tmp_vault.page(day, Level.daily)
    journal_page.path.parent.mkdir(parents=True, exist_ok=True)
    journal_page.path.write_text("# 2025-01-01\nDid work.\n")

    runner = CliRunner()
    mock_model = MagicMock()

    with patch("aww.cli.retro.retro_gen.RecursiveGenerator") as mock_gen_cls:
        async def _fake_run(**kwargs):
            return None
        mock_gen_cls.return_value.run.side_effect = _fake_run

        result = runner.invoke(
            main,
            ["retro", "daily", "-d", "2025-01-01", "--dayflow"],
            obj={"vault": tmp_vault, "llm_model": mock_model},
        )

    assert result.exit_code == 0
    assert "no dayflow provider is configured" in result.output
    assert mock_gen_cls.call_args.kwargs["dayflow_provider"] is None
