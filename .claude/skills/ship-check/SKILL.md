---
name: ship-check
description: Pre-push gate — run the project's full check, review the diff for leftovers and risk, and give a ship / don't-ship verdict. Invoke as /ship-check before pushing or opening a PR.
disable-model-invocation: true
---

# /ship-check

Answer one question: is this branch ready to push? Don't fix anything without
asking. Report.

## 1. What's shipping

Run `git status`, then `git log --oneline <default-branch>..HEAD`, then
`git diff <default-branch>...HEAD --stat`. Flag uncommitted changes, untracked
files that look like they belong in the change, and commits whose messages
don't describe them.

## 2. Run the gate

Run `python -m unittest discover -s tests -v`. Report pass or fail. On failure, give the first real
error, not the whole log. Then read the CI workflow and name any gating step
this didn't cover, so a local pass isn't read as a green CI run.

## 3. Read the diff

Read the full diff once, looking for:

- Leftovers: debug prints, commented-out code, `TODO`s added without context,
  focused or skipped tests (`.only`, `.skip`, `xit`), temporary files.
- Secrets or personal data: keys, tokens, `.env` contents, real emails, or
  internal URLs.
- Risk: migrations, public API or contract changes, dependency additions,
  config or permission changes, and anything touching auth or payments. These
  deserve a line in the PR description.
- Gaps: behavior changes with no test, and docs or CLAUDE.md that are now
  wrong.

If the diff is non-trivial, get a second read in parallel with step 2. Prefer
the built-in `/code-review` skill if this session has it, plus
`/security-review` when the diff touches input handling, auth, secrets or
workflows. Otherwise dispatch the `code-reviewer` agent
(`roster-review:code-reviewer` from a plugin), if one exists.

## Verdict

```markdown
## Ship check: <branch> → <default-branch>
**Gate:** pass | fail (<first error>); not run locally: <CI steps, or "none">
**Blockers:** <must fix before push, or "none">
**Worth a look:** <non-blocking>
**PR notes:** <risky changes to call out>
**Verdict:** ship | fix blockers first
```
