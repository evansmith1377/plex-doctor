"""Repairs for damage done by earlier Plex Doctor versions (and by similar manual mistakes).

0.1.0 bugs these undo:
- The long-path fix asked "Rename folder 'X' to [proposal]:" and used whatever was typed as the new name, so answering
  'y' (or 'n') renamed album/movie/season folders to 'y'. -> repair.stray_folder_names
- The merged-items fix split items but left the files in one folder, so Plex merges them again on the next scan.
  -> repair.split_not_separated
- The LAN-networks fix wrote a setting Plex doesn't have ('LanNetworks'), so nothing changed. Re-running `fix` offers
  the corrected fix (network.wan_classified_lan, LanNetworksBandwidth); repair.lan_networks covers servers whose
  logs no longer show the hairpin traffic.
"""
from __future__ import annotations

import ipaddress
import os
import re
from collections import defaultdict
from typing import Dict, List, Optional, Tuple

from . import Context, Finding, Fix, check
from .library import _lp, short_folder_name
from ..util import ask_name, say

# What people type at a yes/no-looking prompt. Short real names (Adele "21", "IV", "U2") are NOT stray.
STRAY = {"y", "yes", "n", "no", "ok", "s", "skip"}
BAD_CHARS = re.compile(r'[<>:"/\\|?*]')
SIDE_EXT = (".srt", ".ass", ".ssa", ".sub", ".idx", ".vtt", ".nfo", ".jpg", ".png")


def is_stray(name: str) -> bool:
    return name.lower() in STRAY


def _locations(ctx: Context) -> list:
    out = []
    for s in ctx.sections:
        for loc in s.iter("Location"):
            if loc.get("path"):
                out.append((s, loc.get("path")))
    return out


def _part_index(ctx: Context) -> Dict[str, List[Tuple[str, object]]]:
    """dirname -> [(file, item)] for every movie, episode and track Plex knows."""
    if "part_index" in ctx.cache:
        return ctx.cache["part_index"]
    idx: Dict[str, List[Tuple[str, object]]] = defaultdict(list)
    for s in ctx.sections:
        t = {"movie": 1, "show": 4, "artist": 10}.get(s.get("type"))
        if not t:
            continue
        for it in ctx.server.section_items(s.get("key"), t):
            for p in it.iter("Part"):
                f = p.get("file", "")
                if f:
                    idx[os.path.dirname(f)].append((f, it))
    ctx.cache["part_index"] = idx
    return idx


def _listdir(path: str) -> List[str]:
    try:
        return os.listdir(_lp(path))
    except OSError:
        return []


def recover_name(ctx: Context, folder: str) -> Tuple[Optional[str], str]:
    """Best guess for what a stray-named folder was called. Returns (name, how it was found)."""
    parent = os.path.dirname(folder)
    files = set(_listdir(folder))
    idx = _part_index(ctx)
    # 1) Plex hasn't rescanned yet: it still lists these files under the original (now missing) sibling folder.
    for d, entries in idx.items():
        if os.path.dirname(d) == parent and d != folder and not os.path.isdir(_lp(d)):
            if files & {os.path.basename(f) for f, _ in entries}:
                return short_folder_name(os.path.basename(d)), "original name '%s' from Plex, shortened" % os.path.basename(d)
    # 2) Plex already rescanned: use the metadata of what's inside.
    for f, it in idx.get(folder, []):
        typ = it.get("type")
        if typ == "track" and it.get("parentTitle"):
            year = it.get("parentYear")
            if not year and it.get("parentRatingKey"):
                md = ctx.server.metadata(it.get("parentRatingKey"))
                year = md.get("year") if md is not None else None
            return short_folder_name("%s (%s)" % (it.get("parentTitle"), year) if year else it.get("parentTitle")), \
                "album title from Plex"
        if typ == "episode" and it.get("parentIndex"):
            return "Season %02d" % int(it.get("parentIndex")), "season number from Plex"
        if typ == "movie" and it.get("title"):
            return _movie_folder(it, ""), "movie title from Plex"
    # 3) File names like 'Artist - Album - 01 - Title.mp3'
    artist = os.path.basename(parent)
    albums = set()
    for n in files:
        seg = os.path.splitext(n)[0].split(" - ")
        if len(seg) >= 3 and seg[0].strip().lower() == artist.lower():
            albums.add(seg[1].strip())
    if len(albums) == 1:
        return short_folder_name(albums.pop()), "album name from the file names"
    return None, "couldn't work out the original name"


