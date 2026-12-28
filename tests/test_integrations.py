from __future__ import annotations

import datetime
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from aww.config import (
    MacOSCalendarConfig,
    MacOSRemindersConfig,
    NoCalendarConfig,
    NoRemindersConfig,
    Settings,
)
from aww.integrations import (
    CalendarEvent,
    IntegrationError,
    ReminderItem,
    create_calendar_provider,
    create_reminders_provider,
    format_calendar_events,
    format_reminders,
)
from aww.integrations.macos import MacOSCalendarProvider, MacOSRemindersProvider


# --- Config & Factory tests ---


def test_default_settings_use_no_providers():
    settings = Settings()
    assert isinstance(settings.calendar, NoCalendarConfig)
    assert isinstance(settings.reminders, NoRemindersConfig)
    assert create_calendar_provider(settings.calendar) is None
    assert create_reminders_provider(settings.reminders) is None


def test_toml_loads_macos_calendar_and_reminders_config(tmp_path, monkeypatch):
    cfg = tmp_path / "aww.toml"
    cfg.write_text(
        """
model = "local"

[calendar]
provider = "macos"
exclude_calendars = ["Holidays"]

[reminders]
provider = "macos"
lists = ["Work", "Personal"]
"""
    )
    monkeypatch.setenv("AWW_CONFIG_FILE", str(cfg))
    settings = Settings()

    assert isinstance(settings.calendar, MacOSCalendarConfig)
    assert settings.calendar.exclude_calendars == ["Holidays"]
    assert settings.calendar.exclude_declined is True
    assert settings.calendar.include_location is True
    assert settings.calendar.include_notes is True

    assert isinstance(settings.reminders, MacOSRemindersConfig)
    assert settings.reminders.lists == ["Work", "Personal"]
    assert settings.reminders.include_overdue is True
    assert settings.reminders.include_undated is True
    assert settings.reminders.include_notes is True

    assert isinstance(create_calendar_provider(settings.calendar), MacOSCalendarProvider)
    assert isinstance(create_reminders_provider(settings.reminders), MacOSRemindersProvider)


# --- Formatter tests ---


def test_format_calendar_events():
    assert format_calendar_events([]) == ""

    tz = datetime.timezone.utc
    events = [
        CalendarEvent(
            title="Dentist",
            start=datetime.datetime(2026, 12, 6, 0, 0, tzinfo=tz),
            end=datetime.datetime(2026, 12, 7, 0, 0, tzinfo=tz),
            all_day=True,
            calendar_name="Personal",
        ),
        CalendarEvent(
            title="Team Standup",
            start=datetime.datetime(2026, 12, 6, 10, 0, tzinfo=tz),
            end=datetime.datetime(2026, 12, 6, 10, 30, tzinfo=tz),
            calendar_name="Work",
            location="Zoom",
            notes="Discuss Q4   roadmap\nand priorities",
        ),
    ]

    output = format_calendar_events(events)
    assert "- All day: Dentist [Personal]" in output
    assert "- 10:00–10:30: Team Standup [Work] (Zoom)" in output
    assert "  - Notes: Discuss Q4 roadmap and priorities" in output


def test_format_reminders():
    assert format_reminders([]) == ""

    tz = datetime.timezone.utc
    reminders = [
        ReminderItem(
            title="Pay electricity bill",
            due_date=datetime.date(2026, 12, 4),
            list_name="Home",
            is_overdue=True,
            notes="Account #123",
        ),
        ReminderItem(
            title="Submit expense report",
            due_date=datetime.datetime(2026, 12, 6, 14, 0, tzinfo=tz),
            list_name="Work",
        ),
        ReminderItem(
            title="Call mom",
            due_date=datetime.date(2026, 12, 6),
            list_name="Personal",
        ),
        ReminderItem(
            title="Buy coffee beans",
            due_date=None,
            list_name="Shopping",
        ),
    ]

    output = format_reminders(reminders)
    assert "- [OVERDUE 2026-12-04] Pay electricity bill [Home]" in output
    assert "  - Notes: Account #123" in output
    assert "- [Due 14:00] Submit expense report [Work]" in output
    assert "- [Due today] Call mom [Personal]" in output
    assert "- Buy coffee beans [Shopping]" in output


