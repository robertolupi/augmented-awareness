from __future__ import annotations

from aww.integration_config import (
    CalendarConfig,
    DayflowCLIConfig,
    DayflowConfig,
    MacOSCalendarConfig,
    MacOSRemindersConfig,
    NoCalendarConfig,
    NoDayflowConfig,
    NoRemindersConfig,
    RemindersConfig,
)
from aww.integrations.base import (
    CalendarProvider,
    DayflowProvider,
    IntegrationError,
    RemindersProvider,
)
from aww.integrations.dayflow import DayflowCLIProvider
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


def create_dayflow_provider(config: DayflowConfig) -> DayflowProvider | None:
    if isinstance(config, NoDayflowConfig):
        return None
    if isinstance(config, DayflowCLIConfig):
        return DayflowCLIProvider(config)
    raise IntegrationError(f"Unsupported dayflow provider: {config.provider}")
