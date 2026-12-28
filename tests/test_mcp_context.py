"""No EventKit calls or personal notes: exercise the MCP SDK with injected providers."""

import asyncio
import sys
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import Mock
from zoneinfo import ZoneInfo

import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from aww.integrations.base import AccessDenied, CalendarEvent, IntegrationError, ReminderItem
from aww.mcp_server import create_server, load_profile
from aww.mcp_server.apple import AppleReaders

DAY = date(2026, 3, 29)
ZONE = ZoneInfo("Europe/Rome")
DATES = {"start": "2026-03-29", "end": "2026-03-29"}


@pytest.fixture
def config(tmp_path):
    journal = tmp_path / "vault/journal/2026/03"
    journal.mkdir(parents=True)
    (journal / "2026-03-29.md").write_text(
        "# Music\n- [ ] Practice #piano 📅 2026-04-04\n"
        "  - [ ] Practice #piano 📅 2026-04-04\n"
        "## Evening\n- [X] Record #piano ✅ 2026-03-30\n"
        "- [ ] Other #pianola\n~~~md\n- [ ] Example #piano\n~~~\n"
        "1. [ ] Review #music/synth ➕ 2026-03-28 🛫 2026-03-29 ⏳ 2026-03-30\n"
    )
    (journal / "2026-03-30.md").write_text("- [ ] Private #piano")
    config = tmp_path / "profile.toml"
    config.write_text("""
vault_path = "vault"
[mcp.profiles.test]
allowed_folders = ["journal"]
excluded_folders = ["journal/2026/03/2026-03-30.md"]
max_days = 3

[mcp.profiles.test.calendar]
enabled = true
calendars = ["Studio", "Home"]

[mcp.profiles.test.reminders]
enabled = true
lists = ["Errands"]
include_titles = true

[mcp.profiles.calendar_only]
allowed_folders = []
[mcp.profiles.calendar_only.calendar]
enabled = true
calendars = ["Studio"]
[mcp.profiles.calendar_only.reminders]
enabled = true
lists = []

[mcp.profiles.empty]
allowed_folders = []
[mcp.profiles.empty.calendar]
enabled = true
calendars = ["  "]
[mcp.profiles.empty.reminders]
enabled = false
lists = ["Errands"]
""")
    return config


def test_note_tasks_stdio(config):
    async def run():
        params = StdioServerParameters(
            command=str(Path(sys.executable).parent / "aww-mcp"),
            args=["--config", str(config), "--profile", "test"], cwd=config.parent,
        )
        async with stdio_client(params) as streams:
            async with ClientSession(*streams) as client:
                await client.initialize()
                tools = (await client.list_tools()).tools
                assert all(t.annotations.read_only_hint for t in tools)
                assert {"read-calendar", "read-reminders"} <= {t.name for t in tools}

                async def tasks(**args):
                    result = await client.call_tool("read-note-tasks", {**DATES, **args})
                    assert not result.is_error, result.content
                    return result.structured_content

                page = await tasks(tag="#Piano")
                first, second = page["tasks"]
                assert [first["line"], second["line"]] == [2, 3]
                assert first["markdown"].strip() == second["markdown"].strip()
                assert first["heading"] == "Music"
                assert first["date"] == DATES["start"]
                assert first["dates"] == {"due": "2026-04-04"}
                assert first["ref"] == "journal/2026/03/2026-03-29.md"
                done, = (await tasks(status="done"))["tasks"]
                assert done["heading"] == "Evening"
                assert done["dates"]["done"] == "2026-03-30"
                assert len((await tasks(status="all"))["tasks"]) == 5
                review, = (await tasks(tag="music/synth"))["tasks"]
                assert review["dates"] == {
                    "created": "2026-03-28", "start": "2026-03-29", "scheduled": "2026-03-30",
                }
                assert (await tasks(start="2026-03-30", end="2026-03-30"))["status"] == "denied"
                assert (await tasks(end="2026-04-04"))["status"] == "invalid_range"

    asyncio.run(run())


@pytest.fixture
def providers(monkeypatch):
    monkeypatch.setenv("TZ", "Europe/Rome")
    return Mock(), Mock()


