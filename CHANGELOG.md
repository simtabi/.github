# Changelog

Releases of simtabi/.github's shared workflows. Tags are final: a change ships as the next version,
and callers pin `go-release.yml@<commit>  # vX.Y.Z`.

## [Unreleased]

### Fixed

- The documented `release-window.yml` caller schedules the `reopen` run three times on Tuesday, at
  12:47, 13:17 and 15:17 New York time, where it ran once. GitHub delays scheduled runs under load and
  may drop them: on 2026-12-01 neither enrolled repository had run the 12:47 one by 13:00, so pull
  requests from the freeze kept a red window check after it lifted. A later run finds nothing red and
  does nothing. `DocumentedReopenSchedule` guards the documented schedule (#45).
- The documented `release-window.yml` caller (README and the workflow's header) now grants its `window`
  job `actions: write` and `pull-requests: read`. GitHub checks the called workflow's `reopen` job against
  the caller job too, so without the grant the release window check never started (`startup_failure`).
  A test pins both documented callers.

## [0.1.3] - 2026-11-18

### Added

- `release-window.yml` takes `mode: reopen`: run from the caller's own Tuesday 12:47 schedule, it re-runs
  the failed release window check of every open pull request, so a check failed during the freeze no
  longer blocks a required merge after the freeze lifts. Only that job holds `actions: write`, with the
  caller's `GITHUB_TOKEN`; the per-pull-request check still holds no permissions.

## [0.1.2] - 2026-11-18

### Added

- The weekly release train (DEC-044): `release-train.yml` cuts a "Release X.Y.Z" pull request on
  Friday 18:07, tags `vX.Y.Z-rc.N` hourly Saturday to Monday, and tags `vX.Y.Z` on the reviewed rc's
  commit on Tuesday 10:17 (retry 12:17), all America/New_York, for the repositories in
  `release-train/train.json` (pilot: `sangehq/authama`, `laranail/package-tools`). It writes nothing
  until `RELEASE_TRAIN_APPLY` is `true`. `release-window.yml` is the reusable freeze check: only
  `release-fix` pull requests merge from Friday 18:00 to Tuesday 12:30. `bot/policy.json` gains the
  `release-train` job (contents and pull requests write). `release-train/tests` covers the version
  bump, the changelog cut, each step's decisions and the freeze check's shell against a fixed clock.

## [0.1.1] - 2026-11-15

### Fixed

- `go-release.yml` publishes a CHANGELOG section longer than a GitHub release allows (125,000
  characters) up to the last whole line that fits, then links the full section in the CHANGELOG at
  the tag. It used to send it whole: GitHub cut the body, the notes check failed and the run stopped
  before attesting provenance (`sangehq/authama` v0.1.0, 157,941 bytes, 2026-11-15). The check now
  compares the notes sent. `go-release/tests` runs the step's own script against a long section.

### Changed

- `templates/health/orgs.json` renders the health set for six more owned orgs: `sangehq`,
  `simsange`, `tayariai`, `tusente`, `simbi-prjs-clt` and `simbi-prjs-int`, each with the
  default entry `new-org-profile.sh` scaffolds, so `render-health.sh --check` covers them.
- `dependabot/policy.json` reconciles and merge-gates `sangehq`, the eleventh owned org, which was
  missing from `accounts.orgs`. It excludes the three repositories on the WIP ignore list
  (`brandgulp/brandgulp.com`, `simbi-prjs-int/creamer.simtabi.com`, `tusente/web-app`) so turning
  the reconciler on opens no pull request against them.

## [0.1.0] - 2026-11-14

First tagged release of the shared workflows. It replaces `v1.0.0` and `v1.0.1`, withdrawn on
2026-11-14 in a planned history reset; a caller pinned to either moves to this version.

- `.github/workflows/go-release.yml`: the reusable Go release pipeline every Go project's
  `release.yml` calls. It publishes on the repository's GitHub release only, on a pushed `vX.Y.Z` tag
  or on request. Inputs: `tag`, `goreleaser-config`, `go-version-file`, `module-alias-prefix`,
  `changelog`, `post-release`, `runs-on`, `environment`, `node-version` (default: latest), and the
  optional `SIGNPATH_API_TOKEN` secret.
- The release job sets `GOPRIVATE` and `GONOSUMDB` to every Simtabi-owned org, so a release fetches
  our own modules from git and never through proxy.golang.org (finding R-INC-13 from the
  `sangehq/authama` review). `go-release/tests/` pins the list.
- `templates/go/release.yml`: the caller to copy.

[Unreleased]: https://github.com/simtabi/.github/compare/v0.1.3...HEAD
[0.1.3]: https://github.com/simtabi/.github/compare/v0.1.2...v0.1.3
[0.1.2]: https://github.com/simtabi/.github/compare/v0.1.1...v0.1.2
[0.1.1]: https://github.com/simtabi/.github/compare/v0.1.0...v0.1.1
[0.1.0]: https://github.com/simtabi/.github/releases/tag/v0.1.0
