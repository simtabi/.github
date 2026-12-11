#!/usr/bin/env python3
"""Fail a pull request whose title names something its own diff does not touch.

Why this exists
---------------
A squash merge takes its subject from the pull request title
(`squash_merge_commit_title=PR_TITLE`), so a title that misdescribes the change becomes a
commit message on the default branch that misdescribes it for good. Measured 2026-12-10:
`simtabi/get-installer-admin`'s `af7c35b` reads "Advance the action-gh-release pin to v3.0.5
(#60)" over a diff of `package.json` and `package-lock.json`. The real pin change belonged to
`simtabi/get-installer`, where it landed correctly as `a142bf5`. Nothing was lost and nothing
could be repaired afterwards: amending it would mean rewriting a merged commit on a branch
whose ruleset forbids non-fast-forward updates.

What it checks
--------------
Two rules, both grounded in what the repository actually contains rather than in a word list:

1. **A file or path named in the title must appear in the diff.** A title saying
   `composer.lock` over a diff that touches no `composer.lock` is the defect above.
2. **An action named in the title means the diff must touch a workflow.** The candidate is
   only treated as an action when it matches a `uses:` reference that this repository's own
   workflows already carry, so the rule reads the real registry instead of guessing at
   hyphenated words. That is the rule that catches `action-gh-release`.

Deliberately narrow: it says nothing about titles that merely read badly, only about titles
that name a concrete thing the diff contradicts. A false pass is acceptable here; a false
failure would train people to ignore it.

Escape hatch
------------
A pull request carrying the exempt label (default `title-check:exempt`) passes with a note.
The label is the record of the decision, and it is visible on the pull request rather than
buried in a config file.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

#: Extensions whose presence makes a token unambiguously a filename rather than prose.
FILE_EXTENSIONS = (
    "yml",
    "yaml",
    "json",
    "lock",
    "toml",
    "ini",
    "cfg",
    "md",
    "php",
    "py",
    "js",
    "mjs",
    "cjs",
    "ts",
    "tsx",
    "jsx",
    "go",
    "rs",
    "rb",
    "sh",
    "bash",
    "zsh",
    "ps1",
    "sql",
    "css",
    "scss",
    "html",
    "blade",
    "stub",
    "dockerfile",
    "env",
)

_FILE_RE = re.compile(
    r"(?<![\w/.-])((?:[\w.-]+/)*[\w.-]+\.(?:" + "|".join(FILE_EXTENSIONS) + r"))(?![\w/])",
    re.IGNORECASE,
)

#: A bare path with no extension: three or more segments (`a/b/c`), or two segments whose
#: first begins with a dot (`.github/workflows`).
#:
#: Two plain segments are deliberately NOT a path. `nesbot/carbon`, `softprops/action-gh-release`
#: and `src/get_installer` are indistinguishable by shape, and the first two are what every
#: Dependabot title says — reading them as paths failed every honest dependency pull request
#: when this check was first written. Such a token is handed to the action rule instead, where
#: it fires only if the repository's own workflows actually reference it. Losing `src/foo` from
#: the file rule is the price, and a false pass is the right side to err on.
_PATH_RE = re.compile(
    r"(?<![\w/.-])((?:\.[\w.-]+/[\w.-]+)|(?:[\w.-]+/){2,}[\w.-]+)(?![\w/])"
)

#: `uses: owner/name@ref` and `uses: owner/name/sub@ref`, as a workflow writes it.
_USES_RE = re.compile(r"^\s*-?\s*uses:\s*['\"]?([A-Za-z0-9][\w.-]*)/([\w.-]+)", re.MULTILINE)

DEFAULT_EXEMPT_LABEL = "title-check:exempt"


@dataclass
class Result:
    """What the check concluded, and how much it looked at to conclude it."""

    ok: bool
    problems: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    files_inspected: int = 0
    actions_known: int = 0
    tokens_checked: int = 0

    def report(self) -> str:
        lines = []
        for p in self.problems:
            lines.append(f"FAIL  {p}")
        for n in self.notes:
            lines.append(f"note  {n}")
        lines.append(
            f"inspected {self.files_inspected} changed file(s), "
            f"{self.actions_known} known action(s), "
            f"{self.tokens_checked} title token(s)"
        )
        return "\n".join(lines)


def known_actions(workflow_text: list[str]) -> set[str]:
    """Collect `owner/name` and the bare `name` from every `uses:` line given.

    Both forms are returned because a title says "action-gh-release", not
    "softprops/action-gh-release".
    """
    found: set[str] = set()
    for text in workflow_text:
        for owner, name in _USES_RE.findall(text):
            found.add(f"{owner}/{name}".lower())
            found.add(name.lower())
    return found


def read_workflows(root: Path) -> list[str]:
    """Read every workflow file under `root/.github/workflows`."""
    directory = root / ".github" / "workflows"
    if not directory.is_dir():
        return []
    texts = []
    for path in sorted(directory.iterdir()):
        if path.suffix.lower() in (".yml", ".yaml") and path.is_file():
            texts.append(path.read_text(encoding="utf-8", errors="replace"))
    return texts


def _touches_workflow(changed_files: list[str]) -> bool:
    return any(f.startswith(".github/workflows/") for f in changed_files)


def _matches_a_changed_file(token: str, changed_files: list[str]) -> bool:
    """True when `token` plausibly names one of the changed files.

    Biased towards a match, deliberately: this guard must not fail a pull request whose title
    is honest. A basename match counts, and so does a path suffix, so "release.yml" matches
    ".github/workflows/release.yml" and vice versa.
    """
    needle = token.lower().strip("/")
    for raw in changed_files:
        path = raw.lower()
        if needle == path:
            return True
        if path.endswith("/" + needle) or needle.endswith("/" + path):
            return True
        if "/" not in needle and path.rsplit("/", 1)[-1] == needle:
            return True
        if needle.endswith("/") or path.startswith(needle + "/"):
            return True
    return False


def title_tokens(title: str) -> tuple[set[str], set[str]]:
    """Split a title into (file-or-path tokens, other candidate tokens).

    The second set is every remaining word that could name an action; it is filtered against
    the repository's own `uses:` references by `evaluate`, so a plain English word never
    reaches a rule.
    """
    files = {m.group(1) for m in _FILE_RE.finditer(title)}
    paths = {m.group(1) for m in _PATH_RE.finditer(title) if not _FILE_RE.fullmatch(m.group(1))}
    file_like = files | paths
    words = set()
    for raw in re.split(r"[\s,;:()\[\]'\"`]+", title):
        word = raw.strip(".").strip()
        if not word or word in file_like:
            continue
        words.add(word.lower())
    return file_like, words


def evaluate(
    title: str,
    changed_files: list[str],
    actions: set[str],
    labels: list[str] | None = None,
    exempt_label: str = DEFAULT_EXEMPT_LABEL,
) -> Result:
    """Decide whether `title` is consistent with `changed_files`."""
    labels = labels or []
    result = Result(
        ok=True,
        files_inspected=len(changed_files),
        actions_known=len(actions),
    )

    if not changed_files:
        # A pull request always changes something. An empty list means the caller could not
        # read the diff, and a guard that cannot see its subject must fail rather than pass.
        result.ok = False
        result.problems.append(
            "no changed files were supplied, so the title could not be checked against "
            "anything; this is a broken invocation, not a clean pull request"
        )
        return result

    if exempt_label in labels:
        result.notes.append(f"label {exempt_label!r} present: title not checked")
        return result

    file_like, words = title_tokens(title)

    for token in sorted(file_like):
        result.tokens_checked += 1
        if not _matches_a_changed_file(token, changed_files):
            result.ok = False
            result.problems.append(
                f"the title names {token!r}, but the diff touches no such file"
            )

    for token in sorted(words):
        if token not in actions:
            continue
        result.tokens_checked += 1
        if not _touches_workflow(changed_files):
            result.ok = False
            result.problems.append(
                f"the title names the action {token!r}, but the diff touches no file under "
                ".github/workflows/"
            )

    if not actions:
        result.notes.append(
            "this repository declares no `uses:` references, so the action rule was skipped"
        )

    return result


def _changed_files_from_event(event_path: str | None) -> list[str]:
    """Read changed files from a file written by the workflow (one path per line)."""
    if not event_path:
        return []
    path = Path(event_path)
    if not path.is_file():
        return []
    return [line.strip() for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--title", required=True, help="the pull request title")
    parser.add_argument(
        "--changed-files",
        required=True,
        help="path to a file listing the changed paths, one per line",
    )
    parser.add_argument(
        "--labels",
        default="",
        help="comma-separated label names on the pull request",
    )
    parser.add_argument(
        "--root",
        default=".",
        help="repository root, used to read .github/workflows for `uses:` references",
    )
    parser.add_argument(
        "--exempt-label",
        default=DEFAULT_EXEMPT_LABEL,
        help=f"label that skips the check (default {DEFAULT_EXEMPT_LABEL})",
    )
    parser.add_argument(
        "--warn-only",
        action="store_true",
        help="report but always exit 0, for a repository adopting the check",
    )
    args = parser.parse_args(argv)

    changed = _changed_files_from_event(args.changed_files)
    actions = known_actions(read_workflows(Path(args.root)))
    labels = [label.strip() for label in args.labels.split(",") if label.strip()]

    result = evaluate(
        args.title,
        changed,
        actions,
        labels=labels,
        exempt_label=args.exempt_label,
    )
    print(result.report())

    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as handle:
            handle.write("## Pull request title check\n\n")
            handle.write("```\n" + result.report() + "\n```\n")
            if not result.ok:
                handle.write(
                    f"\nTitle checked: `{args.title}`\n\n"
                    f"Either retitle the pull request to describe its own diff, or add the "
                    f"`{args.exempt_label}` label if the title is right and the rule is wrong.\n"
                )

    if result.ok or args.warn_only:
        return 0
    return 1


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
