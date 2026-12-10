---
name: plan-feature
description: Interview the user about a feature, then write a scoped implementation plan with acceptance criteria and shippable steps. Invoke as /plan-feature <short description>.
argument-hint: <feature description>
disable-model-invocation: true
---

# /plan-feature

Feature: `$ARGUMENTS`

## 1. Understand before asking

Read the code the feature touches, plus CLAUDE.md or AGENTS.md and any design
record. Work out what already exists, what has to change, and what is genuinely
undecided.

## 2. Interview

Ask only what the code can't answer: the problem being solved, who it's for,
must-haves versus nice-to-haves, constraints, and how the user will know it
works. Use `AskUserQuestion` with concrete options and your recommendation
first. One or two rounds is usually enough. Don't ask about things you can
decide sensibly yourself. Decide them and list them under **Decisions**.

If `product-manager` or `software-architect` agents exist (in `.claude/agents/`,
or from a plugin as `roster-planning:product-manager`) and the feature is
large or crosses modules, hand them the interview results rather than doing
their job inline.

## 3. Write the plan

Save the plan to `docs/plans/<yyyy-mm-dd>-<slug>.md` (create the folder if
needed), unless the repo already keeps plans somewhere else:

```markdown
# <Feature>

## Problem
## Scope
**In:** … **Out:** …
## Acceptance criteria
1. <observable behavior>
## Decisions
- <decision> — <why> (made by: user | planner)
## Design
<components touched with paths, interface/data changes, failure handling>
## Steps
1. <shippable step> — <files> — <how to verify>
## Risks & open questions
```

Every step should leave the repo working and tested. If a step can't, merge it
with the next one.

## 4. Hand back

Summarize the plan in five lines or fewer, link the file, and ask whether to
start on step 1. Don't start implementing until the user says so.
