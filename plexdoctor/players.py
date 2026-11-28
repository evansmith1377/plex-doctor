"""Find TVs and streaming devices on the LAN and learn what they can tell us without pairing.

One SSDP search (the same UPnP/DIAL discovery TVs use for casting) finds Rokus and Roku TVs, Fire TV sticks/boxes
and Fire TV Edition TVs, Chromecasts and TVs with Chromecast built-in (Google TV, Android TV, Sony, TCL, Hisense,
Vizio, NVIDIA Shield), Samsung (Tizen) and LG (webOS) TVs. Each device description says who made it; then, per
family, an open local API is asked for its network details:

  Roku / Roku TV       http://IP:8060/query/device-info   wired/Wi-Fi, has Ethernet port, TV maker, model
  Cast devices         http://IP:8008/setup/eureka_info    Ethernet connected, Wi-Fi signal (dBm), model
  Samsung Tizen TVs    http://IP:8001/api/v2/              wired/wireless, model
  Fire TV              model code (AFTxxx) from DIAL       product, Ethernet port or adapter, codec limits
  LG webOS TVs         device description                  model (network type needs pairing: unknown)

Plex players found by GDM are merged in by IP address.
"""
from __future__ import annotations

import concurrent.futures as cf
import json
import re
import socket
import time
import urllib.parse
from typing import Dict, List, Optional, Tuple

from .discovery import FoundPlayer
from .util import http, local_ipv4

SSDP_TARGETS = ("ssdp:all", "roku:ecp", "urn:dial-multiscreen-org:service:dial:1",
                "urn:samsung.com:device:RemoteControlReceiver:1", "urn:lge-com:service:webos-second-screen:1")

# Fire TV model codes -> (product, ethernet: builtin/adapter, limits). Limits are formats the device can't decode,
# so Plex transcodes them. Sources: Amazon developer "Device specifications" pages.
FIRE_TV = {
    "AFTM": ("Fire TV Stick (1st gen)", "adapter", {"hevc", "4k"}),
    "AFTT": ("Fire TV Stick (2nd gen)", "adapter", {"hevc", "4k"}),
    "AFTSSS": ("Fire TV Stick (3rd gen)", "adapter", {"4k"}),
    "AFTSS": ("Fire TV Stick Lite", "adapter", {"4k"}),
    "AFTMM": ("Fire TV Stick 4K", "adapter", set()),
    "AFTKM": ("Fire TV Stick 4K (2nd gen)", "adapter", set()),
    "AFTKA": ("Fire TV Stick 4K Max", "adapter", set()),
    "AFTKRT": ("Fire TV Stick 4K Max (2nd gen)", "adapter", set()),
    "AFTB": ("Fire TV (1st gen box)", "builtin", {"hevc", "4k"}),
    "AFTS": ("Fire TV (2nd gen box)", "builtin", set()),
    "AFTN": ("Fire TV (3rd gen)", "adapter", set()),
    "AFTR": ("Fire TV Cube (1st gen)", "adapter", set()),
    "AFTA": ("Fire TV Cube (2nd gen)", "adapter", set()),
    "AFTGAZL": ("Fire TV Cube (3rd gen)", "builtin", set()),
}
# Cast models -> (ethernet, limits)
CAST = {
    "chromecast": ("adapter", {"hevc", "4k"}),                   # 1st-3rd gen dongles: 1080p H.264
    "chromecast ultra": ("builtin", set()),                      # Ethernet port on the power supply
    "chromecast with google tv": ("adapter", set()),
    "google tv streamer": ("builtin", set()),
}
VIDEO_VENDORS = re.compile(r"(?i)roku|amazon|samsung|lg electronics|^lg$|sony|vizio|google|tcl|hisense|nvidia|philips tv|"
                           r"sharp|panasonic|toshiba|insignia|xiaomi")
NOT_VIDEO = re.compile(r"(?i)sonos|hue|synology|router|gateway|printer|nas|speaker|audio|soundbar|bridge")


def ssdp_locations(timeout: float = 3.5) -> Dict[str, Dict[str, str]]:
    """ip -> {location url: SERVER header} for every SSDP responder."""
    out: Dict[str, Dict[str, str]] = {}
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.settimeout(0.3)
    try:
        sock.bind((local_ipv4() or "", 0))
        for st in SSDP_TARGETS:
            msg = ('M-SEARCH * HTTP/1.1\r\nHOST: 239.255.255.250:1900\r\nMAN: "ssdp:discover"\r\nMX: 2\r\nST: %s\r\n\r\n'
                   % st).encode()
            sock.sendto(msg, ("239.255.255.250", 1900))
        end = time.time() + timeout
        while time.time() < end:
            try:
                data, (ip, _) = sock.recvfrom(8192)
            except socket.timeout:
                continue
            text = data.decode("utf-8", "replace")
            loc = re.search(r"(?im)^location:\s*(\S+)", text)
            server = re.search(r"(?im)^server:\s*(.+?)\s*$", text)
            if loc:
                out.setdefault(ip, {})[loc.group(1)] = server.group(1) if server else ""
    except OSError:
        pass
    finally:
        sock.close()
    return out