def server_for(config, providers, profile="test"):
    retrieval, policy = load_profile(config, profile)
    readers = AppleReaders(
        policy.calendar, policy.reminders, max_days=policy.max_days, max_hits=policy.max_hits,
        max_chars=policy.max_chars, calendar_factory=providers[0], reminders_factory=providers[1],
    )
    return create_server(retrieval, readers)


def call(server, name, **args):
    response = asyncio.run(server.call_tool(name, args))
    assert not response.is_error, response.content
    return response.structured_content


def test_discovery_is_independent_and_lazy(config, providers):
    for profile, expected in [("calendar_only", ["read-calendar"]), ("empty", [])]:
        server = server_for(config, providers, profile)
        tools = asyncio.run(server.list_tools())
        assert {t.name for t in tools} == {"get-context", *expected}
        assert call(server, "get-context")["capabilities"] == expected
    for factory in providers:
        factory.assert_not_called()


def test_calendar_dst_and_recurrence(config, providers):
    calendar, reminders = providers
    server = server_for(config, providers)
    begin = datetime(2026, 3, 28, 23, 30, tzinfo=ZONE)
    finish = datetime(2026, 3, 29, 3, 30, tzinfo=ZONE)
    overnight = CalendarEvent("secret", begin, finish, calendar_name="Studio",
                              occurrence_id="series", location="address", notes="private")
    repeat = CalendarEvent("secret", begin + timedelta(days=1), finish + timedelta(days=1),
                           calendar_name="Studio", occurrence_id="series")
    holiday = CalendarEvent("holiday", datetime(2026, 3, 29, tzinfo=ZONE),
                            datetime(2026, 3, 30, tzinfo=ZONE), all_day=True, calendar_name="Studio",
                            occurrence_id="day")
    outside = CalendarEvent("outside", begin, finish, calendar_name="Other")
    calendar.return_value.get_events.side_effect = [[overnight], [overnight, repeat, holiday, outside]]
    result = call(server, "read-calendar", start="2026-03-28", end="2026-03-29",
                  calendars=["Studio", "Other"])
    assert result["status"] == "ok", result
    assert calendar.call_args.args[0].calendars == ["Studio"]
    assert not calendar.call_args.args[0].include_location
    assert not calendar.call_args.args[0].include_notes
    assert len(result["events"]) == 3
    first, all_day, last = result["events"]
    assert first["start"].endswith("+01:00") and first["end"].endswith("+02:00")
    assert all_day["start"] == "2026-03-29" and all_day["end"] == "2026-03-30"
    assert last["start"].startswith("2026-03-29T23:30")
    assert all(set(event) == {"calendar", "all_day", "start", "end"} for event in result["events"])
    assert result["evidence"] == "scheduled"
    reminders.assert_not_called()


def test_reminders_selection(config, providers):
    calendar, reminders = providers
    server = server_for(config, providers)
    reminders.return_value.get_reminders.return_value = [
        ReminderItem("Now", DAY, "Errands", notes="secret"),
        ReminderItem("Earlier", DAY - timedelta(days=1), "Errands"),
        ReminderItem("Later", DAY + timedelta(days=1), "Errands"),
        ReminderItem("Undated", None, "Errands"),
        ReminderItem("Blocked", DAY, "Other"),
        ReminderItem("Local", datetime(2026, 3, 28, 23, 30, tzinfo=timezone.utc), "Errands"),
    ]
    due = call(server, "read-reminders", day=DAY.isoformat())
    assert due["status"] == "ok", due
    assert [row["title"] for row in due["reminders"]] == ["Now", "Local"]
    assert due["selection"]["current_incomplete_only"]
    assert not reminders.call_args.args[0].include_notes
    assert reminders.call_args.args[0].lists == ["Errands"]
    expanded = call(server, "read-reminders", day=DAY.isoformat(),
                    include_overdue=True, include_undated=True)
    assert [row["selection"] for row in expanded["reminders"]] == ["due", "overdue", "undated", "due"]
    assert "secret" not in str(expanded)
    calendar.assert_not_called()


