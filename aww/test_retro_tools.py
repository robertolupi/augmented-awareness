from datetime import date
from pathlib import Path
from types import SimpleNamespace

import pytest
from pydantic_ai.models.test import TestModel

from aww import retro_tools as tools
from aww.obsidian import Level, Vault
from aww.retro import Selection
from aww.retro_gen import RecursiveGenerator


@pytest.fixture
def ctx(tmp_path):
    vault = Vault(tmp_path, "logs", "reviews", "queries")
    dates = Selection(vault, date(2025, 1, 1), Level.weekly).dates
    return SimpleNamespace(deps=tools.RetroContext(
        vault, Level.weekly, dates, ["Projects/Alpha"], ["Hidden"], "Events"
    ))


def write(page, text):
    page.path.parent.mkdir(parents=True, exist_ok=True)
    page.path.write_text(text)


def test_period_tool_registration(ctx, monkeypatch):
    monkeypatch.setenv("AWW_RETRO_TOOLS", "true")
    sel = Selection(ctx.deps.vault, date(2025, 1, 1), Level.weekly)
    generator = RecursiveGenerator(TestModel(), sel)
    assert "wiki links" not in generator.prompts[Level.daily]
    assert "Search existing vault pages" in generator.prompts[Level.daily]
    for agent in generator.agents.values():
        assert set(agent._function_toolset.tools) == {
            "read_pages_tool", "search_pages",
            "get_goals", "get_previous_retro", "read_tasks", "get_busy_summary", "aggregate_metrics"
        }


def test_dated_evidence(ctx):
    vault = ctx.deps.vault
    write(vault.page(date(2024, 12, 30), Level.daily),
          "---\nstress: 0\n---\n- [x] Done\n## Events\n23:45 - 00:15 late\n11:00 open\n"
          "## Hidden\n- [ ] Secret\n")
    write(vault.page(date(2025, 1, 1), Level.daily), "---\nstress: 6\n---\n- [ ] Pending")
    write(vault.page(date(2025, 1, 6), Level.daily), "---\nstress: 9\n---\n- [x] Future")
    tasks = tools.read_tasks(ctx)
    assert "1/2 checked" in tasks and "Secret" not in tasks and "Future" not in tasks
    assert "1 closed events, 30 logged minutes" in tools.get_busy_summary(ctx)
    assert "2/7 days, mean 3.00" in tools.aggregate_metrics(ctx, "stress")
    assert "No numeric" in tools.aggregate_metrics(ctx, "absent")


def test_cross_year_plans_and_previous_week(ctx):
    vault = ctx.deps.vault
    for d in (date(2024, 12, 30), date(2025, 1, 1)):
        write(vault.page(d, Level.monthly), "## Monthly Goals\nplan\n## Retrospective\nLater outcome")
    write(vault.retrospective_page(date(2024, 12, 23), Level.weekly), "previous")
    assert tools.get_goals(ctx).count("plan") == 2
    assert "Later outcome" not in tools.get_goals(ctx)
    assert "previous" in tools.get_previous_retro(ctx)


def test_scope_and_aliases(ctx):
    root = ctx.deps.vault.path
    (root / "Projects").mkdir()
    (root / "Projects/Alpha.md").write_text("Background\n# Hidden\nSecret")
    (root / "Unlinked.md").write_text("Secret")
    assert tools.linked_pages("[[Projects/Alpha|A]]") == ctx.deps.links
    result = tools.read_pages_tool(ctx, ["[[Projects/Alpha|A]]", "Unlinked"])
    assert "Background" in result and "Secret" not in result


def test_future_section_is_available_only_when_explicit(ctx):
    vault = ctx.deps.vault
    write(vault.page(date(2027, 1, 1), Level.yearly),
          "## Horizons of Focus\n### Priorities\nMusic\n## Review\nSecret")
    write(vault.page(date(2027, 1, 1), Level.daily), "Future entry")
    ctx.deps.links = tools.linked_pages("[[Y2027#Horizons of Focus|Plans]]")
    assert "Music" not in tools.get_goals(ctx)
    text = tools.read_pages_tool(ctx, ["Y2027", "2027-01-01", "Y2027#Review"])
    assert "Music" in text and "Secret" not in text and "Future entry" not in text
    assert ctx.deps.calls[-1]["sources"] == ["logs/2027/Y2027.md#Horizons of Focus"]
    ctx.deps.links = tools.linked_pages("[[2027-01-01]]")
    assert "Future entry" in tools.read_pages_tool(ctx, ctx.deps.links)


@pytest.mark.parametrize("event, expected", [
    ("", "No time logs"), ("10:00 Open", "Only open"), ("10:00 - 10:00 Done", "0 logged minutes")
])
def test_missing_vs_zero(ctx, event, expected):
    write(ctx.deps.vault.page(ctx.deps.dates[0], Level.daily), "## Events\n" + event)
    assert "unknown" in tools.read_tasks(ctx)
    assert expected in tools.get_busy_summary(ctx)


def test_search_pages_finds_wiki_notes_and_allows_reading_them(ctx):
    vault = ctx.deps.vault
    root = vault.path
    (root / "3-resources").mkdir()
    (root / "3-resources/Photography Gear.md").write_text(
        "# Photography Gear\nFujifilm X-T5 and 35mm lens.\n# Hidden\nSecret\n"
    )
    (root / "1-projects").mkdir()
    (root / "1-projects/Unsearched.md").write_text("Unsearched secret")
    (root / ".obsidian").mkdir()
    (root / ".obsidian/Photography.md").write_text("Hidden config")
    write(vault.page(date(2025, 1, 1), Level.daily), "Photography in daily journal")
    write(vault.retrospective_page(date(2025, 1, 1), Level.daily), "Photography in retro")

    result = tools.search_pages(ctx, "Photography")
    assert "[[Photography Gear]] (3-resources/Photography Gear.md)" in result
    assert "Fujifilm X-T5" in result
    assert "Secret" not in result
    assert "Hidden config" not in result
    assert "daily journal" not in result
    assert "in retro" not in result
    assert ctx.deps.calls[-1] == {
        "tool": "search_pages",
        "query": "Photography",
        "sources": ["3-resources/Photography Gear.md"],
    }

    missing = tools.search_pages(ctx, "Nonexistent Topic")
    assert "No existing wiki pages found matching 'Nonexistent Topic'." == missing

    read_result = tools.read_pages_tool(ctx, ["Photography Gear", "Unsearched"])
    assert "Fujifilm X-T5" in read_result
    assert "Secret" not in read_result
    assert "Unsearched secret" not in read_result


def test_read_pages_reports_missing_linked_page(ctx):
    ctx.deps.links = ["Missing Project"]
    result = tools.read_pages_tool(ctx, ["Missing Project"])
    assert "Page does not exist." in result


def test_bundled_review_prompts_match():
    root = Path(__file__).resolve().parents[1]
    for name in ("daily", "weekly", "monthly", "yearly", "retro_context", "sparse"):
        prompt = (root / "aww/prompts" / f"{name}.md").read_text()
        assert prompt == (root / "obsidian-plugin/src/prompts" / f"{name}.md").read_text()
        assert "Cognitive Distortions" not in prompt
    for name in ("daily", "weekly"):
        prompt = (root / "aww/prompts" / f"{name}.md").read_text()
        assert "### Wiki pages worth creating" in prompt
