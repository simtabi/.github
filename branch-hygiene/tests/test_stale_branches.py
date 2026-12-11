"""Tests for the stale Dependabot branch report.

The two that carry the design are `test_the_real_case_is_prunable` and
`test_the_other_real_case_is_kept`: together they replay
`simtabi/get-installer-admin` #59 and #61 as they actually were on 2026-12-10. The rest hold
the floors, because this report's ordinary answer is "nothing found", and a check whose clean
answer is an empty result has to be able to prove it can answer otherwise.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import stale_branches as sb  # noqa: E402


def branch(name, pr=None, changed=None, tip="deadbeef"):
    return sb.Branch(name=name, tip=tip, changed_files=changed or {}, pull_request=pr)


class RealCases(unittest.TestCase):
    def test_the_real_case_is_prunable(self):
        """#59: closed unmerged, and both files already identical on main."""
        verdict, reason = sb.classify(
            branch(
                "dependabot/npm_and_yarn/npm-minor-and-patch-7fcf45efc0",
                pr=sb.PullRequest(59, "closed", merged=False),
                changed={
                    "package.json": "612fd7750ad2",
                    "package-lock.json": "002e297d64a0",
                },
            ),
            {"package.json": "612fd7750ad2", "package-lock.json": "002e297d64a0"},
        )
        self.assertEqual(verdict, sb.PRUNABLE)
        self.assertIn("#59", reason)
        self.assertIn("identical", reason)

    def test_the_other_real_case_is_kept(self):
        """#61's branch was already gone, so the sweep never sees it; an open one is kept."""
        verdict, reason = sb.classify(
            branch(
                "dependabot/composer/nesbot/carbon-3.15.2",
                pr=sb.PullRequest(61, "open", merged=False),
            ),
            {},
        )
        self.assertEqual(verdict, sb.KEEP)
        self.assertIn("#61 is open", reason)


class Verdicts(unittest.TestCase):
    def test_a_branch_holding_unique_content_is_for_review_not_pruning(self):
        verdict, reason = sb.classify(
            branch(
                "dependabot/composer/some-package",
                pr=sb.PullRequest(7, "closed", merged=False),
                changed={"composer.lock": "aaa", "composer.json": "bbb"},
            ),
            {"composer.lock": "zzz", "composer.json": "bbb"},
        )
        self.assertEqual(verdict, sb.REVIEW)
        self.assertIn("composer.lock", reason)

    def test_an_unreadable_diff_is_review_never_prunable(self):
        verdict, reason = sb.classify(
            branch(
                "dependabot/npm_and_yarn/thing",
                pr=sb.PullRequest(8, "closed", merged=False),
                changed={},
            ),
            {},
        )
        self.assertEqual(verdict, sb.REVIEW)
        self.assertIn("could not be read", reason)

    def test_a_merged_pull_request_is_left_to_github(self):
        verdict, reason = sb.classify(
            branch("dependabot/x", pr=sb.PullRequest(9, "closed", merged=True)),
            {},
        )
        self.assertEqual(verdict, sb.KEEP)
        self.assertIn("delete_branch_on_merge", reason)

    def test_a_branch_with_no_pull_request_is_kept(self):
        verdict, reason = sb.classify(branch("dependabot/x"), {})
        self.assertEqual(verdict, sb.KEEP)
        self.assertIn("no pull request", reason)

    def test_a_branch_outside_the_prefix_is_never_touched(self):
        for name in ("main", "feat/thing", "chore/fold-dependabot-2026-12-10"):
            with self.subTest(name=name):
                verdict, _ = sb.classify(
                    branch(name, pr=sb.PullRequest(1, "closed", merged=False)), {}
                )
                self.assertEqual(verdict, sb.KEEP)

    def test_a_missing_path_on_the_default_branch_is_a_difference(self):
        # The file exists on the branch and not on main at all: that is unique content.
        verdict, _ = sb.classify(
            branch(
                "dependabot/x",
                pr=sb.PullRequest(10, "closed", merged=False),
                changed={"new-file.json": "aaa"},
            ),
            {},
        )
        self.assertEqual(verdict, sb.REVIEW)


