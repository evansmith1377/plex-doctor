# Plex Doctor

A command-line tool that finds Plex Media Servers on the local network, diagnoses
problems with the server, its storage and its clients, and fixes what it safely
can. Python 3.8+ standard library only, run on Windows, macOS, Linux and
Synology DSM 7. The README is the user guide.

## Commands

```sh
python -m unittest discover -s tests -v              # the test suite; CI runs it on 3.8 (ubuntu-22.04) and 3.13 (windows-latest)
python plexdoctor-run.py --no-update check           # diagnose only, writes plexdoctor-report-<server>.html
python plexdoctor-run.py --no-update fix             # diagnose, then offer each fix
python plexdoctor-run.py --no-update discover        # list servers and players on the network
```

- **Pass `--no-update` (or set `PLEXDOCTOR_NO_UPDATE=1`) when running from a
  working copy.** Every run otherwise checks GitHub first, and on a clean
  `main` it fast-forwards to `origin/main` and restarts itself
  (`plexdoctor/update.py`).
- Running the CLI talks to real servers on the network. `check` and `discover`
  change nothing; `fix` changes server settings and can rename media folders.
  Don't run `fix` against a server without the user's say-so.
- Exit codes: `0` all good, `1` warnings, `2` critical, `3` couldn't connect.

## Layout

- `plexdoctor/cli.py`: argument parsing and the guided wizard (no arguments).
- `plexdoctor/checks/`: one module per category (`network`, `security`,
  `server_settings`, `logs_health`, `library`, `media`, `clients`, `storage`,
  `repairs`). A check is a function decorated with `@check(id, category,
  title)` that takes a `Context` and returns `Finding`s; a finding may carry a
  `Fix` with risk `safe`, `confirm` or `manual` (see `checks/__init__.py`).
- `plexdoctor/plex.py` (Plex API and sign-in), `discovery.py` (GDM and subnet
  scan), `players.py` (client devices), `hostaccess.py` (local, UNC or SSH
  file access to the server), `logs.py` (Plex log parsing), `report.py`
  (console, HTML and JSON output), `config.py`, `update.py`, `util.py`.
- `tests/test_core.py`: unittest suite, built on log and XML fixtures. No
  network.
- `tools/credits-backfill/`: PowerShell scripts that install a scheduled task
  on a Windows Plex server. Separate from the Python package.

## Rules this code depends on

- **Python 3.8 and the standard library only.** DSM 7 ships 3.8, and users
  run it without installing anything. Modules start with
  `from __future__ import annotations` and use `typing.List`/`Optional`; no
  `match`, no third-party imports.
- **`check` never changes anything.** Only a `Fix.apply` changes state, and
  only after the risk level allows it: `safe` may run with `--auto-fix safe`,
  `confirm` always asks, `manual` only explains.
- **Whatever merges to `main` reaches every user on their next run,** through
  the self-update. There is no release step to catch a bad merge.

<!-- seed:github-hygiene -->
## GitHub workflows

- **Pin every action to a full commit SHA**, with the release in a trailing
  comment: `uses: actions/checkout@<sha> # v7.0.1`. A tag can be moved to
  different code; a SHA can't. Dependabot keeps the pins current.
- **Start from no token permissions.** Set `permissions: {}` (or `contents:
  read`) at the top, and grant each job only what it uses.
- **Every `upload-artifact` sets `retention-days`**, short for hand-offs
  between jobs.
- **Spend minutes only on runs that can matter.** Every job sets
  `timeout-minutes` (a hung job otherwise burns six hours). Every workflow
  triggered by `pull_request` has a `concurrency` group that cancels
  superseded PR runs but never runs on the default branch
  (`cancel-in-progress: ${{ github.event_name == 'pull_request' }}`).
  `push` triggers name the default branch, since a branch push is already
  covered by its PR. Expensive jobs (image builds, e2e) get `paths` filters
  when nothing outside those paths can change their result, unless the job is
  a required check: a filtered required check never reports and blocks the PR.
<!-- /seed:github-hygiene -->

<!-- seed:claude-md-house-style -->
## Working agreements

### Done means verified

A change is done when `python -m unittest discover -s tests -v` passes and you have checked the
behavior you changed. That might mean running the test that covers it, the CLI,
or the page in a browser. "It compiles" is not done. If you couldn't verify
something, say exactly what and why. Don't imply you did.

### Scope

Do what was asked. If you notice something else worth fixing, mention it at the
end instead of fixing it in the same change. Unrequested refactors make diffs
harder to review and harder to revert. When the request is ambiguous, ask once,
concretely. When a sensible default exists, pick it and say so.

### Fit the codebase

Before writing something new, look for the existing helper, component, or
pattern, and use it. Match the surrounding naming, error handling, and test
style even where you'd choose differently. Consistency is cheaper than
cleverness. No new dependency without saying what it buys over the platform or
what's already installed.

### Comments

The test for a comment is: **would a reader get something wrong without it?**
Keep comments that record a non-obvious constraint, a rejected alternative, or
an invariant the code can't express. Delete ones that restate the code or
narrate the happy path. Keep them to one or two lines. A long comment guarding
a short check gets skipped, and the one sentence that mattered goes with it.

### Tests

Behavior changes come with tests in the repo's existing style. A bug fix starts
with a test that reproduces the bug. Before trusting a new test, make it fail
once on purpose. Never skip, delete, or loosen a failing test to get green
without saying so. Name tests for the behavior they pin (`a rejected save shows
the server error`), and before adding a test file, look for the one that
already covers the area. A second home for an area starts with one stray test.

### Git

Work on a branch, never directly on the default branch. Commit in coherent
steps, with messages that say what changed and why. Don't push, tag, force-push,
or rewrite published history unless asked. Never commit secrets, `.env` files,
or personal data.

### Raise risks before the PR, not in it

Before calling a branch done, tell the user about the risks you know of: gaps,
shortcuts, unhandled edge cases, anything a reviewer would flag. Ask which to
fix now, while changing course is still cheap. Only the ones they defer go
into the PR, as known follow-ups.

### When blocked

If something fails in a way you don't understand, stop and investigate the cause
before trying alternatives. Don't retry the same command hoping for a different
result, and don't work around a failing check by disabling it. The same goes for
security controls: never loosen a CSP, a permission, an auth check or a
container setting to make something work. Raise it instead. If a permission
or environment limit is the blocker, say so plainly and suggest what the user
can do.
<!-- /seed:claude-md-house-style -->
