"""Tests for the activity page. The figures are collected without network access and the charts are well-formed SVG."""
from __future__ import annotations

import http.server
import json
import os
import re
import signal
import threading
import unittest
import urllib.error
import xml.dom.minidom
from datetime import date, timedelta
from typing import Any
from unittest import mock

import pages_testing as support

activity = support.activity
FIRST_SUNDAY = support.FIRST_SUNDAY
CONFIG = {"exclude": [".github", "excluded"], "featured": ["webtrees-fan-chart"], "webtreesPrefix": "webtrees-"}


def repository(name: str, **fields: Any) -> dict[str, Any]:
    return {"name": name, "fork": False, "archived": False, "private": False, "stargazers_count": 0, **fields}


class ParseContributionGraphTest(unittest.TestCase):
    def test_header_total_and_daily_counts_are_read(self) -> None:
        busy, single = FIRST_SUNDAY + timedelta(days=3), FIRST_SUNDAY + timedelta(days=10)
        parsed = activity.parse_contribution_graph(support.graph_markup({busy: 482, single: 1}, total=14957))

        self.assertEqual(14957, parsed.total)
        self.assertEqual(365, len(parsed.days))
        counts = dict(parsed.days)
        self.assertEqual(482, counts[busy])
        self.assertEqual(1, counts[single])
        self.assertEqual(0, counts[FIRST_SUNDAY])

    def test_days_come_back_in_date_order(self) -> None:
        markup = support.graph_markup({}, total=0)
        cells = re.findall(r"<td [^>]*></td>", markup)
        tips = markup[markup.index("<tool-tip"):]
        shuffled = "".join(reversed(cells))
        parsed = activity.parse_contribution_graph(f"<h2>0 contributions in the last year</h2><table>{shuffled}</table>{tips}")

        self.assertEqual([day for day, _ in parsed.days], sorted(day for day, _ in parsed.days))

    def test_a_cell_with_its_attributes_in_another_order_still_counts(self) -> None:
        busy = FIRST_SUNDAY + timedelta(days=3)
        markup = support.graph_markup({busy: 482}, total=482)
        original = re.search(rf'<td data-ix="3" data-date="{busy.isoformat()}" id="([^"]+)" data-level="0">', markup)
        reordered = markup.replace(
            original.group(0), f'<td id="{original.group(1)}" data-level="0" data-date="{busy.isoformat()}" data-ix="3">'
        )

        parsed = activity.parse_contribution_graph(reordered)

        self.assertEqual(365, len(parsed.days))
        self.assertEqual(482, dict(parsed.days)[busy])

    def test_a_dated_cell_without_an_id_is_an_error_and_not_a_missing_day(self) -> None:
        day = FIRST_SUNDAY + timedelta(days=3)
        markup = support.graph_markup({}, total=0)
        without_id = re.sub(rf'(<td data-ix="3" data-date="{day.isoformat()}") id="[^"]+"', r"\1", markup)

        self.assertNotEqual(markup, without_id)
        with self.assertRaisesRegex(RuntimeError, "no readable date or id"):
            activity.parse_contribution_graph(without_id)

    def test_an_attribute_that_only_ends_in_id_is_not_taken_for_the_id(self) -> None:
        day = FIRST_SUNDAY + timedelta(days=3)
        markup = support.graph_markup({day: 5}, total=5)
        decoy = markup.replace(f'data-date="{day.isoformat()}" id=', f'data-date="{day.isoformat()}" data-id="decoy" id=')

        self.assertNotEqual(markup, decoy)
        self.assertEqual(5, dict(activity.parse_contribution_graph(decoy).days)[day])

    def test_a_cell_with_an_unreadable_date_is_an_error_and_not_a_missing_day(self) -> None:
        day = FIRST_SUNDAY + timedelta(days=3)
        markup = support.graph_markup({}, total=0)

        for unreadable in ("", "abc", "2025-1-1", "20251210", "2025-13-01", "2025-02-30"):
            broken = markup.replace(f'data-date="{day.isoformat()}"', f'data-date="{unreadable}"')

            with self.subTest(date=unreadable):
                self.assertNotEqual(markup, broken)
                with self.assertRaises(RuntimeError):
                    activity.parse_contribution_graph(broken)

    def test_a_date_attribute_without_a_value_is_an_unreadable_date(self) -> None:
        day = FIRST_SUNDAY + timedelta(days=3)
        markup = support.graph_markup({}, total=0)
        bare = markup.replace(f'data-date="{day.isoformat()}"', "data-date")

        self.assertNotEqual(markup, bare)
        with self.assertRaisesRegex(RuntimeError, "no readable date or id"):
            activity.parse_contribution_graph(bare)

    def test_a_tooltip_with_a_child_element_is_read_to_its_own_end(self) -> None:
        busy = FIRST_SUNDAY + timedelta(days=3)
        markup = support.graph_markup({busy: 482}, total=482)
        wrapped = markup.replace('popover="manual">482 contributions', 'popover="manual"><span>482</span> contributions')

        self.assertNotEqual(markup, wrapped)
        self.assertEqual(482, dict(activity.parse_contribution_graph(wrapped).days)[busy])

    def test_a_tooltip_without_a_target_is_ignored(self) -> None:
        busy = FIRST_SUNDAY + timedelta(days=3)
        markup = support.graph_markup({busy: 482}, total=482) + "<tool-tip>Stray note.</tool-tip>"

        self.assertEqual(482, dict(activity.parse_contribution_graph(markup).days)[busy])

    def test_a_tooltip_that_is_never_closed_is_an_error_and_not_a_quiet_day(self) -> None:
        busy = FIRST_SUNDAY + timedelta(days=3)
        markup = support.graph_markup({busy: 482}, total=482)
        unclosed = markup.replace("</tool-tip>", "", 1)

        self.assertNotEqual(markup, unclosed)
        with self.assertRaises(RuntimeError):
            activity.parse_contribution_graph(unclosed)

    def test_two_cells_with_the_same_id_are_an_error_and_not_a_missing_day(self) -> None:
        markup = support.graph_markup({}, total=0)
        duplicated = markup.replace('id="contribution-day-component-4-0"', 'id="contribution-day-component-3-0"', 1)

        self.assertNotEqual(markup, duplicated)
        with self.assertRaisesRegex(RuntimeError, "share an id"):
            activity.parse_contribution_graph(duplicated)

    def test_a_tooltip_inside_a_tooltip_is_an_error_and_not_a_borrowed_count(self) -> None:
        busy = FIRST_SUNDAY + timedelta(days=3)
        markup = support.graph_markup({busy: 482}, total=482)
        nested = markup.replace('popover="manual">482 contributions', 'popover="manual"><tool-tip>482 contributions')

        self.assertNotEqual(markup, nested)
        with self.assertRaisesRegex(RuntimeError, "nested"):
            activity.parse_contribution_graph(nested)

    def test_two_cells_with_the_same_date_are_an_error_and_not_a_missing_day(self) -> None:
        markup = support.graph_markup({}, total=0)
        day, before = FIRST_SUNDAY + timedelta(days=4), FIRST_SUNDAY + timedelta(days=3)
        duplicated = markup.replace(f'data-date="{day.isoformat()}"', f'data-date="{before.isoformat()}"')

        self.assertNotEqual(markup, duplicated)
        with self.assertRaisesRegex(RuntimeError, "share a date"):
            activity.parse_contribution_graph(duplicated)

    def test_a_second_tooltip_for_a_day_is_an_error_and_not_a_new_count(self) -> None:
        markup = support.graph_markup({}, total=0)
        second = markup + '<tool-tip for="contribution-day-component-3-0">99 contributions.</tool-tip>'

        with self.assertRaisesRegex(RuntimeError, "second tooltip"):
            activity.parse_contribution_graph(second)

    def test_a_tooltip_with_a_target_inside_a_tooltip_is_an_error(self) -> None:
        markup = support.graph_markup({}, total=0)
        nested = markup.replace('popover="manual">', 'popover="manual"><tool-tip for="other">', 1)

        self.assertNotEqual(markup, nested)
        with self.assertRaisesRegex(RuntimeError, "nested"):
            activity.parse_contribution_graph(nested)

    def test_broken_markup_does_not_stall_the_parser(self) -> None:
        repeats = 60000
        shapes = {
            "tag openers": "<a " * repeats,
            "tooltip openers": "<tool-tip " * repeats,
            "unterminated tag with many dates": "<a " + 'data-date="1" ' * repeats,
            "closed tag with many dates": "<a " + 'data-date="1" ' * repeats + ">",
            "unterminated tooltip with many targets": "<tool-tip " + 'for="x" ' * repeats,
            "closed tooltip with many targets": "<tool-tip " + 'for="x" ' * repeats + ">",
            "hyphenated tag name": "<" + "a-" * repeats,
            "digits and commas": "1," * repeats,
        }

        # The timer interrupts a scan that stalls, so a slow parser fails within the limit and does not run on for minutes.
        def interrupt(signal_number: int, frame: object) -> None:
            raise AssertionError("the parser did not finish within the limit")

        self.addCleanup(signal.signal, signal.SIGALRM, signal.signal(signal.SIGALRM, interrupt))

        for name, markup in shapes.items():
            with self.subTest(shape=name):
                signal.setitimer(signal.ITIMER_REAL, 5)
                try:
                    with self.assertRaises(RuntimeError):
                        activity.parse_contribution_graph(markup)
                finally:
                    signal.setitimer(signal.ITIMER_REAL, 0)

    def test_missing_header_is_an_error_and_not_a_zero(self) -> None:
        with self.assertRaises(RuntimeError):
            activity.parse_contribution_graph(support.graph_markup({}, total=None))

    def test_too_few_days_is_an_error(self) -> None:
        with self.assertRaises(RuntimeError):
            activity.parse_contribution_graph(support.graph_markup({}, total=5, days=20))

    def test_tooltips_in_an_unknown_wording_are_an_error_and_not_a_quiet_year(self) -> None:
        with self.assertRaises(RuntimeError):
            activity.parse_contribution_graph(support.graph_markup({FIRST_SUNDAY: 5}, total=1234, tooltip="Beiträge"))

    def test_a_day_without_a_tooltip_is_an_error(self) -> None:
        with self.assertRaises(RuntimeError):
            activity.parse_contribution_graph(support.graph_markup({FIRST_SUNDAY: 5}, total=1234, tooltips=False))