def _movie_folder(it, fallback_year: str) -> str:
    title = BAD_CHARS.sub("", it.get("title", "")).strip().rstrip(".")
    year = it.get("year") or fallback_year
    return "%s (%s)" % (title, year) if year else title


@check("repair.stray_folder_names", "Repair", "Folders renamed by mistake (e.g. to 'y')")
def stray_folder_names(ctx: Context) -> List[Finding]:
    found: Dict[str, Tuple[Optional[str], str, object]] = {}
    for s, loc in _locations(ctx):
        if not os.path.isdir(_lp(loc)):
            continue
        # music: Location/Artist/Album; shows: Location/Show/Season; movies: Location/Movie (and one level deeper)
        for top in _listdir(loc):
            p1 = os.path.join(loc, top)
            if not os.path.isdir(_lp(p1)):
                continue
            if is_stray(top):
                found[p1] = (None, "", s)
            for sub in _listdir(p1):
                p2 = os.path.join(p1, sub)
                if is_stray(sub) and os.path.isdir(_lp(p2)):
                    found[p2] = (None, "", s)
    if not found:
        return [Finding("repair.stray_folder_names", "ok", "No folders with stray names like 'y'")]
    for d in list(found):
        name, how = recover_name(ctx, d)
        # A real album/movie called "Y" or "Yes": the recovered title is the folder name itself -> leave it alone.
        if name and re.sub(r"\s*\(\d{4}\)$", "", name).strip().lower() == os.path.basename(d).lower():
            del found[d]
            continue
        found[d] = (name, how, found[d][2])
    if not found:
        return [Finding("repair.stray_folder_names", "ok", "No folders with stray names like 'y'")]

    def apply(c: Context) -> str:
        done = []
        for d, (name, how, s) in found.items():
            parent = os.path.dirname(d)
            new = ask_name("Folder '%s' (%d files; %s)" % (d, len(_listdir(d)), how), name or "")
            if not new:
                continue
            if os.path.exists(_lp(os.path.join(parent, new))):
                say("  skipped: '%s' already exists" % new, "yellow")
                continue
            os.rename(_lp(d), _lp(os.path.join(parent, new)))
            c.server.try_get("/library/sections/%s/refresh" % s.get("key"), {"path": parent})
            done.append("%s -> %s" % (os.path.basename(parent) + "\\" + os.path.basename(d), new))
        return "renamed %d: %s (Plex is rescanning those folders)" % (len(done), "; ".join(done)) if done else "nothing renamed"

    return [Finding("repair.stray_folder_names", "warning", "%d folder(s) have stray names like 'y'" % len(found),
                    "Plex Doctor 0.1.0's long-path fix used whatever was typed at its rename prompt as the new folder "
                    "name, so answering 'y' renamed the folder to 'y'. The files are intact; this restores a proper "
                    "(short) name worked out from Plex's records or the file names.",
                    evidence=["%s -> %s  (%s)" % (d, n or "?", how) for d, (n, how, _) in list(found.items())[:15]],
                    fix=Fix("Rename them back to proper names (you confirm each)", "confirm", apply))]


def move_to_own_folders(c: Context, groups: Dict[str, List[object]], section_key: Dict[str, str]) -> List[str]:
    """Give each movie in a shared folder its own 'Title (Year)' folder; the one matching the folder name stays."""
    from .library import _stem
    done = []
    for d, items in groups.items():
        parent, folder = os.path.split(d)
        fy = re.search(r"\((\d{4})\)", folder)
        home = _stem(folder)
        titles = [it.get("title") for it in items]
        for it in items:
            p = it.find("Media/Part")
            f = p.get("file", "") if p is not None else ""
            if not f or _stem(f) == home or not os.path.exists(_lp(f)):
                continue
            stem = os.path.splitext(os.path.basename(f))[0]
            # A title shared with its neighbours is the mis-match that merged them; name the folder after the file.
            matched = not (it.get("guid", "") or "local://").startswith("local://") and titles.count(it.get("title")) == 1
            new_dir = os.path.join(parent, _movie_folder(it, fy.group(1) if fy else "") if matched else BAD_CHARS.sub("", stem))
            if os.path.exists(_lp(new_dir)) or new_dir == d:
                say("  skipped %s: '%s' already exists" % (os.path.basename(f), os.path.basename(new_dir)), "yellow")
                continue
            os.mkdir(_lp(new_dir))
            for n in _listdir(d):  # the video plus same-name subtitles/artwork
                if n == os.path.basename(f) or (n.startswith(stem) and n.lower().endswith(SIDE_EXT)):
                    os.rename(_lp(os.path.join(d, n)), _lp(os.path.join(new_dir, n)))
            done.append("%s -> %s" % (os.path.basename(f), os.path.basename(new_dir)))
        c.server.try_get("/library/sections/%s/refresh" % section_key[d], {"path": parent})
    return done


