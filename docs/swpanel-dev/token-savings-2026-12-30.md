# Fewer tokens and fewer failed scripts in the Claude tab (2026-12-30)

Continues [fewer steps](fewer-steps-2026-12.md). The December audit of the tab's logs (57 requests, 508 steps, 28.4M
tokens): 38% of the script runs failed, about 35% of the steps looked something up in the library or its docs, and most
of the output was thinking.

## What changed

| Change | Why | Where |
|---|---|---|
| A script's arguments are checked before it runs, all problems at once, with the real signature | one mistake per run before, each after part of the model was built | scriptcheck.py |
| `result = {...}` of a script comes back | the prompt promised it, the worker dropped it | swpanel_worker.py |
| Write + run in one reply instead of a heredoc | Claude Code refuses most real scripts as a heredoc | PANEL_PROMPT.md, AGENT_PROMPT.md |
| The library on one page (signatures from the source, a working example) in both prompts | the lookups | libmap.py |
| The model card and the selection go with the request, read while Claude Code starts | the first step of almost every request | swpanel_taskpane.py `card_reader` |
| A failure carries the signature and up to two lessons learned on this machine | the lookup after the failure | scriptcheck.explain |
| The prompt is shorter: one syntax list, no repeated or contradicting rules | sent on every step | PANEL_PROMPT.md |
| `head` / `grep` / `ls` on the skill folder are allowed (reading only) | refused, a lost round trip each | `read_rules` |
| tokens.csv also logs version, model, effort, thinking, failed scripts, lookups, refusals | real before / after | usagelog.py |

## Measured (no account, no SolidWorks: `python tools/panel_bench.py [--ref REV]`)

| | v2.9.3 | now |
|---|---|---|
| Instructions of the tab, characters | 40,795 | 28,329 (-31%), library page included |
| Everything fixed on every step (instructions, Claude Code's own text, tools) | 60,192 | 47,726 (-21%) |
| The same for a background agent | 27,619 | 29,316 (+6%: the library page) |
| Example scripts refused by Claude Code | 19 of 27 (heredoc) | 0 of 27 (Write + run), one round trip each |
| `head`, `grep`, `ls` on the skill folder | 3 of 3 refused | 3 of 3 allowed |

Measured on Linux with Claude Code 2.1.358. The repository path is part of the text, so absolute sizes differ a little
on a PC.

## Not measured: needs the tab on a PC, on a copy of a model

The live suite does most of it: `python tests/live/live_suite.py live --spend-tokens --only savings`
(`tests/live/checks/checks_8_savings.py`; `savings_log` needs 20 real requests first).

How many steps, tokens and dollars a real request takes now. After about 20 requests: `python usagelog.py` (old lines
show as `older`). Look at:
1. Steps, tokens, cost and seconds per request; `failed_scripts_%` (the audit: 38%) and `lookups_%` (about 35%).
2. The same five requests before and after: `python swpanel_bench.py LABEL`.
3. `card with the request: ... in N s` in taskpane.log, on a part and on the largest assembly.
4. That Write + run, and `head` on the skill folder, pass on Windows (`denied` in tokens.csv).
5. `"effort": "low"` against `medium` on small changes, with the results checked by measurement.
6. Haiku against Sonnet for agents that build simple parts (`gate` passes, tokens, time).

## Models and effort (checked in Anthropic's documentation, 2026-12-30)

- The names the tab uses already mean the current models: `opus` = Opus 5.6, `sonnet` = Sonnet 5.6, `haiku` = Haiku 5.5.
  Opus and Sonnet 5.6 need Claude Code 2.1.354 or newer. Nothing to change in the code.
- Medium is the documented starting effort for all three, and stays the default. Effort is not switched per request: a
  switch can make the fixed prefix be written to the cache again, which costs more than a small request saves (estimate).
- Reading from the cache is now 1/20 of the input price on Opus and Sonnet, so output and thinking weigh more than
  before: fewer steps and fewer failed scripts save more than a shorter chat.