class AnOutageIsNotAnAnswer(unittest.TestCase):
    """A failed read must never read as "identical", because the verdict drives a deletion.

    `_blob` returned `None` for every failure, so two failed lookups compared equal, the branch
    read as identical to the default branch, and `--delete --apply` would have removed it. A rate
    limit mid-sweep was enough. An outage reads as unavailable, never as not-found.
    """

    def test_both_refs_unreadable_is_review_not_prunable(self):
        verdict, reason = sb.classify(
            branch(
                "dependabot/npm_and_yarn/x",
                pr=sb.PullRequest(1, "closed", merged=False),
                changed={"package.json": sb.UNREADABLE},
            ),
            {"package.json": sb.UNREADABLE},
        )
        self.assertEqual(verdict, sb.REVIEW)
        self.assertIn("could not be read", reason)
        self.assertIn("package.json", reason)

    def test_the_branch_side_unreadable_is_review(self):
        verdict, _ = sb.classify(
            branch(
                "dependabot/x",
                pr=sb.PullRequest(2, "closed", merged=False),
                changed={"go.mod": sb.UNREADABLE},
            ),
            {"go.mod": "abc123"},
        )
        self.assertEqual(verdict, sb.REVIEW)

    def test_the_default_side_unreadable_is_review(self):
        verdict, _ = sb.classify(
            branch(
                "dependabot/x",
                pr=sb.PullRequest(3, "closed", merged=False),
                changed={"go.mod": "abc123"},
            ),
            {"go.mod": sb.UNREADABLE},
        )
        self.assertEqual(verdict, sb.REVIEW)

    def test_one_unreadable_path_among_readable_ones_still_blocks_pruning(self):
        verdict, reason = sb.classify(
            branch(
                "dependabot/x",
                pr=sb.PullRequest(4, "closed", merged=False),
                changed={"a": "same", "b": sb.UNREADABLE, "c": "same"},
            ),
            {"a": "same", "b": "same", "c": "same"},
        )
        self.assertEqual(verdict, sb.REVIEW)
        self.assertIn("b", reason)

    def test_the_sentinel_is_not_none_and_not_a_sha(self):
        # The negative control: if UNREADABLE were None or "", the guard above would be
        # indistinguishable from the absent-file case it must not be confused with.
        self.assertIsNotNone(sb.UNREADABLE)
        self.assertNotEqual(sb.UNREADABLE, "")
        self.assertNotEqual(sb.UNREADABLE, None)
        self.assertIsNot(sb.UNREADABLE, None)


class BlobReads(unittest.TestCase):
    """`_blob` must report a failed call as unreadable, never as absence."""

    class Gh:
        def __init__(self, returncode, stdout):
            self.returncode = returncode
            self.stdout = stdout

        def run(self, args, input_text=None, check=True):
            import types

            return types.SimpleNamespace(returncode=self.returncode, stdout=self.stdout, stderr="")

    def test_a_successful_read_returns_the_sha(self):
        self.assertEqual(sb._blob(self.Gh(0, "deadbeef\n"), "o/r", "f", "ref"), "deadbeef")

    def test_a_non_zero_exit_is_unreadable(self):
        # gh prints its 404 JSON on stdout and exits non-zero, so the body discriminates nothing
        # and only the status does.
        body = '{"message":"Not Found","status":"404"}'
        self.assertIs(sb._blob(self.Gh(1, body), "o/r", "f", "ref"), sb.UNREADABLE)

    def test_empty_output_is_unreadable(self):
        self.assertIs(sb._blob(self.Gh(0, "\n"), "o/r", "f", "ref"), sb.UNREADABLE)

    def test_a_json_body_where_a_sha_was_asked_for_is_unreadable(self):
        body = '{"message":"API rate limit exceeded"}'
        self.assertIs(sb._blob(self.Gh(0, body), "o/r", "f", "ref"), sb.UNREADABLE)