# --- Mocked EventKit helpers ---


def _fake_nsdate(dt: datetime.datetime):
    return SimpleNamespace(timeIntervalSince1970=lambda: dt.timestamp())


def _fake_calendar(title: str):
    return SimpleNamespace(title=lambda: title)


def _fake_event(
    title: str,
    start: datetime.datetime,
    end: datetime.datetime,
    *,
    all_day: bool = False,
    calendar_name: str = "Work",
    location: str | None = None,
    notes: str | None = None,
    status: int = 0,
    attendees: list | None = None,
):
    return SimpleNamespace(
        title=lambda: title,
        startDate=lambda: _fake_nsdate(start),
        endDate=lambda: _fake_nsdate(end),
        isAllDay=lambda: all_day,
        calendar=lambda: _fake_calendar(calendar_name),
        location=lambda: location,
        notes=lambda: notes,
        status=lambda: status,
        attendees=lambda: attendees or [],
    )


def _fake_components(
    year: int | None = None,
    month: int | None = None,
    day: int | None = None,
    hour: int | None = None,
    minute: int | None = None,
):
    undef = 9223372036854775807
    return SimpleNamespace(
        year=lambda: year if year is not None else undef,
        month=lambda: month if month is not None else undef,
        day=lambda: day if day is not None else undef,
        hour=lambda: hour if hour is not None else undef,
        minute=lambda: minute if minute is not None else undef,
    )


def _fake_reminder(
    title: str,
    *,
    due_components=None,
    list_name: str = "Tasks",
    priority: int = 0,
    notes: str | None = None,
):
    return SimpleNamespace(
        title=lambda: title,
        dueDateComponents=lambda: due_components,
        calendar=lambda: _fake_calendar(list_name),
        priority=lambda: priority,
        notes=lambda: notes,
    )


def _make_fake_eventkit(store, auth_status: int = 3):
    store_cls = MagicMock()
    store_cls.authorizationStatusForEntityType_.return_value = auth_status
    store_cls.alloc.return_value.init.return_value = store

    eventkit = SimpleNamespace(
        EKEventStore=store_cls,
        EKEntityTypeEvent=0,
        EKEntityTypeReminder=1,
        EKAuthorizationStatusNotDetermined=0,
        EKAuthorizationStatusRestricted=1,
        EKAuthorizationStatusDenied=2,
        EKAuthorizationStatusAuthorized=3,
        EKAuthorizationStatusFullAccess=3,
        EKEventStatusCanceled=3,
        EKParticipantStatusDeclined=3,
    )
    foundation = SimpleNamespace(
        NSDate=SimpleNamespace(
            dateWithTimeIntervalSince1970_=lambda ts: SimpleNamespace(
                timeIntervalSince1970=lambda: ts
            )
        )
    )
    return eventkit, foundation


# --- MacOSCalendarProvider tests ---


