"""Tests for the page build: project selection, ordering, rendering and pagination."""
from __future__ import annotations

import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

import pages_testing as support

build = support.load("build")

CONFIG = {
    "owner": "owner",
    "featured": ["webtrees-fan-chart"],
    "exclude": [".github"],
    "webtreesPrefix": "webtrees-",
    "order": ["webtrees-docker", "zeta"],
    "descriptions": {"webtrees-docker": "Curated text."},
}


def repository(name: str, description: str | None = "Some text.", **flags: bool) -> dict:
    return {"name": name, "description": description, "fork": False, "archived": False, "private": False, **flags}


class SelectProjectsTest(unittest.TestCase):
    def names(self, repositories: list[dict]) -> list[str]:
        return [name for _, name, _ in build.select_projects(repositories, CONFIG)[0]]

    def test_fork_archived_private_excluded_and_featured_are_left_out(self) -> None:
        repositories = [
            repository("kept"),
            repository("forked", fork=True),
            repository("old", archived=True),
            repository("hidden", private=True),
            repository(".github"),
            repository("webtrees-fan-chart"),
        ]

        self.assertEqual(["kept"], self.names(repositories))

    def test_curated_description_wins_over_the_api_text(self) -> None:
        cards, _ = build.select_projects([repository("webtrees-docker", "From the API.")], CONFIG)

        self.assertEqual([("webtrees", "webtrees-docker", "Curated text.")], cards)

    def test_repository_without_any_description_is_skipped_and_reported(self) -> None:
        cards, skipped = build.select_projects([repository("bare", None), repository("kept")], CONFIG)

        self.assertEqual(["kept"], [name for _, name, _ in cards])
        self.assertEqual(["bare"], skipped)

    def test_description_that_cleans_to_nothing_is_skipped_and_reported(self) -> None:
        repositories = [repository("blank", "   "), repository("tail", " — only the tail"), repository("kept")]

        cards, skipped = build.select_projects(repositories, CONFIG)

        self.assertEqual(["kept"], [name for _, name, _ in cards])
        self.assertEqual(["blank", "tail"], skipped)

    def test_skipped_names_are_sorted(self) -> None:
        _, skipped = build.select_projects([repository("zed", None), repository("abe", None)], CONFIG)

        self.assertEqual(["abe", "zed"], skipped)

    def test_prefix_decides_the_section(self) -> None:
        cards, _ = build.select_projects([repository("webtrees-new"), repository("library")], CONFIG)

        self.assertEqual({"webtrees-new": "webtrees", "library": "libraries"}, {name: section for section, name, _ in cards})

    def test_configured_order_comes_first_then_alphabetical(self) -> None:
        repositories = [repository("beta"), repository("zeta"), repository("alpha"), repository("webtrees-docker")]

        self.assertEqual(["webtrees-docker", "zeta", "alpha", "beta"], self.names(repositories))


class CleanDescriptionTest(unittest.TestCase):
    def test_text_after_the_dash_is_dropped_and_a_period_added(self) -> None:
        self.assertEqual("SVG chart module.", build.clean_description("SVG chart module — interactive D3.js tree"))

    def test_existing_period_is_kept(self) -> None:
        self.assertEqual("Already done.", build.clean_description("Already done."))

    def test_long_text_is_cut_at_a_word_boundary(self) -> None:
        cleaned = build.clean_description("abcdefgh " * 25)

        self.assertEqual(("abcdefgh " * 17).rstrip() + "…", cleaned)

    def test_text_at_the_limit_without_a_period_is_cut_to_fit_the_period(self) -> None:
        cleaned = build.clean_description("x" * build.MAX_DESCRIPTION)

        self.assertEqual(build.MAX_DESCRIPTION, len(cleaned))
        self.assertTrue(cleaned.endswith("…"))

    def test_text_one_below_the_limit_gets_its_period(self) -> None:
        self.assertEqual("x" * (build.MAX_DESCRIPTION - 1) + ".", build.clean_description("x" * (build.MAX_DESCRIPTION - 1)))

    def test_text_at_the_limit_with_a_period_is_kept(self) -> None:
        text = "x" * (build.MAX_DESCRIPTION - 1) + "."

        self.assertEqual(text, build.clean_description(text))

    def test_separator_before_the_cut_is_removed(self) -> None:
        self.assertEqual("a" * 150 + "…", build.clean_description("a" * 150 + ", " + "b" * 30))

    def test_text_that_ends_with_an_ellipsis_is_kept(self) -> None:
        self.assertEqual("Wait for it…", build.clean_description("Wait for it…"))

    def test_text_that_is_empty_after_cleaning_stays_empty(self) -> None:
        self.assertEqual("", build.clean_description("   "))
        self.assertEqual("", build.clean_description(" — only the tail"))

    def test_text_without_a_letter_or_digit_stays_empty(self) -> None:
        for text in (".", " . ", "…", ",,,", "- - -"):
            with self.subTest(text=text):
                self.assertEqual("", build.clean_description(text))


