"""Collect the activity figures of the account and draw them as inline SVG charts for the activity page."""
from __future__ import annotations

import html
import json
import re
import urllib.error
import urllib.request
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from html.parser import HTMLParser
from typing import Any

API = "https://api.github.com"
WEB = "https://github.com"
PACKAGIST = "https://packagist.org"

# A contribution graph shorter than this means the markup changed, not that the year was quiet.
MIN_GRAPH_DAYS = 300
MIN_LANGUAGE_SHARE = 0.01
MONTHS_SHOWN = 12
REPOSITORIES_SHOWN = 10

LANGUAGE_COLORS = {
    "PHP": "#4f5d95", "JavaScript": "#f1e05a", "TypeScript": "#3178c6", "Twig": "#c1d026", "Shell": "#89e051",
    "HTML": "#e34c26", "CSS": "#563d7c", "Python": "#3572a5", "Makefile": "#427819", "Dockerfile": "#384d54",
}
FALLBACK_COLORS = ["#8b5cf6", "#06b6d4", "#f97316", "#ec4899", "#64748b"]
OTHER_COLOR = "#94a3b8"
KIND_COLORS = {"webtrees": "var(--accent)", "library": "#14b8a6"}


@dataclass(frozen=True)
class Calendar:
    """The contribution graph of the profile: the total of its header and the count of every day."""

    total: int
    days: list[tuple[date, int]]


@dataclass(frozen=True)
class Repository:
    """A public repository of the account with the figures the page shows."""

    name: str
    kind: str
    stars: int
    commits: int
    downloads: int | None


@dataclass(frozen=True)
class Activity:
    """Everything the activity page is drawn from."""

    calendar: Calendar
    languages: dict[str, int]
    repositories: list[Repository]


# ---- data ------------------------------------------------------------------


def http_get(url: str, headers: dict[str, str]) -> bytes:
    """Return the body of a GET request."""
    request = urllib.request.Request(url, headers={"User-Agent": "pages-build"})
    for name, value in headers.items():
        # A redirect can lead to another host, which must not receive the token.
        if name == "Authorization":
            request.add_unredirected_header(name, value)
        else:
            request.add_header(name, value)

    with urllib.request.urlopen(request, timeout=30) as response:
        return response.read()


