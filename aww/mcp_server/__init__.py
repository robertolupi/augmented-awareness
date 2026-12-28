"""Read-only stdio tools for a locally selected reflection profile."""

import argparse
import logging
import os
import sys
import tomllib
from datetime import date, datetime
from pathlib import Path
from typing import Literal
from zoneinfo import ZoneInfo

from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations
from pydantic import BaseModel, ConfigDict, Field

from .notes import NoteReader
from .retrieval import Period, Retrieval, Scope, Source


class Profile(BaseModel):
    model_config = ConfigDict(extra="forbid")
    allowed_folders: list[str]
    excluded_folders: list[str] = Field(default_factory=list)
    max_days: int = Field(default=7, ge=1, le=366)
    max_hits: int = Field(default=10, ge=1, le=100)
    max_chars: int = Field(default=8000, ge=1, le=8000)


def load_retrieval(config: Path, profile: str) -> Retrieval:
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
    )


def load_reader(config: Path, profile: str) -> NoteReader:
    return load_retrieval(config, profile).notes


def local_context(now: datetime, *, enabled: bool = True) -> dict[str, object]:
    year, week, _ = now.isocalendar()
    return {
        "date": now.date().isoformat(),
        "time_zone": getattr(now.tzinfo, "key", now.tzname()),
        "utc_offset": now.isoformat()[-6:],
        "iso_week": f"{year}-W{week:02d}",
        "capabilities": ["read-note", "read-journal", "search-content"] if enabled else [],
        "day_boundaries": {"vault": "00:00"},
    }


def create_server(retrieval: Retrieval) -> MCPServer:
    server = MCPServer("aww-mcp")
    annotations = ToolAnnotations(
        read_only_hint=True,
        destructive_hint=False,
        idempotent_hint=True,
        open_world_hint=False,
    )

    enabled = bool(retrieval.notes.allowed) and not retrieval.notes.excluded_path(Path("."))

    @server.tool(name="get-context", annotations=annotations, structured_output=True)
    def get_context() -> dict[str, object]:
        """Get local date, time zone, ISO week and capabilities without reading notes. Example: {}."""
        now = datetime.now().astimezone()
        try:
            zone = os.getenv("TZ") or Path("/etc/localtime").resolve().as_posix().split("/zoneinfo/")[-1]
            now = now.astimezone(ZoneInfo(zone))
        except (OSError, ValueError, KeyError):
            pass
        return local_context(now, enabled=enabled)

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
        retrieval = load_retrieval(args.config, args.profile)
    except (OSError, ValueError, TypeError, KeyError, RuntimeError):
        parser.error("Cannot load MCP profile. Check the configuration, vault and folder policy.")
    logging.disable(logging.INFO)
    server = create_server(retrieval)
    if args.count_calls:
        server.middleware.append(CallCounter())
    server.run(transport="stdio")
