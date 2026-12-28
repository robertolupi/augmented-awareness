"""Local date and literal Markdown retrieval for the reflection profile."""

import hashlib
import re
from datetime import date
from pathlib import Path
from typing import Literal

from .notes import NoteReader, headings, relative_ref

Source = Literal["journal", "retrospective"]
Period = Literal["daily", "weekly", "monthly", "yearly"]
Scope = Literal["journal", "retrospectives", "vault"]


def entry_path(folder: Path, day: date, source: Source, period: Period) -> Path:
    year, week, _ = day.isocalendar()
    prefix = "r" if source == "retrospective" else ""
    year_text = f"{day.year:04}"
    if period == "weekly":
        return folder / f"{year:04}/weeks/{prefix}{year:04}-W{week:02}.md"
    if period == "monthly":
        return folder / f"{year_text}/months/{prefix}{day.isoformat()[:7]}.md"
    if period == "yearly":
        return folder / f"{year_text}/{prefix or 'Y'}{year_text}.md"
    return folder / f"{year_text}/{day.month:02}/{prefix}{day.isoformat()}.md"


def note_date(path: Path) -> date | None:
    stem = path.stem.removeprefix("r")
    if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", stem):
        return None
    try:
        return date.fromisoformat(stem)
    except ValueError:
        return None