class SelectRepositoriesTest(unittest.TestCase):
    def test_only_owned_public_active_projects_remain_sorted(self) -> None:
        repositories = [
            repository("zeta"),
            repository("alpha"),
            repository("forked", fork=True),
            repository("old", archived=True),
            repository("secret", private=True),
            repository(".github"),
            repository("excluded"),
        ]

        self.assertEqual(["alpha", "zeta"], [item["name"] for item in activity.select_repositories(repositories, CONFIG)])


class FeaturedRepositoriesTest(unittest.TestCase):
    def test_featured_repositories_are_counted_although_the_cards_hide_them(self) -> None:
        listed = [repository("webtrees-fan-chart"), repository("plain")]

        names = [item["name"] for item in activity.select_repositories(listed, CONFIG)]

        self.assertEqual(["plain", "webtrees-fan-chart"], names)


class LanguageSharesTest(unittest.TestCase):
    def test_small_languages_are_folded_into_other_and_order_is_descending(self) -> None:
        shares = activity.language_shares({"Small": 5, "PHP": 910, "JavaScript": 80, "Tiny": 5})

        self.assertEqual(["PHP", "JavaScript", "Other"], [name for name, _ in shares])
        self.assertAlmostEqual(1.0, sum(share for _, share in shares))
        self.assertAlmostEqual(0.01, shares[-1][1])

    def test_no_other_bucket_when_every_language_is_large_enough(self) -> None:
        self.assertEqual(["PHP", "JavaScript"], [name for name, _ in activity.language_shares({"PHP": 60, "JavaScript": 40})])

    def test_no_languages_gives_no_shares(self) -> None:
        self.assertEqual([], activity.language_shares({}))