class RenderTest(unittest.TestCase):
    def test_names_and_descriptions_are_escaped(self) -> None:
        cards = [("libraries", "a<b", 'say "hi" & go.')]

        rendered = build.render_cards(cards, "libraries", "owner")

        self.assertIn("a&lt;b", rendered)
        self.assertIn("say &quot;hi&quot; &amp; go.", rendered)
        self.assertNotIn("<b", rendered.replace("<h3>", "").replace("<p>", ""))

    def test_only_the_requested_section_is_rendered(self) -> None:
        cards = [("webtrees", "one", "One."), ("libraries", "two", "Two.")]

        self.assertIn("one", build.render_cards(cards, "webtrees", "owner"))
        self.assertNotIn("two", build.render_cards(cards, "webtrees", "owner"))

    def test_page_fills_both_markers(self) -> None:
        template = "<!-- projects:webtrees -->|<!-- projects:libraries -->"
        cards = [("webtrees", "one", "One."), ("libraries", "two", "Two.")]

        page = build.render_page(template, cards, "owner")

        self.assertNotIn("projects:", page)
        self.assertIn("https://github.com/owner/one", page)
        self.assertIn("https://github.com/owner/two", page)

    def test_real_template_holds_one_marker_per_section(self) -> None:
        template = (support.SCRIPTS.parent / "index.template.html").read_text(encoding="utf-8")

        page = build.render_page(template, [], "owner")

        self.assertNotIn("projects:", page)

    def test_missing_or_duplicated_marker_is_an_error(self) -> None:
        with self.assertRaises(ValueError):
            build.render_page("<!-- projects:webtrees -->", [], "owner")

        with self.assertRaises(ValueError):
            build.render_page("<!-- projects:webtrees --><!-- projects:webtrees --><!-- projects:libraries -->", [], "owner")


class FetchRepositoriesTest(unittest.TestCase):
    def response(self, payload: list[dict]) -> mock.MagicMock:
        handle = mock.MagicMock()
        handle.__enter__.return_value = io.StringIO(json.dumps(payload))

        return handle

    def test_every_page_is_followed_until_a_short_page(self) -> None:
        first = [{"name": f"r{index}"} for index in range(100)]
        second = [{"name": "last"}]

        with mock.patch.object(urllib.request, "urlopen", side_effect=[self.response(first), self.response(second)]) as opened:
            result = build.fetch_repositories("owner", None)

        self.assertEqual(101, len(result))
        self.assertEqual(2, opened.call_count)
        self.assertIn("page=2", opened.call_args_list[1].args[0].full_url)

    def test_a_page_below_the_page_size_ends_the_listing(self) -> None:
        page = [{"name": f"r{index}"} for index in range(99)]

        with mock.patch.object(urllib.request, "urlopen", side_effect=[self.response(page)]) as opened:
            result = build.fetch_repositories("owner", None)

        self.assertEqual(99, len(result))
        self.assertEqual(1, opened.call_count)

    def test_an_empty_body_is_an_error_and_does_not_end_the_listing(self) -> None:
        full = [{"name": f"r{index}"} for index in range(100)]
        empty = mock.MagicMock()
        empty.__enter__.return_value = io.StringIO("")

        for pages in ([empty], [self.response(full), empty]):
            with self.subTest(pages=len(pages)):
                with mock.patch.object(urllib.request, "urlopen", side_effect=pages):
                    with self.assertRaisesRegex(ValueError, "empty body"):
                        build.fetch_repositories("owner", None)

    def test_only_owned_repositories_are_requested(self) -> None:
        with mock.patch.object(urllib.request, "urlopen", side_effect=[self.response([])]) as opened:
            build.fetch_repositories("owner", None)

        self.assertIn("/users/owner/repos?type=owner", opened.call_args_list[0].args[0].full_url)

    def test_token_is_sent_only_when_given(self) -> None:
        with mock.patch.object(urllib.request, "urlopen", side_effect=[self.response([]), self.response([])]) as opened:
            build.fetch_repositories("owner", "secret")
            build.fetch_repositories("owner", None)

        with_token, without_token = (call.args[0] for call in opened.call_args_list)
        self.assertEqual("Bearer secret", with_token.get_header("Authorization"))
        self.assertIsNone(without_token.get_header("Authorization"))


