"""Library organization: agents, matching, merged items, misfiled episodes, long paths, markers."""
from __future__ import annotations

import os
import random
import re
from collections import defaultdict
from typing import Dict, List

from . import Context, Finding, Fix, check
from ..util import ask_name, ask_yes_no, say

MODERN = {"movie": ("tv.plex.agents.movie", "tv.plex.agents.none", "tv.plex.agents.nfo.movie"),
          "show": ("tv.plex.agents.series", "tv.plex.agents.none", "tv.plex.agents.nfo.series")}
EPISODE_RE = re.compile(r"(?i)\bS\d{1,4}E\d{1,3}\b|\b\d{1,2}x\d{2}\b")


@check("library.legacy_agents", "Library", "Libraries using retired agents")
def legacy_agents(ctx: Context) -> List[Finding]:
    old = [s for s in ctx.sections if s.get("type") in ("movie", "show") and (s.get("agent") or "").startswith("com.plexapp.agents.")]
    if not old:
        return [Finding("library.legacy_agents", "ok", "All video libraries use current Plex agents")]
    personal = [s for s in old if s.get("agent") == "com.plexapp.agents.none"]
    other = [s for s in old if s not in personal]
    out = []
    if personal:
        def apply(c: Context) -> str:
            done = []
            for s in personal:
                scanner = "Plex TV Series" if s.get("type") == "show" else "Plex Video Files"
                params = {"agent": "tv.plex.agents.none", "scanner": scanner, "language": s.get("language") or "xn",
                          "name": s.get("title"), "location": [l.get("path") for l in s.iter("Location")][0]}
                st = c.server.put("/library/sections/%s" % s.get("key"), params)
                c.server.put("/library/sections/%s/refresh" % s.get("key"))
                done.append("%s (HTTP %s)" % (s.get("title"), st))
            c.cache.pop("sections", None)
            return "switched to Personal Media: " + ", ".join(done)

        out.append(Finding("library.legacy_agents", "warning",
                           "%d librar%s use the retired 'Personal Media (legacy)' agent" %
                           (len(personal), "y" if len(personal) == 1 else "ies"),
                           "Plex is removing legacy agents; these libraries log errors now and will stop refreshing "
                           "later. Switching keeps items, watch history and local artwork.",
                           evidence=["%s (%s, scanner %s)" % (s.get("title"), s.get("type"), s.get("scanner")) for s in personal],
                           fix=Fix("Switch to the current Personal Media agent and rescan", "confirm", apply)))
    if other:
        out.append(Finding("library.legacy_agents", "info", "%d librar%s use legacy online agents" %
                           (len(other), "y" if len(other) == 1 else "ies"),
                           "Legacy IMDb/TheTVDB/TMDB agents still work but get no improvements. Migrating means "
                           "editing the library's Advanced settings and refreshing all metadata (custom edits can be lost).",
                           evidence=["%s: %s" % (s.get("title"), s.get("agent")) for s in other],
                           fix=Fix("Edit library > Advanced > Agent: Plex Movie / Plex TV Series, then Refresh Metadata", "manual")))
    return out


@check("library.unmatched", "Library", "Unmatched movies and shows")
def unmatched(ctx: Context) -> List[Finding]:
    rows = []
    for s in ctx.sections:
        if s.get("type") not in ("movie", "show") or s.get("agent") in ("tv.plex.agents.none", "com.plexapp.agents.none"):
            continue
        for it in ctx.server.section_items(s.get("key"), None, {"unmatched": 1}):
            rows.append((s, it))
    if not rows:
        return [Finding("library.unmatched", "ok", "Everything in movie/TV libraries is matched")]

    def apply(c: Context) -> str:
        applied = 0
        for s, it in rows:
            agent = MODERN[s.get("type")][0]
            title = re.sub(r"[._]", " ", it.get("title", ""))
            mc = c.server.try_get("/library/metadata/%s/matches" % it.get("ratingKey"),
                                  {"manual": 1, "agent": agent, "title": title, "year": it.get("year", ""), "language": "en-US"})
            cands = [r for r in (mc if mc is not None else []) if r.tag == "SearchResult"][:3]
            if not cands:
                continue
            say("\n%s (%s)" % (it.get("title"), it.get("year", "?")), "bold")
            for i, r in enumerate(cands, 1):
                say("  %d) %s (%s)  %s" % (i, r.get("name"), r.get("year", "?"), (r.get("summary") or "")[:90]))
            ans = input("  Match to [1-%d], Enter to skip, q to stop: " % len(cands)).strip().lower() if cands else ""
            if ans == "q":
                break
            if ans.isdigit() and 1 <= int(ans) <= len(cands):
                r = cands[int(ans) - 1]
                c.server.put("/library/metadata/%s/match" % it.get("ratingKey"),
                             {"guid": r.get("guid"), "name": r.get("name"), "year": r.get("year", "")})
                applied += 1
        return "%d item(s) matched" % applied

    return [Finding("library.unmatched", "info", "%d unmatched item(s)" % len(rows),
                    "Unmatched items have no artwork or descriptions. Many are recordings or extras that have no online "
                    "listing; real titles usually fail because of messy file names.",
                    evidence=["%s: %s" % (s.get("title"), it.get("title")) for s, it in rows[:25]] +
                             (["... and %d more" % (len(rows) - 25)] if len(rows) > 25 else []),
                    fix=Fix("Review match candidates one by one (you pick, or skip)", "confirm", apply))]