class ApiListTest(unittest.TestCase):
    def list_with(self, *bodies: bytes) -> list[dict[str, Any]]:
        with mock.patch.object(activity, "http_get", mock.MagicMock(side_effect=bodies)):
            return activity.api_list("/items", None)

    def test_an_empty_body_after_a_full_page_is_an_error_and_not_the_end(self) -> None:
        full = json.dumps([{}] * 100).encode()

        with self.assertRaisesRegex(ValueError, "empty body"):
            self.list_with(full, b"")

    def test_a_first_body_that_is_no_list_is_an_error_even_where_empty_is_allowed(self) -> None:
        for other, message in ((b"null", "null"), (b"{}", "not a list")):
            with self.subTest(body=other):
                with self.assertRaisesRegex(ValueError, message):
                    self.list_with(other)

    def test_a_response_that_is_not_a_list_is_an_error_and_not_the_end(self) -> None:
        full = json.dumps([{}] * 100).encode()

        for other in (b"{}", b'""', b'{"message": "no"}'):
            with self.subTest(body=other):
                with self.assertRaisesRegex(ValueError, "not a list"):
                    self.list_with(full, other)


class RedirectTest(unittest.TestCase):
    def serve(self, handler: type[http.server.BaseHTTPRequestHandler]) -> str:
        server = http.server.HTTPServer(("127.0.0.1", 0), handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)

        return f"http://127.0.0.1:{server.server_port}/"

    def test_the_token_does_not_follow_a_redirect(self) -> None:
        received: list[str | None] = []

        class Quiet(http.server.BaseHTTPRequestHandler):
            def log_message(self, format: str, *arguments: object) -> None:
                return

        class Target(Quiet):
            def do_GET(self) -> None:
                received.append(self.headers.get("Authorization"))
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b"there")

        target = self.serve(Target)

        class Source(Quiet):
            def do_GET(self) -> None:
                received.append(self.headers.get("Authorization"))
                self.send_response(302)
                self.send_header("Location", target)
                self.end_headers()

        with mock.patch.dict(os.environ, {"no_proxy": "*"}):
            body = activity.http_get(self.serve(Source), {"Authorization": "Bearer secret"})

        self.assertEqual(b"there", body)
        self.assertEqual(["Bearer secret", None], received)


