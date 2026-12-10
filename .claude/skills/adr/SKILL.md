---
name: adr
description: Record an architecture decision as a numbered ADR — context, options considered, decision and consequences. Invoke as /adr <decision title>, or /adr supersede <n> <title>.
argument-hint: <decision title> | supersede <n> <title>
disable-model-invocation: true
---

# /adr

Request: `$ARGUMENTS`

## Where

Use the repo's existing ADR folder if there is one (`docs/adr/`,
`docs/decisions/`, `adr/`). Otherwise create `docs/adr/`. Number sequentially
with four digits: `0007-use-sqlite-for-local-storage.md`.

## Gather

From the conversation, the code, and the git history, collect the forces at
play, the options that were really considered, and why one won. If the "why"
or the alternatives aren't clear, ask, in one `AskUserQuestion` round at most.
An ADR with invented reasoning is worse than none.

## Write

```markdown
# <n>. <Decision title, as a statement: "Use SQLite for local storage">

- **Status:** Accepted   <!-- Proposed | Accepted | Superseded by [<m>](…) -->
- **Date:** <yyyy-mm-dd>

## Context
<the problem and forces — constraints, requirements, what made this a decision>

## Options
1. **<option>** — <pros> / <cons>
2. **<option>** — …

## Decision
<what we chose and the deciding reason>

## Consequences
<what becomes easier, what becomes harder, what we must now do or watch>
```

Keep it to one screen. ADRs are records, not essays.

## Supersede

For `supersede <n> <title>`, write the new ADR, then change only the old ADR's
status line to `Superseded by [<new>](<file>)`. Never rewrite an accepted ADR's
content. It is history.

Finish by linking the file. If the repo has a design record (`docs/PLAN.md`)
whose content this decision changes, point out the section that needs updating.
