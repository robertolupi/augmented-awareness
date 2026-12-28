from __future__ import annotations

import datetime
from dataclasses import dataclass
from typing import Protocol


class IntegrationError(RuntimeError):
    """Raised when an external context integration fails (permissions, timeout, API error)."""


class AccessDenied(IntegrationError):
    """The user declined or revoked access to this source."""


@dataclass(frozen=True)
class CalendarEvent:
    title: str
    start: datetime.datetime
    end: datetime.datetime
    all_day: bool = False
    calendar_name: str | None = None
    location: str | None = None
    notes: str | None = None
    occurrence_id: str | None = None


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


@dataclass(frozen=True)
class DayflowCard:
    title: str
    start: datetime.datetime
    end: datetime.datetime
    duration_minutes: int
    category: str | None = None
    summary: str | None = None
    apps: tuple[str, ...] = ()


@dataclass(frozen=True)
class DayflowCategoryTotal:
    name: str
    minutes: int
    share: float


@dataclass(frozen=True)
class DayflowWeeklySummary:
    week_start: datetime.datetime
    week_end: datetime.datetime
    tracked_minutes: int
    focus_minutes: int
    categories: tuple[DayflowCategoryTotal, ...] = ()


class DayflowProvider(Protocol):
    def get_timeline(self, target_date: datetime.date) -> list[DayflowCard]: ...
    def get_weekly(self, target_date: datetime.date) -> DayflowWeeklySummary | None: ...