class LevelTest(unittest.TestCase):
    def eight_active_days(self) -> list[tuple[date, int]]:
        return [(FIRST_SUNDAY + timedelta(days=index), count) for index, count in enumerate([0, 0, 1, 2, 3, 4, 5, 6, 7, 8])]

    def test_the_limits_are_the_quartiles_of_the_active_days(self) -> None:
        self.assertEqual([3, 5, 7], activity.level_thresholds(self.eight_active_days()))

    def test_each_limit_sits_at_its_own_quarter_of_the_active_days(self) -> None:
        days = [(FIRST_SUNDAY + timedelta(days=count), count) for count in range(1, 101)]

        self.assertEqual([26, 51, 76], activity.level_thresholds(days))

    def test_a_count_moves_up_a_level_only_when_it_exceeds_a_limit(self) -> None:
        thresholds = activity.level_thresholds(self.eight_active_days())
        expected = {0: 0, 1: 1, 2: 1, 3: 1, 4: 2, 5: 2, 6: 3, 7: 3, 8: 4}

        self.assertEqual(expected, {count: activity.level(count, thresholds) for count in expected})

    def test_a_year_without_contributions_still_has_thresholds(self) -> None:
        self.assertEqual([1, 2, 3], activity.level_thresholds(support.calendar().days))


