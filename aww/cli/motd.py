import datetime
import json

import click
import rich
from pydantic_ai import Agent
from pydantic_ai.messages import ModelMessagesTypeAdapter
from pydantic_ai.models import Model
from rich.markdown import Markdown

from aww.cli import main
from aww.config import Settings
from aww.deps import ChatDeps
from aww.integrations import (
    CalendarProvider,
    DayflowProvider,
    IntegrationError,
    RemindersProvider,
    create_calendar_provider,
    create_dayflow_provider,
    create_reminders_provider,
    format_calendar_events,
    format_dayflow_timeline,
    format_dayflow_weekly,
    format_reminders,
)
from aww.motd_filters import filter_tasks, journal_questions, split_retro_questions
from aww.obsidian import Level, extract_wiki_links
from aww.prompts import select_prompt_template
from aww.retro_gen import METRIC_FORMATTERS
from aww.tools import FOLLOW_LINKS_PROMPT, read_pages_tool


def get_motd_agent(
    llm_model: Model,
    prompt: str,
    follow_links: bool = False,
) -> Agent:
    """Build the MOTD agent, optionally with tools to follow [[wiki links]]."""
    if follow_links:
        return Agent(
            model=llm_model,
            system_prompt=prompt + FOLLOW_LINKS_PROMPT,
            deps_type=ChatDeps,
            tools=[read_pages_tool],
        )
    return Agent(model=llm_model, system_prompt=prompt)


def rewrite_yesterday_retrospective(content: str, llm_model: Model) -> str:
    """
    Rewrite yesterday's retrospective so relative references remain anchored in the past.
    """
    prompt = select_prompt_template(["motd_rewrite_yesterday.md"]).render()
    agent = Agent(model=llm_model, system_prompt=prompt, output_type=str)
    response = agent.run_sync([content])
    return response.output


def get_motd_context(
    vault,
    llm_model: Model | None = None,
    daily: bool = True,
    yesterday: bool = True,
    weekly: bool = True,
    memory: bool = True,
    ignored_headers: list[str] | None = None,
    calendar_provider: CalendarProvider | None = None,
    reminders_provider: RemindersProvider | None = None,
    dayflow_provider: DayflowProvider | None = None,
    target_date: datetime.date | None = None,
) -> list[str]:
    """
    Gather context for the MOTD prompt.
    """
    today = target_date or datetime.date.today()
    context = []
    # None until today's note turns out to have its own self-reflection questions.
    open_questions: list[str] | None = None
    if daily:
        daily_notes = vault.page(today, Level.daily)
        if daily_notes:
            daily_content = daily_notes.content(ignored_headers=ignored_headers)
            open_questions = journal_questions(daily_content)
            context.append("=== DAILY NOTES ===\n" + filter_tasks(daily_content, today))
            if fm := daily_notes.frontmatter():
                metrics = []
                for key, fmt in METRIC_FORMATTERS.items():
                    if (value := fm.get(key)) is not None:
                        metrics.append(fmt.format(value))
                if metrics:
                    context.append("=== TODAY'S METRICS ===\n" + "\n".join(metrics))
    if yesterday:
        yesterday_retro = vault.retrospective_page(
            today - datetime.timedelta(days=1), Level.daily
        )
        if yesterday_retro:
            # Questions copied to today's note supersede the retrospective's: they
            # are often reworded there, so an answered one can't be matched back.
            yesterday_content, retro_questions = split_retro_questions(
                yesterday_retro.content()
            )
            if open_questions is None:
                open_questions = retro_questions
            if llm_model is not None:
                yesterday_content = rewrite_yesterday_retrospective(
                    yesterday_content, llm_model
                )
            context.append("=== YESTERDAY RETROSPECTIVE ===\n" + yesterday_content)
    if weekly:
        weekly_retro = vault.retrospective_page(today, Level.weekly)
        if weekly_retro:
            context.append("=== WEEKLY RETROSPECTIVE ===\n" + weekly_retro.content())

        weekly_note = vault.page(today, Level.weekly)
        if weekly_note:
            if goals := weekly_note.section("Weekly Goals"):
                context.append("=== WEEKLY GOALS ===\n" + filter_tasks(goals, today))
    if open_questions:
        context.append(
            "=== OPEN QUESTIONS ===\n" + "\n".join(f"- {q}" for q in open_questions)
        )
    if memory:
        scratchpad = vault.page_by_name("aww-scratchpad")
        if scratchpad:
            context.append("=== AGENT MEMORIES ===\n" + scratchpad.content())
    if calendar_provider is not None:
        try:
            events = calendar_provider.get_events(today)
        except IntegrationError as exc:
            click.echo(f"Warning: could not fetch calendar events: {exc}", err=True)
        else:
            if formatted := format_calendar_events(events):
                context.append("=== TODAY'S CALENDAR ===\n" + formatted)
    if reminders_provider is not None:
        try:
            reminders = reminders_provider.get_reminders(today)
        except IntegrationError as exc:
            click.echo(f"Warning: could not fetch reminders: {exc}", err=True)
        else:
            if formatted := format_reminders(reminders):
                context.append("=== TODAY'S REMINDERS ===\n" + formatted)
    if dayflow_provider is not None:
        try:
            today_cards = dayflow_provider.get_timeline(today)
        except IntegrationError as exc:
            click.echo(f"Warning: could not fetch Dayflow timeline: {exc}", err=True)
        else:
            if formatted := format_dayflow_timeline(today_cards):
                context.append("=== TODAY'S DAYFLOW ===\n" + formatted)
        if yesterday:
            try:
                yesterday_cards = dayflow_provider.get_timeline(
                    today - datetime.timedelta(days=1)
                )
            except IntegrationError as exc:
                click.echo(
                    f"Warning: could not fetch yesterday's Dayflow timeline: {exc}",
                    err=True,
                )
            else:
                if formatted := format_dayflow_timeline(yesterday_cards):
                    context.append("=== YESTERDAY'S DAYFLOW ===\n" + formatted)
        if weekly:
            try:
                weekly_summary = dayflow_provider.get_weekly(today)
            except IntegrationError as exc:
                click.echo(
                    f"Warning: could not fetch Dayflow weekly summary: {exc}",
                    err=True,
                )
            else:
                if formatted := format_dayflow_weekly(weekly_summary):
                    context.append("=== WEEKLY DAYFLOW ===\n" + formatted)
    return context


