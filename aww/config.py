from __future__ import annotations

import os
from pathlib import Path
from typing import Annotated, Any, Dict, Literal, Union

import click
from pydantic import BaseModel, Field
from pydantic_ai.models import Model
from pydantic_ai.models.google import GoogleModel
from pydantic_ai.models.openai import OpenAIResponsesModel, OpenAIChatModel
from pydantic_ai.providers.openai import OpenAIProvider
from pydantic_ai.providers.openrouter import OpenRouterProvider
from pydantic_settings import (
    BaseSettings,
    PydanticBaseSettingsSource,
    SettingsConfigDict,
    TomlConfigSettingsSource,
)


class OpenAIConfig(BaseModel):
    provider: Literal["openai"] = "openai"
    model_name: str = "gpt-4.1"
    model_settings: Dict[str, Any] = Field(default_factory=dict)


class GeminiConfig(BaseModel):
    provider: Literal["gemini"] = "gemini"
    model_name: str = "gemini-2.5-flash"
    model_settings: Dict[str, Any] = Field(default_factory=dict)


class OpenRouterConfig(BaseModel):
    provider: Literal["openrouter"] = "openrouter"
    model_name: str = "openai/gpt-4.1"
    model_settings: Dict[str, Any] = Field(default_factory=dict)


class LocalAIConfig(BaseModel):
    provider: Literal["local"] = "local"
    model_name: str
    base_url: str = "http://localhost:1234/v1"
    model_settings: Dict[str, Any] = Field(default_factory=dict)


ModelConfig = Union[OpenAIConfig, GeminiConfig, OpenRouterConfig, LocalAIConfig]


class RagConfig(BaseModel):
    provider: str = "sentence-transformers"
    model_name: str = "all-mpnet-base-v2"
    local_files_only: bool = True
    cache_dir: str | None = None


class NoCalendarConfig(BaseModel):
    provider: Literal["none"] = "none"


class MacOSCalendarConfig(BaseModel):
    provider: Literal["macos"] = "macos"
    calendars: list[str] = Field(default_factory=list)
    exclude_calendars: list[str] = Field(default_factory=list)
    include_all_day: bool = True
    exclude_declined: bool = True
    include_location: bool = True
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


class ConsultServer(BaseModel):
    command: str = Field(min_length=1)
    args: list[str] = Field(default_factory=list)



class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="AWW_", case_sensitive=False, env_nested_delimiter="__"
    )

    models: Dict[str, ModelConfig] = Field(
        default_factory=lambda: {
            "openai": OpenAIConfig(),
            "gemini": GeminiConfig(),
            "openrouter": OpenRouterConfig(),
            "local": LocalAIConfig(model_name="local-model"),
        }
    )
    rag: RagConfig = Field(default_factory=RagConfig)
    calendar: CalendarConfig = Field(default_factory=NoCalendarConfig)
    reminders: RemindersConfig = Field(default_factory=NoRemindersConfig)
    dayflow: DayflowConfig = Field(default_factory=NoDayflowConfig)
    model: str = "local"
    consult_model: str = "local"
    consult_request_limit: int = Field(default=10, gt=0)
    consult_tool_calls_limit: int = Field(default=8, gt=0)
    consult_command: list[str] = Field(default_factory=list)
    consult_servers: dict[str, ConsultServer] = Field(default_factory=dict)

    vault_path: str = "~/data/notes"
    data_path: str = "~/data/aww"
    journal_dir: str = "journal"
    retrospectives_dir: str = "retrospectives"
    queries_dir: str = "retrospectives/queries"
    tags: Dict[str, str] = Field(default_factory=dict)
    ignored_journal_headers: list[str] = Field(
        default_factory=list,
        description="Headers of daily journal sections to exclude when generating retrospectives or MOTD.",
    )
    retro_tools: bool = False
    journal_section: str = "Journal and events"
    follow_links: bool = Field(
        default=False,
        description="Allow retrospective/MOTD agents to follow [[wiki links]] and read linked vault pages.",
    )

    def model_post_init(self, __context: Any) -> None:
        if self.rag.local_files_only:
            os.environ.setdefault("HF_HUB_OFFLINE", "1")
            os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        return (
            env_settings,
            dotenv_settings,
            TomlConfigSettingsSource(
                settings_cls, Path(os.environ.get("AWW_CONFIG_FILE", "aww.toml"))
            ),
            init_settings,
        )


def create_model(model_name: str) -> Model:
    settings = Settings()
    if model_name not in settings.models:
        raise click.ClickException(f"Model '{model_name}' not found in settings.")

    model_config = settings.models[model_name]

    if isinstance(model_config, OpenAIConfig):
        if not os.environ.get("OPENAI_API_KEY"):
            raise click.ClickException(
                "Please set environment variable OPENAI_API_KEY or api_key in config."
            )
        return OpenAIResponsesModel(
            model_name=model_config.model_name,
            settings=model_config.model_settings,
        )
    elif isinstance(model_config, GeminiConfig):
        if not os.environ.get("GEMINI_API_KEY") and not os.environ.get("GOOGLE_API_KEY"):
            raise click.ClickException(
                "Please set environment variable GEMINI_API_KEY or GOOGLE_API_KEY or api_key in config."
            )
        return GoogleModel(
            model_name=model_config.model_name,
            settings=model_config.model_settings,
        )
    elif isinstance(model_config, OpenRouterConfig):
        if not os.environ.get("OPENROUTER_API_KEY"):
            raise click.ClickException(
                "Please set environment variable OPENROUTER_API_KEY or api_key in config."
            )
        return OpenAIChatModel(
            model_name=model_config.model_name,
            provider=OpenRouterProvider(),
            settings=model_config.model_settings,
        )
    elif isinstance(model_config, LocalAIConfig):
        return OpenAIChatModel(
            model_name=model_config.model_name,
            provider=OpenAIProvider(base_url=model_config.base_url),
            settings=model_config.model_settings,
        )
    else:
        # This should not be reached if config parsing is correct
        raise click.ClickException(
            f"Unknown provider for model '{model_name}' with config {model_config}"
        )
