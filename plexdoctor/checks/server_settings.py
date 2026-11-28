"""Server settings: updates, trailers/prerolls, scheduled scans, backups, butler, transcoder."""
from __future__ import annotations

import os
from typing import List

from . import Context, Finding, Fix, check
from ..util import ask_text


@check("settings.update", "Server", "Plex Media Server version")
def update(ctx: Context) -> List[Finding]:
    st = ctx.server.try_get("/updater/status")
    rel = [r for r in (st if st is not None else []) if r.tag == "Release"]
    if rel:
        r = rel[0]
        return [Finding("settings.update", "warning", "Update available: %s (running %s)" % (r.get("version"), ctx.server.version),
                        "Updates include security fixes; internet scanners actively probe Plex servers.",
                        fix=Fix("Install the update from Settings > General (or let automatic updates run)", "manual"))]
    return [Finding("settings.update", "ok", "Plex Media Server %s is up to date" % ctx.server.version)]


@check("settings.trailers", "Server", "Trailers streamed from the internet before movies")
def trailers(ctx: Context) -> List[Finding]:
    on = [k for k in ("CinemaTrailersFromTheater", "CinemaTrailersFromBluRay") if ctx.server.pref(k) == "1"]
    if not on:
        return []
    return [Finding("settings.trailers", "info", "Movies may start with trailers streamed from the internet",
                    "Theater/Blu-ray trailers are fetched online when a movie starts (slower start) and aren't filtered "
                    "by managed users' content restrictions, so a kids' movie can open with an R-rated trailer.",
                    evidence=on,
                    fix=Fix("Turn off trailers from theaters and Blu-ray (library trailers stay on)", "safe",
                            lambda c: c.server.set_prefs(CinemaTrailersFromTheater=0, CinemaTrailersFromBluRay=0)
                            and "theater/Blu-ray trailers turned off"))]


@check("settings.prerolls", "Server", "Pre-roll videos")
def prerolls(ctx: Context) -> List[Finding]:
    value = ctx.server.pref("CinemaTrailersPrerollID")
    if not value.strip():
        return []
    # Plex: ';' = pick one at random, ',' = play all in order.
    sep = ";" if ";" in value else ","
    files = [f.strip() for f in value.split(sep) if f.strip()]
    out = []
    if sep == "," and len(files) > 1:
        out.append(Finding("settings.prerolls", "info", "All %d pre-roll videos play before every movie" % len(files),
                           "Comma-separated pre-rolls play in sequence. Use semicolons to pick one at random.",
                           fix=Fix("Switch to one random pre-roll per movie", "safe",
                                   lambda c: c.server.set_prefs(CinemaTrailersPrerollID=";".join(files))
                                   and "pre-rolls now pick one at random")))
    if ctx.host is not None or os.name == "nt":
        missing = [f for f in files if (ctx.host.exists(f) if ctx.host else os.path.exists(f)) is False]
        if missing:
            out.append(Finding("settings.prerolls", "warning", "%d pre-roll file(s) are missing" % len(missing),
                               evidence=missing,
                               fix=Fix("Remove missing files from Settings > Extras > Movie pre-roll video", "safe",
                                       lambda c: c.server.set_prefs(CinemaTrailersPrerollID=sep.join(
                                           f for f in files if f not in missing)) and "missing pre-rolls removed")))
    return out


@check("settings.scheduled_scan", "Server", "Libraries rescanned on a schedule")
def scheduled_scan(ctx: Context) -> List[Finding]:
    network_paths = [loc.get("path") for s in ctx.sections for loc in s.iter("Location")
                     if (loc.get("path") or "").startswith(("\\\\", "//", "smb:", "nfs:"))]
    if ctx.server.pref("ScheduledLibraryUpdatesEnabled") == "1" or not network_paths:
        return []
    return [Finding("settings.scheduled_scan", "warning", "Network-share libraries rely only on change notifications",
                    "Change notifications over SMB/NFS are unreliable, so new files can go unnoticed for a long time. "
                    "A periodic scan catches anything missed.",
                    evidence=network_paths[:5],
                    fix=Fix("Turn on 'Scan my library periodically' (every 24 hours)", "safe",
                            lambda c: c.server.set_prefs(ScheduledLibraryUpdatesEnabled=1, ScheduledLibraryUpdateInterval=86400)
                            and "periodic library scans enabled"))]