def test_macos_calendar_provider_filters_sorts_and_truncates(monkeypatch):
    tz = datetime.datetime.now().astimezone().tzinfo or datetime.timezone.utc
    target = datetime.date(2026, 12, 6)

    cal_work = _fake_calendar("Work")
    cal_holidays = _fake_calendar("Holidays")

    declined_attendee = SimpleNamespace(
        isCurrentUser=lambda: True, participantStatus=lambda: 3
    )

    ek_events = [
        _fake_event(
            "Afternoon Sync",
            datetime.datetime(2026, 12, 6, 15, 0, tzinfo=tz),
            datetime.datetime(2026, 12, 6, 15, 30, tzinfo=tz),
            calendar_name="Work",
            location="Room A",
            notes="A" * 50,
        ),
        _fake_event(
            "Company Offsite",
            datetime.datetime(2026, 12, 6, 0, 0, tzinfo=tz),
            datetime.datetime(2026, 12, 6, 23, 59, tzinfo=tz),
            all_day=True,
            calendar_name="Work",
        ),
        _fake_event(
            "Declined Meeting",
            datetime.datetime(2026, 12, 6, 11, 0, tzinfo=tz),
            datetime.datetime(2026, 12, 6, 12, 0, tzinfo=tz),
            attendees=[declined_attendee],
        ),
        _fake_event(
            "Canceled Meeting",
            datetime.datetime(2026, 12, 6, 13, 0, tzinfo=tz),
            datetime.datetime(2026, 12, 6, 14, 0, tzinfo=tz),
            status=3,
        ),
        _fake_event(
            "Yesterday Midnight End",
            datetime.datetime(2026, 12, 5, 23, 0, tzinfo=tz),
            datetime.datetime(2026, 12, 6, 0, 0, tzinfo=tz),
        ),
    ]

    store = MagicMock()
    store.calendarsForEntityType_.return_value = [cal_work, cal_holidays]
    store.eventsMatchingPredicate_.return_value = ek_events

    eventkit, foundation = _make_fake_eventkit(store)
    monkeypatch.setattr(
        "aww.integrations.macos._import_eventkit", lambda: (eventkit, foundation)
    )

    provider = MacOSCalendarProvider(
        MacOSCalendarConfig(exclude_calendars=["holidays"], max_notes_length=20)
    )
    events = provider.get_events(target)

    # Holidays calendar excluded in predicate call
    passed_cals = store.predicateForEventsWithStartDate_endDate_calendars_.call_args[0][2]
    assert [c.title() for c in passed_cals] == ["Work"]

    # All-day first, then timed; declined, canceled, and boundary-ended events excluded
    assert [e.title for e in events] == ["Company Offsite", "Afternoon Sync"]
    assert events[0].all_day is True
    assert events[1].location == "Room A"
    assert events[1].notes == "A" * 19 + "…"


def test_macos_calendar_provider_empty_when_all_calendars_filtered(monkeypatch):
    store = MagicMock()
    store.calendarsForEntityType_.return_value = [_fake_calendar("Personal")]
    eventkit, foundation = _make_fake_eventkit(store)
    monkeypatch.setattr(
        "aww.integrations.macos._import_eventkit", lambda: (eventkit, foundation)
    )

    provider = MacOSCalendarProvider(MacOSCalendarConfig(calendars=["Work"]))
    assert provider.get_events(datetime.date(2026, 12, 6)) == []
    store.predicateForEventsWithStartDate_endDate_calendars_.assert_not_called()


def test_macos_calendar_provider_raises_when_denied(monkeypatch):
    store = MagicMock()
    eventkit, foundation = _make_fake_eventkit(store, auth_status=2)
    monkeypatch.setattr(
        "aww.integrations.macos._import_eventkit", lambda: (eventkit, foundation)
    )

    provider = MacOSCalendarProvider(MacOSCalendarConfig())
    with pytest.raises(IntegrationError, match="Access to macOS Calendars is denied"):
        provider.get_events(datetime.date(2026, 12, 6))


# --- MacOSRemindersProvider tests ---


