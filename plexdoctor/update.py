"""Self-update from GitHub at startup.

- Git checkout (git clone): fast-forwards to origin/main with `git merge --ff-only`. Skipped when you're on another
  branch, have uncommitted changes to tracked files, or have local commits, so it never overwrites your own work.
- Plain copy (downloaded zip, e.g. on a Synology without git): compares the installed commit (.plexdoctor-commit)
  with the latest one on GitHub and, if newer, downloads that commit's zip and copies it over this folder.

After an update Plex Doctor restarts itself once with the same arguments. Any failure (offline, GitHub down, no
write access) just prints one line and continues with the current version.

Turn it off with --no-update, PLEXDOCTOR_NO_UPDATE=1, or "auto_update": false in the config file.
"""
from __future__ import annotations

import io
import os
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path
from typing import Optional

from .util import http, say

REPO = "evansmith1377/plex-doctor"
BRANCH = "main"
ROOT = Path(__file__).resolve().parents[1]
STAMP = ROOT / ".plexdoctor-commit"


def _git(*args: str, timeout: float = 20) -> str:
    r = subprocess.run(["git", "-C", str(ROOT)] + list(args), capture_output=True, text=True, timeout=timeout)
    if r.returncode != 0:
        raise RuntimeError((r.stderr or r.stdout).strip().splitlines()[-1] if (r.stderr or r.stdout).strip() else
                           "git %s failed" % args[0])
    return r.stdout.strip()


def git_update() -> Optional[str]:
    if _git("rev-parse", "--abbrev-ref", "HEAD") != BRANCH:
        return None                                   # working on a branch: leave it alone
    _git("fetch", "--quiet", "origin", BRANCH, timeout=30)
    local, remote = _git("rev-parse", "HEAD"), _git("rev-parse", "origin/" + BRANCH)
    if local == remote:
        return None
    if subprocess.run(["git", "-C", str(ROOT), "merge-base", "--is-ancestor", "HEAD", "origin/" + BRANCH]).returncode != 0:
        say("Update available but you have local commits; not updating (git pull to merge).", "yellow")
        return None
    if _git("status", "--porcelain", "--untracked-files=no"):
        say("Update available but you have uncommitted changes; not updating.", "yellow")
        return None
    _git("merge", "--ff-only", "--quiet", "origin/" + BRANCH)
    return "%s -> %s" % (local[:7], remote[:7])


def latest_commit() -> str:
    r = http("GET", "https://api.github.com/repos/%s/commits/%s" % (REPO, BRANCH),
             headers={"Accept": "application/vnd.github.sha"}, timeout=10, verify_tls=True)
    sha = r.text.strip()
    if r.status != 200 or len(sha) != 40:
        raise RuntimeError("GitHub answered %s" % (r.status or "nothing"))
    return sha


def zip_update() -> Optional[str]:
    sha = latest_commit()
    installed = STAMP.read_text().strip() if STAMP.exists() else ""
    if installed == sha:
        return None
    r = http("GET", "https://codeload.github.com/%s/zip/%s" % (REPO, sha), timeout=60, verify_tls=True)
    if r.status != 200:
        raise RuntimeError("download failed (%s)" % (r.status or "no answer"))
    with tempfile.TemporaryDirectory() as tmp:
        with zipfile.ZipFile(io.BytesIO(r.body)) as z:
            for name in z.namelist():                 # refuse anything that would land outside the temp folder
                if name.startswith("/") or ".." in Path(name).parts:
                    raise RuntimeError("unexpected path in download: %s" % name)
            z.extractall(tmp)
        src = next(Path(tmp).iterdir())               # plex-doctor-<sha>/
        if not (src / "plexdoctor" / "__init__.py").exists():
            raise RuntimeError("download doesn't look like Plex Doctor")
        new_pkg, old_pkg = ROOT / "plexdoctor.new", ROOT / "plexdoctor.old"
        shutil.rmtree(new_pkg, ignore_errors=True)
        shutil.rmtree(old_pkg, ignore_errors=True)
        shutil.copytree(src / "plexdoctor", new_pkg)
        for item in src.iterdir():                    # top-level files and other folders (tools, tests, README)
            if item.name == "plexdoctor":
                continue
            dst = ROOT / item.name
            if item.is_dir():
                shutil.rmtree(dst, ignore_errors=True)
                shutil.copytree(item, dst)
            else:
                shutil.copy2(item, dst)
        # swap the package in two renames so a failure never leaves a half-copied package
        os.rename(ROOT / "plexdoctor", old_pkg)
        os.rename(new_pkg, ROOT / "plexdoctor")
        shutil.rmtree(old_pkg, ignore_errors=True)
    STAMP.write_text(sha + "\n")
    return "%s -> %s" % (installed[:7] or "unknown", sha[:7])


def disabled(cfg, flag: bool) -> bool:
    return (flag or bool(os.environ.get("PLEXDOCTOR_NO_UPDATE")) or bool(os.environ.get("PLEXDOCTOR_UPDATED"))
            or cfg.get("auto_update", True) is False or not (ROOT / "plexdoctor-run.py").exists())


def auto_update(cfg, no_update: bool = False) -> None:
    """Update if a newer version exists, then re-run this command on the new code. Never raises."""
    if disabled(cfg, no_update):
        return
    try:
        if (ROOT / ".git").exists() and shutil.which("git"):
            changed = git_update()
        else:
            changed = zip_update()
    except Exception as e:  # offline, rate-limited, read-only folder...: keep going on the current version
        say("Update check skipped (%s)." % e, "grey")
        return
    if not changed:
        return
    say("Plex Doctor updated (%s); restarting with the new version..." % changed, "green")
    env = dict(os.environ, PLEXDOCTOR_UPDATED="1")
    rc = subprocess.call([sys.executable, str(ROOT / "plexdoctor-run.py")] + sys.argv[1:], env=env)
    raise SystemExit(rc)