@check("repair.split_not_separated", "Repair", "Split movies still sharing one folder")
def split_not_separated(ctx: Context) -> List[Finding]:
    groups: Dict[str, List[object]] = {}
    section_key: Dict[str, str] = {}
    roots = {loc.rstrip("\\/") for s, loc in _locations(ctx)}
    for s in ctx.sections:
        # Personal-media libraries (music videos, home videos) keep many videos per folder by design.
        if s.get("type") != "movie" or (s.get("agent") or "").endswith("agents.none"):
            continue
        by_dir: Dict[str, Dict[str, object]] = defaultdict(dict)
        for it in ctx.server.section_items(s.get("key"), 1):
            for p in it.iter("Part"):
                d = os.path.dirname(p.get("file", ""))
                if d and d.rstrip("\\/") not in roots:   # a flat "all movies in one folder" layout is left alone
                    by_dir[d][it.get("ratingKey")] = it
        for d, items in by_dir.items():
            # Only items Plex would merge again: same match (guid) or same title+year. Different movies that
            # share a folder (box sets) aren't re-merged and are left alone.
            keys = [(it.get("guid") if not (it.get("guid") or "local://").startswith("local://")
                     else "%s|%s" % (it.get("title"), it.get("year"))) for it in items.values()]
            if len(keys) != len(set(keys)):
                groups[d] = list(items.values())
                section_key[d] = s.get("key")
    if not groups:
        return []
    reachable = any(os.path.isdir(_lp(d)) for d in list(groups)[:5])
    return [Finding("repair.split_not_separated", "warning", "%d folder(s) hold several separate movies" % len(groups),
                    "These were split into separate items (by Plex Doctor 0.1.0 or by hand) but still share a folder, "
                    "so Plex will merge them back into one title on a future scan. Each needs its own folder.",
                    evidence=["%s: %s" % (d, "; ".join(it.get("title", "?") for it in items[:4])) for d, items in list(groups.items())[:10]],
                    fix=Fix("Move each movie into its own 'Title (Year)' folder", "confirm",
                            lambda c: "moved: " + ("; ".join(move_to_own_folders(c, groups, section_key)) or "nothing"))
                    if reachable else Fix("Move each movie into its own 'Title (Year)' folder on the server/NAS", "manual"))]


@check("repair.lan_networks", "Repair", "LAN Networks setting")
def lan_networks(ctx: Context) -> List[Finding]:
    """0.1.0 wrote 'LanNetworks' (ignored by Plex). Offer the real setting when it's still empty."""
    if ctx.server.pref("LanNetworksBandwidth"):
        return [Finding("repair.lan_networks", "ok", "LAN Networks is set (%s)" % ctx.server.pref("LanNetworksBandwidth"))]
    net = str(ipaddress.ip_network(ctx.server.host + "/24", strict=False))

    def apply(c: Context) -> str:
        c.server.set_prefs(LanNetworksBandwidth=net)
        return "LAN Networks set to %s" % net

    return [Finding("repair.lan_networks", "info", "LAN Networks isn't set",
                    "Plex then decides what's local by itself, and devices that reach it through the router's public "
                    "address (hairpin) get remote quality limits. Plex Doctor 0.1.0's fix for this wrote the wrong "
                    "setting name, so it had no effect.", fix=Fix("Set LAN Networks to %s" % net, "confirm", apply))]
