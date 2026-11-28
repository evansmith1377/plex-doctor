"""Storage: data folder size, database bloat, disk space, library path problems, platform specifics."""
from __future__ import annotations

import re
from typing import List

from . import Context, Finding, Fix, check
from ..util import human_bytes

DATED_BACKUP = re.compile(r"^com\.plexapp\.plugins\.library(\.blobs)?\.db-\d{4}-\d{2}-\d{2}$")


@check("storage.data_folder", "Storage", "Plex data folder size and database health")
def data_folder(ctx: Context) -> List[Finding]:
    h = ctx.host
    if h is None:
        return [Finding("storage.data_folder", "info", "No access to the server's data folder; file-level checks skipped",
                        "Run Plex Doctor on the server itself, or set host access in the config (network path or SSH). "
                        "See README: Host access.")]
    out = []
    sizes = {name: h.tree_size(h.join(name)) for name in ("Metadata", "Media", "Cache", "Plug-in Support", "Crash Reports")}
    total = sum(sizes.values())
    out.append(Finding("storage.data_folder", "info", "Data folder: %s" % human_bytes(total),
                       evidence=["%s: %s" % (k, human_bytes(v)) for k, v in sorted(sizes.items(), key=lambda kv: -kv[1])]))
    db_dir = h.join("Plug-in Support", "Databases")
    names = h.listdir(db_dir)
    wal = sum(h.file_size(h.sep.join([db_dir, n])) or 0 for n in names if n.endswith("-wal"))
    if wal > 1 << 30:
        def apply(c: Context) -> str:
            if not c.server.is_idle():
                return "server is busy (streams or background jobs); not started. Re-run when idle."
            c.server.put("/library/optimize", {"async": 1})
            c.server.wait_for_activities("", timeout=3 * 3600)
            c.server.put("/library/clean/bundles")
            return "Optimize Database and Clean Bundles started"
        out.append(Finding("storage.data_folder", "warning", "Database change logs are %s" % human_bytes(wal),
                           "Large -wal files mean changes aren't being folded back into the database, usually because "
                           "the server is never idle. Optimize Database merges them and compacts the database.",
                           fix=Fix("Run Optimize Database + Clean Bundles now (only if the server is idle)", "confirm", apply)))
    backups = [n for n in names if DATED_BACKUP.match(n)]
    if backups and not ctx.server.pref("ButlerDatabaseBackupPath").startswith(("\\\\", "//")):
        size = sum(h.file_size(h.sep.join([db_dir, n])) or 0 for n in backups)
        out.append(Finding("storage.data_folder", "info", "%d local database backups use %s" % (len(backups), human_bytes(size)),
                           "See 'Database backups stored off the server's own disk'."))
    free = h.disk_free(h.data_dir)
    if free:
        f, t = free
        if f < 20 * (1 << 30) or f / t < 0.05:
            out.append(Finding("storage.data_folder", "critical", "Server disk nearly full (%s free)" % human_bytes(f),
                               "A full disk corrupts the Plex database. Free space or move the data folder."))
        else:
            out.append(Finding("storage.data_folder", "ok", "Server disk has %s free" % human_bytes(f)))
    crash = sizes.get("Crash Reports", 0)
    if crash > 500 << 20:
        out.append(Finding("storage.data_folder", "info", "Crash dumps use %s" % human_bytes(crash),
                           fix=Fix("Delete old files in 'Crash Reports' after any crash investigation", "manual")))
    return out


@check("storage.library_paths", "Storage", "Library folder locations")
def library_paths(ctx: Context) -> List[Finding]:
    out = []
    paths = [(s.get("title"), l.get("path") or "") for s in ctx.sections for l in s.iter("Location")]
    if ctx.is_windows:
        mapped = [(t, p) for t, p in paths if re.match(r"^[D-Zd-z]:\\", p)]
        if mapped:
            out.append(Finding("storage.library_paths", "info", "Libraries use drive letters other than C:",
                               "If any of these are mapped network drives, Plex can't see them when it runs as a service "
                               "or before the user logs in, and libraries empty out after reboots. Use UNC paths "
                               "(\\\\NAS\\share\\folder) for network storage.",
                               evidence=["%s: %s" % tp for tp in mapped]))
    if ctx.is_synology:
        inside = [(t, p) for t, p in paths if "/PlexMediaServer/" in p]
        if inside:
            out.append(Finding("storage.library_paths", "warning", "Media is stored inside the PlexMediaServer app folder",
                               "That folder is reserved for Plex's own data; DSM manages its permissions and package "
                               "updates/reinstalls can affect it. Move media to its own shared folder.",
                               evidence=["%s: %s" % tp for tp in inside]))
        remote = [(t, p) for t, p in paths if p.startswith(("/volumeUSB", "/volume1/@", "/mnt", "/run/")) or "#" in p]
        if remote:
            out.append(Finding("storage.library_paths", "info", "Libraries on removable or remote mounts",
                               "Mounts that aren't present at boot make libraries look empty and Plex may trash items. "
                               "Turn off 'Empty trash automatically' if mounts can disappear.",
                               evidence=["%s: %s" % tp for tp in remote]))
    return out


@check("storage.synology_platform", "Storage", "Synology-specific setup")
def synology_platform(ctx: Context) -> List[Finding]:
    if not ctx.is_synology:
        return []
    out = []
    hw = ctx.logs.hardware() if ctx.logs else ""
    if hw:
        weak = any(k in hw for k in ("C2538", "C2338", "C3538", "Annapurna", "ARMv7", "Realtek RTD"))
        if weak:
            out.append(Finding("storage.synology_platform", "info", "This NAS CPU can't transcode video well",
                               "%s has no usable hardware transcoding. Keep media in formats your players direct-play, "
                               "or run Plex on a PC/mini-PC with Intel Quick Sync and keep the media on the NAS." % hw))
    if ctx.host is not None and ctx.host.kind == "ssh":
        rc, out_text = ctx.host.run("cat /proc/sys/fs/inotify/max_user_watches")
        if rc == 0 and out_text.strip().isdigit() and int(out_text.strip()) < 100000:
            out.append(Finding("storage.synology_platform", "warning",
                               "inotify watch limit is %s" % out_text.strip(),
                               "Large libraries exceed this, so new media isn't detected automatically.",
                               fix=Fix("DSM: Control Panel > Task Scheduler > Triggered task (boot-up, root): "
                                       "sysctl -w fs.inotify.max_user_watches=524288", "manual")))
        rc, dri = ctx.host.run("ls /dev/dri 2>/dev/null")
        if rc == 0 and "renderD128" in dri and ctx.server.pref("HardwareAcceleratedCodecs") != "1":
            out.append(Finding("storage.synology_platform", "warning", "This NAS has a GPU but hardware transcoding is off",
                               fix=Fix("Turn on hardware acceleration", "safe",
                                       lambda c: c.server.set_prefs(HardwareAcceleratedCodecs=1) and "hardware acceleration on")))
    return out
