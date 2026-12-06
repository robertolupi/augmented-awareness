from __future__ import annotations

import datetime
from dataclasses import dataclass
from typing import Protocol


class IntegrationError(RuntimeError):
    """Raised when an external context integration fails (permissions, timeout, API error)."""


@dataclass(frozen=True)
class CalendarEvent:
    title: str
    start: datetime.datetime
    end: datetime.datetime
    all_day: bool = False
    calendar_name: str | None = None
    location: str | None = None
    notes: str | None = None


@dataclass(frozen=True)
class ReminderItem:
    title: str
    due_date: datetime.date | datetime.datetime | None = None
    list_name: str | None = None
    priority: int | None = None
    notes: str | None = None
    is_overdue: bool = False


class CalendarProvider(Protocol):
    def get_events(self, target_date: datetime.date) -> list[CalendarEvent]: ...


class RemindersProvider(Protocol):
    def get_reminders(self, target_date: datetime.date) -> list[ReminderItem]: ...