def test_deny_before_dispatch_and_recheck_permissions(config, providers):
    calendar, reminders = providers
    server = server_for(config, providers)
    assert call(server, "read-calendar", **DATES, calendars=[])["status"] == "denied"
    assert call(server, "read-calendar", **DATES, calendars=["Private"])["status"] == "denied"
    assert call(server, "read-calendar", start="2026-03-01", end="2026-03-29")["status"] == "invalid_range"
    assert call(server, "read-reminders", day=DAY.isoformat(), lists=["Private"])["status"] == "denied"
    calendar.assert_not_called()
    reminders.assert_not_called()
    calendar.return_value.get_events.side_effect = [[], AccessDenied("private"), IntegrationError("private")]
    reminders.return_value.get_reminders.side_effect = [[], PermissionError("private")]
    assert call(server, "read-calendar", **DATES)["events"] == []
    assert call(server, "read-calendar", **DATES)["status"] == "denied"
    assert call(server, "read-reminders", day=DAY.isoformat())["reminders"] == []
    failure = call(server, "read-calendar", **DATES)
    assert failure["status"] == "unavailable"
    assert "private" not in str(failure)
    revoked = call(server, "read-reminders", day=DAY.isoformat())
    assert revoked["status"] == "denied"
    assert revoked["selection"]["due_on"] == DAY.isoformat()
    assert call(server, "read-note-tasks", **DATES)["status"] == "ok"


def test_title_opt_in_limits_and_timeout(config, providers):
    calendar, reminders = providers
    config.write_text(config.read_text().replace('max_days = 3', 'max_days = 3\nmax_hits = 1\nmax_chars = 4')
                      .replace('calendars = ["Studio", "Home"]', 'calendars = ["Studio"]\ninclude_titles = true')
                      .replace('lists = ["Errands"]', 'lists = ["Errands"]\ntimeout_seconds = 0.02'))
    server = server_for(config, providers)
    start = datetime(2026, 3, 29, 9, tzinfo=ZONE)
    calendar.return_value.get_events.return_value = [
        CalendarEvent("Music", start, start + timedelta(hours=1), calendar_name="Studio"),
        CalendarEvent("Coffee", start, start + timedelta(hours=1), calendar_name="Studio"),
    ]
    result = call(server, "read-calendar", **DATES)
    assert result["truncated"] and len(result["events"]) == 1
    assert result["events"][0]["title"] == "Musi"
    reminders.return_value.get_reminders.side_effect = lambda day: time.sleep(0.1)
    timeout = call(server, "read-reminders", day=DAY.isoformat())
    assert timeout["status"] == "unavailable" and timeout["reason"] == "timeout"
    assert timeout["selection"]["current_incomplete_only"]


def test_task_resume_and_exclusions(config):
    config.write_text(config.read_text().replace("max_days = 3", "max_days = 3\nmax_hits = 1"))
    notes, _ = load_profile(config, "test")
    server = create_server(notes)
    first = call(server, "read-note-tasks", **DATES, tag="piano")
    assert first["truncated"]
    assert first["tasks"][0]["line"] == 2
    second = call(server, "read-note-tasks", **DATES, tag="piano", cursor=first["cursor"])
    assert [task["line"] for task in second["tasks"]] == [3]
    assert not second["truncated"]
    assert call(server, "read-note-tasks", **DATES, tag="other", cursor=first["cursor"])["status"] == "stale"
    path = config.parent / "vault/journal/2026/03/2026-03-29.md"
    path.unlink()
    path.symlink_to(path.parent / "2026-03-30.md")
    resumed = call(server, "read-note-tasks", **DATES, tag="piano", cursor=first["cursor"])
    assert resumed["status"] == "stale"
    assert call(server, "read-note-tasks", **DATES)["tasks"] == []


def test_revoke_calendar_partway_drops_prior_evidence(config, providers):
    calendar, reminders = providers
    server = server_for(config, providers)
    start = datetime(2026, 3, 29, 22, tzinfo=ZONE)
    event = CalendarEvent("private", start, start + timedelta(hours=4), calendar_name="Studio")
    calendar.return_value.get_events.side_effect = [[event], AccessDenied("details")]
    result = call(server, "read-calendar", start=DAY.isoformat(), end="2026-03-30")
    assert result["status"] == "denied" and "events" not in result
    reminders.return_value.get_reminders.return_value = []
    assert call(server, "read-reminders", day=DAY.isoformat())["status"] == "ok"
