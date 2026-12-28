"""Profile-scoped Markdown reads. No model or indexing dependencies."""

import os
import re
import stat
from contextlib import ExitStack
from datetime import date
from pathlib import Path


def relative_ref(value: str) -> Path:
    path = Path(value)
    if not value or path.is_absolute() or ".." in path.parts or "\x00" in value:
        raise ValueError("Expected a vault-relative reference")
    return path


def markdown_lines(lines: list[str]):
    """Skip fenced examples and preserve original zero-based positions."""
    fence = None
    for index, line in enumerate(lines):
        if fence:
            if re.fullmatch(r" {0,3}" + fence + r"[ \t]*", line.rstrip("\r\n")):
                fence = None
            continue
        if match := re.match(r" {0,3}(`{3,}|~{3,})", line):
            marker = match[1]
            fence = marker[0] + "{" + str(len(marker)) + ",}"
        else:
            yield index, line


def headings(lines: list[str]):
    """Yield zero-based ATX heading positions outside fenced examples."""
    for index, line in markdown_lines(lines):
        if match := re.match(r" {0,3}(#{1,6})[ \t]+(.+)", line):
            yield index, len(match[1]), re.sub(r"[ \t]+#+$", "", match[2].strip())


def section(lines: list[str], heading: str) -> tuple[int, int] | None:
    start = None
    depth = 0
    for index, level, title in headings(lines):
        if start is not None and level <= depth:
            return start, index
        if start is None and title.casefold() == heading.strip().casefold():
            start, depth = index, level
    return (start, len(lines)) if start is not None else None


class NoteReader:
    def __init__(self, root: Path, allowed: list[str], excluded: list[str], limit: int):
        self.root = root.resolve(strict=True)
        if not self.root.is_dir():
            raise ValueError("Invalid vault")
        self.allowed = [relative_ref(folder) for folder in allowed]
        self.excluded = [relative_ref(folder) for folder in excluded]
        self.limit = limit

    def excluded_path(self, path: Path) -> bool:
        return any(path.is_relative_to(folder) for folder in self.excluded)

    def permitted(self, path: Path) -> bool:
        return not self.excluded_path(path) and any(
            path.is_relative_to(folder) for folder in self.allowed
        )

    def markdown_files(self, scope: Path = Path("."), on_error=None):
        """Prune inaccessible trees before listing notes, even for basename lookups."""
        if not self.allowed or self.excluded_path(Path(".")):
            return
        for directory, folders, files in self.root.walk(on_error=on_error):
            parent = directory.relative_to(self.root)
            for folder in folders.copy():
                child = parent / folder
                if self.excluded_path(child) or not (
                    child.is_relative_to(scope) or scope.is_relative_to(child)
                ) or not (
                    self.permitted(child) or any(root.is_relative_to(child) for root in self.allowed)
                ):
                    folders.remove(folder)
            for name in files:
                path = parent / name
                if name.endswith(".md") and path.is_relative_to(scope) and self.permitted(path):
                    yield path

    def candidates(self, name: str) -> list[str]:
        return sorted(
            path.as_posix() for path in self.markdown_files()
            if path.name == name and not (self.root / path).is_symlink()
            and (self.root / path).is_file()
        )

    def load(self, path: Path) -> list[str]:
        # Pin every directory while opening its child. Exact spelling also prevents
        # bypassing folder exclusions on case-insensitive macOS volumes.
        with ExitStack() as stack:
            directory = os.open(self.root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            stack.callback(os.close, directory)
            for part in path.parts[:-1]:
                if part not in os.listdir(directory):
                    raise FileNotFoundError
                directory = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=directory)
                stack.callback(os.close, directory)
            flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
            fd = os.open(path.name, flags, dir_fd=directory)
            with os.fdopen(fd, "r", encoding="utf-8-sig") as stream:
                if not stat.S_ISREG(os.fstat(fd).st_mode):
                    raise PermissionError
                return stream.readlines()

    def read(
        self, ref: str, heading: str | None = None, start_line: int = 1,
        end_line: int | None = None, start_offset: int = 0, *, limit: int | None = None,
    ) -> dict:
        if start_offset < 0 or start_line < 1 or (end_line is not None and end_line < start_line):
            return {"status": "invalid_range"}
        if heading is not None and (not heading.strip() or start_offset or start_line != 1 or end_line is not None):
            return {"status": "invalid_heading_or_range"}
        try:
            path = relative_ref(ref)
        except ValueError:
            return {"status": "denied"}
        if not path.name:
            return {"status": "denied"}
        if not path.name.endswith(".md"):
            path = path.with_name(path.name + ".md")
        try:
            if len(path.parts) == 1:
                matches = self.candidates(path.name)
                if not matches:
                    return {"status": "missing"}
                if len(matches) > 1:
                    return {"status": "ambiguous", "candidates": matches[:10],
                            "truncated": len(matches) > 10}
                path = Path(matches[0])
            if not self.permitted(path):
                return {"status": "denied"}
            lines = self.load(path)
        except FileNotFoundError:
            return {"status": "missing"}
        except PermissionError:
            return {"status": "denied"}
        except (OSError, UnicodeError):
            return {"status": "unavailable"}

        result = {"source": "vault", "ref": path.as_posix(), "truncated": False}
        try:
            result["date"] = date.fromisoformat(path.stem).isoformat()
        except ValueError:
            pass
        if not lines:
            return dict(result, status="empty", markdown="")
        if heading:
            bounds = section(lines, heading)
            if bounds is None:
                return dict(result, status="heading_not_found")
            first, stop = bounds
        else:
            first, stop = start_line - 1, min(end_line or len(lines), len(lines))
        if first >= stop or start_offset >= len(lines[first]):
            return dict(result, status="out_of_range")

        last = first
        chunks = []
        remaining = min(limit, self.limit) if limit is not None else self.limit
        offset = start_offset
        while last < stop and remaining:
            line = lines[last]
            chunk = line[offset:offset + remaining]
            chunks.append(chunk)
            remaining -= len(chunk)
            offset += len(chunk)
            if offset < len(line):
                break
            last += 1
            offset = 0

        if last < stop:
            result["truncated"] = True
            result["next"] = {
                "ref": result["ref"],
                "start_line": last + 1,
                "start_offset": offset,
                "end_line": stop,
            }
        return dict(
            result,
            status="partial" if last < stop else "ok",
            start_line=first + 1,
            start_offset=start_offset,
            end_line=last + bool(offset),
            markdown="".join(chunks),
        )
