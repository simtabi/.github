"""Tests for the pull request title check.

The case that matters is `test_catches_the_real_defect`: it replays
`simtabi/get-installer-admin`'s `af7c35b`, the commit this guard exists because of. The rest
hold the line against the failure a guard like this really dies of, which is not missing a
defect but failing honest pull requests until people stop reading it.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import check  # noqa: E402

WORKFLOW_WITH_ACTIONS = """
name: release
on:
  push:
    tags: ['v*.*.*']
jobs:
  release:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v7
      - uses: softprops/action-gh-release@f1d5d0e1f1e0e8e5e4e3e2e1e0e9e8e7e6e5e4e3 # v3.0.5
"""


class KnownActions(unittest.TestCase):
    def test_collects_both_the_qualified_and_bare_name(self):
        actions = check.known_actions([WORKFLOW_WITH_ACTIONS])
        self.assertIn("softprops/action-gh-release", actions)
        self.assertIn("action-gh-release", actions)
        self.assertIn("actions/checkout", actions)
        self.assertIn("checkout", actions)

    def test_returns_nothing_for_a_workflow_with_no_uses(self):
        # The negative control: the collector must be able to return empty, or a later
        # "no action named in the title" pass proves nothing.
        self.assertEqual(check.known_actions(["name: x\non: push\njobs: {}\n"]), set())


class TitleTokens(unittest.TestCase):
    def test_picks_out_filenames_and_paths(self):
        file_like, words = check.title_tokens(
            "Point .github/workflows/release.yml at composer.lock and tidy .github/workflows"
        )
        self.assertIn(".github/workflows/release.yml", file_like)
        self.assertIn("composer.lock", file_like)
        self.assertIn(".github/workflows", file_like)
        self.assertNotIn("tidy", file_like)
        self.assertIn("tidy", words)

    def test_two_plain_segments_are_a_package_name_not_a_path(self):
        # `nesbot/carbon` and `src/get_installer` have the same shape, and the first is what
        # every Dependabot title says. Reading it as a path failed every honest dependency
        # pull request, so such a token goes to the action rule instead of the file rule.
        file_like, words = check.title_tokens("Bump nesbot/carbon and tidy src/get_installer")
        self.assertEqual(file_like, set())
        self.assertIn("nesbot/carbon", words)
        self.assertIn("src/get_installer", words)

    def test_prose_is_not_mistaken_for_a_file(self):
        file_like, _ = check.title_tokens(
            "Stop the installer refusing a mismatch, and say why it refused."
        )
        self.assertEqual(file_like, set())


class TheRealDefect(unittest.TestCase):
    def test_catches_the_real_defect(self):
        """af7c35b: an action-gh-release title over an npm lockfile diff."""
        result = check.evaluate(
            "Advance the action-gh-release pin to v3.0.5",
            ["package.json", "package-lock.json"],
            check.known_actions([WORKFLOW_WITH_ACTIONS]),
        )
        self.assertFalse(result.ok)
        self.assertEqual(len(result.problems), 1)
        self.assertIn("action-gh-release", result.problems[0])
        self.assertIn(".github/workflows/", result.problems[0])

    def test_passes_the_same_title_in_the_repository_it_belonged_to(self):
        """a142bf5: the identical title, over the diff that justifies it."""
        result = check.evaluate(
            "Advance the action-gh-release pin to v3.0.5",
            [".github/workflows/release.yml"],
            check.known_actions([WORKFLOW_WITH_ACTIONS]),
        )
        self.assertTrue(result.ok, result.report())


class FileRules(unittest.TestCase):
    def test_a_named_file_absent_from_the_diff_fails(self):
        result = check.evaluate(
            "Fix the composer.lock drift",
            ["src/Thing.php"],
            set(),
        )
        self.assertFalse(result.ok)
        self.assertIn("composer.lock", result.problems[0])

    def test_a_basename_matches_a_full_path(self):
        result = check.evaluate(
            "Rewrite release.yml for the new train",
            [".github/workflows/release.yml"],
            set(),
        )
        self.assertTrue(result.ok, result.report())

    def test_a_full_path_matches_a_basename_diff(self):
        result = check.evaluate(
            "Rewrite .github/workflows/release.yml",
            ["release.yml"],
            set(),
        )
        self.assertTrue(result.ok, result.report())

    def test_a_directory_prefix_matches_files_under_it(self):
        result = check.evaluate(
            "Tidy src/get_installer",
            ["src/get_installer/__main__.py"],
            set(),
        )
        self.assertTrue(result.ok, result.report())


class FalseFailures(unittest.TestCase):
    """What this guard must never do."""

    def test_an_ordinary_title_passes(self):
        for title in (
            "Take the grouped minor and patch dependency updates",
            "Upgrade to Laravel 13 and raise the PHP floor to 8.3",
            "Support and test Python 3.14 and 3.15",
            "Guard the unmigrated database case and document it",
        ):
            with self.subTest(title=title):
                result = check.evaluate(
                    title,
                    ["composer.json", "composer.lock", "CHANGELOG.md"],
                    check.known_actions([WORKFLOW_WITH_ACTIONS]),
                )
                self.assertTrue(result.ok, f"{title}: {result.report()}")

    def test_a_word_that_is_not_an_action_is_never_a_rule(self):
        # "checkout" is a known action; "minor" is not. A title using the English word must
        # not be read as naming an action.
        result = check.evaluate(
            "Take the minor and patch updates",
            ["composer.lock"],
            {"actions/checkout", "checkout"},
        )
        self.assertTrue(result.ok, result.report())

    def test_a_version_string_is_not_a_filename(self):
        result = check.evaluate(
            "Bump nesbot/carbon from 3.15.1 to 3.15.2",
            ["composer.lock"],
            set(),
        )
        self.assertTrue(result.ok, result.report())


class EscapeHatchAndFloors(unittest.TestCase):
    def test_the_exempt_label_skips_the_check(self):
        result = check.evaluate(
            "Advance the action-gh-release pin to v3.0.5",
            ["package-lock.json"],
            check.known_actions([WORKFLOW_WITH_ACTIONS]),
            labels=[check.DEFAULT_EXEMPT_LABEL],
        )
        self.assertTrue(result.ok)
        self.assertTrue(any("not checked" in note for note in result.notes))

    def test_an_empty_diff_fails_rather_than_passes(self):
        # Assert the size of what was inspected: a guard handed nothing must go red, or a
        # broken invocation reports a clean pull request.
        result = check.evaluate("Anything at all", [], set())
        self.assertFalse(result.ok)
        self.assertIn("no changed files", result.problems[0])

    def test_the_result_reports_what_it_inspected(self):
        result = check.evaluate(
            "Rewrite release.yml",
            [".github/workflows/release.yml", "CHANGELOG.md"],
            {"actions/checkout", "checkout"},
        )
        self.assertEqual(result.files_inspected, 2)
        self.assertEqual(result.actions_known, 2)
        self.assertGreaterEqual(result.tokens_checked, 1)
        self.assertIn("inspected 2 changed file(s)", result.report())

    def test_a_repository_with_no_workflows_says_so(self):
        result = check.evaluate("Rewrite something", ["README.md"], set())
        self.assertTrue(result.ok)
        self.assertTrue(any("no `uses:` references" in note for note in result.notes))


class ReadWorkflows(unittest.TestCase):
    def test_reads_only_yaml_from_the_workflows_directory(self):
        import tempfile

        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            directory = root / ".github" / "workflows"
            directory.mkdir(parents=True)
            (directory / "ci.yml").write_text(WORKFLOW_WITH_ACTIONS, encoding="utf-8")
            (directory / "notes.txt").write_text("uses: evil/action@v1", encoding="utf-8")
            texts = check.read_workflows(root)
            self.assertEqual(len(texts), 1)
            actions = check.known_actions(texts)
            self.assertIn("action-gh-release", actions)
            self.assertNotIn("evil/action", actions)

    def test_a_repository_without_the_directory_returns_nothing(self):
        import tempfile

        with tempfile.TemporaryDirectory() as raw:
            self.assertEqual(check.read_workflows(Path(raw)), [])


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
