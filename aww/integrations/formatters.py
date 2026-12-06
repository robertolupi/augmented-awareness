from __future__ import annotations

import datetime

from aww.integrations.base import CalendarEvent, ReminderItem


def _clean_text(text: str | None, max_length: int | None = None) -> str | None:
    if not text:
        return None
    cleaned = " ".join(text.split())
    if not cleaned:
        return None
    if max_length is not None and len(cleaned) > max_length:
        return cleaned[: max(0, max_length - 1)].rstrip() + "…"
    return cleaned


def format_calendar_events(events: list[CalendarEvent]) -> str:
    """Format calendar events into a concise Markdown list for LLM context."""
    if not events:
        return ""

    lines: list[str] = []
    for event in events:
        if event.all_day:
            prefix = "All day"
        else:
            prefix = f"{event.start.strftime('%H:%M')}–{event.end.strftime('%H:%M')}"

        parts = [f"- {prefix}: {event.title}"]
        if event.calendar_name:
            parts.append(f"[{event.calendar_name}]")
        if location := _clean_text(event.location):
            parts.append(f"({location})")
        lines.append(" ".join(parts))

        if notes := _clean_text(event.notes):
            lines.append(f"  - Notes: {notes}")

    return "\n".join(lines)


def format_reminders(reminders: list[ReminderItem]) -> str:
    """Format reminders into a concise Markdown list for LLM context."""
    if not reminders:
        return ""

    lines: list[str] = []
    for item in reminders:
        tags: list[str] = []
        if item.is_overdue and item.due_date is not None:
            due_str = (
                item.due_date.strftime("%Y-%m-%d %H:%M")
                if isinstance(item.due_date, datetime.datetime)
                else item.due_date.strftime("%Y-%m-%d")
            )
            tags.append(f"[OVERDUE {due_str}]")
        elif isinstance(item.due_date, datetime.datetime):
            tags.append(f"[Due {item.due_date.strftime('%H:%M')}]")
        elif isinstance(item.due_date, datetime.date):
            tags.append("[Due today]")

        prefix = " ".join(tags)
        line = f"- {prefix} {item.title}" if prefix else f"- {item.title}"
        if item.list_name:
            line += f" [{item.list_name}]"
        lines.append(line)

        if notes := _clean_text(item.notes):
            lines.append(f"  - Notes: {notes}")

    return "\n".join(lines)
