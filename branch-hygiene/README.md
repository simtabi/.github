# Branch hygiene

Reports Dependabot branches left behind by a pull request that closed without merging.

## Why

`delete_branch_on_merge` fires on merge and nothing else, and Dependabot deletes its own branch
only when Dependabot itself closes the pull request. A pull request closed any other way —
superseded by a folded branch, closed by hand — leaves its branch behind for good, with nothing
watching.

Measured 2026-12-10 in `simtabi/get-installer-admin`: #61's branch vanished when it was closed
through Dependabot, while #59's `dependabot/npm_and_yarn/npm-minor-and-patch-7fcf45efc0` survived
with content that had already reached `main` by another route. It was found by hand, months after
it stopped mattering, and only because someone went looking.

## It reports; it does not delete

Branches are preserved by default, and a deletion is the owner's decision taken per item with the
evidence in front of them. This produces that evidence. The scheduled run deletes nothing, ever.

For each candidate it gives the pull request that closed it and whether every file it changed is
already byte-identical on the default branch:

| Verdict | Meaning |
|---|---|
| `prunable` | closed without merging, and every changed file matches the default branch, so nothing unique is at stake |
| `review` | closed without merging, but it holds a file the default branch does not have, **or its diff could not be read, or a blob lookup did not answer on both refs** — none of which is ever treated as safe |
| `keep` | not a `dependabot/*` branch, or its pull request is open, merged, or absent |

A branch with no pull request at all is kept: there is no evidence to delete it on.

**A failed read is not an answer.** `_blob` returns `UNREADABLE` — a sentinel distinct from
`None`, which means the file is genuinely not on that ref — whenever the call does not answer: a
rate limit, a 5xx, an expired token, a network drop. `classify` checks for it *before* comparing
blobs and never folds it into the comparison, because two failed lookups would otherwise compare
equal, the branch would read as identical to the default branch, and `--delete --apply` would
remove it. **A mid-sweep rate limit was enough to turn an outage into a deletion.** Only a blob
read successfully on *both* refs can make a branch prunable; `gh api` prints its error JSON on
stdout and exits non-zero, so the exit status is the only thing that discriminates a 404 from a
rate limit.

## Running it

```bash
# one repository, or a whole org
python3 branch-hygiene/stale_branches.py simtabi/get-installer-admin
python3 branch-hygiene/stale_branches.py --owner simtabi

# the owner's own prune, dry run first
python3 branch-hygiene/stale_branches.py --owner simtabi --delete
python3 branch-hygiene/stale_branches.py --owner simtabi --delete --apply
```

Client accounts are refused whatever is asked (`dependabot/common.py` `CLIENT_ACCOUNTS`).

`branch-hygiene.yml` runs it weekly on Monday 15:00 UTC and on demand, minting the existing
read-only `estate-read` grant from `bot/policy.json` — `contents: read` and
`pull-requests: read`, nothing else.

## What it found on its first real run

Measured 2026-12-10 with `--owner simtabi`, read-only, from a personal `gh` login (the workflow
itself has never run — the account billing lock refuses jobs):

```
inspected 67 repository/ies and 113 branch(es); skipped 64 repository/ies
prunable 5  review 1  keep 107
```

| Verdict | Repository | Branch |
|---|---|---|
| prunable | `simtabi/gendia` | `dependabot/docker/docker-minor-and-patch-5e9a996020` (#28) |
| prunable | `simtabi/lacommerce` | `dependabot/github_actions/actions-minor-and-patch-14c4546eb3` (#18) |
| prunable | `simtabi/osaat` | `dependabot/go_modules/src/gomod-minor-and-patch-9391bddab9` (#42) |
| prunable | `simtabi/teamcity-installer` | `dependabot/docker/console/docker-minor-and-patch-c19ba31386` (#11) |
| prunable | `simtabi/vigil` | `dependabot/go_modules/src/gomod-minor-and-patch-fa81aa9201` (#57) |
| review | `simtabi/probaci` | `dependabot/go_modules/.../lipgloss-1.1.1` (#57) — `src/go.mod` and `src/go.sum` differ from the default branch |

Six branches that nothing was going to surface. **None of them has been deleted**, and none will
be by this tool on a schedule; the table is the evidence, and the decision is the owner's, per
item. The 64 skipped are archived, forked, empty or policy-excluded repositories, listed with
their reason rather than dropped — a sweep that quietly skips half an estate reports a cleanliness
it never measured.

## Floors

This report's ordinary answer is "nothing found", and a sweep whose query silently stops matching
reports a clean estate rather than a broken search. So it refuses to be believed until it has
inspected something: zero repositories, or zero branches across them, is a floor breach that
exits non-zero and prints `FLOOR BREACH`. Every repository has at least a default branch, so zero
branches cannot be a real reading.

## Tests

`python3 -m unittest discover -s branch-hygiene/tests -v` — 26 cases, run by `ci.yml`, including
a negative control proving `classify` can return each of its three verdicts and an end-to-end
sweep of `main()`'s `--owner` path. Proven able to fail on 2026-12-10 three times: by letting an
unreadable diff read as prunable, by removing the repository floor, and by handing `main()` the
API's repository objects instead of their names.

`AnOutageIsNotAnAnswer` and `BlobReads` cover the fail-closed rule, each proven red twice over:
once by making `_blob` report a failure as absence again, and once by folding the unreadable
check back into the blob comparison.

That last one is not hypothetical. The `--owner` path crashed on its first live run with
`AttributeError: 'dict' object has no attribute 'split'`, because `common.list_repos` returns the
API's objects and this script had treated them as `owner/name` strings — so the scheduled workflow
would have failed on its first firing while every unit test passed. The pure core had tests and
the shell around it had none. `OwnerSweep` now covers it, with a fake that returns
API-shaped objects precisely so it cannot be more capable than the thing it stands for.
