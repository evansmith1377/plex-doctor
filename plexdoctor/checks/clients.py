"""Clients: TVs and streaming devices (Roku, Fire TV, Chromecast, smart TVs): Wi-Fi vs wired, link quality,
formats they can't play, and what's transcoding now and why."""
from __future__ import annotations

import concurrent.futures as cf
import statistics
import time
from typing import List

from . import Context, Finding, check
from ..util import tcp_rtt_ms


TV_KINDS = ("roku", "firetv", "cast", "smarttv")
WEAK_DBM = -67          # below this, Wi-Fi throughput drops sharply (common rule of thumb for video)


def _tvs(ctx: Context) -> list:
    return [p for p in ctx.players if p.kind in TV_KINDS]


@check("clients.wifi_players", "Clients", "TVs and streaming devices on Wi-Fi")
def wifi_players(ctx: Context) -> List[Finding]:
    tvs = _tvs(ctx)
    if not tvs:
        return []
    out = []
    port = [p for p in tvs if p.extra.get("network_type") == "wifi" and p.extra.get("supports_ethernet") == "true"]
    adapter = [p for p in tvs if p.extra.get("network_type") in ("wifi", "") and p.extra.get("supports_ethernet") == "adapter"]
    weak = [p for p in tvs if p.extra.get("signal_dbm", "").lstrip("-").isdigit() and int(p.extra["signal_dbm"]) < WEAK_DBM]
    unknown = [p for p in tvs if not p.extra.get("network_type") and p.extra.get("supports_ethernet") == "true"]
    if weak:
        out.append(Finding("clients.wifi_players", "warning", "%d device(s) have a weak Wi-Fi signal" % len(weak),
                           "Below about %d dBm, Wi-Fi often can't sustain high-bitrate video, so playback buffers. "
                           "Move the access point closer, use 5 GHz, or wire the device." % WEAK_DBM,
                           evidence=["%s (%s) at %s: %s dBm" % (p.name, p.product, p.address, p.extra["signal_dbm"]) for p in weak]))
    if port:
        out.append(Finding("clients.wifi_players", "info", "%d device(s) use Wi-Fi but have an Ethernet port" % len(port),
                           "Wi-Fi is the most common cause of intermittent buffering on direct-played files. A cable (or "
                           "MoCA/powerline adapter) removes interference and roaming stalls.",
                           evidence=["%s (%s) at %s%s" % (p.name, p.product, p.address,
                                                          ", %s dBm" % p.extra["signal_dbm"] if p.extra.get("signal_dbm") else "")
                                     for p in port]))
    if adapter:
        out.append(Finding("clients.wifi_players", "info", "%d streaming stick(s) can be wired with an adapter" % len(adapter),
                           "Fire TV Sticks and Chromecasts have no Ethernet port, but the maker's Ethernet adapter (it "
                           "plugs into the power cable) gives them a wired connection if they buffer on Wi-Fi.",
                           evidence=["%s (%s) at %s%s" % (p.name, p.product, p.address,
                                                          ", Wi-Fi %s dBm" % p.extra["signal_dbm"] if p.extra.get("signal_dbm") else "")
                                     for p in adapter]))
    if unknown:
        out.append(Finding("clients.wifi_players", "info", "%d TV(s) don't report how they're connected" % len(unknown),
                           "These TVs have an Ethernet port but don't say whether it's in use (Fire TV and LG TVs need "
                           "pairing for that). If one buffers, check its network settings and wire it if it's on Wi-Fi.",
                           evidence=["%s (%s) at %s" % (p.name, p.product, p.address) for p in unknown]))
    wired = [p for p in tvs if p.extra.get("network_type") == "ethernet"]
    if wired:
        out.append(Finding("clients.wifi_players", "ok", "%d device(s) are wired" % len(wired),
                           evidence=["%s (%s)" % (p.name, p.product) for p in wired]))
    return out


# Formats each family can't play directly, so Plex transcodes them. dts/truehd: only passed through to an AV
# receiver when the Plex app's passthrough setting is on. pgs: image subtitles are burned in (full video transcode).
FAMILY_LIMITS = {
    "roku": {"dts", "truehd", "pgs"},
    "cast": {"dts", "truehd", "pgs"},
    "firetv": {"dts", "truehd"},
    "samsung": {"dts", "truehd", "pgs"},     # Samsung dropped DTS from 2018 models on
    "lg": {"truehd", "pgs"},                 # some 2020-21 LG models also lack DTS
}
FORMAT_NOTES = {
    "hevc": ("HEVC (H.265) video", {"videoCodec": "hevc"},
             "the device can't decode HEVC, so Plex converts the whole video (heavy on the server)"),
    "4k": ("4K video", {"resolution": "4k"}, "the device can't show 4K, so Plex downscales it by transcoding"),
    "dts": ("DTS audio", {"audioCodec": "dca"},
            "Plex transcodes the audio unless the Plex app's passthrough is on and an AV receiver decodes DTS"),
    "truehd": ("Dolby TrueHD audio", {"audioCodec": "truehd"},
               "Plex transcodes the audio; adding an AC3/EAC3 track to these files avoids it"),
}


