"""Provider settings independent of the model and application configuration."""

from typing import Annotated, Literal, Union

from pydantic import BaseModel, Field


class NoCalendarConfig(BaseModel):
    provider: Literal["none"] = "none"


class MacOSCalendarConfig(BaseModel):
    provider: Literal["macos"] = "macos"
    calendars: list[str] = Field(default_factory=list)
    exclude_calendars: list[str] = Field(default_factory=list)
    include_all_day: bool = True
    exclude_declined: bool = True
    include_location: bool = True
    include_titles: bool = True
    include_notes: bool = True
    max_notes_length: int = 500
    timeout_seconds: float = 15.0


CalendarConfig = Annotated[
    Union[NoCalendarConfig, MacOSCalendarConfig],
    Field(discriminator="provider"),
]


class NoRemindersConfig(BaseModel):
    provider: Literal["none"] = "none"


class MacOSRemindersConfig(BaseModel):
    provider: Literal["macos"] = "macos"
    lists: list[str] = Field(default_factory=list)
    exclude_lists: list[str] = Field(default_factory=list)
    include_overdue: bool = True
    include_undated: bool = True
    include_titles: bool = True
    include_notes: bool = True
    max_notes_length: int = 500
    timeout_seconds: float = 15.0


RemindersConfig = Annotated[
    Union[NoRemindersConfig, MacOSRemindersConfig],
    Field(discriminator="provider"),
]


class NoDayflowConfig(BaseModel):
    provider: Literal["none"] = "none"


class DayflowCLIConfig(BaseModel):
    provider: Literal["cli"] = "cli"
    cli_path: str = "dayflow"
    exclude_categories: list[str] = Field(default_factory=list)
    detailed: bool = False
    include_apps: bool = False
    timeout_seconds: float = 15.0


DayflowConfig = Annotated[
    Union[NoDayflowConfig, DayflowCLIConfig],
    Field(discriminator="provider"),
]
