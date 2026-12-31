# Not released yet: fewer tokens and fewer failed scripts in the tab

- **Mistakes in a script are found before it runs.** Wrong names and wrong arguments come back together, with the right
  signature, before SolidWorks is touched.
- **Claude starts with the model in front of it.** The tab reads the model summary while Claude starts and sends it with
  your request.
- **Less looking things up.** The library's functions are on one page Claude always has.
- **Shorter instructions.** The tab's fixed text is 31% shorter (measured).
- **You can see what it costs.** `python usagelog.py` compares requests by version, model, effort or day, on your computer.

What it saves on real requests is not measured yet. Numbers and open checks:
[token savings](../swpanel-dev/token-savings-2026-12-30.md).
