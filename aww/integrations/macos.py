from __future__ import annotations

import datetime
import os
import sys
import threading
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from aww.integration_config import MacOSCalendarConfig, MacOSRemindersConfig
from aww.integrations.base import AccessDenied, CalendarEvent, IntegrationError, ReminderItem
from aww.integrations.formatters import _clean_text

_NS_UNDEFINED_THRESHOLD = 10000


def _import_eventkit() -> tuple[Any, Any]:
    if sys.platform != "darwin":
        raise IntegrationError("macOS EventKit provider is only supported on macOS.")
    try:
        import EventKit  # type: ignore[import-not-found]
        import Foundation  # type: ignore[import-not-found]
    except ImportError as exc:
        raise IntegrationError(
            "pyobjc-framework-EventKit is required for macOS Calendar/Reminders integration. "
            "Install it with `uv sync` on macOS."
        ) from exc
    return EventKit, Foundation


def _local_tz() -> datetime.tzinfo:
    # A fixed offset for today is wrong for dates on the other side of DST.
    try:
        zone = os.getenv("TZ") or Path("/etc/localtime").resolve().as_posix().split("/zoneinfo/")[-1]
        return ZoneInfo(zone)
    except (OSError, ValueError, KeyError):
        pass
    tz = datetime.datetime.now().astimezone().tzinfo
    return tz if tz is not None else datetime.timezone.utc


def _nsdate_to_datetime(ns_date: Any, tz: datetime.tzinfo) -> datetime.datetime:
    return datetime.datetime.fromtimestamp(ns_date.timeIntervalSince1970(), tz=tz)


def _filter_calendars(
    calendars: list[Any], allowlist: list[str], denylist: list[str]
) -> list[Any]:
    allow = {name.strip().lower() for name in allowlist if name.strip()}
    deny = {name.strip().lower() for name in denylist if name.strip()}

    result = []
    for cal in calendars:
        title = str(cal.title() or "").strip()
        title_lower = title.lower()
        if allow and title_lower not in allow:
            continue
        if deny and title_lower in deny:
            continue
        result.append(cal)
    return result


def _is_valid_component(value: int | None, low: int, high: int) -> bool:
    return value is not None and low <= value <= high and abs(value) < _NS_UNDEFINED_THRESHOLD


def _parse_due_components(
    components: Any, tz: datetime.tzinfo
) -> datetime.date | datetime.datetime | None:
    if components is None:
        return None
    year = components.year()
    month = components.month()
    day = components.day()
    if not (
        _is_valid_component(year, 1, 9999)
        and _is_valid_component(month, 1, 12)
        and _is_valid_component(day, 1, 31)
    ):
        return None

    hour = components.hour()
    minute = components.minute()
    if _is_valid_component(hour, 0, 23) and _is_valid_component(minute, 0, 59):
        return datetime.datetime(year, month, day, hour, minute, tzinfo=tz)
    return datetime.date(year, month, day)


def _request_access(
    store: Any,
    eventkit: Any,
    entity_type: int,
    full_access_method: str,
    entity_label: str,
    timeout: float,
) -> None:
    status = eventkit.EKEventStore.authorizationStatusForEntityType_(entity_type)
    authorized_statuses = {
        getattr(eventkit, "EKAuthorizationStatusAuthorized", 3),
        getattr(eventkit, "EKAuthorizationStatusFullAccess", 3),
    }
    if status in authorized_statuses:
        return

    denied_statuses = {
        getattr(eventkit, "EKAuthorizationStatusDenied", 2),
        getattr(eventkit, "EKAuthorizationStatusRestricted", 1),
    }
    if status in denied_statuses:
        raise AccessDenied(
            f"Access to macOS {entity_label} is denied. "
            f"Grant access in System Settings > Privacy & Security > {entity_label}."
        )

    done = threading.Event()
    result: dict[str, Any] = {"granted": False, "error": None}

    def _callback(granted: bool, error: Any) -> None:
        result["granted"] = bool(granted)
        result["error"] = error
        done.set()

    if hasattr(store, full_access_method):
        getattr(store, full_access_method)(_callback)
    else:
        store.requestAccessToEntityType_completion_(entity_type, _callback)

    if not done.wait(timeout=timeout):
        raise IntegrationError(
            f"Timed out waiting for macOS {entity_label} permission."
        )
    if not result["granted"]:
        err_msg = f" ({result['error']})" if result["error"] else ""
        raise AccessDenied(
            f"Access to macOS {entity_label} was not granted{err_msg}."
        )


def _is_event_declined(ek_event: Any, eventkit: Any) -> bool:
    canceled_status = getattr(eventkit, "EKEventStatusCanceled", 3)
    if ek_event.status() == canceled_status:
        return True

    declined_status = getattr(eventkit, "EKParticipantStatusDeclined", 3)
    for attendee in ek_event.attendees() or []:
        if attendee.isCurrentUser() and attendee.participantStatus() == declined_status:
            return True
    return False