def library_format_counts(ctx: Context) -> dict:
    if "format_counts" not in ctx.cache:
        counts = {}
        for key, (_label, flt, _why) in FORMAT_NOTES.items():
            n = 0
            for s in ctx.sections:
                if s.get("type") in ("movie", "show"):
                    try:
                        n += ctx.server.section_count(s.get("key"), 1 if s.get("type") == "movie" else 4, flt)
                    except Exception:
                        pass
            counts[key] = n
        ctx.cache["format_counts"] = counts
    return ctx.cache["format_counts"]


@check("clients.format_support", "Clients", "Library formats your devices can't play directly")
def format_support(ctx: Context) -> List[Finding]:
    tvs = _tvs(ctx)
    if not tvs:
        return []
    counts = library_format_counts(ctx)
    hits = {}     # format -> [device descriptions]
    pgs_devices = []
    for p in tvs:
        fam = p.extra.get("family") or p.kind
        limits = set(filter(None, p.extra.get("limits", "").split(","))) | FAMILY_LIMITS.get(fam, set())
        for fmt in limits:
            if fmt == "pgs":
                pgs_devices.append(p.name)
            elif counts.get(fmt):
                hits.setdefault(fmt, []).append("%s (%s)" % (p.name, p.product))
    out = []
    for fmt in ("hevc", "4k", "truehd", "dts"):
        if fmt in hits:
            label, _flt, why = FORMAT_NOTES[fmt]
            device_specific = fmt in ("hevc", "4k")
            out.append(Finding("clients.format_support", "warning" if device_specific else "info",
                               "%d items with %s will transcode on %d device(s)" % (counts[fmt], label, len(hits[fmt])),
                               "On these devices %s. %s" % (why, "Plex can keep up only if the server has a GPU or a "
                                                             "fast CPU; an upgraded streaming device avoids it."
                                                             if device_specific else ""),
                               evidence=hits[fmt][:10]))
    if pgs_devices:
        out.append(Finding("clients.format_support", "info",
                           "Image subtitles (PGS/VobSub) force transcoding on %d device(s)" % len(pgs_devices),
                           "When someone turns on Blu-ray/DVD-style subtitles, these apps can't draw them, so Plex burns "
                           "them into the video (a full transcode). Text subtitles (SRT) play directly.",
                           evidence=pgs_devices[:10]))
    return out


@check("clients.link_quality", "Clients", "Network latency to players")
def link_quality(ctx: Context) -> List[Finding]:
    def probe(p):
        rtts = []
        for _ in range(40):
            rtts.append(tcp_rtt_ms(p.address, int(p.extra["probe_port"]), 1.5))
            time.sleep(0.05)
        return p, rtts

    targets = [p for p in _tvs(ctx) if p.extra.get("probe_port", "").isdigit()]
    out = []
    with cf.ThreadPoolExecutor(max_workers=8) as ex:
        results = list(ex.map(probe, targets))
    for p, rtts in results:
        ok = [r for r in rtts if r is not None]
        lost = len(rtts) - len(ok)
        if not ok:
            continue
        p95 = sorted(ok)[max(int(len(ok) * 0.95) - 1, 0)]
        bad = lost >= 2 or p95 > 50 or max(ok) > 250
        out.append(Finding("clients.link_quality", "warning" if bad else "ok",
                           "%s: %s link (median %.0f ms, p95 %.0f ms, %d/%d lost)" %
                           (p.name, p.extra.get("network_type") or "unknown", statistics.median(ok), p95, lost, len(rtts)),
                           "Spikes and loss on an idle link get worse under streaming load and cause buffering." if bad else ""))
    return out


@check("clients.sessions", "Clients", "What's playing now and why it transcodes")
def sessions(ctx: Context) -> List[Finding]:
    out = []
    for s in ctx.server.sessions():
        player = s.find("Player")
        ts = s.find("TranscodeSession")
        who = "%s on %s" % ((s.find("User").get("title") if s.find("User") is not None else "?"),
                            player.get("title") if player is not None else "?")
        title = s.get("grandparentTitle") and "%s - %s" % (s.get("grandparentTitle"), s.get("title")) or s.get("title")
        if ts is None:
            out.append(Finding("clients.sessions", "ok", "%s: direct play of %s" % (who, title)))
            continue
        reasons = []
        if ts.get("videoDecision") == "transcode":
            reasons.append("video %s->%s" % (ts.get("sourceVideoCodec"), ts.get("videoCodec")))
        if ts.get("audioDecision") == "transcode":
            reasons.append("audio %s->%s" % (ts.get("sourceAudioCodec"), ts.get("audioCodec")))
        if ts.get("subtitleDecision") == "burn":
            reasons.append("subtitles burned in")
        speed = float(ts.get("speed", "0") or 0)
        throttled = ts.get("throttled") == "1"
        slow = speed and speed < 1.0 and not throttled
        hw = ts.get("transcodeHwFullPipeline") == "1" or ts.get("transcodeHwEncoding")
        out.append(Finding("clients.sessions", "warning" if slow else "info",
                           "%s: transcoding %s (%s)" % (who, title, ", ".join(reasons) or "container/stream copy"),
                           ("The server is transcoding slower than real time (speed %.2f) - this stream will buffer. " % speed
                            if slow else "") +
                           ("Hardware transcoding is in use." if hw else "Software transcoding (CPU)."),
                           evidence=["speed=%s throttled=%s location=%s" % (ts.get("speed"), ts.get("throttled"),
                                                                          player.get("local") if player is not None else "?")]))
    return out
