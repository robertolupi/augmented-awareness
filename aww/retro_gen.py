import asyncio
import hashlib
import logging
import re
from dataclasses import dataclass, replace
from datetime import date, datetime

import click
import yaml
from pydantic_ai import Agent
from pydantic_ai.models import Model
from pydantic_ai.usage import UsageLimits

from aww.config import Settings
from aww.integrations import (
    DayflowProvider,
    IntegrationError,
    format_dayflow_timeline,
    format_dayflow_weekly,
)
from aww.obsidian import Level, Page
from aww.prompts import get_prompt_template
from aww.retro import CachePolicy, Node, Selection
from aww.retro_tools import PERIOD_TOOLS, RetroContext, linked_pages, read_pages_tool, search_pages


def md5(s: str) -> str:
    """Return the MD5 hash of the given string."""
    return hashlib.md5(s.encode("utf-8")).hexdigest()


MARKDOWN_RE = re.compile("```markdown\n(.*?)\n```", re.DOTALL | re.MULTILINE)


@dataclass
class RecursiveResult:
    """Holds the result of a recursive generation, including dates, output, and the associated page."""

    dates: list[date]
    output: str
    page: Page


logger = logging.getLogger(__name__)

# Table-driven approach for extensible frontmatter metrics
METRIC_FORMATTERS = {
    # Table-driven approach for extensible frontmatter metrics
    "stress": "Stress level {} of 10.",
    "kg": "Weight {} kg.",
    "bmi": "Body Mass Index (BMI) {}.",
    "mood": "Mood: {}",
    "meditation": "Meditation: {}",
    "relax": "Relax: {}",
    "career": "Career: {}",
    "social": "Social connections: {}",
    "exercise": "Exercise: {}",
    "sleep_score": "Sleep Score: {} of 100.",
    "vitals_score": "Vitals Score: {} of 100.",
    "activity_score": "Physical Activity Score: {} of 100.",
    "relax_score": "Relax Score: {} of 100.",
    "pushups": "Push-ups: {}",
    "exercise_time": "Exercise Time: {} minutes",
}


async def page_content(node, ignored_journal_headers: list[str] | None = None) -> str:
    """Return the content of a node's page, including formatted frontmatter metrics if present."""
    ignored = ignored_journal_headers if node.level == Level.daily else None
    return format_page_content(node, node.page.content(ignored_headers=ignored))


def has_daily_observations(body: str) -> bool:
    """Ignore empty template headings, separators and the weekly goals embed."""
    return any(
        line.strip() and not re.fullmatch(r"(?:#+\s+.*|-{3,}|!\[\[\d{4}-W\d{2}#Weekly Goals\]\])", line.strip())
        for line in body.splitlines()
    )


def format_page_content(node: Node, body: str) -> str:
    content = [f"Page: [[{node.page.name}]]", body]
    if fm := node.page.frontmatter():
        for key, fmt in METRIC_FORMATTERS.items():
            if (value := fm.get(key)) is not None:
                content.append(fmt.format(value))
    return "\n".join(content)


async def prepare_output(node, result, target_page) -> str:
    """Prepare the output for a recursive generation, extracting markdown and formatting the title."""
    output = result.output.strip()
    if m := MARKDOWN_RE.match(output):
        output = m.group(1)
    if not output.strip():
        raise ValueError("Empty retrospective received.")
    output = output.replace("![[", "[[")
    output_title = f"# {target_page.name}"
    output = output_title + "\n\n" + output
    return output


