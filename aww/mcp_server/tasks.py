"""Read checkboxes in scoped, original daily notes by note date."""

import re
from datetime import date
from typing import Literal

from aww.task_markers import DATE_PATTERN, DUE_RE, SCHEDULED_RE, START_RE, find_date

from .notes import headings, markdown_lines
from .retrieval import Retrieval, entry_path

Status = Literal["open", "done", "all"]
CHECKBOX = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+\[([ xX])\]\s+(.+)$")
TAG = re.compile(r"(?<![\w/])#([\w/-]+)")
MARKERS = {
    "created": re.compile("➕" + DATE_PATTERN),
    "start": START_RE,
    "scheduled": SCHEDULED_RE,
    "due": DUE_RE,
    "done": re.compile("✅" + DATE_PATTERN),
    "cancelled": re.compile("❌" + DATE_PATTERN),
}


def checkboxes(lines: list[str], status: Status, tag: str | None):
    titles = {i: title for i, _, title in headings(lines)}
    heading = None
    for index, line in markdown_lines(lines):
        if index in titles:
            heading = titles[index]
        match = CHECKBOX.match(line)
        if not match:
            continue
        state = "open" if match[1] == " " else "done"
        if status != "all" and status != state:
            continue
        if tag and not any(value.casefold() == tag for value in TAG.findall(match[2])):
            continue
        markers = {
            name: value.isoformat() for name, pattern in MARKERS.items()
            if (value := find_date(pattern, match[2]))
        }
        yield index + 1, heading, state, markers, line.rstrip("\r\n")


def note_tasks(service: Retrieval, start: date, end: date, tag: str | None = None,
               status: Status = "open", cursor: str | None = None) -> dict:
    if end < start or (end - start).days >= service.max_days:
        return {"status": "invalid_range", "max_days": service.max_days}
    if not service.accessible(service.journal):
        return {"status": "stale" if cursor else "denied"}
    if tag is not None:
        tag = tag.strip().removeprefix("#").casefold()
        if not re.fullmatch(r"[\w/-]+", tag):
            return {"status": "invalid_tag"}

    scope = dict(start=start.isoformat(), end=end.isoformat(), tag=tag, status=status)
    paths = [
        entry_path(service.journal, date.fromordinal(day), "journal", "daily")
        for day in range(start.toordinal(), end.toordinal() + 1)
    ]
    allowed = [path for path in paths if service.notes.permitted(path)]
    if not allowed:
        return {"status": "denied"}
    snapshot = service.fingerprint(("tasks", scope), allowed)

    def continuation(index, number):
        token = service.fingerprint((snapshot, index, number), [])
        return f"{token}:{index}:{number}"

    position = (0, 0)
    if cursor is not None:
        try:
            _, page, line = cursor.split(":")
            position = (int(page), int(line))
            if cursor != continuation(*position) or not 0 <= position[0] < len(paths) or position[1] < 1:
                return {"status": "stale"}
        except ValueError:
            return {"status": "stale"}

    tasks = []
    missing = []
    result = dict(scope=scope, tasks=tasks, missing_dates=missing, truncated=False,
                  denied_count=0, unavailable_count=0)
    remaining = service.notes.limit
    for index in range(position[0], len(paths)):
        path = paths[index]
        if not service.notes.permitted(path):
            result["denied_count"] += 1
            continue
        try:
            lines = service.notes.load(path)
        except FileNotFoundError:
            missing.append(path.stem)
            continue
        except (OSError, UnicodeError):
            result["unavailable_count"] += 1
            continue
        for number, heading, state, markers, text in checkboxes(lines, status, tag):
            if (index, number) < position:
                continue
            if len(tasks) >= service.max_hits or not remaining:
                result.update(status="partial", truncated=True, cursor=continuation(index, number))
                return result
            excerpt = text[:remaining]
            remaining -= len(excerpt)
            tasks.append(dict(
                ref=path.as_posix(), date=path.stem, line=number, source="journal",
                heading=heading[:120] if heading else None, status=state, dates=markers,
                markdown=excerpt, truncated=len(excerpt) < len(text),
            ))
    if result["unavailable_count"] == len(paths):
        result["status"] = "unavailable"
    elif len(missing) == len(paths):
        result["status"] = "missing"
    elif result["unavailable_count"] or result["denied_count"] or missing:
        result["status"] = "partial"
    else:
        result["status"] = "ok" if tasks else "no_matches"
    return result
