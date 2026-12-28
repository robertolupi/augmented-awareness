"""Obsidian Tasks date markers shared by local readers and the MOTD."""

import re
from datetime import date

# Symbols of the Obsidian Tasks plugin (emoji format), including the alternates
# it accepts when reading. Each may be followed by a variation selector.
DATE_PATTERN = r"\ufe0f?\s*(\d{4}-\d{2}-\d{2})"
START_RE = re.compile("🛫" + DATE_PATTERN)
SCHEDULED_RE = re.compile("[⏳⌛]" + DATE_PATTERN)
DUE_RE = re.compile("[📅📆🗓]" + DATE_PATTERN)


def find_date(regex: re.Pattern, text: str) -> date | None:
    if m := regex.search(text):
        try:
            return date.fromisoformat(m.group(1))
        except ValueError:
            return None
    return None
