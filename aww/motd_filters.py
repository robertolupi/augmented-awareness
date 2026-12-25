"""
Deterministic clean-up of the MOTD input: resolve task dates and find the
self-reflection questions that are still open, so the LLM doesn't have to.
"""

import re
from datetime import date

from aww.obsidian import HEADER_RE

# Symbols of the Obsidian Tasks plugin (emoji format), including the alternates
# it accepts when reading. Each may be followed by a variation selector.
_DATE = r"\ufe0f?\s*(\d{4}-\d{2}-\d{2})"
START_RE = re.compile("🛫" + _DATE)
SCHEDULED_RE = re.compile("[⏳⌛]" + _DATE)
DUE_RE = re.compile("[📅📆🗓]" + _DATE)
# Fields that carry nothing useful for the MOTD: created, done and cancelled
# dates, recurrence, on-completion action, id and dependencies.
NOISE_RE = re.compile(
    "[➕✅❌]" + _DATE
    + r"|🔁\ufe0f?\s*[a-zA-Z0-9, !]+"
    + r"|🏁\ufe0f?\s*[a-zA-Z]+"
    + r"|(?:🆔|⛔)\ufe0f?\s*[\w-]+(?:\s*,\s*[\w-]+)*"
)
PRIORITIES = {
    "🔺": "highest priority",
    "⏫": "high priority",
    "🔼": "medium priority",
    "🔽": "low priority",
    "⏬": "lowest priority",
}
PRIORITY_RE = re.compile("([" + "".join(PRIORITIES) + "])\ufe0f?")

OPEN_TASK_RE = re.compile(r"^(\s*)([-*+]|\d+[.)]) \[ \] (.*)$")
QUESTIONS_TITLE_RE = re.compile(r"self\W*reflection\s+questions", re.IGNORECASE)
# An emphasized question in a list item, with an optional answer after it.
QUESTION_RE = re.compile(
    r"^\s*(?:[-*+•]|\d+[.)])\s+(\*\*|__|\*|_)(?P<question>.+?\?)\s*\1(?P<answer>.*)$"
)
BULLET_RE = re.compile(r"^\s*(?:[-*+•]|\d+[.)])\s+")


def _find_date(regex: re.Pattern, text: str) -> date | None:
    if m := regex.search(text):
        try:
            return date.fromisoformat(m.group(1))
        except ValueError:
            return None
    return None


def _format_day(d: date) -> str:
    return f"{d:%A} {d.day} {d:%B}"


def _format_due(due: date, today: date) -> str:
    days = (due - today).days
    if days == 0:
        return "due today"
    if days == 1:
        return "due tomorrow"
    if days < 0:
        return f"overdue since {_format_day(due)}"
    return f"due in {days} days, on {_format_day(due)}"


def _indent(line: str) -> int:
    expanded = line.expandtabs(4)
    return len(expanded) - len(expanded.lstrip())


def filter_tasks(text: str, today: date) -> str:
    """
    Drop open tasks that start or are scheduled after today (with their nested
    lines), and spell out the remaining tasks' due dates and priorities.
    A task that is due by today is always kept.
    """
    out = []
    waiting: list[date] = []
    skip_indent = None
    for line in text.splitlines():
        if skip_indent is not None:
            if line.strip() and _indent(line) > skip_indent:
                continue
            skip_indent = None
        m = OPEN_TASK_RE.match(line)
        if not m:
            out.append(line)
            continue
        indent, bullet, description = m.groups()
        due = _find_date(DUE_RE, description)
        dates = [_find_date(START_RE, description), _find_date(SCHEDULED_RE, description)]
        actionable_from = max((d for d in dates if d), default=None)
        if (
            actionable_from
            and actionable_from > today
            and not (due and due <= today)
        ):
            waiting.append(actionable_from)
            skip_indent = _indent(line)
            continue
        notes = [PRIORITIES[p] for p in PRIORITY_RE.findall(description)]
        if due:
            notes.append(_format_due(due, today))
        for regex in (START_RE, SCHEDULED_RE, DUE_RE, NOISE_RE, PRIORITY_RE):
            description = regex.sub("", description)
        description = " ".join(description.split())
        suffix = f" ({'; '.join(notes)})" if notes else ""
        out.append(f"{indent}{bullet} [ ] {description}{suffix}")
    if waiting:
        noun = "task is" if len(waiting) == 1 else "tasks are"
        out.append(
            f"\n({len(waiting)} other open {noun} not actionable yet; "
            f"the earliest starts on {_format_day(min(waiting))}.)"
        )
    return "\n".join(out)


def _split_sections(text: str, matches) -> tuple[str, str]:
    """Split text into (everything else, body of the sections whose title matches)."""
    rest, body = [], []
    level_found = None
    for line in text.splitlines():
        if m := HEADER_RE.match(line):
            level = len(m.group(1))
            if level_found is None or level <= level_found:
                level_found = level if matches(m.group(2)) else None
                if level_found is not None:
                    continue
        (rest if level_found is None else body).append(line)
    return "\n".join(rest), "\n".join(body)


def journal_questions(text: str) -> list[str] | None:
    """
    Return the unanswered self-reflection questions of a journal page, or None
    if it has none at all, answered or not. They are recognized by their shape (a
    list item with an emphasized question), under any header. Any text after a
    question, on the same line or below it up to the next header, is its answer.
    """
    questions: list[list] = []  # [question, answered]
    in_section = False
    for line in text.splitlines():
        if HEADER_RE.match(line):
            in_section = False
        elif m := QUESTION_RE.match(line):
            questions.append([m["question"].strip(), bool(m["answer"].strip())])
            in_section = True
        elif in_section and re.search(r"\w", line):
            questions[-1][1] = True
    if not questions:
        return None
    return [question for question, answered in questions if not answered]


def split_retro_questions(text: str) -> tuple[str, list[str]]:
    """
    Separate a retrospective from the questions in its reflection section.
    The text is returned unchanged if that section asks nothing.
    """

    def is_reflection(title: str) -> bool:
        return title.strip().lower() == "reflection" or bool(
            QUESTIONS_TITLE_RE.search(title)
        )

    rest, body = _split_sections(text, is_reflection)
    questions = [
        BULLET_RE.sub("", line).strip() for line in body.splitlines() if "?" in line
    ]
    if not questions:
        return text, []
    return rest, questions
