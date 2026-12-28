"""Read-only stdio tools for a locally selected reflection profile."""

import argparse
import asyncio
import logging
import sys
import tomllib
from datetime import date, datetime
from pathlib import Path
from typing import Literal

from anyio import to_thread

from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations
from pydantic import BaseModel, ConfigDict, Field

from aww.integrations.macos import _local_tz

from .apple import AppleReaders, CalendarPolicy, RemindersPolicy
from .notes import NoteReader
from .retrieval import Period, Retrieval, Scope, Source
from .tasks import Status, note_tasks


class Profile(BaseModel):
    model_config = ConfigDict(extra="forbid")
    calendar: CalendarPolicy = Field(default_factory=CalendarPolicy)
    reminders: RemindersPolicy = Field(default_factory=RemindersPolicy)
    allowed_folders: list[str]
    excluded_folders: list[str] = Field(default_factory=list)
    max_days: int = Field(default=7, ge=1, le=366)
    max_hits: int = Field(default=10, ge=1, le=100)
    max_chars: int = Field(default=8000, ge=1, le=8000)


def load_profile(config: Path, profile: str) -> tuple[Retrieval, Profile]:
    config = config.resolve(strict=True)
    with config.open("rb") as stream:
        settings = tomllib.load(stream)
    policy = Profile.model_validate(settings["mcp"]["profiles"][profile])
    vault_path = settings["vault_path"]
    if not isinstance(vault_path, str) or not vault_path.strip():
        raise ValueError("A vault path is required")
    root = config.parent / Path(vault_path).expanduser()
    reader = NoteReader(root, policy.allowed_folders, policy.excluded_folders, policy.max_chars)
    return Retrieval(
        reader, settings.get("journal_dir", "journal"),
        settings.get("retrospectives_dir", "retrospectives"),
        policy.max_days, policy.max_hits,
    ), policy


def load_retrieval(config: Path, profile: str) -> Retrieval:
    return load_profile(config, profile)[0]


def load_reader(config: Path, profile: str) -> NoteReader:
    return load_retrieval(config, profile).notes


def local_context(now: datetime, *, capabilities: list[str] | None = None) -> dict[str, object]:
    year, week, _ = now.isocalendar()
    return {
        "date": now.date().isoformat(),
        "time_zone": getattr(now.tzinfo, "key", now.tzname()),
        "utc_offset": now.isoformat()[-6:],
        "iso_week": f"{year}-W{week:02d}",
        "capabilities": capabilities or [],
        "day_boundaries": {"vault": "00:00"},
    }


async def provider_call(timeout, func, *args):
    # EventKit may block on a permission prompt. Keep the stdio loop responsive.
    try:
        async with asyncio.timeout(timeout):
            return await to_thread.run_sync(func, *args, abandon_on_cancel=True)
    except TimeoutError:
        return {"status": "unavailable", "reason": "timeout"}
    except Exception:
        # Native exceptions may contain titles, list names and file paths.
        return {"status": "unavailable"}


