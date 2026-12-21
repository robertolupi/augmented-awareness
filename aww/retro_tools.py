"""Read-only evidence for a single retrospective generation."""
import math
import re
from dataclasses import dataclass, field
from datetime import date, timedelta
from functools import cached_property

from pydantic_ai import RunContext

from aww.obsidian import HEADER_RE, TASK_RE, WIKI_LINK_RE, Level, Vault


def link_target(name: str) -> str:
    raw = name.strip().removeprefix("[[").removesuffix("]]").split("|", 1)[0]
    page, _, heading = raw.partition("#")
    page = page.strip().removesuffix(".md")
    return page + ("#" + heading.strip() if heading.strip() else "")


def linked_pages(text: str) -> list[str]:
    """Only direct links in the input authorize reads, including dated targets."""
    names = (link_target(m[1]) for m in WIKI_LINK_RE.finditer(text))
    return list(dict.fromkeys(n for n in names if n and not n.startswith("#")))


def requested_links(pages: list[str], allowed: list[str]) -> list[str]:
    targets = []
    for request in pages[:5]:
        name = link_target(request)
        if name in allowed:
            targets.append(name)
        elif "#" not in name:
            # A bare model request must not widen a section-only link.
            targets.extend(link for link in allowed if link.startswith(name + "#"))
    return list(dict.fromkeys(targets))[:5]


PLAN_HEADING = re.compile(
    r"(?:(?:weekly|monthly|annual|yearly) )?(?:goals(?: and objectives)?|priorities|"
    r"plans?|intentions|important projects|projects and priorities|horizons of focus)",
    re.I,
)


def sections(body: str, heading: str | None = None) -> str:
    """Select a linked heading or planning sections, including their subheadings."""
    selected = []
    depth = 0
    for line in body.splitlines():
        if match := HEADER_RE.match(line):
            level, title = len(match[1]), match[2].strip()
            if depth and level <= depth:
                if heading:
                    break
                depth = 0
            if not depth and (
                title.casefold() == heading.casefold() if heading else PLAN_HEADING.fullmatch(title)
            ):
                depth = level
        if depth:
            selected.append(line)
    return "\n".join(selected).strip()


def bounded(text: str) -> str:
    if len(text) > 8000:
        return text[:8000] + "\n[truncated]"
    return text or "No records available."


@dataclass
class RetroContext:
    vault: Vault
    level: Level
    dates: list[date]
    links: list[str]
    ignored: list[str]
    section: str
    calls: list[dict] = field(default_factory=list, init=False)

    def record(self, tool: str, sources=(), **details):
        paths = [p.path.relative_to(self.vault.path).as_posix()
                 if p.path.is_relative_to(self.vault.path) else p.path.name for p in sources]
        self.calls.append({"tool": tool, "sources": paths, **details})
        return paths

    @cached_property
    def days(self):
        return [(d, page) for d in self.dates if (page := self.vault.page(d, Level.daily))]

    @cached_property
    def bodies(self):
        return [(d, page.content(self.ignored)) for d, page in self.days]


def read_pages_tool(ctx: RunContext[RetroContext], pages: list[str]) -> str:
    """Read up to five directly linked notes or Note#Heading sections, including future plans."""
    deps = ctx.deps
    vault = deps.vault
    targets = requested_links(pages, deps.links)
    names = {t.partition("#")[0] for t in targets}
    sources = deps.record("read_pages", requested=targets.copy())
    output = []
    root = vault.path.resolve()
    for page in vault.walk():
        if not targets:
            break
        if page.name not in names and page.path.relative_to(vault.path).with_suffix("").as_posix() not in names:
            continue
        path = page.path.resolve()
        if not path.is_relative_to(root) or path.suffix != ".md":
            continue
        rel = path.relative_to(root)
        if any(part.startswith(".") for part in rel.parts) or page.path.is_symlink():
            continue
        for target in targets.copy():
            name, _, heading = target.partition("#")
            if name not in (page.name, rel.with_suffix("").as_posix()):
                continue
            targets.remove(target)
            body = page.content(deps.ignored)
            if heading:
                body = sections(body, heading)
            if body:
                sources.append(rel.as_posix() + ("#" + heading if heading else ""))
                output.append(f"# {name}\n{body}")
    return bounded("\n".join(output))


