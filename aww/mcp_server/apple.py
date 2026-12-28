"""Read-only, profile-selected context. Provider objects and permissions are per request."""

from collections.abc import Callable
from datetime import date, datetime, time, timedelta, timezone

from pydantic import BaseModel, ConfigDict, Field

from aww.integration_config import MacOSCalendarConfig, MacOSRemindersConfig
from aww.integrations.base import AccessDenied, CalendarProvider, IntegrationError, RemindersProvider
from aww.integrations.factory import create_calendar_provider, create_reminders_provider
from aww.integrations.macos import _local_tz


class SourcePolicy(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, strict=True)
    enabled: bool = False
    include_titles: bool = False
    timeout_seconds: float = Field(default=15, gt=0, le=60)

    def select(self, names: list[str], requested: list[str] | None) -> list[str]:
        if not self.enabled:
            return []
        return sorted({name for name in names if name and (requested is None or name in requested)})


class CalendarPolicy(SourcePolicy):
    calendars: list[str] = Field(default_factory=list)


class RemindersPolicy(SourcePolicy):
    lists: list[str] = Field(default_factory=list)


def bounded(result, key, records, max_hits, max_chars):
    items = []
    remaining = max_chars
    for record in records:
        if len(items) >= max_hits or remaining <= 0:
            break
        if "title" in record:
            title = record["title"]
            record["title"] = title[:remaining]
            remaining -= len(record["title"])
            if len(record["title"]) < len(title):
                record["title_truncated"] = True
        items.append(record)
    clipped = len(items) < len(records) or any(row.get("title_truncated") for row in items)
    return dict(result, status="partial" if clipped else "ok", truncated=clipped, **{key: items})


class AppleReaders:
    def __init__(
        self, calendar: CalendarPolicy, reminders: RemindersPolicy, *,
        max_days: int, max_hits: int, max_chars: int,
        calendar_factory: Callable[[MacOSCalendarConfig], CalendarProvider | None] = create_calendar_provider,
        reminders_factory: Callable[[MacOSRemindersConfig], RemindersProvider | None] = create_reminders_provider,
    ):
        self.calendar = calendar
        self.reminders = reminders
        self.max_days = max_days
        self.max_hits = max_hits
        self.max_chars = max_chars
        self.calendar_factory = calendar_factory
        self.reminders_factory = reminders_factory

    def read_calendar(self, start: date, end: date, calendars: list[str] | None = None):
        names = self.calendar.select(self.calendar.calendars, calendars)
        if not names:
            return {"status": "denied"}
        days = (end - start).days + 1
        if not 1 <= days <= self.max_days or end == date.max:
            return {"status": "invalid_range", "max_days": self.max_days}

        zone = _local_tz()
        lower = datetime.combine(start, time.min, zone)
        upper = datetime.combine(end + timedelta(days=1), time.min, zone)
        result = dict(source="calendar", evidence="scheduled", start=start.isoformat(),
                      end=end.isoformat(), time_zone=str(zone), calendars=names)
        records = []
        seen = set()
        try:
            provider = self.calendar_factory(MacOSCalendarConfig(
                calendars=names, include_titles=self.calendar.include_titles, include_notes=False, include_location=False,
                timeout_seconds=self.calendar.timeout_seconds,
            ))
            if provider is None:
                return dict(result, status="unavailable")
            for offset in range(days):
                day = start + timedelta(days=offset)
                for event in provider.get_events(day):
                    if event.calendar_name not in names:
                        continue
                    begin = event.start.astimezone(zone)
                    finish = event.end.astimezone(zone)
                    if begin >= upper or finish <= lower:
                        continue
                    if event.occurrence_id:
                        key = (event.calendar_name, event.occurrence_id, begin.astimezone(timezone.utc))
                        if key in seen:
                            continue
                        seen.add(key)
                    record = dict(
                        calendar=event.calendar_name, all_day=event.all_day,
                        start=begin.date().isoformat() if event.all_day else begin.isoformat(),
                        end=finish.date().isoformat() if event.all_day else finish.isoformat(),
                    )
                    if self.calendar.include_titles:
                        record["title"] = event.title
                    records.append(record)
        except (AccessDenied, PermissionError):
            return dict(result, status="denied")
        except (IntegrationError, OSError):
            return dict(result, status="unavailable")
        records.sort(key=lambda row: row["start"])
        return bounded(result, "events", records, self.max_hits, self.max_chars)

    def read_reminders(self, day: date, lists: list[str] | None = None,
                       include_overdue: bool = False, include_undated: bool = False):
        names = self.reminders.select(self.reminders.lists, lists)
        result = dict(source="reminders")
        if not names:
            return dict(result, status="denied")
        result["lists"] = names
        zone = _local_tz()
        result["time_zone"] = str(zone)
        records = []
        try:
            provider = self.reminders_factory(MacOSRemindersConfig(
                lists=names, include_titles=self.reminders.include_titles, include_notes=False, include_overdue=include_overdue,
                include_undated=include_undated, timeout_seconds=self.reminders.timeout_seconds,
            ))
            if provider is None:
                return dict(result, status="unavailable")
            for item in provider.get_reminders(day):
                if item.list_name not in names:
                    continue
                due = item.due_date
                if isinstance(due, datetime):
                    due = due.astimezone(zone)
                due_day = due.date() if isinstance(due, datetime) else due
                if due_day is None:
                    if not include_undated:
                        continue
                    bucket = "undated"
                elif due_day < day and include_overdue:
                    bucket = "overdue"
                elif due_day == day:
                    bucket = "due"
                else:
                    continue
                record = dict(list_name=item.list_name, due=due.isoformat() if due else None,
                              selection=bucket, status="incomplete")
                if self.reminders.include_titles:
                    record["title"] = item.title
                records.append(record)
        except (AccessDenied, PermissionError):
            return dict(result, status="denied")
        except (IntegrationError, OSError):
            return dict(result, status="unavailable")
        return bounded(result, "reminders", records, self.max_hits, self.max_chars)
