"""Media files: damaged files, analysis failures, formats that force transcoding."""
from __future__ import annotations

import os
import shutil
import subprocess
from typing import Dict, List, Optional

from . import Context, Finding, Fix, check


def ffprobe_diagnose(path: str) -> Optional[str]:
    """One-line diagnosis of a media file, or None if ffprobe isn't installed / the file isn't reachable."""
    exe = shutil.which("ffprobe")
    if not exe or not os.path.exists(path):
        return None
    try:
        p = subprocess.run([exe, "-v", "error", "-show_entries", "format=duration:stream=codec_type,codec_name",
                            "-of", "compact", path], capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        return None
    out = p.stdout + p.stderr
    size = os.path.getsize(path)
    if "moov atom not found" in out:
        return "incomplete/corrupt MP4 (no index) - re-download"
    if "EBML header parsing failed" in out or "Invalid data found when processing input" in out and "codec_type" not in out:
        return "file header is damaged - re-download"
    kinds = [l.split("codec_type=")[1].split("|")[0] for l in out.splitlines() if "codec_type=" in l]
    dur = next((l.split("duration=")[1] for l in out.splitlines() if l.startswith("format|") and "duration=" in l), "0")
    try:
        d = float(dur)
    except ValueError:
        d = 0
    if d and d < 5:
        return "only %.1f s long (%d bytes) - broken fragment" % (d, size)
    if "video" in kinds and "audio" not in kinds:
        return "no audio track"
    if "error" in out.lower() or "invalid" in out.lower():
        return "decoder errors: " + out.strip().splitlines()[0][:100]
    return "opens fine in ffprobe (the problem may be a damaged audio stream - see loudness failures)"


def _reachable_parent(path: str) -> bool:
    """True if we can see the share/drive the file lives on (so 'missing' really means missing)."""
    parts = path.split("\\")
    if path.startswith("\\\\") and len(parts) > 4:
        return os.path.isdir("\\".join(parts[:4]))
    return os.path.isdir(os.path.dirname(os.path.dirname(path)) or "/nonexistent")


@check("media.failing_files", "Media", "Files Plex repeatedly fails to analyze", needs_logs=True)
def failing_files(ctx: Context) -> List[Finding]:
    if not ctx.logs:
        return []
    files = ctx.logs.failing_files()
    # Drop files that no longer exist (already deleted/replaced), when the path is reachable from here.
    files = {f: k for f, k in files.items() if not _reachable_parent(f) or os.path.exists(f)}
    if not files:
        return [Finding("media.failing_files", "ok", "No files repeatedly fail analysis")]
    ev = []
    for f, kinds in sorted(files.items(), key=lambda kv: -sum(kv[1].values()))[:20]:
        diag = ffprobe_diagnose(f) if ctx.deep else None
        ev.append("%s  [%s]%s" % (f, ", ".join(kinds), ("  -> " + diag) if diag else ""))
    return [Finding("media.failing_files", "warning", "%d file(s) fail analysis every night" % len(files),
                    "Plex retries these during every maintenance window. Files with no streams or a broken index won't "
                    "play at all; replace them. (Run with --deep to have ffprobe diagnose each file.)",
                    evidence=ev, fix=Fix("Replace or delete the listed files", "manual"))]


@check("media.loudness_failures", "Media", "Damaged audio found by loudness analysis", needs_logs=True)
def loudness_failures(ctx: Context) -> List[Finding]:
    if not ctx.logs:
        return []
    items = ctx.logs.failing_loudness_items()
    if not items:
        return []
    crash_times = ctx.logs.unclean_stops()
    last_fail = {}
    for l in ctx.logs.grep(r"LoudnessJobManager: job for item \d+ failed"):
        import re as _re
        last_fail[_re.search(r"item (\d+)", l.msg).group(1)] = l.ts
    ev = []
    for rk, n in items.most_common(15):
        md = ctx.server.metadata(rk)
        if md is None:
            continue
        # Skip items replaced/re-analyzed since their last failure.
        updated = int(md.get("updatedAt", "0") or 0)
        if rk in last_fail and updated and updated > last_fail[rk].timestamp():
            continue
        p = md.find("Media/Part")
        name = md.get("title") if md.get("type") == "movie" else "%s - %s" % (md.get("grandparentTitle"), md.get("title"))
        ev.append("%s (failed %dx)  %s" % (name, n, p.get("file") if p is not None else ""))
    detail = ("Loudness analysis decodes the whole audio track, so it finds damaged audio before viewers do. Damaged "
              "AAC audio has preceded server crashes.")
    if not ev:
        return []
    if crash_times:
        detail += " This server stopped uncleanly %d time(s); check whether those stops followed these jobs." % len(crash_times)
    return [Finding("media.loudness_failures", "warning", "%d item(s) have audio Plex can't decode" % len(ev), detail,
                    evidence=ev, fix=Fix("Re-encode the audio (HandBrake/ffmpeg) or replace the files; if a file can't be "
                                         "repaired, a replacement copy is the reliable fix", "manual"))]


@check("media.transcode_formats", "Media", "Formats that force transcoding on TVs and streaming sticks")
def transcode_formats(ctx: Context) -> List[Finding]:
    from .clients import TV_KINDS
    if any(p.kind in TV_KINDS for p in ctx.players):
        return []     # clients.format_support reports this per device instead
    counts: Dict[str, int] = {}
    for s in ctx.sections:
        if s.get("type") not in ("movie", "show"):
            continue
        t = 1 if s.get("type") == "movie" else 4
        for codec in ("truehd", "dca"):
            try:
                n = ctx.server.section_count(s.get("key"), t, {"audioCodec": codec})
            except Exception:
                continue
            if n:
                counts["%s (%s)" % ("TrueHD" if codec == "truehd" else "DTS", s.get("title"))] = n
        try:
            n = ctx.server.section_count(s.get("key"), t, {"resolution": "4k"})
            if n:
                counts["4K video (%s)" % s.get("title")] = n
        except Exception:
            pass
    if not counts:
        return []
    return [Finding("media.transcode_formats", "info", "Some media will transcode on most TVs/Rokus",
                    "TrueHD and DTS audio aren't supported by most TV apps and Rokus without a passthrough receiver, so "
                    "Plex transcodes the audio, and if subtitles are on, the video too. Image subtitles (PGS/VOBSUB) are "
                    "burned in on Roku, which forces a full video transcode; 4K files make that very heavy. Adding an "
                    "AC3/EAC3 track or SRT subtitles avoids it.",
                    evidence=["%s: %d items" % kv for kv in counts.items()])]
