---
name: catchup
description: Catch the user up in plain words on what changed since their last message, then list every decision waiting on them with your pick, so they can act from the reply alone. Read-only. Invoke as /catchup when returning to a session, or when the last reply didn't land.
disable-model-invocation: true
---

# /catchup

Assume the user remembers their own last message and nothing after it.
Notifications, CI results and subagent reports are not their messages. Keep
this turn read-only: check state, change nothing, post nothing.

## Gather

Collect what happened since their last message: your own work, subagent
reports, PR and CI events. Check the current state of each PR, run or task
you mention rather than repeating what an earlier message said. Collect every
decision only the user can make (an approval, a merge, a product choice,
access you lack), including ones raised earlier and still open. Work you can
still do yourself is not a decision.

## Write

Open with one sentence: what waits on them, or that nothing does.

**What happened**, under about 100 words: one short line per thing they asked
for, saying what came of it and whether it is done, running, failed or
unchecked. Say what changed for them, not how ("search is fast again", not
"added an index to the query planner"). Drop hashes, paths, commands and
counts unless they need one to act. Never call something done that still
waits on them.

**Waiting on you**: one bullet per decision with the item's link, what it
changes for users, the evidence, the risk (even when low), and your pick.
Where several items share a decision, state the decision and pick once, then
one line per item, riskiest first. For a choice between options, give each
option's gain and cost.

Plain words, short sentences, no jargon. If a fact needs context to make
sense, give the context or leave the fact out.
