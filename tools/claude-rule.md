
## Work tracker (every session)

My live task board is https://dulguunodgiiv123.github.io/work-tracker/ . Update it with the
`wt` command (`wt --help`); the data is encrypted and `wt` handles that.

- Run these `wt` commands yourself without asking me. They are exempt from "Clarify before acting",
  and `wt` saves to GitHub directly, so never ask me to push or approve anything for the tracker.
- Starting real work on something I track (a report, pipeline, deck, study block): find it in the
  open-task list the start hook gives you, or with `wt list -q "<words>"`, then `wt set <id> --status doing`
  (or `--progress N`). Work that continues an open task goes on that task, never a near-duplicate. If nothing
  matches and the work is more than a one-off answer: `wt add "<short title>" --project "<project>" --status doing`.
  Reuse project names already shown by `wt list --all`.
- When that work is finished and verified: `wt set <id> --status done`. If verification comes later (tomorrow's
  run, my check), leave it at its % with `--note "verify: <what>, <when>"`. Any later session that sees it
  verified marks it done: `wt set <id> --status done --on <day it was verified>` (`--on` puts a change on the
  day it really happened, so past weeks in the Excel are right).
- At the end of every request that changed something (files, reports, data, config, a sent message):
  `wt log "<what changed, about 15 words>" --project "<project>"`. Plain English, concrete. Never put
  passwords, tokens or customers' personal data in it.
- Skip all of this for pure questions, explanations and read-only investigation.
- If `wt` fails (offline, not set up on this PC), say so in one line and carry on. Never block my task on it.
- Mention the update in at most one short line at the end.
- Hooks back this up in Claude Code and Codex (`~/work-tracker/tools/wt_hook.py`, set up by
  `install_hooks.py`). At session start you get the open tasks of the last 7 days, and once a day the stale ones
  (no change for 7+ days): then ask me once in that session, as one numbered list with your guess
  (done / keep / drop), and apply my answers. At the end of a reply that changed something without a `wt`
  update, the stop hook sends you back once to do it.
