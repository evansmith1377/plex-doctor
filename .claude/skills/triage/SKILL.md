---
name: triage
description: "Triage a bug from a report, error message, log or issue number — reproduce it, find the root cause, and propose (not apply) the fix with a regression test. Invoke as /triage <report, error text, or issue #>."
argument-hint: <bug report | error text | issue number>
disable-model-invocation: true
---

# /triage

Report: `$ARGUMENTS`

If this is an issue number and `gh` is available, read the issue and its
comments first.

## 1. Reproduce

Turn the report into exact steps. Then reproduce the bug: with a failing test
(preferred), a script, or by running the app. Record the exact error text.
Use `python -m unittest discover -s tests -v` to run the suite, and the run commands in CLAUDE.md to
reproduce through the app.

If you can't reproduce it, say so, list what you tried, and give the one or two
facts that would unblock you (environment, data, version). Then stop. Don't
guess at a fix for a bug you haven't seen.

## 2. Root cause

Work from the symptom back to the cause: stack trace, logs, `git log -S` or
`git blame` on the suspect lines, and recent changes in the area. Keep going
until you can explain the **mechanism**: why this input, through this path,
produces this result. Stop at the cause, not the first suspicious line.

Check the blast radius. Do other callers or similar code share the same flaw?

## 3. Report

```markdown
## <one-line summary>
**Severity:** critical | major | minor — <who is affected, how often>
**Repro:** <steps or failing test path>
**Root cause:** <mechanism, with `path:line`>
**Introduced:** <commit/PR if found>
**Fix:** <smallest correct change; alternatives if there's a real trade-off>
**Regression test:** <what it asserts, where it goes>
**Also affected:** <other places with the same flaw, or "none found">
```

Leave the failing test in place if you wrote one. Ask before applying the fix.
