"""Helpers shared by the tests of the page build: loading the scripts by path and building sample data without network access."""
from __future__ import annotations

import importlib.util
import sys
from datetime import date, timedelta
from pathlib import Path
from types import ModuleType
from typing import Any

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
FIRST_SUNDAY = date(2025, 12, 7)


def load(name: str) -> ModuleType:
    """Load scripts/<name>.py once and register it, so that `import <name>` inside another script finds it."""
    path = SCRIPTS / f"{name}.py"
    loaded = sys.modules.get(name)
    if loaded is not None and getattr(loaded, "__file__", None) == str(path):
        return loaded

    specification = importlib.util.spec_from_file_location(name, path)
    assert specification is not None and specification.loader is not None
    module = importlib.util.module_from_spec(specification)
    sys.modules[name] = module
    specification.loader.exec_module(module)

    return module


activity = load("activity")


def graph_markup(
    counts: dict[date, int], total: int | None = None, days: int = 365, tooltip: str | None = None, tooltips: bool = True
) -> str:
    """Build the markup of a contribution graph with one cell and one tooltip per day.

    A tooltip text replaces the wording of every tooltip, and tooltips=False leaves the elements out.
    """
    cells, tips = [], []
    for offset in range(days):
        day = FIRST_SUNDAY + timedelta(days=offset)
        cell_id = f"contribution-day-component-{offset % 7}-{offset // 7}"
        count = counts.get(day, 0)
        cells.append(f'<td data-ix="{offset}" data-date="{day.isoformat()}" id="{cell_id}" data-level="0"></td>')
        text = tooltip or ("No contributions" if not count else f"{count} contribution{'s' if count != 1 else ''}")
        if tooltips:
            tips.append(f'<tool-tip for="{cell_id}" popover="manual">{text} on {day.strftime("%B")} {day.day}th.</tool-tip>')

    header = "" if total is None else f"<h2>\n    {total:,}\n    contributions\n    in the last year\n</h2>"

    return header + "<table>" + "".join(cells) + "</table>" + "".join(tips)


def calendar(counts: dict[date, int] | None = None) -> Any:
    """A calendar of one year whose total is the sum of the given daily counts."""
    counts = counts or {}
    days = [(FIRST_SUNDAY + timedelta(days=offset), counts.get(FIRST_SUNDAY + timedelta(days=offset), 0)) for offset in range(365)]

    return activity.Calendar(sum(count for _, count in days), days)


def sample_activity() -> Any:
    """An activity with a busy year, ten repositories of one kind and a webtrees module."""
    counts = {FIRST_SUNDAY + timedelta(days=offset): 1 + offset % 40 for offset in range(0, 365, 2)}
    repositories = [activity.Repository(f"repo-{index}", "library", index, 100 * (index + 1), None) for index in range(10)]
    repositories.append(activity.Repository("webtrees-fan-chart", "webtrees", 3, 50, 7))

    return activity.Activity(calendar(counts), {"PHP": 900, "JavaScript": 80, "Shell": 10, "Make": 10}, repositories)