@main.command()
@click.option("--output-file", type=click.Path(), help="File to write the output to.")
@click.option("-d", "--daily", is_flag=True, help="Include daily note.")
@click.option(
    "-y", "--yesterday", is_flag=True, help="Include yesterday retrospective."
)
@click.option("-w", "--weekly", is_flag=True, help="Include weekly retrospective.")
@click.option("-m", "--memory", is_flag=True, help="Use memory (aww-scratchpad) to generate prompt.")
@click.option("-c", "--calendar", is_flag=True, help="Include today's calendar events.")
@click.option("-r", "--reminders", is_flag=True, help="Include today's reminders.")
@click.option("--dayflow", is_flag=True, help="Include Dayflow activity summaries.")
@click.option(
    "--plain-text",
    is_flag=True,
    default=False,
    help="Output plain text instead of markdown.",
)
@click.option(
    "-v", "--verbose", is_flag=True, default=False, help="Show verbose output (prints user prompt)."
)
@click.option(
    "--debug",
    is_flag=True,
    default=False,
    help="Print the full LLM message history used to generate the MOTD.",
)
@click.pass_context
def motd(
    ctx,
    output_file,
    plain_text,
    daily,
    yesterday,
    weekly,
    memory,
    calendar,
    reminders,
    dayflow,
    verbose,
    debug,
):
    """Show a motivational message of the day."""
    vault = ctx.obj["vault"]
    llm_model = ctx.obj["llm_model"]
    settings = ctx.obj.get("settings") or Settings()

    hour = datetime.datetime.now().hour
    part_of_day = "full"
    if hour in range(0, 4) or hour in range(21, 24):
        part_of_day = "night"
    elif hour in range(4, 7):
        part_of_day = "early_morning"
    elif hour in range(7, 12):
        part_of_day = "morning"
    elif hour in range(12, 15):
        part_of_day = "afternoon"
    elif hour in range(15, 18):
        part_of_day = "early_evening"
    elif hour in range(18, 21):
        part_of_day = "evening"

    prompt = select_prompt_template([f"motd.{part_of_day}.md", "motd.md"]).render()

    agent = get_motd_agent(llm_model, prompt, follow_links=settings.follow_links)

    calendar_provider = None
    if calendar:
        try:
            calendar_provider = create_calendar_provider(settings.calendar)
        except IntegrationError as exc:
            click.echo(f"Warning: could not initialize calendar provider: {exc}", err=True)
        else:
            if calendar_provider is None:
                click.echo(
                    "Warning: --calendar requested, but no calendar provider is configured in aww.toml.",
                    err=True,
                )

    reminders_provider = None
    if reminders:
        try:
            reminders_provider = create_reminders_provider(settings.reminders)
        except IntegrationError as exc:
            click.echo(f"Warning: could not initialize reminders provider: {exc}", err=True)
        else:
            if reminders_provider is None:
                click.echo(
                    "Warning: --reminders requested, but no reminders provider is configured in aww.toml.",
                    err=True,
                )

    dayflow_provider = None
    if dayflow:
        try:
            dayflow_provider = create_dayflow_provider(settings.dayflow)
        except IntegrationError as exc:
            click.echo(f"Warning: could not initialize dayflow provider: {exc}", err=True)
        else:
            if dayflow_provider is None:
                click.echo(
                    "Warning: --dayflow requested, but no dayflow provider is configured in aww.toml.",
                    err=True,
                )

    user_prompt = get_motd_context(
        vault,
        llm_model=llm_model,
        daily=daily,
        yesterday=yesterday,
        weekly=weekly,
        memory=memory,
        ignored_headers=settings.ignored_journal_headers,
        calendar_provider=calendar_provider,
        reminders_provider=reminders_provider,
        dayflow_provider=dayflow_provider,
    )

    user_prompt.append(
        f"Today, it is {datetime.datetime.now().strftime('%A %B %d %Y at %H:%M')}"
    )

    if settings.follow_links:
        if links := extract_wiki_links("\n".join(user_prompt)):
            linked = ", ".join(f"[[{name}]]" for name in links)
            user_prompt.append(
                f"Linked pages referenced in the input: {linked}. "
                "Use the read_pages tool to read the relevant ones before writing your output."
            )

    user_prompt.append("Write an impactful Message Of The Day (MOTD)")

    if verbose:
        for part in user_prompt:
            rich.print(part)

    if settings.follow_links:
        response = agent.run_sync(user_prompt, deps=ChatDeps(vault=vault))
    else:
        response = agent.run_sync(user_prompt)
    if debug:
        rich.print_json(
            data=json.loads(
                ModelMessagesTypeAdapter.dump_json(response.all_messages()).decode(
                    "utf-8"
                )
            )
        )
    if plain_text:
        print(response.output)
    else:
        rich.print(Markdown(response.output))

    if output_file:
        with open(output_file, "w") as f:
            f.write(response.output)