@check("settings.backup_location", "Server", "Database backups stored off the server's own disk")
def backup_location(ctx: Context) -> List[Finding]:
    if ctx.server.pref("ButlerTaskBackupDatabase", "1") != "1":
        return [Finding("settings.backup_location", "warning", "Automatic database backups are off",
                        "If the database corrupts (a common Plex failure) there's nothing to restore.",
                        fix=Fix("Turn on Settings > Scheduled Tasks > Backup database every three days", "safe",
                                lambda c: c.server.set_prefs(ButlerTaskBackupDatabase=1) and "database backups enabled"))]
    path = ctx.server.pref("ButlerDatabaseBackupPath")
    local_disk = path and not path.startswith(("\\\\", "//", "/volume"))
    if ctx.is_synology or not local_disk:
        return []

    def apply(c: Context) -> str:
        target = ask_text("Network folder for database backups", c.config.get("backup_path", ""))
        if not target:
            return "no path given; unchanged"
        c.server.set_prefs(ButlerDatabaseBackupPath=target)
        st = c.server.post("/butler/BackupDatabase")
        return "backup path set to %s; a backup run was started (HTTP %s) - check that files appear there" % (target, st)

    return [Finding("settings.backup_location", "info", "Database backups are on the same disk as the database",
                    "Each backup set is several GB and a drive failure loses the database and its backups together.",
                    evidence=[path],
                    fix=Fix("Point backups at a NAS folder and run one backup to verify", "confirm", apply))]


@check("settings.butler_window", "Server", "Maintenance window")
def butler_window(ctx: Context) -> List[Finding]:
    s, e = int(ctx.server.pref("ButlerStartHour", "2") or 2), int(ctx.server.pref("ButlerEndHour", "5") or 5)
    hours = (e - s) % 24
    if hours < 3:
        return [Finding("settings.butler_window", "info", "Nightly maintenance window is only %d hour(s)" % hours,
                        "Analysis, credits/intro detection and database optimization only run in this window; large "
                        "libraries fall behind.",
                        fix=Fix("Widen it to 01:00-06:00", "safe",
                                lambda c: c.server.set_prefs(ButlerStartHour=1, ButlerEndHour=6) and "window set to 01-06"))]
    return []


@check("settings.transcoder", "Server", "Transcoder configuration")
def transcoder(ctx: Context) -> List[Finding]:
    out = []
    tmp = ctx.server.pref("TranscoderTempDirectory")
    if tmp.startswith(("\\\\", "//")):
        out.append(Finding("settings.transcoder", "warning", "Transcoder temp folder is on a network share",
                           "Every transcode writes segments over the network, which causes buffering.",
                           evidence=[tmp],
                           fix=Fix("Use a local disk (clear the setting to use the default)", "safe",
                                   lambda c: c.server.set_prefs(TranscoderTempDirectory="") and "transcoder temp reset")))
    if ctx.server.pref("HardwareAcceleratedCodecs") != "1" and ctx.server.root.get("transcoderVideo") == "1":
        out.append(Finding("settings.transcoder", "info", "Hardware-accelerated transcoding is off",
                           "With Plex Pass and a supported GPU (Intel Quick Sync, NVIDIA), turning this on cuts CPU load "
                           "and transcoding buffering dramatically.",
                           fix=Fix("Turn on 'Use hardware acceleration when available'", "safe",
                                   lambda c: c.server.set_prefs(HardwareAcceleratedCodecs=1) and "hardware acceleration on")))
    return out


@check("settings.debug_logging", "Server", "Debug logging and log history")
def debug_logging(ctx: Context) -> List[Finding]:
    out = []
    pref_on = ctx.server.pref("logDebug") == "1"
    logs = ctx.logs
    writing_debug = bool(logs and logs.debug_enabled())
    if pref_on:
        out.append(Finding("settings.debug_logging", "info", "Debug logging is on",
                           "Useful while diagnosing; otherwise logs rotate quickly and history gets short. "
                           "`plexdoctor diagnose` turns it on temporarily.",
                           fix=Fix("Turn debug logging off (takes full effect after Plex restarts)", "safe",
                                   lambda c: c.server.set_prefs(logDebug=0) and "logDebug=0; restart Plex to apply")))
    elif writing_debug:
        out.append(Finding("settings.debug_logging", "warning", "Plex is still writing debug logs although the setting is off",
                           "Plex applies 'debug logging off' only after a restart. Until then logs fill and rotate "
                           "quickly, so diagnostic history covers only hours.",
                           fix=Fix("Restart Plex Media Server when nobody is watching (tray icon > Exit, start again; "
                                   "Synology: Package Center > Plex > Stop/Run)", "manual")))
    if logs:
        start, end = logs.span
        if start and end and (end - start).total_seconds() < 36 * 3600:
            out.append(Finding("settings.debug_logging", "info",
                               "Server logs only cover %.0f hours" % ((end - start).total_seconds() / 3600),
                               "Older events (crashes, nightly failures) have already rotated out, so some checks see "
                               "only recent history. Usually caused by debug logging or a very chatty client."))
    return out
