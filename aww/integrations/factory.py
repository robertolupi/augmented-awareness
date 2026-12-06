from __future__ import annotations

from aww.config import (
    CalendarConfig,
    MacOSCalendarConfig,
    MacOSRemindersConfig,
    NoCalendarConfig,
    NoRemindersConfig,
    RemindersConfig,
)
from aww.integrations.base import CalendarProvider, IntegrationError, RemindersProvider
from aww.integrations.macos import MacOSCalendarProvider, MacOSRemindersProvider


def create_calendar_provider(config: CalendarConfig) -> CalendarProvider | None:
    if isinstance(config, NoCalendarConfig):
        return None
    if isinstance(config, MacOSCalendarConfig):
        return MacOSCalendarProvider(config)
    raise IntegrationError(f"Unsupported calendar provider: {config.provider}")


def create_reminders_provider(config: RemindersConfig) -> RemindersProvider | None:
    if isinstance(config, NoRemindersConfig):
        return None
    if isinstance(config, MacOSRemindersConfig):
        return MacOSRemindersProvider(config)
    raise IntegrationError(f"Unsupported reminders provider: {config.provider}")
