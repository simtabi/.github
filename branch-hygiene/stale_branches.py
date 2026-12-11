#!/usr/bin/env python3
"""Find Dependabot branches left behind by a pull request that closed without merging.

Why this exists
---------------
`delete_branch_on_merge` fires on merge and nothing else, and Dependabot deletes its own
branch only when Dependabot itself closes the pull request. A pull request closed any other
way — superseded by a folded branch, closed by hand — leaves its branch behind for good, with
nothing watching. Measured 2026-12-10 in `simtabi/get-installer-admin`: #61's branch vanished
when it was closed through Dependabot, while #59's `dependabot/npm_and_yarn/npm-minor-and-patch-*`
survived with content that had already reached `main` by another route.

What it does, and what it deliberately does not
-----------------------------------------------
It reports. A scheduled run never deletes anything: branches are preserved by default, and a
deletion is the owner's decision taken per item with the evidence in front of them. The
evidence is what this produces — for each candidate, the pull request that closed it and
whether every file it changed is already byte-identical on the default branch.

`--delete` exists for the owner at a terminal, dry-run unless `--apply` is given too, in the
same shape as `package-tools`' `prune-merged-branches.sh`. The weekly workflow calls it
without either flag.

Verdicts
--------
``prunable``  closed without merging, and every changed file matches the default branch, so
              nothing unique is at stake
``review``    closed without merging, but it holds a file the default branch does not have, or
              its diff could not be read
``keep``      not a Dependabot branch, or its pull request is open, merged, or absent
"""

from __future__ import annotations

import argparse
import os
import sys
from dataclasses import dataclass, field

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "dependabot"))

import common  # noqa: E402

PRUNABLE = "prunable"
REVIEW = "review"
KEEP = "keep"


class _Unreadable:
    """A lookup that did not answer: rate limit, 5xx, expired token, network.

    Distinct from `None`, which means the file is genuinely not on that ref. Conflating the two
    is how an outage turns into a deletion: two failed reads compare equal, the branch reads as
    identical to the default branch, and `--delete --apply` removes it. An outage must read as
    *unavailable*, never as not-found.
    """

    __slots__ = ()

    def __repr__(self) -> str:  # pragma: no cover - diagnostics only
        return "<unreadable>"


#: Returned by `_blob` when the API did not answer.
UNREADABLE = _Unreadable()

DEFAULT_PREFIX = "dependabot/"


@dataclass
class PullRequest:
    number: int
    state: str
    merged: bool


@dataclass
class Branch:
    name: str
    tip: str
    #: path -> blob sha on this branch, for the files its pull request changed.
    changed_files: dict[str, str] = field(default_factory=dict)
    pull_request: PullRequest | None = None


def classify(branch: Branch, default_blobs: dict[str, str], prefix: str = DEFAULT_PREFIX):
    """Return (verdict, reason) for one branch. Pure: no network, no git."""
    if not branch.name.startswith(prefix):
        return KEEP, f"not a {prefix}* branch"

    pr = branch.pull_request
    if pr is None:
        # No record of why it exists, so there is no evidence to delete it on.
        return KEEP, "no pull request found for this branch"
    if pr.state == "open":
        return KEEP, f"#{pr.number} is open"
    if pr.merged:
        return KEEP, f"#{pr.number} merged; delete_branch_on_merge covers this"

    if not branch.changed_files:
        # A closed pull request changed something. An empty mapping means the diff could not
        # be read, and an unreadable diff must never read as "safe to delete".
        return REVIEW, f"#{pr.number} closed unmerged, but its diff could not be read"

    unreadable = sorted(
        path
        for path in branch.changed_files
        if branch.changed_files[path] is UNREADABLE
        or default_blobs.get(path) is UNREADABLE
    )
    if unreadable:
        # Checked before the comparison, and never folded into it: two UNREADABLE values must
        # not be allowed to compare equal and read as "identical".
        shown = ", ".join(unreadable[:3])
        more = "" if len(unreadable) <= 3 else f" (+{len(unreadable) - 3} more)"
        return (
            REVIEW,
            f"#{pr.number} closed unmerged, but {shown}{more} could not be read on both refs, "
            "so nothing is proven about it",
        )

    differing = [
        path
        for path, blob in sorted(branch.changed_files.items())
        if default_blobs.get(path) != blob
    ]
    if differing:
        shown = ", ".join(differing[:3])
        more = "" if len(differing) <= 3 else f" (+{len(differing) - 3} more)"
        return (
            REVIEW,
            f"#{pr.number} closed unmerged and differs from the default branch in {shown}{more}",
        )

    paths = ", ".join(sorted(branch.changed_files))
    return (
        PRUNABLE,
        f"#{pr.number} closed unmerged; {paths} identical to the default branch",
    )