class MainTest(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name) / "site"
        (self.root / "assets").mkdir(parents=True)
        (self.root / "assets" / "picture.txt").write_text("picture")
        (self.root / "style.css").write_text("body {}")
        (self.root / "index.template.html").write_text("<!-- projects:webtrees -->|<!-- projects:libraries -->")
        (self.root / "activity.css").write_text("p {}")
        (self.root / "activity.template.html").write_text(
            "|".join(f"<!-- activity:{name} -->" for name in ("total", "updated", "facts", "heatmap", "monthly", "languages", "repositories"))
        )
        config = dict(CONFIG, descriptions={})
        (self.root / "site.json").write_text(json.dumps(config))
        self.out = Path(self.directory.name) / "dist"

    def run_main(
        self, repositories: list[dict], environment: dict | None = None, activity: mock.MagicMock | None = None
    ) -> tuple[int, str, mock.MagicMock]:
        stderr = io.StringIO()
        with (
            mock.patch.object(build, "ROOT", self.root),
            mock.patch.object(build, "fetch_repositories", return_value=repositories) as fetch,
            mock.patch.object(build, "collect_activity", activity or mock.MagicMock(return_value=support.sample_activity())),
            mock.patch.object(sys, "argv", ["build.py", "--out", str(self.out)]),
            mock.patch.dict(os.environ, environment or {}, clear=False),
            contextlib.redirect_stderr(stderr),
        ):
            return build.main(), stderr.getvalue(), fetch

    def test_successful_build_writes_page_stylesheet_and_assets(self) -> None:
        status, _, _ = self.run_main([repository("alpha"), repository("webtrees-new")])

        self.assertEqual(0, status)
        page = (self.out / "index.html").read_text()
        self.assertIn("https://github.com/owner/alpha", page)
        self.assertIn("https://github.com/owner/webtrees-new", page)
        self.assertEqual("body {}", (self.out / "style.css").read_text())
        self.assertEqual("picture", (self.out / "assets" / "picture.txt").read_text())

    def test_a_successful_build_replaces_an_existing_output(self) -> None:
        self.out.mkdir()
        (self.out / "stale.html").write_text("stale")

        status, _, _ = self.run_main([repository("kept")])

        self.assertEqual(0, status)
        self.assertFalse((self.out / "stale.html").exists())
        self.assertTrue((self.out / "index.html").exists())

    def test_no_cards_fails_and_leaves_an_existing_output_untouched(self) -> None:
        self.out.mkdir()
        (self.out / "index.html").write_text("previous")

        status, stderr, _ = self.run_main([])

        self.assertEqual(1, status)
        self.assertIn("No project cards", stderr)
        self.assertEqual("previous", (self.out / "index.html").read_text())

    def test_repository_without_description_is_named_on_stderr(self) -> None:
        status, stderr, _ = self.run_main([repository("bare", None), repository("kept")])

        self.assertEqual(0, status)
        self.assertIn("Skipped without a usable description: bare", stderr)

    def test_build_writes_the_activity_page_and_its_stylesheet(self) -> None:
        status, _, _ = self.run_main([repository("kept")])

        self.assertEqual(0, status)
        page = (self.out / "activity" / "index.html").read_text()
        self.assertTrue(page.startswith(f"{support.sample_activity().calendar.total:,}|"))
        self.assertNotIn("<!-- activity:", page)
        self.assertEqual("p {}", (self.out / "activity.css").read_text())

    def test_unreadable_activity_fails_and_leaves_an_existing_output_untouched(self) -> None:
        self.out.mkdir()
        (self.out / "index.html").write_text("previous")
        errors = (
            RuntimeError("markup changed"),
            urllib.error.URLError("connection dropped"),
            json.JSONDecodeError("Expecting value", "", 0),
        )

        for error in errors:
            with self.subTest(error=type(error).__name__):
                status, stderr, _ = self.run_main([repository("kept")], activity=mock.MagicMock(side_effect=error))

                self.assertEqual(1, status)
                self.assertIn(f"Could not collect the activity: {error}", stderr)
                self.assertEqual("previous", (self.out / "index.html").read_text())
                self.assertFalse((self.out / "activity").exists())

    def test_activity_is_collected_for_the_owner_with_the_repositories_the_config_and_the_token(self) -> None:
        listed = [repository("kept")]
        collected = mock.MagicMock(return_value=support.sample_activity())

        self.run_main(listed, {"GITHUB_TOKEN": "secret"}, collected)

        collected.assert_called_once_with("owner", listed, dict(CONFIG, descriptions={}), "secret")

    def test_token_of_the_environment_reaches_the_fetch(self) -> None:
        _, _, fetch = self.run_main([repository("kept")], {"GITHUB_TOKEN": "secret"})

        fetch.assert_called_once_with("owner", "secret")


if __name__ == "__main__":
    unittest.main()