def read_tasks(ctx: RunContext[RetroContext]) -> str:
    """Get dated journal checkboxes and counts for this period, including open tasks."""
    ctx.deps.record("read_tasks", (p for _, p in ctx.deps.days))
    rows = []
    done = 0
    for d, body in ctx.deps.bodies:
        for line in body.splitlines():
            if match := TASK_RE.match(line):
                done += match[1].lower() == "x"
                rows.append(f"{d} {line.strip()}")
    if not rows:
        return "No checkbox data. Task completion is unknown."
    return bounded("\n".join([f"{done}/{len(rows)} checked", *rows]))


def get_goals(ctx: RunContext[RetroContext]) -> str:
    """Read enclosing plans, or the year's own intentions for a yearly review."""
    deps = ctx.deps
    levels = {
        Level.daily: [Level.weekly, Level.monthly, Level.yearly],
        Level.weekly: [Level.monthly, Level.yearly],
        Level.monthly: [Level.yearly],
        Level.yearly: [Level.yearly],
    }[deps.level]
    pages = dict.fromkeys(deps.vault.page(d, level) for level in levels for d in deps.dates)
    plans = {p: text for p in pages if p and (text := sections(p.content(deps.ignored)))}
    deps.record("get_goals", plans)
    return bounded("\n".join(f"# {p.name}\n{text}" for p, text in plans.items()))


def get_previous_retro(ctx: RunContext[RetroContext]) -> str:
    """Read the immediately preceding period at this level, for comparison."""
    deps = ctx.deps
    d = deps.dates[0]
    start = {
        Level.daily: d,
        Level.weekly: d - timedelta(days=d.weekday()),
        Level.monthly: d.replace(day=1),
        Level.yearly: d.replace(month=1, day=1),
    }[deps.level]
    page = deps.vault.retrospective_page(start - timedelta(days=1), deps.level)
    deps.record("get_previous_retro", [page] if page else [])
    return bounded(f"# {page.name}\n{page.content()}" if page else "")


def get_busy_summary(ctx: RunContext[RetroContext]) -> str:
    """Sum closed events by start date. Overlapping entries count separately."""
    deps = ctx.deps
    deps.record("get_busy_summary", (p for _, p in deps.days))
    rows = []
    has_open = False
    total = longest = count = 0
    for d, body in deps.bodies:
        active = False
        minutes = 0
        for line in body.splitlines():
            if heading := re.match(r"^#+\s+(.*)", line):
                if active:
                    break
                active = heading[1].strip() == deps.section
            if active and (m := re.match(r"^([01]\d|2[0-3]):([0-5]\d)\s*-\s*([01]\d|2[0-3]):([0-5]\d)", line)):
                h, a, end, b = map(int, m.groups())
                duration = ((end - h) * 60 + b - a) % 1440
                longest = max(longest, duration)
                count += 1
                minutes += duration
            elif active and re.match(r"^(?:[01]\d|2[0-3]):[0-5]\d", line):
                has_open = True
        if minutes:
            rows.append(f"{d} {minutes}")
            total += minutes
    if not count:
        return "Only open events. Duration unknown." if has_open else "No time logs. Duration unknown."
    return bounded("\n".join([f"{count} closed events, {total} logged minutes, longest {longest} min", *rows]))


def aggregate_metrics(ctx: RunContext[RetroContext], metric: str) -> str:
    """Summarize one numeric daily frontmatter field such as sleep_score or stress."""
    ctx.deps.record("aggregate_metrics", (p for _, p in ctx.deps.days), metric=metric)
    values = []
    for d, page in ctx.deps.days:
        value = page.frontmatter().get(metric)
        if type(value) in (float, int) and math.isfinite(value):
            values.append((d, value))
    if not values:
        return "No numeric observations."
    numbers = [v for _, v in values]
    first, last = values[0], values[-1]
    return (f"{metric}: {len(values)}/{len(ctx.deps.dates)} days, mean {sum(numbers)/len(numbers):.2f}, "
            f"min {min(numbers)}, max {max(numbers)}, first {first[0]} {first[1]}, last {last[0]} {last[1]}")


PERIOD_TOOLS = [read_tasks, get_goals, get_previous_retro, get_busy_summary, aggregate_metrics]
