"""Health signals mined from the server logs."""
from __future__ import annotations

from collections import Counter
from datetime import timedelta
from typing import List

from . import Context, Finding, Fix, check


@check("logs.crashes", "Health", "Server crashes", needs_logs=True)
def crashes(ctx: Context) -> List[Finding]:
    if not ctx.logs:
        return []
    stops = ctx.logs.unclean_stops()
    dumps = []
    if ctx.host is not None:
        crash_dir = ctx.host.join("Crash Reports")
        for sub in ctx.host.listdir(crash_dir):
            for f in ctx.host.listdir(ctx.host.sep.join([crash_dir, sub])):
                if f.lower().endswith(".dmp"):
                    dumps.append("%s%s%s" % (sub, ctx.host.sep, f))
    if not stops and not dumps:
        start, end = ctx.logs.span
        return [Finding("logs.crashes", "ok", "No unclean server stops in the logs (%s to %s)" % (
            start.strftime("%b %d") if start else "?", end.strftime("%b %d") if end else "?"))]
    ev = []
    for st, last in stops:
        ev.append("restarted %s; last line before: %s %s" % (
            st.strftime("%Y-%m-%d %H:%M"), last.ts.strftime("%H:%M") if last else "", (last.msg[:100] if last else "(none)")))
    ev += ["crash dump: %s" % d for d in dumps[:10]]
    night = sum(1 for st, _ in stops if 0 <= st.hour < 6)
    detail = ("Plex stopped without an orderly shutdown %d time(s). That's a crash, a forced kill, or the PC rebooting/"
              "losing power (check Windows Update restart history / the Synology's power log). " % len(stops))
    if dumps:
        detail += "%d crash dump(s) exist, which confirms real crashes. " % len(dumps)
    if night:
        detail += ("%d happened in the nightly maintenance window; if they are crashes, the usual cause is a damaged media "
                   "file being analyzed (see the media checks)." % night)
    sev = "warning" if dumps or len(stops) >= 2 else "info"
    title = ("Plex Media Server crashed (%d crash dump(s))" % len(dumps) if dumps
             else "Plex stopped uncleanly %d time(s)" % len(stops))
    return [Finding("logs.crashes", sev, title, detail, evidence=ev)]


@check("logs.database", "Health", "Database corruption and contention", needs_logs=True)
def database(ctx: Context) -> List[Finding]:
    if not ctx.logs:
        return []
    out = []
    corrupt = ctx.logs.grep(r"database disk image is malformed|SQLITE_CORRUPT|corrupt", "ERROR")
    if corrupt:
        out.append(Finding("logs.database", "critical", "The Plex database is corrupted",
                           "Corruption gets worse over time and recurs if the cause (failing disk, unclean shutdowns, "
                           "database on a network share) remains.",
                           evidence=[c.msg[:150] for c in corrupt[:5]],
                           fix=Fix("Stop Plex and repair the database (Plex support: 'Repair a Corrupted Database', or the "
                                   "community DBRepair tool); restore a backup if repair fails", "manual")))
    busy = ctx.logs.count(r"Sleeping for \d+ms to retry busy DB|database is locked")
    if busy > 50:
        out.append(Finding("logs.database", "warning", "Database lock contention (%d busy-retry messages)" % busy,
                           "Usually a slow disk under the database, antivirus scanning it, or the database on a network "
                           "drive. It shows up as slow browsing and stalled playback starts.",
                           fix=Fix("Exclude the Plex data folder from antivirus; keep it on a local SSD", "manual")))
    for hour, n in ctx.logs.storms():
        reqs = ctx.logs.requests_between(hour, hour + timedelta(hours=1))
        writers = Counter("%s %s" % (r.ip, r.method) for r in reqs if r.method in ("PUT", "POST", "DELETE"))
        src = ", ".join("%s x%d" % kv for kv in writers.most_common(3)) or "unknown (enable debug logging to see clients)"
        out.append(Finding("logs.database", "info", "Database slowdown storm at %s (%d slow transactions)" %
                           (hour.strftime("%Y-%m-%d %H:00"), n),
                           "Something made thousands of database writes in one hour. Top writers: %s. Bulk tools "
                           "(metadata/label scripts, *arr apps, Kometa) should run overnight." % src))
    return out