class HeadlineFactsTest(unittest.TestCase):
    def test_figures_follow_the_calendar_and_the_repositories(self) -> None:
        counts = [5, 7, 0, 3, 9, 2]
        days = {FIRST_SUNDAY + timedelta(days=offset): count for offset, count in enumerate(counts)}
        repositories = [activity.Repository("a", "library", 4, 10, 100), activity.Repository("b", "library", 6, 20, None)]
        data = activity.Activity(support.calendar(days), {}, repositories)
        busiest_day = (FIRST_SUNDAY + timedelta(days=counts.index(9))).strftime("%-d %b %Y")

        facts = {label: value for value, label in activity.headline_facts(data)}

        self.assertEqual("26", facts["contributions in the last year"])
        self.assertEqual("5", facts["active days"])
        self.assertEqual("3 days", facts["best streak"])
        self.assertEqual("9", facts[f"on the busiest day, {busiest_day}"])
        self.assertEqual("~5", facts["per active day"])
        self.assertEqual("2", facts["public repositories"])
        self.assertEqual("10", facts["stars"])
        self.assertEqual("100", facts["Packagist downloads"])


class RenderTest(unittest.TestCase):
    def test_every_chart_is_well_formed_xml(self) -> None:
        data = support.sample_activity()
        charts = [
            activity.render_heatmap(data.calendar),
            activity.render_monthly(data.calendar),
            activity.render_languages(data.languages),
            activity.render_repositories(data.repositories),
        ]

        for chart in charts:
            with self.subTest(chart=chart[:60]):
                self.assertEqual("svg", xml.dom.minidom.parseString(chart).documentElement.tagName)

    def test_heatmap_draws_every_day_and_a_legend(self) -> None:
        output = activity.render_heatmap(support.sample_activity().calendar)
        legend_squares = 5

        self.assertEqual(365 + legend_squares, output.count("<rect "))

    def test_a_month_label_needs_three_columns_after_the_label_before_it(self) -> None:
        names = "Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec"
        # Each calendar starts in November, and December begins that many columns later.
        for start, columns_apart, shown in ((date(2025, 11, 30), 1, False), (date(2025, 11, 23), 2, False), (date(2025, 11, 16), 3, True)):
            days = [(start + timedelta(days=offset), 0) for offset in range(365)]
            output = activity.render_heatmap(activity.Calendar(0, days))
            labels = re.findall(rf'class="axis" x="\d+" y="12">({names})</text>', output)

            with self.subTest(columns_apart=columns_apart):
                self.assertEqual("Nov", labels[0])
                self.assertEqual("Dec" if shown else "Jan", labels[1])

    def test_month_labels_keep_clear_of_the_right_edge(self) -> None:
        output = activity.render_heatmap(support.sample_activity().calendar)
        positions = [int(position) for position in re.findall(r'class="axis" x="(\d+)" y="12"', output)]
        step, left, columns = 18, 34, 53

        self.assertGreater(len(positions), 8)
        self.assertLessEqual(positions[-1], left + (columns - 3) * step)

    def test_monthly_chart_shows_at_most_twelve_months_and_keeps_the_most_recent_ones(self) -> None:
        output = activity.render_monthly(support.sample_activity().calendar)

        self.assertEqual(activity.MONTHS_SHOWN, output.count("contributions in"))
        self.assertIn("contributions in December 2026", output)
        self.assertNotIn("contributions in December 2025", output)

    def test_repository_chart_is_limited_and_sorted_by_commits(self) -> None:
        output = activity.render_repositories(support.sample_activity().repositories)

        self.assertEqual(activity.REPOSITORIES_SHOWN, output.count(" commits</title>"))
        self.assertLess(output.index("repo-9"), output.index("repo-8"))
        self.assertNotIn("webtrees-fan-chart", output)

    def test_each_repository_gets_the_gradient_of_its_own_kind(self) -> None:
        output = activity.render_repositories(
            [activity.Repository("webtrees-a", "webtrees", 0, 5, None), activity.Repository("library-b", "library", 0, 4, None)]
        )
        groups = {name: next(group for group in output.split("<g>") if f"<title>{name}:" in group) for name in ("webtrees-a", "library-b")}

        self.assertIn("url(#repository-webtrees)", groups["webtrees-a"])
        self.assertNotIn("url(#repository-library)", groups["webtrees-a"])
        self.assertIn("url(#repository-library)", groups["library-b"])
        self.assertNotIn("url(#repository-webtrees)", groups["library-b"])

    def test_repository_names_are_escaped(self) -> None:
        output = activity.render_repositories([activity.Repository("a&b<c>", "library", 0, 5, None)])

        self.assertIn("a&amp;b&lt;c&gt;", output)
        self.assertNotIn("a&b<c>", output)
        xml.dom.minidom.parseString(output)

    def test_language_names_are_escaped(self) -> None:
        output = activity.render_languages({"A&B<c>": 1000})

        self.assertIn("A&amp;B&lt;c&gt;", output)
        self.assertNotIn("A&B<c>", output)
        xml.dom.minidom.parseString(output)

    def test_a_month_without_contributions_still_draws_a_visible_cylinder(self) -> None:
        output = activity.render_monthly(support.calendar({date(2026, 3, 10): 100}))

        # Every shown month but the one with contributions stands at the minimum height.
        self.assertEqual(11, len(re.findall(r'd="M[\d.]+ 230\.0 L', output)))

    def test_a_repository_without_commits_still_draws_a_visible_bar(self) -> None:
        output = activity.render_repositories([activity.Repository("big", "library", 0, 1000, None), activity.Repository("none", "library", 0, 0, None)])

        self.assertRegex(output, r'<rect x="250" y="50" width="14\.0"')

    def test_a_tiny_language_share_still_shows_a_visible_liquid_level(self) -> None:
        output = activity.render_languages({"PHP": 990, "Small": 10})

        self.assertIn("Small", output)
        # The fill keeps a minimum height, although one percent of the tube is far less.
        self.assertRegex(output, r'fill="url\(#language-1\)" d="M[\d.]+ 250\.0 L')

    def test_a_year_without_contributions_renders_every_chart(self) -> None:
        quiet = activity.Activity(support.calendar(), {"PHP": 100}, [activity.Repository("idle", "library", 0, 0, None)])

        for chart in (
            activity.render_heatmap(quiet.calendar),
            activity.render_monthly(quiet.calendar),
            activity.render_languages(quiet.languages),
            activity.render_repositories(quiet.repositories),
        ):
            xml.dom.minidom.parseString(chart)

    def test_no_languages_and_no_repositories_still_render(self) -> None:
        xml.dom.minidom.parseString(activity.render_languages({}))
        xml.dom.minidom.parseString(activity.render_repositories([]))