def _stem(path: str) -> str:
    base = re.split(r"[\\/]", path)[-1].rsplit(".", 1)[0].lower()
    return re.sub(r"[\W_]+", " ", re.sub(r"\b(2160p|1080p|720p|480p|webdl|web dl|bluray|remux|hdr|x26[45]|hevc|h26[45])\b", "", base)).strip()


@check("library.merged_items", "Library", "Different videos merged into one item")
def merged_items(ctx: Context) -> List[Finding]:
    """Several different files in one movie folder make Plex treat them as versions of one movie."""
    suspects = []
    for s in ctx.sections:
        if s.get("type") != "movie":
            continue
        for it in ctx.server.section_items(s.get("key"), 1):
            media = it.findall("Media")
            if len(media) < 3:
                continue
            files = [m.find("Part").get("file", "") for m in media if m.find("Part") is not None]
            stems = {_stem(f) for f in files}
            durations = sorted(int(m.get("duration", "0")) for m in media)
            spread = (durations[-1] - durations[0]) / max(durations[-1], 1)
            if len(stems) >= 3 or spread > 0.15:
                suspects.append((it, files))
    if not suspects:
        return []
    extras_rx = re.compile(r"(?i)deleted|making of|behind the scenes|featurette|interview|trailer|extra|bonus|scene|short")
    parts_rx = re.compile(r"(?i)\b(pt|part|cd|disc|disk)\s*\d+\b|prelude")
    extras, parts, separate = [], [], []
    for it, files in suspects:
        names = [os.path.basename(f) for f in files]
        if any(extras_rx.search(n) for n in names):
            extras.append((it, names))
        elif any(parts_rx.search(n) for n in names):
            parts.append((it, names))
        else:
            separate.append((it, files))
    out = []
    if extras:
        out.append(Finding("library.merged_items", "warning", "%d movie(s) show their extras as extra 'versions'" % len(extras),
                           "Bonus videos (deleted scenes, making-of, featurettes) sit next to the movie with ordinary names, "
                           "so Plex treats them as alternate versions of the movie. Rename them with a Plex extras suffix, "
                           "e.g. 'Movie (Year) - Making Of-behindthescenes.mp4' (suffixes: -deleted, -behindthescenes, "
                           "-featurette, -interview, -scene, -short, -trailer, -other), or move them into a subfolder "
                           "named 'Behind The Scenes', 'Deleted Scenes', 'Featurettes' or 'Other'.",
                           evidence=["%s: %s" % (it.get("title"), "; ".join(n[:3])) for it, n in extras[:10]],
                           fix=Fix("Rename the extras with Plex suffixes or move them into extras subfolders", "manual")))
    if parts:
        out.append(Finding("library.merged_items", "warning", "%d multi-part movie(s) play as separate 'versions'" % len(parts),
                           "Plex joins split movies only when the parts are named '- pt1', '- pt2' (or cd1/disc1/part1) "
                           "with the same base name, e.g. 'Waco (1997) - pt1.mp4'. Otherwise each part is a 'version' and "
                           "only one plays.",
                           evidence=["%s: %s" % (it.get("title"), "; ".join(n[:4])) for it, n in parts[:10]],
                           fix=Fix("Rename the parts to 'Title (Year) - pt1/pt2...' with identical base names", "manual")))
    if separate:
        def apply(c: Context) -> str:
            n = sum(1 for it, _ in separate if c.server.put("/library/metadata/%s/split" % it.get("ratingKey")) == 200)
            # Splitting alone doesn't last: Plex re-merges files in one folder on the next scan. Move them apart too.
            dirs = {os.path.dirname(f[0]) for _, f in separate if f}
            if not any(os.path.isdir(_lp(d)) for d in dirs):
                return ("split %d item(s). Now give each file its own 'Title (Year)' folder on the server/NAS, or Plex "
                        "will merge them again on the next scan." % n)
            from .repairs import split_not_separated
            c.cache.pop("part_index", None)
            moved = [f for f in split_not_separated(c) if f.fix and f.fix.apply]
            return "split %d item(s); %s" % (n, moved[0].fix.apply(c) if moved else "no folder moves needed")
        out.append(Finding("library.merged_items", "warning", "%d movie(s) contain several different videos" % len(separate),
                           "Different movies share one folder, so Plex shows them as one title with multiple versions and "
                           "picking it can play the wrong video. Each movie needs its own folder.",
                           evidence=["%s: %d versions, e.g. %s" % (it.get("title"), len(f), "; ".join(os.path.basename(x) for x in f[:3]))
                                     for it, f in separate[:10]],
                           fix=Fix("Split the merged items and move each file into its own folder", "confirm", apply)))
    return out