@check("logs.credits_model", "Health", "Credits detection works", needs_logs=True)
def credits_model(ctx: Context) -> List[Finding]:
    if not ctx.logs:
        return []
    fails = ctx.logs.grep(r"CreditsDetectionManager\] Job failed: OpenCV.*netBinSize \|\| netTxtSize")
    if not fails:
        return []
    gave_up = ctx.logs.count(r"Credits detection for item \d+ has failed too many times")
    host = ctx.host
    folder = host.join("Scanners", "Credits Detection") if host else None

    def apply(c: Context) -> str:
        new = folder + ".old"
        c.host.rename(folder, new)
        return ("renamed %s -> %s. Plex downloads a fresh model on the next credits job. Items that 'failed too many "
                "times' need a forced retry: plexdoctor fix --only library.markers" % (folder, new))

    model = host.join("Scanners", "Credits Detection", "model_v1.pb") if host else None
    size = host.file_size(model) if host else None
    evidence = ["%d failures, last %s" % (len(fails), fails[-1].ts.strftime("%Y-%m-%d %H:%M")),
                "%d items marked 'failed too many times' (won't be retried automatically)" % gave_up]
    if size is not None:
        evidence.append("model_v1.pb is %d bytes" % size)
    return [Finding("logs.credits_model", "warning", "Credits detection is broken (the detection model is empty)",
                    "Every job fails with OpenCV 'netBinSize || netTxtSize', meaning the downloaded model "
                    "(Scanners/Credits Detection/model_v1.pb) is 0 bytes. Reinstalling Plex doesn't replace it.",
                    evidence=evidence,
                    fix=Fix("Rename the 'Credits Detection' folder so Plex downloads the model again", "confirm", apply)
                    if host and folder and host.exists(folder) else
                    Fix("Quit Plex, rename <data folder>\\Scanners\\Credits Detection to 'Credits Detection.old', start Plex",
                        "manual"))]


@check("logs.legacy_agents", "Health", "Errors from retired metadata agents", needs_logs=True)
def legacy_agent_errors(ctx: Context) -> List[Finding]:
    if not ctx.logs:
        return []
    n = ctx.logs.count(r"Unable to find metadata agent provider for identifier")
    if n < 20:
        return []
    return [Finding("logs.legacy_agents", "info", "%d errors from retired metadata agents" % n,
                    "See the library check 'Libraries using retired agents' for the fix.")]


@check("logs.permissions", "Health", "File permission errors", needs_logs=True)
def permissions(ctx: Context) -> List[Finding]:
    if not ctx.logs:
        return []
    lines = ctx.logs.grep(r"Permission denied|Access is denied|EACCES|Operation not permitted")
    if len(lines) < 5:
        return []
    if ctx.is_synology:
        steps = ("DSM 7: Control Panel > Shared Folder > (each media share) > Edit > Permissions > choose 'System "
                 "internal user' > PlexMediaServer > Read (or Read/Write) and apply to subfolders. DSM updates sometimes "
                 "drop this grant.")
    elif ctx.is_windows:
        steps = ("Give the account Plex runs as read access to the media shares (on the NAS) and use UNC paths "
                 "(\\\\NAS\\share) in the libraries, not mapped drive letters.")
    else:
        steps = "Give the 'plex' user read access to the media folders (and execute on directories)."
    return [Finding("logs.permissions", "warning", "Plex can't read some files (%d permission errors)" % len(lines),
                    "Affected files are skipped by scans and won't play.", evidence=[l.msg[:150] for l in lines[:6]],
                    fix=Fix(steps, "manual"))]


@check("logs.file_watcher", "Health", "File change monitoring", needs_logs=True)
def file_watcher(ctx: Context) -> List[Finding]:
    if not ctx.logs:
        return []
    lines = ctx.logs.grep(r"inotify|No space left on device.*watch|Failed to add watch|unable to monitor")
    if not lines:
        return []
    return [Finding("logs.file_watcher", "warning", "Plex can't watch all folders for new files",
                    "The Linux inotify watch limit is too low for the number of media folders, so new files aren't "
                    "picked up automatically. Raise fs.inotify.max_user_watches (Synology: a boot-time task running "
                    "`sysctl -w fs.inotify.max_user_watches=524288`) and keep periodic scans on.",
                    evidence=[l.msg[:150] for l in lines[:4]],
                    fix=Fix("Raise fs.inotify.max_user_watches and enable periodic scans", "manual"))]


@check("logs.long_paths", "Health", "Paths too long for Windows", needs_logs=True)
def long_paths(ctx: Context) -> List[Finding]:
    if not ctx.logs:
        return []
    lines = ctx.logs.grep(r"Couldn't get size of file .*(cannot find the path|path specified)")
    if not lines:
        return []
    import re
    msgs = [l.msg.replace("&&", "&") for l in lines]  # Plex logs '&' as '&&'
    files = Counter(re.search(r'file "([^"]+)"', m).group(1) for m in msgs if re.search(r'file "([^"]+)"', m))
    from .library import _lp
    import os
    # Log lines outlive renames: drop files that no longer exist, when we can see their share.
    files = Counter({f: n for f, n in files.items()
                     if os.path.exists(_lp(f)) or not os.path.exists(_lp(os.path.dirname(os.path.dirname(f))))})
    if not files:
        return [Finding("logs.long_paths", "ok", "Files Plex couldn't open (too-long paths) have all been renamed")]
    folders = Counter(f.rsplit("\\", 1)[0] for f in files)
    return [Finding("logs.long_paths", "warning", "Plex can't read files whose paths are too long (%d files)" % len(files),
                    "Windows Plex can't open paths of 260+ characters. Shorten the folder name (album/show folder "
                    "titles come from tags, so a short folder name doesn't change what Plex displays). The library "
                    "check 'long paths' can rename folders for you when host access is available.",
                    evidence=["%s (%d files, longest path %d chars)" % (d, n, max(len(f) for f in files if f.startswith(d)))
                              for d, n in folders.most_common(5)])]