class Floors(unittest.TestCase):
    """This report's normal answer is "nothing found", so it must drive its own controls."""

    def test_zero_repositories_is_a_floor_breach(self):
        report = sb.Report()
        self.assertIsNotNone(report.floor_failure())
        # Assert on text only the repository floor emits. "0 repositories" alone also
        # appears in the branch floor's message, so asserting that passed with this rule
        # deleted — a test that cannot fail for its own subject.
        self.assertIn("repository query returned nothing", report.floor_failure())
        self.assertIn("FLOOR BREACH", report.render())

    def test_zero_branches_is_a_floor_breach(self):
        report = sb.Report()
        report.repos_inspected = 3
        self.assertIsNotNone(report.floor_failure())
        self.assertIn("0 branches", report.floor_failure())

    def test_a_real_sweep_with_nothing_found_passes_the_floor(self):
        report = sb.Report()
        report.repos_inspected = 2
        report.branches_inspected = 9
        report.add("simtabi/a", "main", sb.KEEP, "not a dependabot/* branch")
        self.assertIsNone(report.floor_failure())
        self.assertNotIn("FLOOR BREACH", report.render())
        self.assertIn("prunable 0", report.render())

    def test_the_report_counts_and_lists_only_what_needs_acting_on(self):
        report = sb.Report()
        report.repos_inspected = 1
        report.branches_inspected = 4
        report.add("simtabi/a", "main", sb.KEEP, "not a dependabot/* branch")
        report.add("simtabi/a", "dependabot/x", sb.PRUNABLE, "#1 closed unmerged; identical")
        report.add("simtabi/a", "dependabot/y", sb.REVIEW, "#2 differs")
        rendered = report.render()
        self.assertEqual(report.count(sb.PRUNABLE), 1)
        self.assertEqual(len(report.prunable), 1)
        self.assertIn("dependabot/x", rendered)
        self.assertIn("dependabot/y", rendered)
        self.assertNotIn("  main  ", rendered)
        self.assertIn("inspected 1 repository/ies and 4 branch(es)", rendered)


class CountsReconcile(unittest.TestCase):
    def test_every_inspected_branch_gets_a_verdict(self):
        """A report whose verdicts do not sum to what it inspected is under-reporting.

        Found 2026-12-10 by running the live path: collect() skipped non-Dependabot branches
        instead of recording them, so a sweep of two repositories printed "inspected 2
        branch(es)" and "keep 0".
        """
        report = sb.Report()
        report.repos_inspected = 2
        report.branches_inspected = 3
        report.add("simtabi/a", "main", sb.KEEP, "not a dependabot/* branch")
        report.add("simtabi/b", "main", sb.KEEP, "not a dependabot/* branch")
        report.add("simtabi/b", "dependabot/x", sb.PRUNABLE, "#1 closed unmerged; identical")
        total = report.count(sb.KEEP) + report.count(sb.REVIEW) + report.count(sb.PRUNABLE)
        self.assertEqual(total, report.branches_inspected)
        self.assertIn("keep 2", report.render())


class NegativeControl(unittest.TestCase):
    def test_classify_can_return_each_verdict(self):
        # A classifier that can only ever answer one way proves nothing about the estate.
        seen = {
            sb.classify(branch("main"), {})[0],
            sb.classify(
                branch(
                    "dependabot/a",
                    pr=sb.PullRequest(1, "closed", merged=False),
                    changed={"f": "x"},
                ),
                {"f": "x"},
            )[0],
            sb.classify(
                branch(
                    "dependabot/b",
                    pr=sb.PullRequest(2, "closed", merged=False),
                    changed={"f": "x"},
                ),
                {"f": "y"},
            )[0],
        }
        self.assertEqual(seen, {sb.KEEP, sb.PRUNABLE, sb.REVIEW})