@check("library.misfiled_episodes", "Library", "TV episodes filed as movies")
def misfiled_episodes(ctx: Context) -> List[Finding]:
    hits = []
    for s in ctx.sections:
        if s.get("type") != "movie":
            continue
        for it in ctx.server.section_items(s.get("key"), 1):
            p = it.find("Media/Part")
            f = p.get("file", "") if p is not None else ""
            if EPISODE_RE.search(os.path.basename(f)):
                hits.append("%s  <- %s" % (it.get("title"), f))
    if not hits:
        return []
    return [Finding("library.misfiled_episodes", "info", "%d movie(s) look like TV episodes" % len(hits),
                    "Episode-style names (S01E05) in a movie library never match properly. Move them to a TV library "
                    "as Show (Year)/Season 01/Show (Year) - S01E05 - Title.ext.",
                    evidence=hits[:15], fix=Fix("Move the files into the TV library folder structure", "manual"))]


@check("library.long_paths", "Library", "File paths over the Windows limit")
def long_paths(ctx: Context) -> List[Finding]:
    if not ctx.is_windows:
        return []
    long: Dict[str, set] = defaultdict(set)
    for s in ctx.sections:
        t = {"movie": 1, "show": 4, "artist": 10}.get(s.get("type"))
        if not t:
            continue
        for it in ctx.server.section_items(s.get("key"), t):
            for p in it.iter("Part"):
                f = p.get("file", "")
                if len(f) >= LONG:
                    long[os.path.dirname(f)].add(f)
    # Files Plex couldn't open at all never appear in the library, only in its log ("Couldn't get size of file").
    try:
        logs = ctx.logs
    except Exception:
        logs = None
    if logs:
        for l in logs.grep(r"Couldn't get size of file .*(cannot find the path|path specified)"):
            m = re.search(r'file "([^"]+)"', l.msg.replace("&&", "&"))  # Plex logs '&' as '&&'
            # old log lines outlive renames: keep only files that still exist (when the share is reachable)
            if m and len(m.group(1)) >= LONG and (os.path.exists(_lp(m.group(1))) or
                                                  not os.path.exists(_lp(os.path.dirname(os.path.dirname(m.group(1)))))):
                long[os.path.dirname(m.group(1))].add(m.group(1))
    if not long:
        return [Finding("library.long_paths", "ok", "No file paths exceed the Windows path limit")]

    def apply(c: Context) -> str:
        done = []
        for folder in sorted(long):
            parent, name = os.path.split(folder)
            if not os.path.isdir(_lp(folder)):
                continue
            files = [os.path.join(folder, n) for n in os.listdir(_lp(folder))]
            longest = max(map(len, files), default=0)
            # 1) shorten the folder if that alone (or mostly) solves it
            if longest >= LONG and len(name) > 30:
                new = ask_name("Folder '%s' (longest path %d chars)" % (name, longest), short_folder_name(name))
                if new and new != name:
                    if os.path.exists(_lp(os.path.join(parent, new))):
                        say("  skipped: '%s' already exists" % new, "yellow")
                    else:
                        os.rename(_lp(folder), _lp(os.path.join(parent, new)))
                        done.append("folder -> %s" % new)
                        folder, name = os.path.join(parent, new), new
                        files = [os.path.join(folder, n) for n in os.listdir(_lp(folder))]
            # 2) files whose own name is still too long
            for f in files:
                if len(f) < LONG:
                    continue
                stem, ext = os.path.splitext(os.path.basename(f))
                new = ask_name("File '%s' (path %d chars)" % (os.path.basename(f), len(f)),
                               short_file_name(stem, LONG - 15 - len(folder) - len(ext)) + ext)
                if new and new != os.path.basename(f) and not os.path.exists(_lp(os.path.join(folder, new))):
                    os.rename(_lp(f), _lp(os.path.join(folder, new)))
                    done.append("file -> %s" % new)
        return ("renamed %d: %s (rescan the library)" % (len(done), "; ".join(done))) if done else "nothing renamed"

    reachable = any(os.path.exists(_lp(d)) for d in list(long)[:5])
    return [Finding("library.long_paths", "warning", "%d folder(s) hold files with paths of 255+ characters" % len(long),
                    "Plex for Windows can't read these files (they show as unavailable, or are missing from the library, "
                    "and log 'Couldn't get size'). Shortening the folder name, or the file name when the track/episode "
                    "title itself is very long, fixes it. Music album and track titles come from tags, not names.",
                    evidence=["%s (%d files, longest %d chars)" % (d, len(f), max(map(len, f))) for d, f in list(long.items())[:8]],
                    fix=Fix("Rename the folders (and over-long file names) to shorter names", "confirm", apply) if reachable
                    else Fix("Rename the folders to shorter names on the server/NAS", "manual"))]


