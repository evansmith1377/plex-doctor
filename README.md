# Plex Doctor

Finds Plex Media Servers on your network, diagnoses problems with the server, its storage and its clients, and fixes
what it safely can. Built from a real troubleshooting session on a Windows PMS with media on a Synology NAS, plus
common Plex problems from experience and the Plex forums.

- **Automatic first:** discovers servers, signs in, detects whether it can see the server's files, runs every check.
- **Manual fallback:** anything automatic can be overridden on the command line or in a config file.
- **Safe by default:** `check` never changes anything. `fix` asks before every change unless you allow low-risk fixes
  to run automatically.
- **No installs:** Python 3.8+ standard library only. Runs on Windows, macOS, Linux and Synology DSM 7.

## Quick start

Get it with `git clone https://github.com/evansmith1377/plex-doctor.git`, or download the ZIP from GitHub and
unpack it (fine on a Synology without git).

```
plexdoctor.cmd                         # Windows: double-click, or run in a terminal (guided wizard)
python plexdoctor-run.py               # any OS: guided wizard
python plexdoctor-run.py discover      # list servers and players on the network
python plexdoctor-run.py check         # diagnose only; writes plexdoctor-report-<server>.html
python plexdoctor-run.py fix           # diagnose, then offer each fix
python plexdoctor-run.py fix --auto-fix safe   # apply low-risk fixes without asking; still asks for the rest
python plexdoctor-run.py check --deep  # adds a throughput test and ffprobe diagnosis of failing files
python plexdoctor-run.py diagnose --minutes 30 # debug logging on for 30 min while you reproduce a problem
```

Exit codes: `0` all good, `1` warnings, `2` critical problems, `3` couldn't connect.

### Automatic updates

Every run first checks GitHub for a newer version, installs it, and restarts itself with the same arguments.

- **Git clone:** fast-forwards to `origin/main`. It's skipped if you're on another branch, have uncommitted changes,
  or have local commits, so your own edits are never overwritten.
- **ZIP copy:** compares the installed commit (`.plexdoctor-commit`) with GitHub's latest and copies the new version
  over the folder.
- **Offline or no write access:** prints one line and runs the current version.
- **Turn it off:** `--no-update`, `PLEXDOCTOR_NO_UPDATE=1`, or `"auto_update": false` in the config file.

## How the automatic parts work, and their manual overrides

| Step | Automatic | Manual override |
|---|---|---|
| Find servers | GDM broadcast (what Plex apps use), then a TCP scan of your /24 subnet | `--server http://IP:32400`, or `servers[].url` / `scan_subnets` in the config |
| Sign in | 1) no sign-in needed (device is in *allowedNetworks*) 2) token of the Plex server on this machine (Windows registry / Preferences.xml) 3) plex.tv PIN sign-in in your browser (Plex Doctor never sees your password) | `--token`, `PLEX_TOKEN` env var, or `servers[].token` |
| File-level access | Detects when it's running on the server itself | `--host-dir <path>` (local or `\\server\share\...`), `--ssh user@host` (Synology/Linux), or `servers[].host` |
| Find players | GDM + one SSDP/DIAL search, then each device's local API (Roku ECP, Cast eureka_info, Samsung API) | `trusted_devices` for the allowedNetworks fix |

Config file: `~/.plexdoctor/config.json` (override with `--config` or `PLEXDOCTOR_CONFIG`). See the docstring in
`plexdoctor/config.py` for a commented example.

## Supported setups

### Plex on Windows, media on local disks or a NAS
- Works from any PC on the LAN through the Plex API.
- For file-level checks (data-folder size, database bloat, broken credits model, crash dumps, disk space), run Plex
  Doctor **on the server**, or point `--host-dir` at the data folder over the network, e.g.
  `--host-dir "\\SERVER\C$\Users\<user>\AppData\Local\Plex Media Server"` (needs admin share access).
- NAS-specific checks: UNC vs mapped drive letters, periodic scans for SMB libraries, Windows path-length limit,
  permissions.

### Plex on a Synology NAS (DSM 7), media on the NAS or another share
- API checks work from any PC.
- For file-level checks either run on the NAS (`ssh admin@nas`, then `python3 plexdoctor-run.py check`; DSM 7
  includes Python 3.8) or from a PC with `--ssh admin@nas` (set up key-based SSH login first).
- Synology-specific checks: the `PlexMediaServer` system user's permissions (DSM updates can drop them), media stored
  inside the PlexMediaServer app folder, removable/remote mounts, the inotify watch limit, NAS CPUs that can't
  transcode, an unused GPU.

## What it checks

**Network:** remote access confirmed by plex.tv; custom server URLs that don't reach Plex; DNS rebinding protection
(router/Pi-hole) blocking `plex.direct`; LAN devices connecting through the public address (treated as remote);
relayed streams; server-to-network throughput (`--deep`).

