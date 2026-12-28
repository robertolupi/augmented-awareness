"""Read-only stdio tools for a locally selected reflection profile."""

import argparse
import logging
import os
import tomllib
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations
from pydantic import BaseModel, ConfigDict, Field

from .notes import NoteReader


class Profile(BaseModel):
    model_config = ConfigDict(extra="forbid")
    allowed_folders: list[str]
    excluded_folders: list[str] = Field(default_factory=list)
    max_chars: int = Field(default=8000, ge=1, le=8000)


def load_reader(config: Path, profile: str) -> NoteReader:
    config = config.resolve(strict=True)
    with config.open("rb") as stream:
        settings = tomllib.load(stream)
    policy = Profile.model_validate(settings["mcp"]["profiles"][profile])
    vault_path = settings["vault_path"]
    if not isinstance(vault_path, str) or not vault_path.strip():
        raise ValueError("A vault path is required")
    root = config.parent / Path(vault_path).expanduser()
    return NoteReader(root, policy.allowed_folders, policy.excluded_folders, policy.max_chars)


def local_context(now: datetime) -> dict[str, object]:
    year, week, _ = now.isocalendar()
    return {
        "date": now.date().isoformat(),
        "time_zone": getattr(now.tzinfo, "key", now.tzname()),
        "utc_offset": now.isoformat()[-6:],
        "iso_week": f"{year}-W{week:02d}",
        "capabilities": ["read-note"],
        "day_boundaries": {"vault": "00:00"},
    }


def create_server(reader: NoteReader) -> MCPServer:
    server = MCPServer("aww-mcp")
    annotations = ToolAnnotations(
        read_only_hint=True,
        destructive_hint=False,
        idempotent_hint=True,
        open_world_hint=False,
    )

    @server.tool(name="get-context", annotations=annotations, structured_output=True)
    def get_context() -> dict[str, object]:
        """Get local date, time zone, ISO week and capabilities without reading notes. Example: {}."""
        now = datetime.now().astimezone()
        try:
            zone = os.getenv("TZ") or Path("/etc/localtime").resolve().as_posix().split("/zoneinfo/")[-1]
            now = now.astimezone(ZoneInfo(zone))
        except (OSError, ValueError, KeyError):
            pass
        return local_context(now)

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
        return reader.read(ref, heading, start_line, end_line, start_offset)

    return server


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--profile", required=True)
    args = parser.parse_args()
    try:
        reader = load_reader(args.config, args.profile)
    except (OSError, ValueError, TypeError, KeyError, RuntimeError):
        parser.error("Cannot load MCP profile. Check the configuration, vault and folder policy.")
    logging.disable(logging.INFO)
    create_server(reader).run(transport="stdio")