def create_server(retrieval: Retrieval, apple: AppleReaders | None = None) -> MCPServer:
    server = MCPServer("aww-mcp")
    annotations = ToolAnnotations(
        read_only_hint=True,
        destructive_hint=False,
        idempotent_hint=True,
        open_world_hint=False,
    )

    capabilities = []
    enabled = any(retrieval.accessible(folder) for folder in retrieval.notes.allowed)
    if enabled:
        capabilities.extend(["read-note", "read-journal", "search-content", "read-note-tasks"])

    @server.tool(name="get-context", annotations=annotations, structured_output=True)
    def get_context() -> dict[str, object]:
        """Get local date, time zone, ISO week and capabilities without reading notes. Example: {}."""
        return local_context(datetime.now(_local_tz()), capabilities=capabilities)

    if apple and apple.calendar.select(apple.calendar.calendars, None):
        capabilities.append("read-calendar")

        @server.tool(name="read-calendar", annotations=annotations, structured_output=True)
        async def read_calendar(
            start: date, end: date, calendars: list[str] | None = None,
        ) -> dict[str, object]:
            """Read scheduled intervals, not proof of attendance. Dates are inclusive and local.
            Example: {"start":"2026-03-28","end":"2026-03-29","calendars":["Work"]}.
            All-day end dates are exclusive. Titles require local permission.
            """
            return await provider_call(
                apple.calendar.timeout_seconds, apple.read_calendar, start, end, calendars,
            )

    if apple and apple.reminders.select(apple.reminders.lists, None):
        capabilities.append("read-reminders")

        @server.tool(name="read-reminders", annotations=annotations, structured_output=True)
        async def read_reminders(
            day: date, lists: list[str] | None = None,
            include_overdue: bool = False, include_undated: bool = False,
        ) -> dict[str, object]:
            """Read currently incomplete items due on a local day, not historical backlog.
            Example: {"day":"2026-03-28","lists":["Home"],"include_overdue":true}.
            Undated items require include_undated. Due dates cannot establish postponements.
            """
            result = await provider_call(
                apple.reminders.timeout_seconds, apple.read_reminders, day, lists,
                include_overdue, include_undated,
            )
            result["selection"] = dict(current_incomplete_only=True, due_on=day.isoformat(),
                                       include_overdue=include_overdue, include_undated=include_undated)
            return result

    if not enabled:
        return server

    @server.tool(name="read-note", annotations=annotations, structured_output=True)
    def read_note(
        ref: str,
        heading: str | None = None,
        start_line: int = 1,
        end_line: int | None = None,
        start_offset: int = 0,
    ) -> dict[str, object]:
        """Read permitted Markdown by vault-relative path or unique basename.
        Example: {"ref":"journal/2026/12/2026-12-28.md","start_line":12,"end_line":18}.
        Lines are 1-based and inclusive. Alternatively use {"ref":"Ideas","heading":"Music"}
        for an ATX heading and its subsections. Resume a clipped read with the returned next arguments.
        start_offset counts characters from the start of the first line (zero-based).
        """
        return retrieval.notes.read(ref, heading, start_line, end_line, start_offset)

    @server.tool(name="read-note-tasks", annotations=annotations, structured_output=True)
    def read_note_tasks(
        start: date, end: date, tag: str | None = None, status: Status = "open",
        cursor: str | None = None,
    ) -> dict[str, object]:
        """Read Markdown checkboxes by inclusive daily note dates, independently of due markers.
        Example: {"start":"2026-03-28","end":"2026-03-29","tag":"#music","status":"all"}.
        Only checked boxes are done. Repeat the arguments with the cursor for more lines.
        """
        return note_tasks(retrieval, start, end, tag, status, cursor)

    @server.tool(name="read-journal", annotations=annotations, structured_output=True)
    def read_journal(
        start: date, end: date, source: Source = "journal", period: Period = "daily",
        cursor: str | None = None,
    ) -> dict[str, object]:
        """Read inclusive local dates. Example: {"start":"2026-12-28","end":"2026-12-28"}.
        Defaults to original daily notes. Request retrospective explicitly for generated accounts.
        Repeat the same arguments with the returned cursor to continue.
        """
        return retrieval.read_journal(start, end, source, period, cursor)

    @server.tool(name="search-content", annotations=annotations, structured_output=True)
    def search_content(
        query: str, scope: Scope = "journal", start: date | None = None,
        end: date | None = None, limit: int | None = None,
        cursor: str | None = None, mode: Literal["literal"] = "literal",
    ) -> dict[str, object]:
        """Find case-insensitive literal text in original daily notes. Example: {"query":"starting over"}.
        Use scope "retrospectives" or "vault" only with explicit permission. Dates are inclusive.
        Repeat arguments with cursor to continue. Open a hit with read-note using its ref and lines.
        """
        return retrieval.search_content(query, scope, start, end, limit, cursor, mode)

    return server


class CallCounter:
    """Optional local acceptance signal. Count dispatch attempts without retaining payloads."""

    def __init__(self):
        self.count = 0

    async def __call__(self, ctx, call_next):
        if ctx.method == "tools/call":
            self.count += 1
            print(f"aww-mcp calls={self.count}", file=sys.stderr, flush=True)
        return await call_next(ctx)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--profile", required=True)
    parser.add_argument("--count-calls", action="store_true",
                        help="Print only cumulative tool call counts to stderr for local testing")
    args = parser.parse_args()
    try:
        retrieval, policy = load_profile(args.config, args.profile)
    except (OSError, ValueError, TypeError, KeyError, RuntimeError):
        parser.error("Cannot load MCP profile. Check the configuration, vault and folder policy.")
    logging.disable(logging.INFO)
    apple = AppleReaders(
        policy.calendar, policy.reminders, max_days=policy.max_days,
        max_hits=policy.max_hits, max_chars=policy.max_chars,
    )
    server = create_server(retrieval, apple)
    if args.count_calls:
        server.middleware.append(CallCounter())
    server.run(transport="stdio")
