import asyncio
import sys
from datetime import date
from pathlib import Path

import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from aww.mcp_server import load_retrieval

START = date(2026, 1, 31)
END = date(2026, 2, 1)
JAN = "journal/2026/01/2026-01-31.md"
FEB = "journal/2026/02/2026-02-01.md"


def put(root, ref, text):
    path = root / ref
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


@pytest.fixture
def config(tmp_path):
    root = tmp_path / "book"
    put(root, JAN, "# Sketches\nStarting over felt good.\n")
    put(root, FEB, "# Ideas\nStarting over felt hard.\n")
    put(root, "journal/2026/02/2026-02-02.md", "")
    put(root, "journal/2026/02/2026-02-03.md", "Starting over excluded")
    put(root, "journal/2026/02/2026-02-04.md", "Starting over duplicate")
    put(root, "retrospectives/2026/01/r2026-01-31.md", "Starting over generated")
    put(root, "ideas/Plans.md", "Starting over tomorrow")
    put(root, "ideas/private/Secret.md", "Starting over secret")
    (root / "ideas/link.md").symlink_to(root / "ideas/private/Secret.md")
    config = tmp_path / "profile.toml"
    config.write_text("""
vault_path = "book"
[mcp.profiles.test]
allowed_folders = ["journal", "retrospectives", "ideas"]
excluded_folders = ["ideas/private", "journal/2026/02/2026-02-03.md"]
max_days = 2
max_hits = 2

[mcp.profiles.restricted]
allowed_folders = ["journal/2026/01"]
""")
    return config


def test_journal_dates_and_periods(config):
    service = load_retrieval(config, "test")
    result = service.read_journal(START, date(2026, 2, 3))
    assert [entry["ref"] for entry in result["entries"]] == [JAN, FEB]
    page = service.read_journal(START, date(2026, 2, 3), cursor=result["cursor"])
    assert [entry["status"] for entry in page["entries"]] == ["empty", "denied"]
    assert not page["missing_dates"]
    gap = service.read_journal(date(2026, 1, 30), START)
    assert gap["missing_dates"] == ["2026-01-30"]
    assert service.read_journal(END, START)["status"] == "invalid_range"
    retro = service.read_journal(START, START, source="retrospective")
    assert retro["entries"][0]["source"] == "retrospective"
    assert retro["entries"][0]["markdown"] == "Starting over generated"

    root = config.parent / "book"
    for period, ref in [("weekly", "2026/weeks/2026-W05.md"),
                        ("monthly", "2026/months/2026-01.md"), ("yearly", "2026/Y2026.md")]:
        put(root, "journal/" + ref, period)
        records = service.read_journal(START, START, period=period)["entries"]
        assert [item["markdown"] for item in records] == [period]


def test_clipped_journal_and_stale_resume(config):
    service = load_retrieval(config, "test")
    service.notes.limit = 9
    first = service.read_journal(START, END)
    assert first["truncated"]
    assert service.read_journal(START, START, cursor=first["cursor"])["status"] == "stale"
    chunks = []
    page = first
    while True:
        chunks.extend(item["markdown"] for item in page["entries"])
        if not page["truncated"]:
            break
        page = service.read_journal(START, END, cursor=page["cursor"])
    root = config.parent / "book"
    assert "".join(chunks) == (root / JAN).read_text() + (root / FEB).read_text()
    (root / JAN).rename(root / "moved.md")
    assert service.read_journal(START, END, cursor=first["cursor"])["status"] == "stale"


def test_search_scope_and_freshness(config):
    service = load_retrieval(config, "test")
    search = service.search_content
    first = search("starting OVER")
    assert [hit["ref"] for hit in first["hits"]] == [JAN, FEB]
    assert first["hits"][0]["heading"] == "Sketches"
    cursor = first["cursor"]
    assert search("starting OVER", cursor=cursor)["hits"][0]["date"] == "2026-02-04"
    assert search("other", cursor=cursor)["status"] == "stale"
    assert search("starting OVER", scope="vault", cursor=cursor)["status"] == "stale"
    assert search(".*")["status"] == "no_matches"
    assert search("starting", start=END, end=END)["hits"][0]["ref"] == FEB
    assert search("starting", scope="retrospectives")["hits"][0]["source"] == "retrospective"
    assert search("secret", scope="vault")["hits"] == []
    assert search("tomorrow", scope="vault")["hits"][0]["ref"] == "ideas/Plans.md"
    restricted = load_retrieval(config, "restricted")
    assert restricted.search_content("starting OVER", cursor=cursor)["status"] == "stale"
    assert restricted.search_content("starting", scope="retrospectives")["status"] == "denied"
    root = config.parent / "book"
    (root / FEB).rename(root / "ideas/moved.md")
    assert search("starting OVER", cursor=cursor)["status"] == "stale"


