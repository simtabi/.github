# Pull request title check

Fails a pull request whose title names something its own diff does not touch.

## Why

A squash merge takes its subject from the pull request title
(`squash_merge_commit_title=PR_TITLE`, set by `package-tools`' `apply-rulesets.sh`), so a title
that misdescribes the change becomes a commit message on the default branch that misdescribes it
for good.

Measured 2026-12-10: `simtabi/get-installer-admin`'s `af7c35b` reads *"Advance the
action-gh-release pin to v3.0.5 (#60)"* over a diff of `package.json` and `package-lock.json`.
The real pin change belonged to `simtabi/get-installer`, where it landed correctly as `a142bf5`.
Nothing was lost, and nothing could be repaired: amending a merged commit needs a history
rewrite and a force-push, and `main`'s ruleset forbids non-fast-forward updates. The correction
is [a comment on the pull request](https://github.com/simtabi/get-installer-admin/pull/60#issuecomment-7605781924)
and that is all it can ever be.

## What it checks

Two rules, both read from what the repository actually contains rather than from a word list:

1. **A file or path named in the title must appear in the diff.** A title saying `composer.lock`
   over a diff touching no `composer.lock` is the defect above.
2. **An action named in the title means the diff must touch a workflow.** A word counts as an
   action only when it matches a `uses:` reference the repository's own workflows already carry,
   so the rule reads the real registry instead of guessing at hyphenated words. This is the rule
   that catches `action-gh-release`.

Deliberately narrow. It says nothing about a title that merely reads badly, only about one that
names a concrete thing its diff contradicts. **A false pass is acceptable; a false failure is
not** — a guard that fails honest pull requests gets ignored, and then it guards nothing. The
first version of this check read `nesbot/carbon` as a path and would have failed every Dependabot
pull request in the estate; `test_two_plain_segments_are_a_package_name_not_a_path` holds that
line.

## Using it

```yaml
jobs:
  title:
    uses: simtabi/.github/.github/workflows/pr-title.yml@main
```

Inputs: `exempt-label` (default `title-check:exempt`) and `warn-only` (default `false`, for a
repository adopting the check). The job mints no token and writes nothing.

A pull request whose title is right and whose rule is wrong passes with the exempt label on it.
The label is the record of that decision, visible on the pull request rather than buried in a
config file.

## Running it by hand

```bash
gh api repos/OWNER/NAME/pulls/N/files --paginate --jq '.[].filename' > /tmp/changed.txt
python3 pr-title/check.py --title "$(gh pr view N --repo OWNER/NAME --json title --jq .title)" \
  --changed-files /tmp/changed.txt --root /path/to/the/checkout
```

## Tests

`python3 -m unittest discover -s pr-title/tests -v` — 20 cases, run by `ci.yml`. Proven able to
fail on 2026-12-10 by disabling the action rule and watching
`test_catches_the_real_defect` go red.