def describe(location: str) -> Dict[str, str]:
    r = http("GET", location, timeout=3)
    if r.status != 200:
        return {}
    g = lambda k: (re.search(r"<%s>([^<]*)</%s>" % (k, k), r.text) or [None, ""])[1].strip()
    return {"friendlyName": g("friendlyName"), "manufacturer": g("manufacturer"), "modelName": g("modelName"),
            "modelNumber": g("modelNumber"), "location": location}


def classify(desc: Dict[str, str], server: str = "") -> str:
    """Device family from a UPnP description: roku, firetv, cast, samsung, lg, tv, or '' (not a video player)."""
    man, model, name = desc.get("manufacturer", ""), desc.get("modelName", ""), desc.get("friendlyName", "")
    blob = " ".join((man, model, name, server))
    if NOT_VIDEO.search(man + " " + model) and not re.search(r"(?i)\btv\b", blob):
        return ""
    if re.search(r"(?i)roku", man + server):
        return "roku"
    if re.search(r"(?i)amazon", man) or re.match(r"AFT[A-Z0-9]+$", model):
        return "firetv"
    if re.search(r"(?i)google", man) or re.search(r"(?i)eureka|chromecast", model):
        return "cast"
    if re.search(r"(?i)samsung", man) and re.search(r"(?i)tv|tizen|remotecontrolreceiver|^[A-Z]{1,2}\d{2}", blob):
        return "samsung"
    if re.search(r"(?i)^lg|lg electronics", man) and re.search(r"(?i)tv|webos", blob):
        return "lg"
    if VIDEO_VENDORS.search(man) and re.search(r"(?i)tv|bravia|display|media ?renderer|dial", blob + desc.get("location", "")):
        return "tv"
    return ""


def _port(location: str) -> str:
    return str(urllib.parse.urlparse(location).port or 80)


def roku_info(ip: str) -> Optional[FoundPlayer]:
    root = http("GET", "http://%s:8060/query/device-info" % ip, timeout=3).xml()
    if root is None:
        return None
    g = lambda k: (root.findtext(k) or "").strip()
    model = g("model-name")
    is_tv = g("is-tv") == "true"
    vendor = g("vendor-name")
    product = ("%s Roku TV" % vendor if vendor and vendor.lower() != "roku" else "Roku TV") if is_tv else \
        (model if model.lower().startswith("roku") else "Roku " + model)
    return FoundPlayer(ip, g("user-device-name") or g("friendly-device-name") or ip, product, "roku", {
        "network_type": g("network-type"), "supports_ethernet": g("supports-ethernet"),
        "model_number": g("model-number"), "software": g("software-version"), "power_mode": g("power-mode"),
        "is_tv": "true" if is_tv else "false", "probe_port": "8060", "family": "roku"})


def cast_info(ip: str) -> Optional[Dict[str, str]]:
    r = http("GET", "http://%s:8008/setup/eureka_info?params=name,net,wifi,device_info" % ip, timeout=3)
    if r.status != 200:
        return None
    try:
        j = json.loads(r.text)
    except ValueError:
        return None
    model = (j.get("device_info") or {}).get("model_name", "")
    if not model:   # newer firmware moved device_info to the HTTPS endpoint (self-signed certificate)
        r2 = http("GET", "https://%s:8443/setup/eureka_info?params=device_info" % ip, timeout=3)
        try:
            dev = json.loads(r2.text).get("device_info", {}) if r2.status == 200 else {}
            model, man = dev.get("model_name", ""), dev.get("manufacturer", "")
        except ValueError:
            man = ""
    else:
        man = (j.get("device_info") or {}).get("manufacturer", "")
    return {"name": j.get("name", ""), "network_type": "ethernet" if j.get("ethernet_connected") else "wifi",
            "signal_dbm": str(j.get("signal_level", "")) if not j.get("ethernet_connected") else "",
            "model": model, "manufacturer": man}