class RenderPageTest(unittest.TestCase):
    NAMES = ("total", "updated", "facts", "heatmap", "monthly", "languages", "repositories")

    def test_every_marker_is_replaced_once(self) -> None:
        template = "|".join(f"<!-- activity:{name} -->" for name in self.NAMES)
        page = activity.render_page(template, support.sample_activity())

        self.assertNotIn("<!-- activity:", page)
        self.assertTrue(page.startswith(f"{support.sample_activity().calendar.total:,}|"))
        self.assertIn("<svg", page)

    def test_the_real_template_renders_and_names_the_kinds_by_what_the_build_decides(self) -> None:
        template = (support.SCRIPTS.parent / "activity.template.html").read_text(encoding="utf-8")
        page = activity.render_page(template, support.sample_activity())

        self.assertNotIn("<!-- activity:", page)
        self.assertIn("webtrees projects", page)
        self.assertIn("other projects", page)
        self.assertNotIn("webtrees module", page)
        self.assertNotIn("PHP library", page)

    def test_a_missing_or_repeated_marker_is_an_error(self) -> None:
        full = "|".join(f"<!-- activity:{name} -->" for name in self.NAMES)

        with self.assertRaises(ValueError):
            activity.render_page(full.replace("<!-- activity:facts -->", ""), support.sample_activity())

        with self.assertRaises(ValueError):
            activity.render_page(full + "<!-- activity:facts -->", support.sample_activity())


