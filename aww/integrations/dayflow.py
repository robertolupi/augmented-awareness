from __future__ import annotations

import datetime
import json
import subprocess
from typing import Any

from aww.integration_config import DayflowCLIConfig
from aww.integrations.base import (
    DayflowCard,
    DayflowCategoryTotal,
    DayflowWeeklySummary,
    IntegrationError,
)
from aww.integrations.formatters import _clean_text


def _parse_iso_datetime(value: Any) -> datetime.datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        return datetime.datetime.fromisoformat(value)
    except ValueError:
        return None


class DayflowCLIProvider:
    """Fetches daily timeline cards and weekly totals via the `dayflow` CLI."""

    def __init__(self, config: DayflowCLIConfig):
        self.config = config

    def _excluded_categories(self) -> set[str]:
        return {c.strip().lower() for c in self.config.exclude_categories if c.strip()}

    def _run_json(self, args: list[str]) -> dict[str, Any] | None:
        cmd = [self.config.cli_path, *args, "--json"]
        try:
            proc = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=self.config.timeout_seconds,
                check=False,
            )
        except FileNotFoundError as exc:
            raise IntegrationError(
                f"Dayflow CLI not found at '{self.config.cli_path}'."
            ) from exc
        except subprocess.TimeoutExpired as exc:
            raise IntegrationError(
                f"Timed out running Dayflow CLI after {self.config.timeout_seconds}s."
            ) from exc
        except OSError as exc:
            raise IntegrationError(f"Failed to execute Dayflow CLI: {exc}") from exc

        raw = (proc.stdout or "").strip()
        payload: dict[str, Any] | None = None
        if raw:
            try:
                parsed = json.loads(raw)
                if isinstance(parsed, dict):
                    payload = parsed
            except json.JSONDecodeError:
                payload = None

        if proc.returncode != 0:
            if payload and isinstance(payload.get("error"), dict):
                err = payload["error"]
                code = str(err.get("code") or "")
                message = str(err.get("message") or raw)
                if code == "not_found":
                    return None
                raise IntegrationError(f"Dayflow CLI error ({code or proc.returncode}): {message}")
            err_text = (proc.stderr or "").strip() or raw or f"exit code {proc.returncode}"
            raise IntegrationError(f"Dayflow CLI failed: {err_text}")

        if payload is None:
            raise IntegrationError("Dayflow CLI returned invalid JSON output.")
        return payload

    def get_timeline(self, target_date: datetime.date) -> list[DayflowCard]:
        detail_flag = "--detailed" if self.config.detailed else "--summary"
        payload = self._run_json(["timeline", target_date.isoformat(), detail_flag])
        if not payload:
            return []

        raw_cards = payload.get("cards")
        if not isinstance(raw_cards, list):
            return []

        excluded = self._excluded_categories()
        cards: list[DayflowCard] = []
        for item in raw_cards:
            if not isinstance(item, dict):
                continue

            category_raw = item.get("category")
            category = str(category_raw).strip() if category_raw else None
            if category and category.lower() in excluded:
                continue

            start = _parse_iso_datetime(item.get("start"))
            end = _parse_iso_datetime(item.get("end"))
            if start is None or end is None:
                continue

            title = str(item.get("title") or "(Untitled)").strip() or "(Untitled)"
            duration_minutes = int(item.get("duration_minutes") or 0)
            summary = _clean_text(
                str(item.get("summary")) if item.get("summary") is not None else None
            )
            apps: tuple[str, ...] = ()
            if self.config.include_apps and isinstance(item.get("apps"), list):
                apps = tuple(str(a).strip() for a in item["apps"] if str(a).strip())

            cards.append(
                DayflowCard(
                    title=title,
                    start=start,
                    end=end,
                    duration_minutes=duration_minutes,
                    category=category,
                    summary=summary,
                    apps=apps,
                )
            )

        cards.sort(key=lambda c: (c.start, c.title.lower()))
        return cards

    def get_weekly(self, target_date: datetime.date) -> DayflowWeeklySummary | None:
        payload = self._run_json(["weekly", target_date.isoformat()])
        if not payload:
            return None

        week_start = _parse_iso_datetime(payload.get("week_start"))
        week_end = _parse_iso_datetime(payload.get("week_end"))
        if week_start is None or week_end is None:
            return None

        tracked_minutes = int(payload.get("tracked_minutes") or 0)
        focus_minutes = int(payload.get("focus_minutes") or 0)

        excluded = self._excluded_categories()
        categories: list[DayflowCategoryTotal] = []
        for item in payload.get("categories") or []:
            if not isinstance(item, dict):
                continue
            name = str(item.get("name") or "").strip()
            if not name or name.lower() in excluded:
                continue
            minutes = int(item.get("minutes") or 0)
            share = float(item.get("share") or 0.0)
            categories.append(DayflowCategoryTotal(name=name, minutes=minutes, share=share))

        if tracked_minutes == 0 and not categories:
            return None

        return DayflowWeeklySummary(
            week_start=week_start,
            week_end=week_end,
            tracked_minutes=tracked_minutes,
            focus_minutes=focus_minutes,
            categories=tuple(categories),
        )