@dataclass
class Report:
    rows: list[tuple[str, str, str, str]] = field(default_factory=list)
    repos_inspected: int = 0
    branches_inspected: int = 0
    #: (full_name, reason) for a repository the sweep did not look into.
    repos_skipped: list[tuple[str, str]] = field(default_factory=list)

    def add(self, repo: str, branch: str, verdict: str, reason: str) -> None:
        self.rows.append((repo, branch, verdict, reason))

    def count(self, verdict: str) -> int:
        return sum(1 for row in self.rows if row[2] == verdict)

    @property
    def prunable(self):
        return [row for row in self.rows if row[2] == PRUNABLE]

    def floor_failure(self) -> str | None:
        """Why this report must not be believed, or None.

        A sweep whose query silently stopped matching reports a clean estate rather than a
        broken search, so "nothing found" is only meaningful once it has inspected something.
        """
        if self.repos_inspected == 0:
            return "inspected 0 repositories: the repository query returned nothing"
        if self.branches_inspected == 0:
            return (
                f"inspected {self.repos_inspected} repositories and 0 branches: "
                "every repository has at least a default branch, so this is a broken query"
            )
        return None

    def render(self) -> str:
        lines = [
            f"inspected {self.repos_inspected} repository/ies and "
            f"{self.branches_inspected} branch(es); "
            f"skipped {len(self.repos_skipped)} repository/ies",
            f"prunable {self.count(PRUNABLE)}  review {self.count(REVIEW)}  "
            f"keep {self.count(KEEP)}",
            "",
        ]
        for name, reason in self.repos_skipped:
            lines.append(f"{'skipped':9} {name}\n          {reason}")
        for repo, branch, verdict, reason in self.rows:
            if verdict == KEEP:
                continue
            lines.append(f"{verdict:9} {repo}  {branch}\n          {reason}")
        failure = self.floor_failure()
        if failure:
            lines.append(f"\nFLOOR BREACH: {failure}")
        return "\n".join(lines)


def _changed_files(gh, repo: str, number: int) -> dict[str, str]:
    """blob sha per path for the files a pull request changed, as its head has them."""
    files = gh.api(f"repos/{repo}/pulls/{number}/files", paginate=True)
    pr = gh.api(f"repos/{repo}/pulls/{number}")
    head = pr.get("head", {}).get("sha")
    blobs: dict[str, str] = {}
    for item in files:
        path = item.get("filename")
        if not path or not head:
            continue
        blobs[path] = _blob(gh, repo, path, head)
    return blobs


def _blob(gh, repo: str, path: str, ref: str):
    """The blob sha of `path` at `ref`; `None` if absent; `UNREADABLE` if the call failed.

    `gh api` prints its error JSON on **stdout** and exits non-zero, so neither the body nor an
    empty check discriminates a 404 from a rate limit — only the exit status says the call did
    not answer, and this treats every non-zero exit as unreadable. That is deliberately
    conservative: a file the branch added and the default branch lacks then reads as unreadable
    rather than absent, which lands on the same `review` verdict it already had. Only a blob read
    successfully on both refs can make a branch prunable.
    """
    quoted = path.replace("/", "%2F")
    result = gh.run(
        ["api", f"repos/{repo}/contents/{quoted}?ref={ref}", "--jq", ".sha"],
        check=False,
    )
    if result.returncode != 0:
        return UNREADABLE
    sha = result.stdout.strip()
    if not sha or sha.startswith("{"):
        # Exit 0 with no sha, or with a JSON body where a sha was asked for: not an answer.
        return UNREADABLE
    return sha


