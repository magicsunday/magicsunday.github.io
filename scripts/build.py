#!/usr/bin/env python3
"""Build the static site: fetch the public repositories of the owner, render the project cards and the activity page."""
from __future__ import annotations

import argparse
import html
import json
import os
import shutil
import sys
import urllib.request
from pathlib import Path
from typing import Any

from activity import collect as collect_activity
from activity import render_page as render_activity_page

ROOT = Path(__file__).resolve().parent.parent
API = "https://api.github.com"
MAX_DESCRIPTION = 160


def fetch_repositories(owner: str, token: str | None) -> list[dict[str, Any]]:
    """Return every public repository of the owner, following the pagination."""
    repositories: list[dict[str, Any]] = []
    page = 1

    while True:
        request = urllib.request.Request(
            f"{API}/users/{owner}/repos?type=owner&per_page=100&page={page}",
            headers={"Accept": "application/vnd.github+json", "User-Agent": "pages-build"},
        )
        if token:
            request.add_header("Authorization", f"Bearer {token}")

        with urllib.request.urlopen(request, timeout=30) as response:
            batch = json.load(response)

        repositories.extend(batch)
        if len(batch) < 100:
            return repositories

        page += 1


def clean_description(text: str) -> str:
    """Shorten an API description to one plain sentence that fits a card, empty when it holds no letter or digit."""
    first = text.split(" — ")[0].strip()

    if not any(character.isalnum() for character in first):
        return ""

    closing = "" if first.endswith((".", "…")) else "."

    if len(first) + len(closing) > MAX_DESCRIPTION:
        return first[: MAX_DESCRIPTION - 1].rsplit(" ", 1)[0].rstrip(",;:") + "…"

    return first + closing


def select_projects(
    repositories: list[dict[str, Any]], config: dict[str, Any]
) -> tuple[list[tuple[str, str, str]], list[str]]:
    """Return the (section, name, description) cards in display order and the names skipped for lack of a usable description."""
    hidden = set(config["exclude"]) | set(config["featured"])
    order = {name: index for index, name in enumerate(config["order"])}
    cards: list[tuple[str, str, str]] = []
    skipped: list[str] = []

    for repository in repositories:
        name = repository["name"]

        if repository.get("fork") or repository.get("archived") or repository.get("private") or name in hidden:
            continue

        description = clean_description(config["descriptions"].get(name) or repository.get("description") or "")
        if not description:
            skipped.append(name)
            continue

        section = "webtrees" if name.startswith(config["webtreesPrefix"]) else "libraries"
        cards.append((section, name, description))

    cards.sort(key=lambda card: (order.get(card[1], len(order)), card[1]))

    return cards, sorted(skipped)


def render_cards(cards: list[tuple[str, str, str]], section: str, owner: str) -> str:
    """Render the cards of one section as HTML."""
    return "\n".join(
        f'            <a class="mini" href="https://github.com/{owner}/{html.escape(name)}">'
        f"<h3>{html.escape(name)}</h3><p>{html.escape(description)}</p></a>"
        for card_section, name, description in cards
        if card_section == section
    )


def render_page(template: str, cards: list[tuple[str, str, str]], owner: str) -> str:
    """Fill the section markers of the template."""
    for section in ("webtrees", "libraries"):
        marker = f"<!-- projects:{section} -->"
        if template.count(marker) != 1:
            raise ValueError(f"template needs exactly one {marker}")

        template = template.replace(marker, render_cards(cards, section, owner))

    return template


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=ROOT / "dist")
    arguments = parser.parse_args()

    config = json.loads((ROOT / "site.json").read_text())
    token = os.environ.get("GITHUB_TOKEN")
    repositories = fetch_repositories(config["owner"], token)
    cards, skipped = select_projects(repositories, config)

    # An empty result means the API answered unexpectedly, so keep the deployed site as it is.
    if not cards:
        print("No project cards were produced.", file=sys.stderr)
        return 1

    for name in skipped:
        print(f"Skipped without a usable description: {name}", file=sys.stderr)

    # Like the missing cards, an unreadable activity keeps the deployed site as it is.
    try:
        activity = collect_activity(config["owner"], repositories, config, token)
    except (OSError, RuntimeError, ValueError) as error:
        print(f"Could not collect the activity: {error}", file=sys.stderr)
        return 1

    page = render_page((ROOT / "index.template.html").read_text(), cards, config["owner"])
    activity_page = render_activity_page((ROOT / "activity.template.html").read_text(), activity)

    shutil.rmtree(arguments.out, ignore_errors=True)
    arguments.out.mkdir(parents=True)
    (arguments.out / "index.html").write_text(page)
    (arguments.out / "activity").mkdir()
    (arguments.out / "activity" / "index.html").write_text(activity_page)
    shutil.copy(ROOT / "style.css", arguments.out / "style.css")
    shutil.copy(ROOT / "activity.css", arguments.out / "activity.css")
    shutil.copytree(ROOT / "assets", arguments.out / "assets")

    return 0


if __name__ == "__main__":
    sys.exit(main())