class FakeGh:
    """Stands in for common.Gh, returning what the real API returns and nothing more.

    The repository objects carry `full_name`, `archived` and `size` because that is what
    `orgs/{org}/repos` answers, and the real `common.active_repos` is left to filter them. A
    double that handed back bare names would test a world where the defect this test exists for
    -- main() treating API objects as "owner/name" strings -- cannot happen.
    """

    def __init__(self, responses, blobs):
        self.responses = responses
        self.blobs = blobs
        self.paths = []

    def api(self, path, paginate=False):
        self.paths.append(path)
        if path not in self.responses:
            raise AssertionError(f"unexpected API path: {path}")
        return self.responses[path]

    def run(self, args, input_text=None, check=True):
        import types

        key = args[1] if len(args) > 1 else ""
        if key in self.blobs:
            return types.SimpleNamespace(returncode=0, stdout=self.blobs[key] + "\n", stderr="")
        return types.SimpleNamespace(returncode=1, stdout="", stderr="not found")


class OwnerSweep(unittest.TestCase):
    """main()'s --owner path: the one the scheduled workflow runs."""

    def setUp(self):
        self.responses = {
            "orgs/simtabi/repos?type=all&per_page=100": [
                {"full_name": "simtabi/a", "size": 20},
                {"full_name": "simtabi/dead", "size": 5, "archived": True},
                {"full_name": "simtabi/forked", "size": 5, "fork": True},
            ],
            "repos/simtabi/a": {"default_branch": "main"},
            "repos/simtabi/a/branches": [
                {"name": "main", "commit": {"sha": "m0"}},
                {"name": "dependabot/npm_and_yarn/x", "commit": {"sha": "b0"}},
            ],
            "repos/simtabi/a/pulls?state=all&head=simtabi:dependabot/npm_and_yarn/x": [
                {"number": 9, "state": "closed", "merged_at": None}
            ],
            "repos/simtabi/a/pulls/9": {"head": {"sha": "headsha"}},
            "repos/simtabi/a/pulls/9/files": [{"filename": "package.json"}],
        }
        self.blobs = {
            "repos/simtabi/a/contents/package.json?ref=headsha": "sameblob",
            "repos/simtabi/a/contents/package.json?ref=main": "sameblob",
        }
        self.real_gh = sb.common.Gh
        self.real_kind = sb.common.account_kind
        sb.common.Gh = lambda: FakeGh(self.responses, self.blobs)
        sb.common.account_kind = lambda policy, owner: "org"

    def tearDown(self):
        sb.common.Gh = self.real_gh
        sb.common.account_kind = self.real_kind

    def test_an_owner_sweep_finds_a_prunable_branch(self):
        rc = sb.main(["--owner", "simtabi"])
        self.assertEqual(rc, 0)

    def test_the_archived_and_forked_repositories_are_skipped_visibly(self):
        # They cannot be swept, and a silent skip is how a sweep reports an estate it never read.
        report = None

        real_collect = sb.collect

        def capture(gh, repos, prefix=sb.DEFAULT_PREFIX):
            nonlocal report
            report = real_collect(gh, repos, prefix=prefix)
            return report

        sb.collect = capture
        try:
            sb.main(["--owner", "simtabi"])
        finally:
            sb.collect = real_collect

        self.assertEqual(report.repos_inspected, 1)
        self.assertEqual(report.count(sb.PRUNABLE), 1)
        self.assertEqual(report.count(sb.KEEP), 1)
        names = [name for name, _ in report.repos_skipped]
        self.assertEqual(names, ["simtabi/dead", "simtabi/forked"])
        rendered = report.render()
        self.assertIn("skipped 2 repository/ies", rendered)
        self.assertIn("simtabi/dead", rendered)
        self.assertIsNone(report.floor_failure())

    def test_a_client_account_is_refused(self):
        self.assertEqual(sb.main(["--owner", "adelsaiq"]), 2)
        self.assertEqual(sb.main(["adelsaiq/anything"]), 2)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
