---
name: correct
description: Find the mistakes agents keep repeating in this repo and make each one impossible to repeat, preferring architecture, then types, then a lint or check whose error names the fix, then a test, and a doc rule last. Proves each new check fails on a real past mistake. Invoke as /correct, or /correct <mistake> after a repeated correction.
argument-hint: "[mistake]"
disable-model-invocation: true
---

# /correct

Assume every contributor is an agent that sees only the files it opened,
copies the nearest example, and takes the shortest path that passes. A rule in
`CLAUDE.md` is read sometimes; a failing check is read every time. Change the
repo so the wrong change fails, not so it is discouraged.

## 1. Find the mistake classes

With an argument, start from that mistake. Otherwise read recent commits,
reverts, review comments, `CLAUDE.md`/`AGENTS.md`, and comments that explain
workarounds. Group mistakes into classes. A class counts once it has happened
twice; cite both.

## 2. Fix each class at the highest level that works

1. **Architecture.** One owner per piece of state, one supported way per task.
   Hide internals so the wrong import fails. Replace hand-synced lists with
   one source. Delete the old way an agent would copy.
2. **Types.** Make the bad state unrepresentable.
3. **A check whose error names the fix.** A lint rule, script or CI step that
   says which file, function or type to use instead. If the pattern is already
   common, fail only on new occurrences.
4. **A test** of the behavior, not the internals.
5. **A doc rule, last**, only for judgment calls no check can make. Nothing
   fails when an agent skips it.

Say why each higher level didn't work before you settle lower.

## 3. Prove it

Fix the most frequent classes, one commit each. Show each new check failing on
a real past mistake (revert the fix locally, or replay the bad commit), then
passing. Run it the way CI runs it, and wire it into `python -m unittest discover -s tests -v` so it
runs locally and in CI alike. An exception goes on the offending line with a
reason and the owner's name.

## 4. Keep the rule table

Keep a table in `CLAUDE.md` (or `AGENTS.md`) pairing each rule with what
enforces it. When a rule is listed and the mistake still happened, nothing
enforces it: fix it a level higher in the same change. Drop a rule once its
mistake can no longer happen.

**Reply:** each class with its evidence, the level chosen, why a higher level
didn't work, and the proof that the check bites.