class MacOSCalendarProvider:
    """Fetches calendar events for a target date via macOS EventKit."""

    def __init__(self, config: MacOSCalendarConfig):
        self.config = config

    def get_events(self, target_date: datetime.date) -> list[CalendarEvent]:
        eventkit, foundation = _import_eventkit()
        store = eventkit.EKEventStore.alloc().init()
        _request_access(
            store,
            eventkit,
            eventkit.EKEntityTypeEvent,
            "requestFullAccessToEventsWithCompletion_",
            "Calendars",
            self.config.timeout_seconds,
        )

        all_calendars = list(store.calendarsForEntityType_(eventkit.EKEntityTypeEvent) or [])
        calendars = _filter_calendars(
            all_calendars, self.config.calendars, self.config.exclude_calendars
        )
        if not calendars:
            return []

        tz = _local_tz()
        start_dt = datetime.datetime.combine(target_date, datetime.time.min, tzinfo=tz)
        end_dt = start_dt + datetime.timedelta(days=1)

        start_ns = foundation.NSDate.dateWithTimeIntervalSince1970_(start_dt.timestamp())
        end_ns = foundation.NSDate.dateWithTimeIntervalSince1970_(end_dt.timestamp())

        predicate = store.predicateForEventsWithStartDate_endDate_calendars_(
            start_ns, end_ns, calendars
        )
        ek_events = list(store.eventsMatchingPredicate_(predicate) or [])

        events: list[CalendarEvent] = []
        for ek_event in ek_events:
            all_day = bool(ek_event.isAllDay())
            if all_day and not self.config.include_all_day:
                continue
            if self.config.exclude_declined and _is_event_declined(ek_event, eventkit):
                continue

            ev_start = _nsdate_to_datetime(ek_event.startDate(), tz)
            ev_end = _nsdate_to_datetime(ek_event.endDate(), tz)

            # EventKit predicates can include boundary-touching events from adjacent days.
            if ev_start >= end_dt:
                continue
            if not all_day and ev_end <= start_dt:
                continue

            title = ""
            if self.config.include_titles:
                title = str(ek_event.title() or "(Untitled)").strip() or "(Untitled)"
            cal_obj = ek_event.calendar()
            calendar_name = str(cal_obj.title()).strip() if cal_obj and cal_obj.title() else None
            location = (
                _clean_text(str(ek_event.location()))
                if self.config.include_location and ek_event.location()
                else None
            )
            notes = (
                _clean_text(str(ek_event.notes()), max_length=self.config.max_notes_length)
                if self.config.include_notes and ek_event.notes()
                else None
            )

            events.append(
                CalendarEvent(
                    title=title,
                    occurrence_id=getattr(ek_event, "eventIdentifier", lambda: None)(),
                    start=ev_start,
                    end=ev_end,
                    all_day=all_day,
                    calendar_name=calendar_name,
                    location=location,
                    notes=notes,
                )
            )

        events.sort(key=lambda ev: (not ev.all_day, ev.start, ev.title.lower()))
        return events


class MacOSRemindersProvider:
    """Fetches incomplete reminders for a target date via macOS EventKit."""

    def __init__(self, config: MacOSRemindersConfig):
        self.config = config

    def get_reminders(self, target_date: datetime.date) -> list[ReminderItem]:
        eventkit, _ = _import_eventkit()
        store = eventkit.EKEventStore.alloc().init()
        _request_access(
            store,
            eventkit,
            eventkit.EKEntityTypeReminder,
            "requestFullAccessToRemindersWithCompletion_",
            "Reminders",
            self.config.timeout_seconds,
        )

        all_lists = list(store.calendarsForEntityType_(eventkit.EKEntityTypeReminder) or [])
        lists = _filter_calendars(all_lists, self.config.lists, self.config.exclude_lists)
        if not lists:
            return []

        predicate = store.predicateForIncompleteRemindersWithDueDateStarting_ending_calendars_(
            None, None, lists
        )

        done = threading.Event()
        fetched: dict[str, Any] = {"items": []}

        def _callback(ek_reminders: Any) -> None:
            fetched["items"] = list(ek_reminders or [])
            done.set()

        store.fetchRemindersMatchingPredicate_completion_(predicate, _callback)
        if not done.wait(timeout=self.config.timeout_seconds):
            raise IntegrationError("Timed out fetching macOS Reminders.")

        tz = _local_tz()
        items: list[ReminderItem] = []
        for ek_rem in fetched["items"]:
            due = _parse_due_components(ek_rem.dueDateComponents(), tz)
            if due is None:
                if not self.config.include_undated:
                    continue
                is_overdue = False
            else:
                due_day = due.date() if isinstance(due, datetime.datetime) else due
                if due_day > target_date:
                    continue
                if due_day < target_date:
                    if not self.config.include_overdue:
                        continue
                    is_overdue = True
                else:
                    is_overdue = False

            title = ""
            if self.config.include_titles:
                title = str(ek_rem.title() or "(Untitled)").strip() or "(Untitled)"
            cal_obj = ek_rem.calendar()
            list_name = str(cal_obj.title()).strip() if cal_obj and cal_obj.title() else None
            raw_priority = ek_rem.priority()
            priority = int(raw_priority) if raw_priority else None
            notes = (
                _clean_text(str(ek_rem.notes()), max_length=self.config.max_notes_length)
                if self.config.include_notes and ek_rem.notes()
                else None
            )

            items.append(
                ReminderItem(
                    title=title,
                    due_date=due,
                    list_name=list_name,
                    priority=priority,
                    notes=notes,
                    is_overdue=is_overdue,
                )
            )

        def _sort_key(item: ReminderItem) -> tuple[int, datetime.datetime, int, str]:
            if item.is_overdue and item.due_date is not None:
                bucket = 0
                dt = (
                    item.due_date
                    if isinstance(item.due_date, datetime.datetime)
                    else datetime.datetime.combine(item.due_date, datetime.time.max, tzinfo=tz)
                )
            elif item.due_date is not None:
                bucket = 1
                dt = (
                    item.due_date
                    if isinstance(item.due_date, datetime.datetime)
                    else datetime.datetime.combine(item.due_date, datetime.time.max, tzinfo=tz)
                )
            else:
                bucket = 2
                dt = datetime.datetime.max.replace(tzinfo=tz)
            # EventKit priority: 1 is highest, 9 is lowest, None/0 is unprioritized.
            prio_sort = item.priority if item.priority is not None else 99
            return (bucket, dt, prio_sort, item.title.lower())

        items.sort(key=_sort_key)
        return items
