import asyncio
import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from aww.mcp_server import load_reader, local_context


@pytest.fixture
def vault(tmp_path):
    root = tmp_path / "vault"
    journal = root / "journal"
    private = journal / "private"
    private.mkdir(parents=True)
    (journal / "2026-12-28.md").write_text("# Music\nPiano\n## More\nBass\n# Plans\nWalk\n")
    (private / "Secret.md").write_text("excluded")
    (root / "Outside.md").write_text("outside")
    (journal / "Alias.md").symlink_to(private / "Secret.md")
    (journal / "linked").symlink_to(private)
    config = tmp_path / "profile.toml"
    config.write_text("""
vault_path = "vault"
[mcp.profiles.reflection]
allowed_folders = ["journal"]
excluded_folders = ["journal/private"]
max_chars = 20

[mcp.profiles.closed]
allowed_folders = []
""")
    return config


def test_context_uses_iso_week_year():
    context = local_context(datetime(2021, 1, 1, tzinfo=ZoneInfo("Europe/Rome")))
    assert context["iso_week"] == "2020-W53"
    assert context["date"] == "2021-01-01"
    assert context["time_zone"] == "Europe/Rome"
    assert context["utc_offset"] == "+01:00"


def test_scope_and_ambiguity(vault):
    reader = load_reader(vault, "reflection")
    root = vault.parent / "vault"
    for ref in ["../Outside.md", str(root / "Outside.md"), "journal/private/Secret",
                "journal/Private/Secret", "journal/Alias", "journal/linked/Secret",
                "journal/../Outside", "Secret"]:
        assert reader.read(ref)["status"] in {"denied", "missing", "unavailable"}
    assert load_reader(vault, "closed").read("journal/2026-12-28")["status"] == "denied"
    for folder in ["a", "b", "private"]:
        directory = root / "journal" / folder
        directory.mkdir(exist_ok=True)
        (directory / "Idea.md").write_text(folder)
    assert reader.read("Idea")["candidates"] == ["journal/a/Idea.md", "journal/b/Idea.md"]


def test_sections_and_ranges(vault):
    reader = load_reader(vault, "reflection")
    page = vault.parent / "vault/journal/Test.md"
    page.write_text("# A\n~~~\n# Fake\n~~~\n## B\nHi\n# C\n")
    assert reader.read("Test", heading="Fake")["status"] == "heading_not_found"
    result = reader.read("Test", heading="A")
    assert result["truncated"]
    assert result["markdown"] + reader.read(**result["next"])["markdown"] == "".join(
        page.read_text().splitlines(keepends=True)[:6]
    )
    page.write_text("é" * 25)
    clipped = reader.read("Test")
    assert len(clipped["markdown"]) == 20
    assert reader.read(**clipped["next"])["markdown"] == "é" * 5
    assert reader.read("Test", start_line=3, end_line=2)["status"] == "invalid_range"
    assert reader.read("Test", start_line=30)["status"] == "out_of_range"
    page.write_text("")
    assert reader.read("Test")["status"] == "empty"
    assert reader.read("Unknown")["status"] == "missing"


def test_stdio_from_unrelated_directory(vault, tmp_path):
    cwd = tmp_path / "unrelated"
    cwd.mkdir()
    params = StdioServerParameters(
        command=str(Path(sys.executable).parent / "aww-mcp"),
        args=["--config", str(vault), "--profile", "reflection"],
        cwd=cwd,
        env={"HOME": str(cwd)},
    )

    async def run():
        async with stdio_client(params) as streams:
            async with ClientSession(*streams) as client:
                await client.initialize()
                tools = (await client.list_tools()).tools
                assert {tool.name for tool in tools} == {"get-context", "read-note", "read-journal", "search-content", "read-note-tasks"}
                assert all(tool.annotations.read_only_hint for tool in tools)

                async def call(name, **args):
                    result = await client.call_tool(name, args)
                    assert not result.is_error, result.content
                    return result.structured_content

                assert (await call("get-context"))["capabilities"] == ["read-note", "read-journal", "search-content", "read-note-tasks"]
                blocked = await call("read-note", ref="journal/private/Secret.md")
                assert blocked == {"status": "denied"}
                note = await call("read-note", ref="journal/2026-12-28.md", start_line=2, end_line=3)
                assert note["markdown"] == "Piano\n## More\n"
                assert note["date"] == "2026-12-28"
                assert note["ref"] == "journal/2026-12-28.md"

    asyncio.run(run())


def test_profile_fails_closed(vault):
    with pytest.raises(KeyError):
        load_reader(vault, "unknown")
    vault.write_text("""
vault_path = "vault"
[mcp.profiles.reflection]
allowed_folders = ["../other"]
""")
    with pytest.raises(ValueError):
        load_reader(vault, "reflection")


def test_resume_rechecks_scope(vault):
    reader = load_reader(vault, "reflection")
    args = reader.read("2026-12-28")["next"]
    assert load_reader(vault, "closed").read(**args) == {"status": "denied"}
    page = vault.parent / "vault/journal/2026-12-28.md"
    page.unlink()
    page.symlink_to(page.parent / "private/Secret.md")
    assert reader.read(**args)["status"] in {"denied", "unavailable"}
