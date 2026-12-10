---
name: handoff
description: Write a handoff note so the next session (or person) can pick up exactly where this one stopped — goal, state, decisions, what's next and what's tricky. Invoke as /handoff at the end of a work session.
disable-model-invocation: true
---

# /handoff

Write the note the next person needs, assuming they have the repo and none of
this conversation.

## Gather

From this session: the goal, what was done (check with `git status`,
`git diff --stat`, and `git log` since the session began), decisions made and
why, what was tried and abandoned, and what's still open. Verify the state
instead of recalling it. Run the tests if it's cheap, and say whether they
pass.

## Write

Save the note to `docs/handoffs/<yyyy-mm-dd>-<slug>.md` (create the folder if
needed), unless the repo keeps notes elsewhere or the user asks for it in chat
only:

```markdown
# Handoff: <topic> — <yyyy-mm-dd>

## Goal
<what we're trying to achieve, and why>

## State
- Branch `<name>` at `<short sha>`; <committed / uncommitted changes>
- Tests: <pass / fail (which) / not run>

## Done
- <item> (`path`)

## Decisions
- <decision> — <why>; rejected <alternative> because <reason>

## Next
1. <concrete next step, with the file to start in>

## Watch out
- <traps, flaky things, non-obvious constraints discovered>
```

Be specific: name files, commands, and error messages. "Fix the remaining
tests" is useless. "`test/sync.test.ts` fails on the DST case because
`toLocalDate` ignores the offset (see `src/date.ts:42`)" is a handoff.

Link the file when done. Don't commit it unless asked.