def collect(gh, repos: list[str], prefix: str = DEFAULT_PREFIX) -> Report:
    report = Report()
    for repo in repos:
        report.repos_inspected += 1
        branches = gh.api(f"repos/{repo}/branches", paginate=True)
        default = gh.api(f"repos/{repo}").get("default_branch", "main")
        for item in branches:
            name = item.get("name", "")
            report.branches_inspected += 1
            if not name.startswith(prefix):
                # Recorded, not skipped: classify() answers from the name alone, so this costs
                # no API call, and leaving it out made the verdict counts fail to sum to the
                # branches inspected -- a report of "keep 0" over two kept branches.
                report.add(repo, name, *classify(Branch(name=name, tip=""), {}, prefix=prefix))
                continue
            owner = repo.split("/", 1)[0]
            prs = gh.api(f"repos/{repo}/pulls?state=all&head={owner}:{name}")
            pull_request = None
            changed: dict[str, str] = {}
            if prs:
                raw = prs[0]
                pull_request = PullRequest(
                    number=raw["number"],
                    state=raw["state"],
                    merged=raw.get("merged_at") is not None,
                )
                if pull_request.state == "closed" and not pull_request.merged:
                    changed = _changed_files(gh, repo, pull_request.number)
            branch = Branch(
                name=name,
                tip=item.get("commit", {}).get("sha", ""),
                changed_files=changed,
                pull_request=pull_request,
            )
            default_blobs = {
                path: _blob(gh, repo, path, default) for path in changed
            }
            verdict, reason = classify(branch, default_blobs, prefix=prefix)
            report.add(repo, name, verdict, reason)
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("repos", nargs="*", help="owner/name; omit to read --owner")
    parser.add_argument("--owner", help="an org whose repositories are swept")
    parser.add_argument("--prefix", default=DEFAULT_PREFIX, help="branch prefix to consider")
    parser.add_argument(
        "--delete",
        action="store_true",
        help="delete the prunable branches (the owner's decision; dry run unless --apply)",
    )
    parser.add_argument("--apply", action="store_true", help="with --delete, actually delete")
    args = parser.parse_args(argv)

    gh = common.Gh()
    policy = common.load_policy()
    repos = list(args.repos)
    skipped: list[tuple[str, str]] = []
    if args.owner:
        if args.owner in common.CLIENT_ACCOUNTS:
            print(f"{args.owner} is client-owned; refusing.", file=sys.stderr)
            return 2
        kind = common.account_kind(policy, args.owner)
        # list_repos returns the API's objects, not names, and an archived, forked or empty
        # repository cannot be swept: an empty one answers 409 on /branches. active_repos is
        # the same filter the Dependabot control plane uses, so one contract covers both.
        listed = common.list_repos(gh, args.owner, kind)
        active, skipped = common.active_repos(gh, policy, listed)
        repos += [repo["full_name"] for repo in active]
    for repo in repos:
        if repo.split("/", 1)[0] in common.CLIENT_ACCOUNTS:
            print(f"{repo} is client-owned; refusing.", file=sys.stderr)
            return 2
    if not repos:
        print("no repositories given.", file=sys.stderr)
        return 2

    report = collect(gh, repos, prefix=args.prefix)
    report.repos_skipped = skipped
    print(report.render())
    common.write_summary("## Stale Dependabot branches\n\n```\n" + report.render() + "\n```\n")

    if report.floor_failure():
        return 1

    if args.delete:
        for repo, branch, _verdict, reason in report.prunable:
            print(f"{'delete' if args.apply else 'would delete'}  {repo}  {branch}  ({reason})")
            if args.apply:
                gh.run(["api", "-X", "DELETE", f"repos/{repo}/git/refs/heads/{branch}"])
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