@pytest.mark.parametrize("demo", [False, True], ids=["synthetic", "book"])
def test_stdio_journal_search_and_citation(config, demo):
    if demo:
        root = Path(__file__).resolve().parents[1] / "demo_vault/demo_vault"
        config.write_text(f"""
vault_path = "{root}"
[mcp.profiles.test]
allowed_folders = ["journal"]
""")
        stamp = "2024-12-24"
        phrase = "the ambassador occasions me infinite annoyance"
    else:
        stamp = "2026-01-31"
        phrase = "Starting over felt good"

    async def run():
        params = StdioServerParameters(
            command=str(Path(sys.executable).parent / "aww-mcp"),
            args=["--config", str(config), "--profile", "test"],
            cwd=config.parent,
        )
        async with stdio_client(params) as streams:
            async with ClientSession(*streams) as client:
                await client.initialize()

                async def call(name, **args):
                    result = await client.call_tool(name, args)
                    assert not result.is_error, result.content
                    return result.structured_content

                journal = await call("read-journal", start=stamp, end=stamp)
                assert phrase in journal["entries"][0]["markdown"]
                found = await call("search-content", query=phrase, start=stamp, end=stamp)
                assert found["backend"] == "literal"
                hit, = found["hits"]
                assert hit["ref"] == journal["entries"][0]["ref"]
                note = await call("read-note", ref=hit["ref"], start_line=hit["start_line"],
                                  end_line=hit["end_line"])
                assert phrase in note["markdown"]

    asyncio.run(run())


def test_repeated_hits_and_clipping(config):
    service = load_retrieval(config, "test")
    service.notes.limit = 12
    put(config.parent / "book", JAN, "a" * 100 + "C++?\nC++? again\n")
    page = service.search_content("C++?", end=START)
    first, = page["hits"]
    assert "C++?" in first["excerpt"]
    assert first["truncated"] and first["start_line"] == 1
    second = service.search_content("C++?", end=START, cursor=page["cursor"])
    assert second["hits"][0]["start_line"] == 2
    assert not second["truncated"]


def test_journal_denied_page_and_missing_days(config):
    service = load_retrieval(config, "test")
    start = date(2026, 2, 1)
    end = date(2026, 2, 4)
    first = service.read_journal(start, end)
    second = service.read_journal(start, end, cursor=first["cursor"])
    assert [entry["status"] for entry in second["entries"]] == ["denied", "ok"]
    assert service.read_journal(date(2026, 2, 3), date(2026, 2, 3))["status"] == "denied"
    assert service.read_journal(date(2026, 2, 5), date(2026, 2, 5))["status"] == "missing"


def test_invalid_and_unavailable_search(config):
    service = load_retrieval(config, "test")
    assert service.search_content(" ")["status"] == "invalid_query"
    assert service.search_content("x", start=END, end=START)["status"] == "invalid_range"
    assert service.search_content("x", cursor="bad")["status"] == "stale"
    (config.parent / "book" / JAN).write_bytes(b"\xff")
    result = service.search_content("starting")
    assert result["status"] == "partial"
    assert result["unavailable_count"] == 1
    assert result["hits"][0]["ref"] == FEB


def test_iso_week_and_custom_roots(config):
    config.write_text("""
vault_path = "book"
journal_dir = "diary"
retrospectives_dir = "reviews"
[mcp.profiles.test]
allowed_folders = ["diary", "reviews"]
""")
    root = config.parent / "book"
    put(root, "diary/2020/weeks/2020-W53.md", "Original")
    put(root, "reviews/2020/weeks/r2020-W53.md", "Generated")
    put(root, "diary/2021/01/2021-01-01.md", "Original")
    service = load_retrieval(config, "test")
    first = date(2020, 12, 31)
    last = date(2021, 1, 1)
    for source, expected in [("journal", "Original"), ("retrospective", "Generated")]:
        result = service.read_journal(first, last, source=source, period="weekly")
        entry, = result["entries"]
        assert entry["markdown"] == expected
        assert not result["truncated"]
    hit, = service.search_content("original")["hits"]
    assert hit["date"] == "2021-01-01"