class HttpGetTest(unittest.TestCase):
    def test_request_carries_a_user_agent_and_the_given_headers(self) -> None:
        captured: dict[str, Any] = {}

        class Response:
            def __enter__(self) -> "Response":
                return self

            def __exit__(self, *arguments: Any) -> bool:
                return False

            def read(self) -> bytes:
                return b"body"

        def fake_urlopen(request: Any, timeout: float) -> Response:
            captured["headers"] = {key.lower(): value for key, value in request.header_items()}
            captured["timeout"] = timeout

            return Response()

        with mock.patch.object(activity.urllib.request, "urlopen", fake_urlopen):
            body = activity.http_get("https://example.org/x", {"Accept": "text/html"})

        self.assertEqual(b"body", body)
        self.assertEqual("text/html", captured["headers"]["accept"])
        self.assertIn("user-agent", captured["headers"])
        self.assertIsNotNone(captured["timeout"])


class CollectTest(unittest.TestCase):
    def fake_http(self, pages: dict[str, Any]) -> tuple[Any, list[tuple[str, dict[str, str]]]]:
        """Answer a request with the body of the longest key that the URL contains, and raise that body when it is an exception."""
        requested: list[tuple[str, dict[str, str]]] = []
        ordered = dict(sorted(pages.items(), key=lambda item: -len(item[0])))

        def get(url: str, headers: dict[str, str]) -> bytes:
            requested.append((url, headers))
            for key, body in ordered.items():
                if key in url:
                    if isinstance(body, Exception):
                        raise body

                    return body

            raise AssertionError(f"unexpected request {url}")

        return get, requested

    def packagist(self, total: int) -> bytes:
        return json.dumps({"package": {"downloads": {"total": total}}}).encode()

    def not_found(self) -> urllib.error.HTTPError:
        return urllib.error.HTTPError("https://packagist.org", 404, "Not Found", {}, None)  # type: ignore[arg-type]

    def test_collect_sums_languages_commits_and_pages_and_reads_stars_and_downloads(self) -> None:
        pages = {
            "/languages": json.dumps({"PHP": 10}).encode(),
            "/contributors?anon=1&per_page=100&page=1": json.dumps([{"contributions": 1}] * 100).encode(),
            "/contributors?anon=1&per_page=100&page=2": json.dumps([{"contributions": 1}]).encode(),
            "packagist.org": self.packagist(1234),
            "/contributions": support.graph_markup({}, total=7).encode(),
        }
        get, requested = self.fake_http(pages)
        listed = [repository("one", stargazers_count=4), repository("webtrees-two", stargazers_count=9)]

        with mock.patch.object(activity, "http_get", get):
            data = activity.collect("someone", listed, CONFIG, None)

        self.assertEqual({"PHP": 20}, data.languages)
        self.assertEqual([("one", "library", 4, 101, 1234), ("webtrees-two", "webtrees", 9, 101, 1234)], [
            (item.name, item.kind, item.stars, item.commits, item.downloads) for item in data.repositories
        ])
        self.assertEqual(7, data.calendar.total)
        self.assertTrue(any("/contributors?anon=1&per_page=100&page=2" in url for url, _ in requested))

    def test_only_a_leading_prefix_makes_a_module(self) -> None:
        get, _ = self.fake_http({"/languages": b"{}", "/contributors": b"[]", "packagist.org": self.not_found(), "/contributions": support.graph_markup({}, total=0).encode()})

        with mock.patch.object(activity, "http_get", get):
            data = activity.collect("someone", [repository("webtrees-a"), repository("my-webtrees-tool")], CONFIG, None)

        self.assertEqual({"webtrees-a": "webtrees", "my-webtrees-tool": "library"}, {item.name: item.kind for item in data.repositories})

    def test_empty_repository_has_no_languages_and_no_commits(self) -> None:
        get, _ = self.fake_http({"/languages": b"", "/contributors": b"", "packagist.org": self.not_found(), "/contributions": support.graph_markup({}, total=0).encode()})

        with mock.patch.object(activity, "http_get", get):
            data = activity.collect("someone", [repository("empty")], CONFIG, None)

        self.assertEqual({}, data.languages)
        self.assertEqual([activity.Repository("empty", "library", 0, 0, None)], data.repositories)

    def test_a_repository_without_a_package_has_no_downloads(self) -> None:
        get, _ = self.fake_http({"packagist.org": self.not_found()})

        with mock.patch.object(activity, "http_get", get):
            self.assertIsNone(activity.fetch_downloads("someone", "plain"))

    def test_another_packagist_error_stops_the_collection(self) -> None:
        get, _ = self.fake_http({"packagist.org": urllib.error.HTTPError("https://packagist.org", 503, "Unavailable", {}, None)})  # type: ignore[arg-type]

        with mock.patch.object(activity, "http_get", get), self.assertRaises(urllib.error.HTTPError):
            activity.fetch_downloads("someone", "plain")

    def test_the_token_goes_to_every_api_call_and_to_no_other_host(self) -> None:
        get, requested = self.fake_http({
            "/languages": b"{}",
            "/contributors": b"[]",
            "packagist.org": self.not_found(),
            "/contributions": support.graph_markup({}, total=0).encode(),
        })

        with mock.patch.object(activity, "http_get", get):
            activity.collect("someone", [repository("one")], CONFIG, "secret")

        api = [headers for url, headers in requested if url.startswith(activity.API)]
        other = [headers for url, headers in requested if not url.startswith(activity.API)]
        self.assertEqual(2, len(api))
        self.assertTrue(all(headers.get("Authorization") == "Bearer secret" for headers in api))
        self.assertEqual(2, len(other))
        self.assertTrue(all("Authorization" not in headers for headers in other))


    def test_the_commit_total_includes_contributors_without_a_github_account(self) -> None:
        get, requested = self.fake_http({
            "/languages": b"{}",
            "/contributors": json.dumps([{"contributions": 5}, {"type": "Anonymous", "contributions": 2}]).encode(),
            "packagist.org": self.not_found(),
            "/contributions": support.graph_markup({}, total=0).encode(),
        })

        with mock.patch.object(activity, "http_get", get):
            result = activity.collect("someone", [repository("one")], CONFIG, None)

        self.assertEqual(7, result.repositories[0].commits)
        self.assertTrue(all("anon=1" in url for url, _ in requested if "/contributors" in url))

    def test_without_a_token_no_call_carries_an_authorization_header(self) -> None:
        get, requested = self.fake_http({
            "/languages": b"{}",
            "/contributors": b"[]",
            "packagist.org": self.not_found(),
            "/contributions": support.graph_markup({}, total=0).encode(),
        })

        with mock.patch.object(activity, "http_get", get):
            activity.collect("someone", [repository("one")], CONFIG, None)

        self.assertEqual(4, len(requested))
        self.assertTrue(all("Authorization" not in headers for _, headers in requested))


if __name__ == "__main__":
    unittest.main()