def api_get(path: str, token: str | None) -> Any:
    """Return the decoded JSON of an API path, or None for an empty body such as an empty repository, never for a null."""
    headers = {"Accept": "application/vnd.github+json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"

    body = http_get(f"{API}{path}", headers)

    if not body:
        return None

    value = json.loads(body)
    if value is None:
        raise ValueError(f"The API answered {path} with null.")

    return value


def api_list(path: str, token: str | None, allow_empty_body: bool = True) -> list[dict[str, Any]]:
    """Return every item of a paginated list endpoint, where an empty first body counts as an empty list only if allowed."""
    separator = "&" if "?" in path else "?"
    items: list[dict[str, Any]] = []
    page = 1

    while True:
        batch = api_get(f"{path}{separator}per_page=100&page={page}", token)
        if batch is None:
            if page > 1 or not allow_empty_body:
                raise ValueError(f"The API answered {path} with an empty body.")
            batch = []

        if not isinstance(batch, list):
            raise ValueError(f"The API answered {path} with something that is not a list.")

        items.extend(batch)

        if len(batch) < 100:
            return items

        page += 1


class GraphMarkup(HTMLParser):
    """Collect the day cells and the tooltips of the public contribution graph markup."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.cells: dict[str, str] = {}
        self.tips: dict[str, str] = {}
        self.dates: set[str] = set()
        self.target: str | None = None
        self.text: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attributes: dict[str, str] = {}
        for name, value in attrs:
            attributes.setdefault(name, value or "")

        if "data-date" in attributes:
            day, cell_id = attributes["data-date"], attributes.get("id", "")

            try:
                readable = date.fromisoformat(day).isoformat() == day
            except ValueError:
                readable = False

            # A cell that carries a date but no readable date or id would leave a hole in the year.
            if not readable or not cell_id:
                raise RuntimeError("The contribution graph markup has changed, a day cell has no readable date or id.")

            if cell_id in self.cells:
                raise RuntimeError("The contribution graph markup has changed, two day cells share an id.")

            if day in self.dates:
                raise RuntimeError("The contribution graph markup has changed, two day cells share a date.")

            self.cells[cell_id] = day
            self.dates.add(day)

        if tag == "tool-tip":
            # Without a target of its own, an inner tooltip would hand its text and end tag to the open one.
            if self.target is not None:
                raise RuntimeError("The contribution graph tooltips have changed, a tooltip is nested in another one.")

            if attributes.get("for") in self.tips:
                raise RuntimeError("The contribution graph tooltips have changed, a day has a second tooltip.")

            if attributes.get("for"):
                self.target, self.text = attributes["for"], []

    def handle_data(self, data: str) -> None:
        if self.target is not None:
            self.text.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag == "tool-tip" and self.target is not None:
            self.tips[self.target] = "".join(self.text)
            self.target = None


def parse_contribution_graph(markup: str) -> Calendar:
    """Read the header total and the daily counts out of the public contribution graph markup."""
    graph = GraphMarkup()
    graph.feed(markup)
    graph.close()
    cells, tips = graph.cells, graph.tips
    # A match starts only at the head of a number, so a long run of digits and commas cannot stall the search.
    header = re.search(r"(?<![\d,])([\d,]+)\s+contributions\s+in the last year", markup)

    if header is None or len(cells) < MIN_GRAPH_DAYS:
        raise RuntimeError("The contribution graph markup has changed, no total or too few days found.")

    days = []
    for cell_id, day in cells.items():
        tip = tips.get(cell_id, "")
        count = re.match(r"(\d+) contribution", tip)

        # A tooltip in an unknown shape would count as a quiet day and draw an empty year under the real total.
        if count is None and not tip.startswith("No contributions"):
            raise RuntimeError("The contribution graph tooltips have changed, a day has no readable count.")

        days.append((date.fromisoformat(day), int(count.group(1)) if count else 0))

    return Calendar(int(header.group(1).replace(",", "")), sorted(days))


def fetch_calendar(owner: str) -> Calendar:
    """Return the contribution graph that every visitor of the profile sees."""
    return parse_contribution_graph(http_get(f"{WEB}/users/{owner}/contributions", {}).decode())


def fetch_downloads(owner: str, name: str) -> int | None:
    """Return the total Packagist downloads of a repository, or None when it has no package."""
    try:
        body = http_get(f"{PACKAGIST}/packages/{owner}/{name}.json", {})
    except urllib.error.HTTPError as error:
        if error.code == 404:
            return None

        raise

    return int(json.loads(body)["package"]["downloads"]["total"])


def select_repositories(repositories: list[dict[str, Any]], config: dict[str, Any]) -> list[dict[str, Any]]:
    """Return the repositories the charts count: public, owned, not archived and not excluded, sorted by name."""
    excluded = set(config["exclude"])

    return sorted(
        (
            repository
            for repository in repositories
            if not repository.get("fork")
            and not repository.get("archived")
            and not repository.get("private")
            and repository["name"] not in excluded
        ),
        key=lambda repository: repository["name"],
    )


def collect(owner: str, repositories: list[dict[str, Any]], config: dict[str, Any], token: str | None) -> Activity:
    """Fetch the contribution graph, the languages, the commit counts and the downloads of the account."""
    languages: dict[str, int] = defaultdict(int)
    charted = []

    for repository in select_repositories(repositories, config):
        name = repository["name"]

        for language, size in (api_get(f"/repos/{owner}/{name}/languages", token) or {}).items():
            languages[language] += size

        contributors = api_list(f"/repos/{owner}/{name}/contributors?anon=1", token)
        charted.append(
            Repository(
                name,
                "webtrees" if name.startswith(config["webtreesPrefix"]) else "library",
                int(repository.get("stargazers_count", 0)),
                sum(contributor["contributions"] for contributor in contributors),
                fetch_downloads(owner, name),
            )
        )

    return Activity(fetch_calendar(owner), dict(languages), charted)


# ---- drawing helpers -------------------------------------------------------


def number(value: int) -> str:
    return f"{value:,}"


def escape(text: object) -> str:
    return html.escape(str(text))


def tube_gradient(gradient_id: str, color: str) -> str:
    """Horizontal shading of a cylinder body: dark edge, bright highlight, base colour, dark edge."""
    return (
        f'<linearGradient id="{gradient_id}" x1="0" x2="1" y1="0" y2="0">'
        f'<stop offset="0" style="stop-color:color-mix(in srgb, {color} 58%, black)"/>'
        f'<stop offset=".3" style="stop-color:color-mix(in srgb, {color} 66%, white)"/>'
        f'<stop offset=".58" style="stop-color:{color}"/>'
        f'<stop offset="1" style="stop-color:color-mix(in srgb, {color} 52%, black)"/></linearGradient>'
    )


def cylinder(gradient_id: str, cx: float, base_y: float, width: float, height: float, color: str, label: str) -> str:
    """A vertical cylinder that stands on base_y and has an elliptical top."""
    rx, ry = width / 2, width * 0.17
    top_y = base_y - height

    return (
        f"<g><title>{escape(label)}</title>"
        f'<ellipse class="shadow" cx="{cx + 5}" cy="{base_y + 3}" rx="{rx + 6}" ry="{ry + 2}"/>'
        f'<path fill="url(#{gradient_id})" d="M{cx - rx:.1f} {top_y:.1f} L{cx - rx:.1f} {base_y:.1f} A{rx:.1f} {ry:.1f} 0 0 0 {cx + rx:.1f} {base_y:.1f} L{cx + rx:.1f} {top_y:.1f} Z"/>'
        f'<ellipse cx="{cx}" cy="{top_y:.1f}" rx="{rx:.1f}" ry="{ry:.1f}" style="fill:color-mix(in srgb, {color} 52%, white)"/></g>'
    )


def level_thresholds(days: list[tuple[date, int]]) -> list[int]:
    """Return the quartile limits of the days with contributions, so one record day does not wash out the rest."""
    counts = sorted(count for _, count in days if count)

    return [counts[int(len(counts) * share)] for share in (0.25, 0.5, 0.75)] if counts else [1, 2, 3]


def level(count: int, thresholds: list[int]) -> int:
    return 0 if not count else 1 + sum(count > limit for limit in thresholds)


# ---- charts ----------------------------------------------------------------


def render_heatmap(calendar: Calendar) -> str:
    """The contribution calendar, one rounded cell per day."""
    cell, gap, left, top = 14, 4, 34, 24
    step = cell + gap
    days = calendar.days
    origin = days[0][0] - timedelta(days=(days[0][0].weekday() + 1) % 7)
    columns = (days[-1][0] - origin).days // 7 + 1
    width = left + columns * step
    height = top + 7 * step
    thresholds = level_thresholds(days)

    shapes, labels, previous_month, last_label = [], [], None, -9
    for column in range(columns):
        sunday = origin + timedelta(days=column * 7)
        if sunday.month != previous_month:
            if column - last_label >= 3 and column <= columns - 3:
                labels.append(f'<text class="axis" x="{left + column * step}" y="12">{sunday.strftime("%b")}</text>')
                last_label = column
            previous_month = sunday.month

    for day, count in days:
        row = (day.weekday() + 1) % 7
        column = (day - origin).days // 7
        tip = f"{number(count)} contribution{'s' if count != 1 else ''} on {day.strftime('%-d %b %Y')}"
        shapes.append(
            f'<rect class="l{level(count, thresholds)}" x="{left + column * step}" y="{top + row * step}" '
            f'width="{cell}" height="{cell}" rx="4"><title>{escape(tip)}</title></rect>'
        )

    for row, name in ((1, "Mon"), (3, "Wed"), (5, "Fri")):
        labels.append(f'<text class="axis" x="0" y="{top + row * step + cell - 3}">{name}</text>')

    legend_x = width - 5 * step - 40
    legend = "".join(
        f'<rect class="l{index}" x="{legend_x + index * step}" y="{height + 12}" width="{cell}" height="{cell}" rx="4"/>'
        for index in range(5)
    )

    return (
        f'<svg class="chart chart--heatmap" viewBox="0 0 {width} {height + 36}" role="img" '
        f'aria-label="Contribution calendar, {number(calendar.total)} contributions in the last year">'
        f"{''.join(labels)}{''.join(shapes)}"
        f'<text class="axis" x="{legend_x - 8}" y="{height + 24}" text-anchor="end">Less</text>{legend}'
        f'<text class="axis" x="{legend_x + 5 * step + 4}" y="{height + 24}">More</text></svg>'
    )


def render_monthly(calendar: Calendar) -> str:
    """Contributions per month as cylinders on a floor slab."""
    totals: dict[str, int] = defaultdict(int)
    for day, count in calendar.days:
        totals[day.strftime("%Y-%m")] += count

    months = sorted(totals)[-MONTHS_SHOWN:]
    peak = max(totals[month] for month in months) or 1
    bar_width, pitch, chart_height, top = 46, 70, 200, 40
    width = len(months) * pitch + 20
    base_y = top + chart_height

    cylinders = []
    for index, month in enumerate(months):
        value = totals[month]
        cx = 20 + pitch / 2 + index * pitch
        height = max(10, value / peak * chart_height)
        label = datetime.strptime(month, "%Y-%m")
        cylinders.append(
            cylinder("month-tube", cx, base_y, bar_width, height, "var(--accent)", f"{number(value)} contributions in {label.strftime('%B %Y')}")
        )
        cylinders.append(f'<text class="value" x="{cx}" y="{base_y - height - bar_width * 0.17 - 10:.1f}" text-anchor="middle">{number(value)}</text>')
        cylinders.append(f'<text class="slab-label" x="{cx}" y="{base_y + 26}" text-anchor="middle">{label.strftime("%b")}</text>')

    return (
        f'<svg class="chart chart--timeline" viewBox="0 0 {width} {base_y + 46}" role="img" aria-label="Contributions per month">'
        f"<defs>{tube_gradient('month-tube', 'var(--accent)')}"
        '<linearGradient id="month-slab" x1="0" x2="0" y1="0" y2="1">'
        '<stop offset="0" style="stop-color:color-mix(in srgb, var(--accent) 14%, var(--surface))"/>'
        '<stop offset="1" style="stop-color:color-mix(in srgb, var(--accent) 30%, var(--surface))"/></linearGradient></defs>'
        f'<rect x="4" y="{base_y + 8}" width="{width - 8}" height="26" rx="13" fill="url(#month-slab)" class="slab"/>'
        f'{"".join(cylinders)}</svg>'
    )


def language_shares(languages: dict[str, int]) -> list[tuple[str, float]]:
    """Return the languages above the minimum share, largest first, with the rest folded into Other."""
    total = sum(languages.values())
    if not total:
        return []

    shown = [(name, size) for name, size in sorted(languages.items(), key=lambda item: -item[1]) if size / total >= MIN_LANGUAGE_SHARE]
    rest = total - sum(size for _, size in shown)
    if rest > 0:
        shown.append(("Other", rest))

    return [(name, size / total) for name, size in shown]


def render_languages(languages: dict[str, int]) -> str:
    """Languages as test tubes filled to their share of the code."""
    shares = language_shares(languages)
    tube_width, tube_height, pitch, top = 58, 210, 104, 46
    rx, ry = tube_width / 2, tube_width * 0.17
    base = top + tube_height

    gradients, tubes = [], []
    for index, (name, share) in enumerate(shares):
        color = OTHER_COLOR if name == "Other" else LANGUAGE_COLORS.get(name, FALLBACK_COLORS[index % len(FALLBACK_COLORS)])
        gradients.append(tube_gradient(f"language-{index}", color))
        cx = pitch / 2 + 14 + index * pitch
        liquid_top = base - max(6.0, share * tube_height)
        tubes.append(
            f"<g><title>{escape(name)}, {share * 100:.1f}% of the code</title>"
            f'<ellipse class="shadow" cx="{cx + 6}" cy="{base + 4}" rx="{rx + 8}" ry="{ry + 2}"/>'
            f'<path class="glass" d="M{cx - rx} {top} L{cx - rx} {base} A{rx} {ry} 0 0 0 {cx + rx} {base} L{cx + rx} {top} Z"/>'
            f'<path fill="url(#language-{index})" d="M{cx - rx:.1f} {liquid_top:.1f} L{cx - rx:.1f} {base} A{rx} {ry} 0 0 0 {cx + rx:.1f} {base} L{cx + rx:.1f} {liquid_top:.1f} Z"/>'
            f'<ellipse cx="{cx}" cy="{liquid_top:.1f}" rx="{rx}" ry="{ry}" style="fill:color-mix(in srgb, {color} 50%, white)"/>'
            f'<ellipse class="glass-rim" cx="{cx}" cy="{top}" rx="{rx}" ry="{ry}"/>'
            f'<rect class="gloss" x="{cx - rx + 7}" y="{top + 8}" width="6" height="{tube_height - 24}" rx="3"/>'
            f'<text class="value" x="{cx}" y="{top - ry - 12}" text-anchor="middle">{share * 100:.1f}%</text>'
            f'<text class="slab-label" x="{cx}" y="{base + 30}" text-anchor="middle">{escape(name)}</text></g>'
        )

    return (
        f'<svg class="chart chart--tubes" viewBox="0 0 {max(len(shares), 1) * pitch + 28} {base + 46}" role="img" aria-label="Languages by share of code">'
        f'<defs>{"".join(gradients)}</defs>{"".join(tubes)}</svg>'
    )


def render_repositories(repositories: list[Repository]) -> str:
    """Commits per repository as horizontal cylinders, webtrees projects apart from the other projects."""
    shown = sorted(repositories, key=lambda repository: -repository.commits)[:REPOSITORIES_SHOWN]
    most = max((repository.commits for repository in shown), default=0) or 1
    x0, longest, pitch, body = 250, 560, 40, 22
    cap = body / 2
    gradients = "".join(
        f'<linearGradient id="repository-{kind}" x1="0" x2="0" y1="0" y2="1">'
        f'<stop offset="0" style="stop-color:color-mix(in srgb, {color} 62%, white)"/>'
        f'<stop offset=".45" style="stop-color:{color}"/>'
        f'<stop offset="1" style="stop-color:color-mix(in srgb, {color} 55%, black)"/></linearGradient>'
        for kind, color in KIND_COLORS.items()
    )

    rows = []
    for index, repository in enumerate(shown):
        y = 10 + index * pitch
        length = max(14, repository.commits / most * longest)
        fill = f"url(#repository-{repository.kind})"
        rows.append(
            f"<g><title>{escape(repository.name)}: {number(repository.commits)} commits</title>"
            f'<text class="label" x="0" y="{y + body - 5}">{escape(repository.name)}</text>'
            f'<ellipse class="shadow" cx="{x0 + length / 2 + 4}" cy="{y + body + 3}" rx="{length / 2 + 6}" ry="4"/>'
            f'<ellipse cx="{x0}" cy="{y + cap}" rx="6" ry="{cap}" fill="{fill}"/>'
            f'<rect x="{x0}" y="{y}" width="{length:.1f}" height="{body}" fill="{fill}"/>'
            f'<ellipse cx="{x0 + length:.1f}" cy="{y + cap}" rx="6" ry="{cap}" style="fill:color-mix(in srgb, {KIND_COLORS[repository.kind]} 50%, white)"/>'
            f'<text class="value" x="{x0 + length + 18:.1f}" y="{y + body - 5}">{number(repository.commits)}</text></g>'
        )

    return (
        f'<svg class="chart chart--repositories" viewBox="0 0 900 {10 + max(len(shown), 1) * pitch + 10}" role="img" aria-label="Commits per repository">'
        f"<defs>{gradients}</defs>{''.join(rows)}</svg>"
    )


def headline_facts(activity: Activity) -> list[tuple[str, str]]:
    """Return the (value, label) pairs of the figures above the charts."""
    days = activity.calendar.days
    best = run = 0
    for _, count in days:
        run = run + 1 if count else 0
        best = max(best, run)

    active_days = sum(1 for _, count in days if count)
    busiest_day, busiest = max(days, key=lambda item: item[1])

    return [
        (number(activity.calendar.total), "contributions in the last year"),
        (str(active_days), "active days"),
        (f"{best} days", "best streak"),
        (number(busiest), f"on the busiest day, {busiest_day.strftime('%-d %b %Y')}"),
        (f"~{activity.calendar.total / max(active_days, 1):.0f}", "per active day"),
        (str(len(activity.repositories)), "public repositories"),
        (number(sum(repository.stars for repository in activity.repositories)), "stars"),
        (number(sum(repository.downloads or 0 for repository in activity.repositories)), "Packagist downloads"),
    ]


def render_page(template: str, activity: Activity) -> str:
    """Fill the markers of the activity template."""
    facts = "".join(f"<div class=\"fact\"><b>{escape(value)}</b><span>{escape(label)}</span></div>" for value, label in headline_facts(activity))
    replacements = {
        "total": number(activity.calendar.total),
        "updated": activity.calendar.days[-1][0].strftime("%-d %B %Y"),
        "facts": facts,
        "heatmap": render_heatmap(activity.calendar),
        "monthly": render_monthly(activity.calendar),
        "languages": render_languages(activity.languages),
        "repositories": render_repositories(activity.repositories),
    }

    for name, value in replacements.items():
        marker = f"<!-- activity:{name} -->"
        if template.count(marker) != 1:
            raise ValueError(f"template needs exactly one {marker}")

        template = template.replace(marker, value)

    return template