def test_macos_reminders_provider_includes_overdue_today_undated_and_sorts(monkeypatch):
    target = datetime.date(2026, 12, 6)

    ek_reminders = [
        _fake_reminder("Undated low", list_name="Personal", priority=9),
        _fake_reminder("Undated high", list_name="Personal", priority=1, notes="Important note"),
        _fake_reminder(
            "Future task",
            due_components=_fake_components(2026, 12, 10),
            list_name="Work",
        ),
        _fake_reminder(
            "Today date-only",
            due_components=_fake_components(2026, 12, 6),
            list_name="Work",
        ),
        _fake_reminder(
            "Today 09:00",
            due_components=_fake_components(2026, 12, 6, 9, 0),
            list_name="Work",
        ),
        _fake_reminder(
            "Overdue task",
            due_components=_fake_components(2026, 12, 4),
            list_name="Work",
        ),
    ]

    store = MagicMock()
    store.calendarsForEntityType_.return_value = [
        _fake_calendar("Work"),
        _fake_calendar("Personal"),
    ]
    store.fetchRemindersMatchingPredicate_completion_.side_effect = (
        lambda pred, cb: cb(ek_reminders)
    )

    eventkit, foundation = _make_fake_eventkit(store)
    monkeypatch.setattr(
        "aww.integrations.macos._import_eventkit", lambda: (eventkit, foundation)
    )

    provider = MacOSRemindersProvider(MacOSRemindersConfig())
    items = provider.get_reminders(target)

    assert [i.title for i in items] == [
        "Overdue task",
        "Today 09:00",
        "Today date-only",
        "Undated high",
        "Undated low",
    ]
    assert items[0].is_overdue is True
    assert items[1].is_overdue is False
    assert isinstance(items[1].due_date, datetime.datetime)
    assert items[3].notes == "Important note"


def test_macos_reminders_provider_respects_overdue_and_undated_flags(monkeypatch):
    target = datetime.date(2026, 12, 6)

    ek_reminders = [
        _fake_reminder("Undated"),
        _fake_reminder("Overdue", due_components=_fake_components(2026, 12, 4)),
        _fake_reminder("Today", due_components=_fake_components(2026, 12, 6)),
    ]

    store = MagicMock()
    store.calendarsForEntityType_.return_value = [_fake_calendar("Tasks")]
    store.fetchRemindersMatchingPredicate_completion_.side_effect = (
        lambda pred, cb: cb(ek_reminders)
    )

    eventkit, foundation = _make_fake_eventkit(store)
    monkeypatch.setattr(
        "aww.integrations.macos._import_eventkit", lambda: (eventkit, foundation)
    )

    provider = MacOSRemindersProvider(
        MacOSRemindersConfig(include_overdue=False, include_undated=False)
    )
    items = provider.get_reminders(target)
    assert [i.title for i in items] == ["Today"]


def test_macos_reminders_provider_raises_when_denied(monkeypatch):
    store = MagicMock()
    eventkit, foundation = _make_fake_eventkit(store, auth_status=2)
    monkeypatch.setattr(
        "aww.integrations.macos._import_eventkit", lambda: (eventkit, foundation)
    )

    provider = MacOSRemindersProvider(MacOSRemindersConfig())
    with pytest.raises(IntegrationError, match="Access to macOS Reminders is denied"):
        provider.get_reminders(datetime.date(2026, 12, 6))


def test_eventkit_query_uses_local_midnights_and_retains_occurrence_id(monkeypatch):
    from zoneinfo import ZoneInfo

    monkeypatch.setenv("TZ", "Europe/Rome")
    zone = ZoneInfo("Europe/Rome")
    store = MagicMock()
    store.calendarsForEntityType_.return_value = [_fake_calendar("Work")]
    event = _fake_event(
        "Meeting", datetime.datetime(2026, 3, 29, 1, tzinfo=zone),
        datetime.datetime(2026, 3, 29, 4, tzinfo=zone),
    )
    event.eventIdentifier = lambda: "occurrence-17"
    store.eventsMatchingPredicate_.return_value = [event]
    eventkit, foundation = _make_fake_eventkit(store)
    monkeypatch.setattr("aww.integrations.macos._import_eventkit", lambda: (eventkit, foundation))
    provider = MacOSCalendarProvider(MacOSCalendarConfig(calendars=["Work"]))
    entry, = provider.get_events(datetime.date(2026, 3, 29))
    start, end, _ = store.predicateForEventsWithStartDate_endDate_calendars_.call_args.args
    assert end.timeIntervalSince1970() - start.timeIntervalSince1970() == 23 * 3600
    assert entry.occurrence_id == "occurrence-17"