class RecursiveGenerator:
    """
    Generates content recursively for a set of dates and a given level using an AI agent.
    Handles cache policies, concurrency, and prompt management.
    """

    def __init__(
        self,
        model: Model,
        sel: Selection,
        concurrency_limit: int = 10,
        prompt_prefix: str = "",
        extra_vars: dict = None,
        get_target_page=None,
        dayflow_provider: DayflowProvider | None = None,
    ):
        """
        Initialize the generator with model, selection, and other parameters.
        Loads system prompts and sets up agents for each level.
        """
        self.extra_vars = extra_vars or {}
        self.prompt_prefix = prompt_prefix
        # Default target page is the retro_page from the node
        self.get_target_page = get_target_page or (lambda node: node.retro_page)
        self.dayflow_provider = dayflow_provider

        settings = Settings()
        self.ignored_journal_headers = settings.ignored_journal_headers
        self.follow_links = settings.follow_links
        self.period_tools = settings.retro_tools and not prompt_prefix
        search_tools = self.period_tools or (self.follow_links and not prompt_prefix)
        tools = []
        if self.follow_links or self.period_tools:
            tools.append(read_pages_tool)
        if search_tools:
            tools.append(search_pages)
        if self.period_tools:
            tools.extend(PERIOD_TOOLS)
        self.deps = RetroContext(
            sel.vault, sel.root.level, sel.dates, [], self.ignored_journal_headers, settings.journal_section
        ) if tools else None
        normalized_tags = {}
        for tag, desc in (settings.tags or {}).items():
            normalized_tag = tag.strip().lower().replace(" ", "_")
            if not normalized_tag:
                continue
            normalized_tags[normalized_tag] = (desc or "").strip()

        canonical_tags = sorted(normalized_tags.keys())
        canonical_tags_block_lines = []
        for tag in canonical_tags:
            desc = normalized_tags[tag]
            if desc:
                canonical_tags_block_lines.append(f"- #{tag}: {desc}")
            else:
                canonical_tags_block_lines.append(f"- #{tag}")
        canonical_tags_block = "\n".join(canonical_tags_block_lines)

        self.prompts = {
            l: get_prompt_template(f"{self.prompt_prefix}{l.name}.md").render(
                canonical_tags=canonical_tags,
                canonical_tags_block=canonical_tags_block,
                **self.extra_vars,
            )
            for l in Level
        }
        if tools:
            guidance = get_prompt_template("retro_context.md").render(
                follow_links=self.follow_links,
                search_tools=search_tools,
                period_tools=self.period_tools,
            )
            self.prompts = {level: f"{prompt}\n\n{guidance}" for level, prompt in self.prompts.items()}
        self.agents = {
            level: Agent(model=model, system_prompt=prompt, deps_type=RetroContext, tools=tools)
            for level, prompt in self.prompts.items()
        }
        self.sel = sel
        self.semaphore = asyncio.Semaphore(concurrency_limit)

    async def run(
        self,
        context_levels: list[Level],
        cache_policies: list[CachePolicy],
        gather=asyncio.gather,
    ) -> RecursiveResult | None:
        """
        Run the content generation for the configured selection.
        Applies cache policies and generates the result for the root node.
        """
        for policy in cache_policies:
            self.sel.apply_cache_policy(policy)
        return await self._generate(self.sel.root, set(context_levels), gather)

    async def _generate(
        self, node: Node, context_levels: set[Level], gather=asyncio.gather
    ) -> RecursiveResult | None:
        """
        Recursively generate content for the given node and its sources.
        Returns a RecursiveResult or None if no content is available.
        """
        if node.level == Level.daily and (not node.page or not node.page.path.exists()):
            d = sorted(node.dates)[0] if node.dates else (node.page.name if node.page else "")
            print(f"Missing daily journal file for {d}")
            return None

        target_page = self.get_target_page(node)

        if node.use_cache and target_page and target_page.path.exists():
            return RecursiveResult(
                dates=list(node.dates),
                output=target_page.content(),
                page=target_page,
            )

        sources = list(sorted(node.sources))

        source_results = await gather(
            *[
                self._generate(source, context_levels, gather)
                for source in sources
                if source.level in context_levels
            ]
        )

        source_content = [result.output for result in source_results if result]
        sparse = False
        if node.page:
            ignored = self.ignored_journal_headers if node.level == Level.daily else None
            body = node.page.content(ignored_headers=ignored)
            if node.level == Level.daily and not self.prompt_prefix:
                sparse = not has_daily_observations(body)
            source_content.insert(0, format_page_content(node, body))

        if self.dayflow_provider is not None and node.dates:
            if node.level == Level.daily:
                try:
                    cards = await asyncio.to_thread(
                        self.dayflow_provider.get_timeline, min(node.dates)
                    )
                except IntegrationError as exc:
                    click.echo(f"Warning: could not fetch Dayflow timeline: {exc}", err=True)
                else:
                    if formatted := format_dayflow_timeline(cards):
                        source_content.append("=== DAYFLOW ACTIVITY ===\n" + formatted)
                        sparse = False
            elif node.level == Level.weekly:
                try:
                    weekly_summary = await asyncio.to_thread(
                        self.dayflow_provider.get_weekly, min(node.dates)
                    )
                except IntegrationError as exc:
                    click.echo(
                        f"Warning: could not fetch Dayflow weekly summary: {exc}",
                        err=True,
                    )
                else:
                    if formatted := format_dayflow_weekly(weekly_summary):
                        source_content.append("=== DAYFLOW WEEKLY SUMMARY ===\n" + formatted)

        if not source_content:
            return None

        # The generator's synthetic Page: [[name]] label is not an explicit link.
        links = []
        if self.follow_links or self.period_tools:
            bodies = source_content.copy()
            if node.page:
                bodies[0] = bodies[0].partition("\n")[2]
            links = linked_pages("\n".join(bodies))
        if self.deps:
            source_content.append(f"Review period: {min(node.dates)} to {max(node.dates)}.")
            if links and self.follow_links:
                linked = ", ".join(f"[[{name}]]" for name in links)
                source_content.append(
                    f"Linked pages referenced in the input: {linked}. "
                    "Use read_pages_tool to read the relevant ones before writing your output."
                )

        if sparse:
            source_content.append(get_prompt_template("sparse.md").render())
        agent = self.agents[node.level]
        model_name = agent.model.model_name
        sys_prompt = self.prompts[node.level]

        deps = None
        async with self.semaphore:
            if self.deps is not None:
                deps = replace(self.deps, level=node.level, dates=sorted(node.dates), links=links)
                result = await agent.run(
                    user_prompt=source_content,
                    deps=deps,
                    usage_limits=UsageLimits(request_limit=8, tool_calls_limit=12),
                )
            else:
                result = await agent.run(user_prompt=source_content)

        usage = result.usage
        frontmatter = dict(
            sys_prompt_hash=md5(sys_prompt),
            model_name=model_name,
            ctime=datetime.now().isoformat(),
            user_prompt_hash=md5("\n".join(source_content)),
            request_tokens=usage.input_tokens,
            response_tokens=usage.output_tokens,
            total_tokens=usage.total_tokens,
            details=usage.details,
            requests=usage.requests,
        )

        if deps is not None:
            frontmatter["tool_calls"] = deps.calls
        output = await prepare_output(node, result, target_page)
        await self.save_page(
            target_page, output, sources, context_levels, frontmatter, node.page
        )
        return RecursiveResult(
            dates=list(node.dates), output=output, page=target_page
        )

    @staticmethod
    async def save_page(
        target_page, output, sources, levels, frontmatter, source_page=None
    ):
        """
        Save the generated page to disk, including frontmatter and source references.
        If the file already exists, it will be renamed with a progressive number.
        """
        # ensure parent directory exists
        target_page.path.parent.mkdir(parents=True, exist_ok=True)

        if target_page.path.exists():
            # Find the next available progressive number
            i = 1
            while True:
                new_path = target_page.path.with_suffix(
                    f".{i}{target_page.path.suffix}"
                )
                if not new_path.exists():
                    target_page.path.rename(new_path)
                    break
                i += 1

        logger.info(
            "Writing generated page %s",
            target_page.path,
        )
        with target_page.path.open("w") as fd:
            source_items = []
            if source_page:
                source_items.append(f"[[{source_page.name}]]")
            for n in sources:
                if not n.retro_page:
                    continue
                if n.level in levels:
                    source_items.append(f"[[{n.retro_page.name}]]")

            frontmatter["sources"] = source_items
            fd.write("---\n")
            fd.write(yaml.dump(frontmatter, default_flow_style=False))
            fd.write("---\n")
            fd.write(output)
