# Fewer steps per request in the Claude tab (December 2026)

Source: the tab's own logs. On 10.12 a long chat made 91 Claude calls for 15 user messages (about 6 per message),
and its context grew from 18k to 220k tokens. About two thirds of that growth was Claude's own output: thinking,
plus 35 scripts written with Write (72k characters). About a quarter was tool results. 27% of the scripts failed.
The later logs from the same day (two more chats, 36 requests) show the same pattern. The edits that cost the most
were drawing tables, cable placement and display states.

## What changed

| Change | Where |
|---|---|
| `structured-tools` merged: about 30 one-call commands (`mate`, `measure`, `components`, `verify`, ...). The drawing BOM became `drawing_bom` and closing one document became `close_doc`, so the released `bom` (Excel) and `close --under` keep their meaning | swtools.py, contract |
| `move PART --by / --to / --rotate / --like REF / --mirror-of REF --plane x` (one call, reports when mates pulled it back) | swtools.move |
| `measure --bbox` / `--interference`; `mate --a selected --b selected` | swtools.measure_extra, mate |
| `table`: list the drawing's tables, fill one from pasted rows (rows added or deleted to fit), set cells, even row heights, or add a new table at a sheet corner | swtools.table |
| `display_state`: add or activate a state; show these components and hide the rest or make it transparent; set a sub-assembly's state, with a "by hand" answer when SolidWorks refuses | swtools.display_state |
| `swx run - <<'EOF'` / `run -c CODE`: writing and running a script is one call, and the code is in the chat only once | swx.inline_args |
| Every answer is cut at 1500 characters; the whole answer goes to `logs/` and the cut answer gives its path | swx.shorten |
| `swx help MODULE`: signatures only (asmtools: 6k instead of 49k characters) | swx.help_text |
| `card` / `info` on a drawing no longer crash (a drawing has no active configuration) | swpanel_worker.config_name |
| A missing document method names the document ("this is the part X") | swauto._which_doc |
| Prompt: use these commands first, run scripts inline, reach app files with Read/Grep (cat/head/ls on them are refused) | PANEL_PROMPT.md |

## Before / after for three typical requests

"Before" is measured from the logs: tool calls in the turn and characters Claude wrote (tool inputs plus text).
"After" is the expected path with the new commands. It has not been measured live yet.

| Request | Before (log) | After (expected) |
|---|---|---|
| Update a BOM / general table on a drawing from pasted part numbers (11:57, 09:35) | 4 calls (Write 1.25k script, run failed on `SetText` binding, Edit, run), **2.4k chars**. 09:35: 2 calls, 2.1k | **1 call**: `table --selected --rows - <<'EOF'` with the pasted rows, ~0.6k chars. The answer already holds the cells and row heights |
| Make the mirrored cables sit like the first one (12:28 + 12:47) | 12 calls (card, info, 4 Write, 6 run), **13.0k chars** | **3-4 calls**: `info` (or `card`), `move CABLE-7 --mirror-of CABLE-3 --plane x` (or `--like`, `--by`) per cable, then `measure --a THIMBLE --b EYE-BOLT`. About 1k chars |
| Change one dimension | 2 calls (`card`, `set`), about 0.2k chars. Already one command | Same 2 calls. Only the answer is shorter if the card is long |

Plus, on every request that still needs a script:
- Write + run becomes 1 call (inline), and the script is not stored twice.
- A large answer costs at most 1.5k characters of context instead of up to 10k+.
- Library questions take 1 `swx help` call instead of reading 11-49k-character files.

## Not verified yet (needs a live run on a throwaway copy)
`live_tools_test.py COPY.SLDASM` now also covers `move` (by / rotate / to / mirror-of), `measure --bbox` /
`--interference`, `display_state` (add, transparent, hide), `table` (new, list, rows, cell) and `card` on a
drawing. These are the SolidWorks 2019 calls that only a live run can confirm:
- `AssemblyDoc.SetComponentTransparent`
- `IComponent2.ReferencedDisplayState` put
- `ITableAnnotation.SetRowHeight`
- `IDrawingDoc.InsertTableAnnotation2`