def samsung_info(ip: str) -> Optional[Dict[str, str]]:
    r = http("GET", "http://%s:8001/api/v2/" % ip, timeout=3)
    if r.status != 200:
        return None
    try:
        d = json.loads(r.text).get("device", {})
    except ValueError:
        return None
    net = (d.get("networkType") or "").lower()
    return {"name": d.get("name", ""), "model": d.get("modelName", ""),
            "network_type": "ethernet" if net == "wired" else "wifi" if net == "wireless" else ""}


def build_player(ip: str, family: str, desc: Dict[str, str]) -> Optional[FoundPlayer]:
    name = desc.get("friendlyName") or ip
    port = _port(desc.get("location", ""))
    if family == "roku":
        return roku_info(ip)
    if family == "firetv":
        code = desc.get("modelName", "").upper()
        product, eth, limits = FIRE_TV.get(code, ("Fire TV (%s)" % code if code else "Fire TV", "", set()))
        if code and code not in FIRE_TV:
            eth = "true"         # unknown AFT codes are mostly Fire TV Edition TVs, which have Ethernet ports
        return FoundPlayer(ip, name, product, "firetv", {
            "model_number": code, "supports_ethernet": {"builtin": "true", "adapter": "adapter"}.get(eth, eth),
            "network_type": "", "limits": ",".join(sorted(limits)), "probe_port": port, "family": "firetv"})
    if family == "samsung":
        info = samsung_info(ip) or {}
        return FoundPlayer(ip, info.get("name") or name, "Samsung TV %s" % (info.get("model") or desc.get("modelName", "")),
                           "smarttv", {"network_type": info.get("network_type", ""), "supports_ethernet": "true",
                                       "model_number": info.get("model") or desc.get("modelName", ""),
                                       "probe_port": "8001" if info else port, "family": "samsung"})
    cast = cast_info(ip) if family in ("cast", "tv", "lg") or port == "8008" else None
    if family == "cast" or (cast and family == "tv" and not desc.get("manufacturer")):
        cast = cast or {}
        model = cast.get("model") or desc.get("modelName", "")
        eth, limits = CAST.get(model.lower().replace("eureka dongle", "chromecast"), ("true", set()))
        man = cast.get("manufacturer") or desc.get("manufacturer", "")
        if man and not re.search(r"(?i)google", man):
            eth = "true"        # a TV/box with Chromecast built-in
        return FoundPlayer(ip, cast.get("name") or name, model if re.search(r"(?i)google", man or "Google") else
                           "%s (Chromecast built-in)" % (man or model), "cast", {
                               "network_type": cast.get("network_type", ""), "signal_dbm": cast.get("signal_dbm", ""),
                               "supports_ethernet": {"builtin": "true", "adapter": "adapter"}.get(eth, eth),
                               "model_number": model, "limits": ",".join(sorted(limits)), "probe_port": "8008",
                               "family": "cast"})
    maker = "LG" if family == "lg" else desc.get("manufacturer", "").replace("Corporation", "").strip()
    product = "%s TV %s" % (maker, desc.get("modelName", ""))
    extra = {"network_type": (cast or {}).get("network_type", ""), "signal_dbm": (cast or {}).get("signal_dbm", ""),
             "supports_ethernet": "true", "model_number": desc.get("modelName", ""),
             "probe_port": "8008" if cast else port, "family": family}
    return FoundPlayer(ip, (cast or {}).get("name") or name, product.strip(), "smarttv", extra)


def find_players(gdm_players: Optional[List[FoundPlayer]] = None, timeout: float = 3.5) -> List[FoundPlayer]:
    """All TVs/streaming devices on the LAN, merged with Plex players from GDM (by IP)."""
    candidates: Dict[str, Tuple[str, Dict[str, str]]] = {}
    for ip, locs in ssdp_locations(timeout).items():
        best: Tuple[str, Dict[str, str]] = ("", {})
        for loc, server in locs.items():
            if "roku" in server.lower():
                best = ("roku", {"location": loc})
                break
            desc = describe(loc)
            fam = classify(desc, server)
            if fam and (not best[0] or best[0] == "tv"):
                best = (fam, desc)
        if best[0]:
            candidates[ip] = best
    with cf.ThreadPoolExecutor(max_workers=16) as ex:
        built = list(ex.map(lambda kv: build_player(kv[0], kv[1][0], kv[1][1]), candidates.items()))
    players = {p.address: p for p in built if p}
    for p in gdm_players or []:
        if p.address in players:     # same device: keep the richer TV record, note the Plex app on it
            players[p.address].extra.setdefault("plex_app", p.product)
        else:
            players[p.address] = p
    return sorted(players.values(), key=lambda p: tuple(int(x) for x in p.address.split(".") if x.isdigit()))