LONG = 255


def _lp(path: str) -> str:
    """Windows long-path form so renames work on paths that are already too long."""
    if os.name != "nt" or path.startswith("\\\\?\\"):
        return path
    return "\\\\?\\UNC\\" + path[2:] if path.startswith("\\\\") else "\\\\?\\" + os.path.abspath(path)


def short_folder_name(name: str) -> str:
    year = re.search(r"\((\d{4})\)\s*$", name)
    base = name[:year.start()] if year else name
    vol = re.search(r"(?i)\b(?:vol(?:ume)?\.?)\s*(\d+|[IVX]+)\b", base)
    base = re.sub(r"\s*\([^)]*\)", "", base)               # drop parentheticals: "A (Without You) + B" -> "A + B"
    if len(base) > 50:
        base = re.split(r"[-:–]\s", base)[0]             # drop subtitles after "- "
    if len(base) > 50:
        base = base[:50].rsplit(" ", 1)[0]
    base = base.strip(" -,+&")
    if vol and vol.group(0).lower() not in base.lower():
        base += ", Vol. " + vol.group(1)                     # keep volume numbers so Vol. 1 and 2 don't collide
    return "%s (%s)" % (base, year.group(1)) if year else base


def short_file_name(stem: str, room: int) -> str:
    # Taggers sometimes write medley titles twice: "Medley- A + B- A + B" -> "Medley- A + B"
    m = re.match(r"^(.*?- )?(.{10,}?)- \2$", stem.split(" - ")[-1])
    if m:
        stem = stem[:-len(stem.split(" - ")[-1])] + (m.group(1) or "") + m.group(2).rstrip()
    if len(stem) > room > 20:
        stem = stem[:room].rsplit(" ", 1)[0].rstrip(" -,+&")
    return stem


@check("library.markers", "Library", "Intro and credits markers coverage")
def markers(ctx: Context) -> List[Finding]:
    eps = []
    for s in ctx.sections:
        if s.get("type") == "show" and s.get("agent") != "tv.plex.agents.none":
            total = ctx.server.section_count(s.get("key"), 4)
            for _ in range(min(40, total)):
                off = random.randint(0, max(total - 1, 0))
                mc = ctx.server.get("/library/sections/%s/all" % s.get("key"),
                                    {"type": 4, "X-Plex-Container-Start": off, "X-Plex-Container-Size": 1})
                v = mc.find("Video")
                if v is not None:
                    eps.append(v.get("ratingKey"))
    if not eps:
        return []
    with_credits = with_intro = 0
    for rk in eps:
        md = ctx.server.metadata(rk, includeMarkers=1)
        types = {m.get("type") for m in (md.findall("Marker") if md is not None else [])}
        with_credits += "credits" in types
        with_intro += "intro" in types
    pc, pi = 100 * with_credits / len(eps), 100 * with_intro / len(eps)
    sev = "warning" if pc < 40 and ctx.server.pref("GenerateCreditsMarkerBehavior") != "never" else "info"
    return [Finding("library.markers", sev if pc < 60 else "ok",
                    "Sampled %d episodes: %.0f%% have credits markers, %.0f%% intro markers" % (len(eps), pc, pi),
                    "Low credits coverage usually means credits detection failed for a while (see 'Credits detection "
                    "works'). Items that failed repeatedly are never retried; Plex Doctor's backfill script forces a "
                    "retry for every item missing credits (see README: Credits backfill).")]


@check("library.auto_empty_trash", "Library", "Removed files cleaned up")
def auto_empty_trash(ctx: Context) -> List[Finding]:
    if ctx.server.pref("autoEmptyTrash", "1") == "1":
        return []
    return [Finding("library.auto_empty_trash", "info", "Deleted files stay in libraries as 'unavailable'",
                    fix=Fix("Turn on 'Empty trash automatically after every scan'", "safe",
                            lambda c: c.server.set_prefs(autoEmptyTrash=1) and "auto empty trash on"))]
