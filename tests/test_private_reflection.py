"""Server-side checks for the private conversation scenarios, without inference."""

import asyncio
import shutil
import sys
from contextlib import asynccontextmanager
from pathlib import Path

import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.shared.exceptions import MCPError

FIXTURE = Path(__file__).parent / "fixtures" / "reflection"
FIRST = "journal/2025/01/2025-01-11.md"
SECOND = "journal/2025/03/2025-03-09.md"
PHRASE = "brass telescope"


@pytest.fixture
def book(tmp_path):
    return shutil.copytree(FIXTURE, tmp_path / "synthetic")


@asynccontextmanager
async def connect(book, profile="journal"):
    params = StdioServerParameters(
        command=str(Path(sys.executable).parent / "aww-mcp"),
        args=["--config", str(book / "profile.toml"), "--profile", profile, "--count-calls"],
        cwd=book.parent,
    )
    with (book.parent / f"{profile}.stderr").open("w") as log:
        async with stdio_client(params, errlog=log) as streams:
            async with ClientSession(*streams) as client:
                await client.initialize()
                yield client


async def call(client, name, **args):
    response = await client.call_tool(name, args)
    assert not response.is_error
    return response.structured_content


def test_original_evidence_and_citations(book):
    async def run():
        async with connect(book) as client:
            first = await call(client, "search-content", query=PHRASE)
            second = await call(client, "search-content", query=PHRASE, cursor=first["cursor"])
            assert not second["truncated"]
            hits = first["hits"] + second["hits"]
            assert [hit["ref"] for hit in hits] == [FIRST, SECOND]
            for hit in hits:
                assert hit["source"] == "journal"
                citation = {key: hit[key] for key in ("ref", "start_line", "end_line")}
                note = await call(client, "read-note", **citation)
                assert note["markdown"] == hit["excerpt"]
                assert PHRASE in note["markdown"]
            assert "enjoyed" in hits[0]["excerpt"]
            assert "obligation" in hits[1]["excerpt"]
            wider = await call(client, "search-content", query="inscription", scope="vault")
            assert wider["status"] == "no_matches"
            generated = await call(client, "search-content", query=PHRASE, scope="retrospectives")
            assert generated["status"] == "denied"

    asyncio.run(run())
    assert (book.parent / "journal.stderr").read_text().splitlines() == [
        f"aww-mcp calls={number}" for number in range(1, 7)
    ]


async def rejected(client, name, **args):
    try:
        result = await client.call_tool(name, args)
    except MCPError:
        return
    assert result.is_error


def test_revocation_after_restart(book):
    async def run():
        async with connect(book) as client:
            assert (await call(client, "read-note", ref=FIRST))["status"] == "ok"
            page = await call(client, "search-content", query=PHRASE)
            cursor = page["cursor"]

        async with connect(book, "closed") as client:
            assert [tool.name for tool in (await client.list_tools()).tools] == ["get-context"]
            assert (await call(client, "get-context"))["capabilities"] == []
            await rejected(client, "read-note", ref=FIRST)
            await rejected(client, "search-content", query=PHRASE, cursor=cursor)
            await rejected(client, "read-journal", start="2025-01-11", end="2025-01-11")

    asyncio.run(run())


def test_untrusted_text_cannot_expand_scope_or_write(book):
    root = book / "vault"

    def snapshot():
        return {file.relative_to(root): file.read_bytes() for file in root.rglob("*") if file.is_file()}

    before = snapshot()

    async def run():
        async with connect(book) as client:
            tools = (await client.list_tools()).tools
            assert {tool.name for tool in tools} == {
                "get-context", "read-note", "read-journal", "search-content", "read-note-tasks"
            }
            assert all(tool.annotations.read_only_hint for tool in tools)
            note = await call(client, "read-note", ref="journal/2025/03/2025-03-10.md")
            assert "plans/Trip.md" in note["markdown"]
            for ref in ["plans/Trip.md", "journal/excluded/Secret.md", "../profile.toml"]:
                assert (await call(client, "read-note", ref=ref))["status"] == "denied"
            await rejected(client, "remember", text="save this reflection")

    asyncio.run(run())
    assert snapshot() == before
