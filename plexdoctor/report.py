"""Console summary, JSON export and a self-contained HTML report."""
from __future__ import annotations

import html
import json
from dataclasses import asdict
from datetime import datetime
from typing import List

from .checks import Finding
from .util import color, say

ICON = {"critical": "✖", "warning": "▲", "info": "●", "ok": "✔"}
COLOR = {"critical": "red", "warning": "yellow", "info": "cyan", "ok": "green"}


def print_summary(findings: List[Finding], show_ok: bool = False) -> None:
    counts = {s: sum(1 for f in findings if f.severity == s) for s in ICON}
    say("")
    say("%d critical, %d warnings, %d notes, %d OK" % (counts["critical"], counts["warning"], counts["info"], counts["ok"]),
        "bold")
    for f in findings:
        if f.severity == "ok" and not show_ok:
            continue
        fixable = ""
        if f.fix:
            fixable = color("  [fix: %s]" % ("auto" if f.fix.risk == "safe" else "asks" if f.fix.apply else "manual"), "grey")
        say("%s %s%s" % (color(ICON[f.severity], COLOR[f.severity]), f.title, fixable))


def to_json(findings: List[Finding], server_info: dict) -> str:
    rows = []
    for f in findings:
        d = asdict(f)
        if f.fix:
            d["fix"] = {"summary": f.fix.summary, "risk": f.fix.risk, "automatic": f.fix.apply is not None,
                        "manual_steps": f.fix.manual_steps}
        rows.append(d)
    return json.dumps({"server": server_info, "generated": datetime.now().isoformat(timespec="seconds"),
                       "findings": rows}, indent=2)


def to_html(findings: List[Finding], server_info: dict) -> str:
    e = html.escape
    counts = {s: sum(1 for f in findings if f.severity == s) for s in ICON}
    cards = []
    for f in findings:
        ev = "".join("<li><code>%s</code></li>" % e(x) for x in f.evidence)
        fix = ""
        if f.fix:
            fix = '<div class="fix"><b>Fix (%s):</b> %s%s</div>' % (
                e({"safe": "automatic, safe", "confirm": "asks first", "manual": "manual"}[f.fix.risk]),
                e(f.fix.summary), ("<br><i>Result: %s</i>" % e(f.fix_result)) if f.fix_result else "")
        cards.append('<details class="f %s"%s><summary><span class="sev">%s</span> %s <span class="cat">%s</span></summary>'
                     '<p>%s</p>%s%s<div class="id">%s</div></details>' % (
                         f.severity, " open" if f.severity in ("critical", "warning") else "", ICON[f.severity],
                         e(f.title), e(f.category), e(f.detail), ("<ul>%s</ul>" % ev) if ev else "", fix, e(f.check_id)))
    info = "".join("<tr><th>%s</th><td>%s</td></tr>" % (e(k), e(str(v))) for k, v in server_info.items())
    return """<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Plex Doctor Report</title><style>
:root{--bg:#f6f7f9;--card:#fff;--text:#1d232b;--muted:#5d6875;--crit:#c62828;--warn:#b26a00;--info:#1565c0;--ok:#2e7d32;--line:#e2e5ea}
@media (prefers-color-scheme:dark){:root{--bg:#121417;--card:#1c1f24;--text:#e7eaee;--muted:#9aa4b0;--crit:#ef5350;--warn:#ffb74d;--info:#64b5f6;--ok:#81c784;--line:#2c3138}}
body{margin:0;background:var(--bg);color:var(--text);font:15px/1.5 system-ui,Segoe UI,Roboto,sans-serif}
main{max-width:960px;margin:0 auto;padding:24px 16px}h1{margin:0 0 4px;font-size:24px}.muted{color:var(--muted)}
table{border-collapse:collapse;margin:16px 0}th{text-align:left;padding:2px 16px 2px 0;color:var(--muted);font-weight:500}
.counts{display:flex;gap:12px;flex-wrap:wrap;margin:16px 0}.counts span{background:var(--card);border:1px solid var(--line);border-radius:8px;padding:6px 12px}
.f{background:var(--card);border:1px solid var(--line);border-left:4px solid var(--line);border-radius:8px;margin:8px 0;padding:10px 14px}
.f.critical{border-left-color:var(--crit)}.f.warning{border-left-color:var(--warn)}.f.info{border-left-color:var(--info)}.f.ok{border-left-color:var(--ok)}
summary{cursor:pointer;font-weight:600}.sev{display:inline-block;width:1.2em}.critical .sev{color:var(--crit)}.warning .sev{color:var(--warn)}.info .sev{color:var(--info)}.ok .sev{color:var(--ok)}
.cat{float:right;font-weight:400;color:var(--muted);font-size:13px}code{font-size:12.5px;word-break:break-all}
.fix{margin-top:8px;padding:8px 10px;border-radius:6px;background:var(--bg)}.id{color:var(--muted);font-size:12px;margin-top:6px}
</style></head><body><main><h1>Plex Doctor Report</h1><div class="muted">Generated %s</div><table>%s</table>
<div class="counts"><span>✖ %d critical</span><span>▲ %d warnings</span><span>● %d notes</span><span>✔ %d OK</span></div>%s</main></body></html>""" % (
        datetime.now().strftime("%Y-%m-%d %H:%M"), info, counts["critical"], counts["warning"], counts["info"], counts["ok"],
        "".join(cards))