**Security:** *allowedNetworks* covering whole networks (admin access without sign-in); write requests from the
internet (blocked or not); transcoder option injection; DLNA exposure.

**Server:** update available; trailers streamed from the internet before movies (slow start, not kid-filtered);
pre-roll mode (`;` = one at random, `,` = all in order) and missing pre-roll files; periodic scans for network
libraries; database backups on the same disk; maintenance window; transcoder temp on a network share; hardware
transcoding off; debug logging left on, or still active after being turned off (needs a restart); short log history.

**Health (from logs):** unclean stops / crashes (orderly shutdowns are told apart from crashes, and log-rotation
banners aren't mistaken for restarts); database corruption, lock contention and write storms with their source IPs;
credits detection broken by an empty `model_v1.pb`; retired-agent errors; permission errors (with Synology/Windows
specific fixes); inotify limits; paths too long for Windows.

**Library:** libraries on retired agents (one-step switch to Personal Media); unmatched items (interactive matching);
extras or multi-part movies shown as "versions", and different movies merged into one item; TV episodes filed as
movies; paths of 255+ characters (folder rename); intro/credits marker coverage; automatic trash emptying.

**Media:** files that fail analysis every night (`--deep` adds ffprobe diagnosis: missing index, zeroed header, no
audio, broken fragment); damaged audio found by loudness analysis (skips items replaced since); TrueHD/DTS/4K
content that forces transcoding.

**Clients:** finds TVs and streaming devices on the network: Rokus and Roku TVs, Fire TV sticks, boxes and Fire TV
Edition TVs, Chromecasts and TVs with Chromecast built-in (Google TV, Android TV, Sony, TCL, Hisense, Vizio, NVIDIA
Shield), Samsung and LG smart TVs, plus any Plex app that announces itself. For each one, where the device will say:
wired or Wi-Fi, Wi-Fi signal strength, and whether it has an Ethernet port (or takes an adapter). It also measures link
latency and loss to each device, works out which of your library's formats each device can't play directly (HEVC and
4K on older sticks and Chromecasts; DTS, TrueHD and image subtitles on most TV apps), and shows what's transcoding right
now and why.

**Storage (host access):** data-folder breakdown; oversized database `-wal` files (Optimize Database + Clean Bundles,
only when idle); local backups; free disk space; crash dumps.

**Repair (undoes damage from Plex Doctor 0.1.0):** folders renamed to a typed prompt answer such as `y` by the old
long-path fix (the proper short name is recovered from Plex's records, the album/season/movie metadata, or the file
names; real short names like Adele's *21* are left alone); movies that were split but still share a folder, so Plex
would merge them again (each gets its own folder, named after the file when the Plex title was the mis-match);
LAN Networks still empty because the old fix wrote a setting name Plex doesn't have. To repair another server that
ran 0.1.0: `python plexdoctor-run.py fix --only Repair` from a PC that can open the media share.

## Fix risk levels

| Level | Meaning | With `--auto-fix safe` |
|---|---|---|
| safe | Reversible setting change, no data touched | applied automatically |
| confirm | Changes data or behaviour (renames, matches, allowedNetworks, agent switch) | always asks |
| manual | Plex Doctor explains the steps | listed at the end |

## Credits backfill (tools/credits-backfill)

When credits detection was broken for a while, Plex marks many items "failed too many times" and never retries them.
`Install-Backfill.ps1` (run on a Windows server) installs a scheduled task that forces credits detection, one item at a
time, for every movie/episode without a credits marker, watched titles first. It's resumable, reports progress to
`status.json`, and runs Optimize Database + Clean Bundles once the server goes idle after it finishes.

## Adding a check

```python
from plexdoctor.checks import Context, Finding, Fix, check

@check("network.example", "Network", "What this checks")
def example(ctx: Context):
    if ctx.server.pref("SomePref") == "bad":
        return [Finding("network.example", "warning", "Short title", "Why it matters",
                        fix=Fix("What the fix does", "safe", lambda c: c.server.set_prefs(SomePref="good") and "done"))]
    return [Finding("network.example", "ok", "All good")]
```

Put it in a module under `plexdoctor/checks/` that `run_checks` imports. Tests: `python -m unittest discover -s tests -v`; CI runs them on Python 3.8 (Linux) and 3.13 (Windows) for every pull request.

## Limits

- Plex logs only record client IPs for write requests unless debug logging is on, so "who caused it" can be unknown;
  `diagnose` turns debug logging on temporarily (Plex needs a restart to turn it fully off again).
- Plex Doctor doesn't repair a corrupted database itself; it detects corruption and points to the repair procedure.
- Moving or renaming media files is offered only where the fix is unambiguous; everything else is listed as manual.

## License

MIT. See [LICENSE](LICENSE).