class Retrieval:
    def __init__(self, notes: NoteReader, journal="journal", retrospectives="retrospectives",
                 max_days=7, max_hits=10):
        self.notes = notes
        self.journal = relative_ref(journal)
        self.retrospectives = relative_ref(retrospectives)
        self.max_days = max_days
        self.max_hits = max_hits

    def fingerprint(self, query: tuple, paths: list[Path]) -> str:
        # Bind continuations to the current policy and file revisions without
        # putting queries, absolute paths or note contents in the cursor.
        policy = (self.notes.root, self.notes.allowed, self.notes.excluded,
                  self.notes.limit, self.journal, self.retrospectives, self.max_days, self.max_hits)
        digest = hashlib.sha256(repr((query, policy)).encode())
        for path in paths:
            try:
                info = (self.notes.root / path).lstat()
                revision = (info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)
            except OSError:
                revision = None
            digest.update(repr((path, revision)).encode())
        return digest.hexdigest()

    def read_journal(self, start: date, end: date, source: Source = "journal",
                     period: Period = "daily", cursor: str | None = None) -> dict:
        if end < start:
            return {"status": "invalid_range"}
        folder = self.journal if source == "journal" else self.retrospectives
        if not self.accessible(folder):
            return {"status": "stale" if cursor is not None else "denied"}
        scope = dict(start=start.isoformat(), end=end.isoformat(), source=source, period=period)
        day = start
        line, offset = 1, 0
        if cursor is not None:
            try:
                key, raw_day, raw_line, raw_offset = cursor.split(":")
                day = date.fromisoformat(raw_day)
                line, offset = int(raw_line), int(raw_offset)
                if not start <= day <= end or line < 1 or offset < 0:
                    raise ValueError
            except ValueError:
                return {"status": "stale"}
            path = entry_path(folder, day, source, period)
            if key != self.journal_key(scope, path, day, line, offset):
                return {"status": "stale"}

        entries, missing = [], []
        result = dict(scope=scope, entries=entries, missing_dates=missing, truncated=False)
        remaining = self.notes.limit
        previous = None
        for ordinal in range(day.toordinal(), end.toordinal() + 1):
            current = date.fromordinal(ordinal)
            path = entry_path(folder, current, source, period)
            if path == previous:
                continue
            if (current - day).days >= self.max_days or not remaining:
                key = self.journal_key(scope, path, current, line, offset)
                result.update(truncated=True, cursor=f"{key}:{current}:{line}:{offset}")
                break

            note = self.notes.read(path.as_posix(), start_line=line, start_offset=offset, limit=remaining)
            previous = path
            line, offset = 1, 0
            if note["status"] == "missing":
                missing.append(current.isoformat())
                continue
            note.update(source=source, period=period, date=current.isoformat())
            entries.append(note)
            remaining -= len(note.get("markdown", ""))
            if resume := note.pop("next", None):
                line, offset = resume["start_line"], resume["start_offset"]
                key = self.journal_key(scope, path, current, line, offset)
                result.update(truncated=True, cursor=f"{key}:{current}:{line}:{offset}")
                break

        statuses = {entry["status"] for entry in entries}
        if result["truncated"]:
            result["status"] = "partial"
        elif not entries:
            result["status"] = "missing"
        elif statuses <= {"ok", "empty"}:
            result["status"] = "partial" if missing else "ok"
        elif len(statuses) == 1 and not missing:
            result["status"] = statuses.pop()
        else:
            result["status"] = "partial"
        return result

    def journal_key(self, scope, path, day, line, offset):
        paths = [path] if self.notes.permitted(path) else []
        return self.fingerprint((scope, day, line, offset), paths)

    def accessible(self, folder: Path) -> bool:
        return not self.notes.excluded_path(folder) and (
            self.notes.permitted(folder) or any(root.is_relative_to(folder) for root in self.notes.allowed)
        )

    def search_content(self, query: str, scope: Scope = "journal", start: date | None = None,
                       end: date | None = None, limit: int | None = None,
                       cursor: str | None = None, mode: Literal["literal"] = "literal") -> dict:
        if mode != "literal":
            return {"status": "unsupported_mode"}
        if len(query) > self.notes.limit:
            return {"status": "query_too_long"}
        if not query.strip() or "\n" in query or "\r" in query:
            return {"status": "invalid_query"}
        if start and end and start > end:
            return {"status": "invalid_range"}
        if limit is not None and limit < 1:
            return {"status": "invalid_limit"}
        folder = {"journal": self.journal, "retrospectives": self.retrospectives,
                  "vault": Path(".")}[scope]
        if not self.accessible(folder):
            return {"status": "stale" if cursor is not None else "denied"}
        hits = []
        result = dict(backend="literal", scope=scope, hits=hits, truncated=False,
                      start=start.isoformat() if start else None, end=end.isoformat() if end else None)
        failures = 0

        def failed(error):
            nonlocal failures
            failures += 1

        paths = []
        for path in self.notes.markdown_files(folder, on_error=failed):
            if (self.notes.root / path).is_symlink():
                continue
            day = note_date(path)
            if scope == "journal" and (not day or path != entry_path(folder, day, "journal", "daily")):
                continue
            if (start and (not day or day < start)) or (end and (not day or day > end)):
                continue
            paths.append(path)
        paths.sort()
        count = min(limit or self.max_hits, self.max_hits)
        snapshot = self.fingerprint((query, scope, start, end, count, mode), paths)

        def continuation(index, number):
            return self.fingerprint((snapshot, index, number), [])[:32] + f":{index}:{number}"
        position = (0, 0)
        if cursor is not None:
            try:
                _, page, line = cursor.split(":")
                position = (int(page), int(line))
                if cursor != continuation(*position) or not 0 <= position[0] < len(paths) or position[1] < 1:
                    raise ValueError
            except ValueError:
                return {"status": "stale"}

        remaining = self.notes.limit
        pattern = re.compile(re.escape(query), re.IGNORECASE)
        for index in range(position[0], len(paths)):
            path = paths[index]
            try:
                lines = self.notes.load(path)
            except (OSError, UnicodeError):
                failures += 1
                continue
            heading = None
            titles = iter(headings(lines))
            title = next(titles, None)
            for number, line in enumerate(lines, 1):
                if title and title[0] == number - 1:
                    heading = title[2]
                    title = next(titles, None)
                if (index, number) < position:
                    continue
                match = pattern.search(line)
                if not match:
                    continue
                if len(hits) >= count or remaining < len(query):
                    result.update(truncated=True, cursor=continuation(index, number))
                    break
                width = min(remaining, max(500, len(query)))
                left = max(0, match.start() - max(0, width - len(query)) // 2)
                excerpt = line[left:left + width]
                remaining -= len(excerpt)
                kind = "note"
                if path.is_relative_to(self.retrospectives):
                    kind = "retrospective"
                elif path.is_relative_to(self.journal):
                    kind = "journal"
                day = note_date(path)
                hits.append(dict(
                    source=kind, ref=path.as_posix(), date=day.isoformat() if day else None,
                    heading=heading[:120] if heading else None, start_line=number, end_line=number,
                    start_offset=left, excerpt=excerpt, truncated=bool(left or len(excerpt) < len(line)),
                ))
            if result["truncated"]:
                break
        result["unavailable_count"] = failures
        if failures and not hits:
            result["status"] = "unavailable"
        elif failures or result["truncated"]:
            result["status"] = "partial"
        else:
            result["status"] = "ok" if hits else "no_matches"
        return result
