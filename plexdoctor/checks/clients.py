"""Clients: Wi-Fi vs wired players, link quality, what's transcoding and why."""
from __future__ import annotations

import statistics
import time
from typing import List

from . import Context, Finding, check
from ..util import tcp_rtt_ms


@check("clients.roku_network", "Clients", "Rokus on Wi-Fi that have an Ethernet port")
def roku_network(ctx: Context) -> List[Finding]:
    rokus = [p for p in ctx.players if p.kind == "roku"]
    if not rokus:
        return []
    wifi_capable = [p for p in rokus if p.extra.get("network_type") == "wifi" and p.extra.get("supports_ethernet") == "true"]
    out = []
    if wifi_capable:
        out.append(Finding("clients.roku_network", "info", "%d Roku(s) use Wi-Fi but have an Ethernet port" % len(wifi_capable),
                           "Wi-Fi is the most common cause of intermittent buffering on direct-played files. A cable (or "
                           "MoCA/powerline adapter) removes interference and roaming stalls.",
                           evidence=["%s (%s %s) at %s" % (p.name, p.product, p.extra.get("model_number"), p.address)
                                     for p in wifi_capable]))
    wired = [p for p in rokus if p.extra.get("network_type") == "ethernet"]
    if wired:
        out.append(Finding("clients.roku_network", "ok", "%d Roku(s) are wired" % len(wired),
                           evidence=[p.name for p in wired]))
    return out


@check("clients.link_quality", "Clients", "Network latency to players")
def link_quality(ctx: Context) -> List[Finding]:
    out = []
    for p in [p for p in ctx.players if p.kind == "roku"]:
        rtts = []
        for _ in range(40):
            r = tcp_rtt_ms(p.address, 8060, 1.5)
            rtts.append(r)
            time.sleep(0.05)
        ok = [r for r in rtts if r is not None]
        lost = len(rtts) - len(ok)
        if not ok:
            continue
        p95 = sorted(ok)[int(len(ok) * 0.95) - 1]
        jitter = statistics.pstdev(ok)
        bad = lost >= 2 or p95 > 50 or max(ok) > 250
        sev = "warning" if bad else "ok"
        out.append(Finding("clients.link_quality", sev,
                           "%s: %s link (median %.0f ms, p95 %.0f ms, %d/%d lost)" %
                           (p.name, p.extra.get("network_type", "?"), statistics.median(ok), p95, lost, len(rtts)),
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
