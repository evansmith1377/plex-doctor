"""Unit tests. Run: python -m unittest discover -s tests -v"""
import os
import sys
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from plexdoctor.checks import Context, REGISTRY, run_checks  # noqa: E402
from plexdoctor.checks.security import broad_networks  # noqa: E402
from plexdoctor.config import Config, _strip_trailing_comments  # noqa: E402
from plexdoctor.logs import PlexLogs, normalize  # noqa: E402

START = "INFO - Plex Media Server v1.43.5.11079-b3b13e506 - LENOVO 20M90011US x64-x64 - build: windows-x86_64 windows - GMT -06:00"


def L(ts, level, msg, tid=100):
    return "%s [%d] %s - %s" % (ts, tid, level, msg)


def logs_fixture():
    banner = START.split(" - ", 1)[1]
    pms = "\n".join([
        L("Nov 20, 2026 22:00:00.000", "INFO", banner),
        L("Nov 20, 2026 22:00:02.000", "INFO", "Running migrations. (EPG 0)"),
        L("Nov 21, 2026 01:29:12.155", "ERROR", "LoudnessJobManager: job for item 635830 failed (1073807364)"),
        # unclean: next start with no shutdown evidence
        L("Nov 21, 2026 01:33:36.080", "INFO", banner),
        L("Nov 21, 2026 01:33:38.000", "INFO", "Running migrations. (EPG 0)"),
        # log rotation banner: NOT a start (no startup work follows)
        L("Nov 23, 2026 00:08:05.990", "INFO", banner),
        L("Nov 23, 2026 00:08:06.000", "DEBUG", "Request: [192.168.1.156:5000 (Allowed Network (Subnet))] GET /video/:/transcode/universal/x"),
        L("Nov 25, 2026 12:32:52.957", "INFO", "Killing Plex Transcoder.exe process with pid 14308"),
        # clean: preceded by Killing ... lines
        L("Nov 25, 2026 12:34:01.151", "INFO", banner),
        L("Nov 25, 2026 12:34:03.000", "INFO", "Running migrations. (EPG 0)"),
        L("Nov 25, 2026 12:35:38.061", "ERROR", "[Req#121/CreditsDetectionManager] Job failed: OpenCV(4.5.5-pre) "
          "D:\\x\\tf_importer.cpp:2984: error: (-215:Assertion failed) netBinSize || netTxtSize in function"),
        L("Nov 25, 2026 12:36:00.000", "ERROR", "[CreditsDetectionManager] Credits detection for item 5 has failed too many times, we will not retry again."),
        L("Oct 25, 2026 08:00:36.002", "INFO", "Request: [45.151.122.34:44754 (WAN)] PUT /:/prefs?TranscoderH264Options=dump-yuv%3D%2Ftmp (3 live) #2b9a5d GZIP Signed-in"),
        L("Oct 25, 2026 08:00:36.007", "INFO", "Completed: [45.151.122.34:44754] 401 PUT /:/prefs?TranscoderH264Options=dump-yuv%3D%2Ftmp (3 live) #2b9a5d GZIP 5ms 386 bytes"),
        L("Nov 19, 2026 11:19:04.532", "INFO", "Request: [192.168.1.172:53544 (WAN)] PUT /library/sections/7/all?type=1&id=1 (5 live) #35795e TLS GZIP Signed-in Token (owner)"),
        L("Nov 12, 2026 01:40:55.408", "WARN", "Failed to transcode file (-22): \\\\NAS\\TV\\Show\\ep.mp4"),
        L("Nov 13, 2026 01:40:55.408", "ERROR", "Failed to transcode file (-22): \\\\NAS\\TV\\Show\\ep.mp4"),
    ])
    uploader_clean = "Nov 25, 2026 12:32:52.901 [8164] INFO - Crash Uploader - Session Health - Status: exited StartTime: 1 Duration: 769"
    uploader_start = ("Nov 21, 2026 01:33:38.320 [16392] INFO - Crash Uploader - Platform: Windows\n"
                      "Nov 21, 2026 01:33:38.320 [16392] INFO - Pre-processed minidump directory: C:\\x")
    return PlexLogs({"Plex Media Server.log": pms, "Plex Crash Uploader.1.log": uploader_clean,
                     "Plex Crash Uploader.2.log": uploader_start})


class LogTests(unittest.TestCase):
    def setUp(self):
        self.logs = logs_fixture()

    def test_unclean_stops_distinguishes_restart_from_crash(self):
        stops = [s[0].strftime("%m-%d %H:%M") for s in self.logs.unclean_stops()]
        self.assertEqual(stops, ["11-21 01:33"])

    def test_rotation_banner_is_not_a_start(self):
        starts = [s[0].strftime("%m-%d %H:%M") for s in self.logs.starts()]
        self.assertNotIn("11-23 00:08", starts)
        self.assertEqual(len(starts), 3)

    def test_requests_pair_with_status(self):
        writes = self.logs.write_requests()
        probe = [r for r in writes if r.ip == "45.151.122.34"][0]
        self.assertEqual(probe.status, 401)
        self.assertEqual(probe.user, "Signed-in")
        lan = [r for r in writes if r.ip == "192.168.1.172"][0]
        self.assertEqual(lan.user, "owner")
        self.assertEqual(lan.net, "WAN")

    def test_failing_files(self):
        f = self.logs.failing_files()
        self.assertEqual(sum(f["\\\\NAS\\TV\\Show\\ep.mp4"].values()), 2)

    def test_loudness_items(self):
        self.assertEqual(self.logs.failing_loudness_items()["635830"], 1)

    def test_normalize(self):
        self.assertEqual(normalize("[Req#3a] Held transaction for too long (D:\\a.cpp:522): 0.140625 seconds"),
                         "Held transaction for too long (D:\\a.cpp:N): N seconds")

    def test_hardware(self):
        self.assertIn("LENOVO", self.logs.hardware())


class HelperTests(unittest.TestCase):
    def test_broad_networks(self):
        self.assertEqual(broad_networks("192.168.0.0/255.255.254.0"), ["192.168.0.0/23"])
        self.assertEqual(broad_networks("127.0.0.1,192.168.1.177,192.168.1.0/30"), [])

    def test_config_comments(self):
        self.assertEqual(_strip_trailing_comments('"url": "http://x//y", // note'), '"url": "http://x//y", ')

    def test_short_folder_name(self):
        from plexdoctor.checks.library import short_folder_name
        self.assertEqual(short_folder_name("A Picture Of Me (Without You) + Nothing Ever Hurt Me (Half As Bad As "
                                           "Losing You) (2009)"), "A Picture Of Me + Nothing Ever Hurt Me (2009)")
        # volume numbers survive, so Vol. 1 and Vol. 2 folders can't collide
        self.assertEqual(short_folder_name("20th Century Masters- The Millennium Collection- The Best of Don "
                                           "Williams, Volume 2 (2004)"), "20th Century Masters, Vol. 2 (2004)")

    def test_short_file_name_dedupes_medley(self):
        from plexdoctor.checks.library import short_file_name
        self.assertEqual(short_file_name("LF - Album - 03 - Medley- Spanish Moon + Skin It Back- Spanish Moon + Skin It Back", 200),
                         "LF - Album - 03 - Medley- Spanish Moon + Skin It Back")

    def test_ask_name_never_accepts_stray_answers(self):
        from unittest import mock
        from plexdoctor import util
        with mock.patch.object(util, "INTERACTIVE", True), mock.patch("builtins.print"):
            for answers, expected in ((["y"], "Proposed (2009)"), ([""], "Proposed (2009)"), (["s"], ""),
                                      (["ab", "My Album (2009)"], "My Album (2009)")):
                with mock.patch("builtins.input", side_effect=answers):
                    self.assertEqual(util.ask_name("Folder", "Proposed (2009)"), expected)

    def test_machine_id_works_before_sign_in(self):
        # A server that requires sign-in answers 401 on '/', but /identity is open (needed to pick the token).
        from plexdoctor.plex import PlexServer
        from plexdoctor.util import HttpResult
        srv = PlexServer("http://192.168.1.10:32400")
        srv.request = lambda m, path, *a, **k: (
            HttpResult(200, b'<MediaContainer machineIdentifier="abc123"/>', {}) if path == "/identity"
            else HttpResult(401, b"", {}))
        self.assertEqual(srv.machine_id, "abc123")

    def test_set_prefs_rejects_unknown_setting(self):
        from plexdoctor.plex import PlexServer
        srv = PlexServer.__new__(PlexServer)
        store = {"LanNetworksBandwidth": ""}
        srv.prefs = lambda refresh=False: {k: ET.fromstring('<Setting value="%s"/>' % v) for k, v in store.items()}
        srv.put = lambda path, params=None: (store.update({k: str(v) for k, v in params.items() if k in store}), 200)[1]
        with self.assertRaises(RuntimeError):
            srv.set_prefs(LanNetworks="192.168.1.0/24")       # Plex says 200 but ignores unknown names
        self.assertTrue(srv.set_prefs(LanNetworksBandwidth="192.168.1.0/24"))


# ---------------------------------------------------------------- fake server for check tests

class FakeServer:
    def __init__(self, prefs, sections=(), platform="Windows", logs=None):
        self._prefs = dict(prefs)
        self._sections = [ET.fromstring(s) for s in sections]
        self.platform = platform
        self.machine_id = "abc"
        self.url = "http://192.168.1.177:32400"
        self.host = "192.168.1.177"
        self.port = 32400
        self.version = "1.43.5"
        self.root = ET.fromstring('<MediaContainer platformVersion="10" transcoderVideo="1"/>')
        self.puts = []
        self._logs = logs

    def pref(self, k, d=""):
        return self._prefs.get(k, d)

    def set_prefs(self, **kv):
        self._prefs.update({k: str(v) for k, v in kv.items()})
        return True

    def sections(self):
        return self._sections

    def section_items(self, *a, **k):
        return iter(())

    def section_count(self, *a, **k):
        return 0

    def try_get(self, *a, **k):
        return None

    def sessions(self):
        return []

    def put(self, path, params=None):
        self.puts.append((path, params))
        return 200

    def download_logs(self):
        raise RuntimeError("no logs in tests")


def run_one(check_id, server, logs=None):
    ctx = Context(server, Config(Path("does-not-exist.json")), None, log=lambda *_: None)
    ctx.cache["logs"] = logs
    ctx.cache["players"] = []
    return [f for f in run_checks(ctx, only=[check_id]) if f.check_id == check_id]


class CheckTests(unittest.TestCase):
    def test_registry_ids_unique(self):
        run_checks.__globals__  # import side effects
        from plexdoctor.checks import clients, library, logs_health, media, network, repairs, security, server_settings, storage  # noqa
        ids = [c.id for c in REGISTRY]
        self.assertEqual(len(ids), len(set(ids)))

    def test_allowed_networks_broad_is_warning(self):
        f = run_one("security.allowed_networks", FakeServer({"allowedNetworks": "192.168.0.0/255.255.254.0"}))
        self.assertEqual(f[0].severity, "warning")
        self.assertEqual(f[0].fix.risk, "confirm")

    def test_allowed_networks_specific_is_ok(self):
        f = run_one("security.allowed_networks", FakeServer({"allowedNetworks": "192.168.1.201,192.168.1.152"}))
        self.assertEqual(f[0].severity, "ok")

    def test_prerolls_semicolon_is_random_and_not_flagged(self):
        srv = FakeServer({"CinemaTrailersPrerollID": "a.mp4;b.mp4"})
        self.assertFalse([f for f in run_one("settings.prerolls", srv) if "play before every movie" in f.title])

    def test_prerolls_comma_offers_safe_fix(self):
        srv = FakeServer({"CinemaTrailersPrerollID": "a.mp4,b.mp4"}, platform="Linux")
        f = [x for x in run_one("settings.prerolls", srv) if "play before" in x.title][0]
        self.assertEqual(f.fix.risk, "safe")
        f.fix.apply(None if False else type("C", (), {"server": srv})())
        self.assertEqual(srv.pref("CinemaTrailersPrerollID"), "a.mp4;b.mp4")

    def test_trailers_fix(self):
        srv = FakeServer({"CinemaTrailersFromTheater": "1", "CinemaTrailersFromBluRay": "1"})
        f = run_one("settings.trailers", srv)[0]
        f.fix.apply(type("C", (), {"server": srv})())
        self.assertEqual((srv.pref("CinemaTrailersFromTheater"), srv.pref("CinemaTrailersFromBluRay")), ("0", "0"))

    def test_legacy_agent_fix_switches_to_personal_media(self):
        sec = ('<Directory key="8" type="show" title="Fitness" agent="com.plexapp.agents.none" '
               'scanner="Plex Series Scanner" language="xn"><Location path="\\\\NAS\\Fitness"/></Directory>')
        srv = FakeServer({}, [sec])
        f = run_one("library.legacy_agents", srv)[0]
        self.assertEqual(f.severity, "warning")
        ctx = Context(srv, Config(Path("x.json")), None)
        ctx.cache["sections"] = srv.sections()
        f.fix.apply(ctx)
        path, params = srv.puts[0]
        self.assertEqual((path, params["agent"], params["scanner"]), ("/library/sections/8", "tv.plex.agents.none", "Plex TV Series"))

    def test_scheduled_scan_for_network_libraries(self):
        sec = '<Directory key="7" type="movie" title="Movies"><Location path="\\\\NAS\\Movies"/></Directory>'
        f = run_one("settings.scheduled_scan", FakeServer({"ScheduledLibraryUpdatesEnabled": "0"}, [sec]))
        self.assertEqual(f[0].fix.risk, "safe")

    def test_credits_model_detected(self):
        f = run_one("logs.credits_model", FakeServer({}), logs_fixture())
        self.assertEqual(len(f), 1)
        self.assertIn("1 items marked", f[0].evidence[1])

    def test_internet_probe_blocked_is_info(self):
        f = run_one("security.internet_probes", FakeServer({}), logs_fixture())
        self.assertEqual(f[0].severity, "info")

    def test_crashes_uses_unclean_stops(self):
        f = run_one("logs.crashes", FakeServer({}), logs_fixture())
        self.assertIn("1 time", f[0].title)

    def test_transcoder_injection(self):
        f = run_one("security.transcoder_injection", FakeServer({"TranscoderH264Options": "dump-yuv=/tmp/x"}))
        self.assertEqual(f[0].severity, "critical")


class RepairTests(unittest.TestCase):
    """Undoing damage from Plex Doctor 0.1.0 fixes."""

    def setUp(self):
        import tempfile
        from unittest import mock
        from plexdoctor import util
        self.tmp = tempfile.TemporaryDirectory()
        self.root = self.tmp.name
        self.noninteractive = mock.patch.object(util, "INTERACTIVE", False)
        self.noninteractive.start()

    def tearDown(self):
        self.noninteractive.stop()
        self.tmp.cleanup()

    def _touch(self, *parts):
        import os
        p = os.path.join(self.root, *parts)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        open(p, "w").close()
        return p

    def test_stray_folder_renamed_back_from_file_names(self):
        import os
        self._touch("George Jones", "y", "George Jones - A Picture Of Me (Without You) - 01 - Song.mp3")
        self._touch("George Jones", "y", "George Jones - A Picture Of Me (Without You) - 02 - Other.mp3")
        self._touch("George Jones", "Alone Again (1976)", "x.mp3")
        srv = FakeServer({}, ['<Directory key="1" type="artist"><Location path="%s"/></Directory>' % self.root])
        f = run_one("repair.stray_folder_names", srv)
        self.assertEqual(f[0].severity, "warning")
        self.assertIn("-> A Picture Of Me", f[0].evidence[0])
        f[0].fix.apply(Context(srv, Config(Path("does-not-exist.json")), None, log=lambda *_: None))  # non-interactive
        self.assertEqual(sorted(os.listdir(os.path.join(self.root, "George Jones"))), ["A Picture Of Me", "Alone Again (1976)"])

    def test_stray_folder_uses_original_name_plex_still_has(self):
        import os
        old = os.path.join(self.root, "Don Williams", "20th Century Masters- The Best of Don Williams, Volume 2 (2004)")
        self._touch("Don Williams", "y", "01 - Track.mp3")

        class Srv(FakeServer):
            def section_items(self, key, t=None, *a, **k):
                return iter([ET.fromstring('<Track type="track"><Media><Part file="%s"/></Media></Track>'
                                           % os.path.join(old, "01 - Track.mp3"))])
        srv = Srv({}, ['<Directory key="1" type="artist"><Location path="%s"/></Directory>' % self.root])
        f = run_one("repair.stray_folder_names", srv)
        self.assertIn("-> 20th Century Masters, Vol. 2 (2004)", f[0].evidence[0])

    def test_no_stray_folders_is_ok(self):
        self._touch("Artist", "Album (2001)", "a.mp3")
        self._touch("Adele", "21", "Adele - 21 - 01 - Rolling in the Deep.mp3")   # short real names aren't stray
        self._touch("U2", "Boy (1980)", "a.mp3")
        srv = FakeServer({}, ['<Directory key="1" type="artist"><Location path="%s"/></Directory>' % self.root])
        self.assertEqual(run_one("repair.stray_folder_names", srv)[0].severity, "ok")

    def test_split_movies_moved_to_own_folders(self):
        import os
        d = os.path.join(self.root, "Baby Einstein Discovering Shapes (2007)")
        a = self._touch(d, "Baby Einstein Discovering Shapes (2007).mp4")
        b = self._touch(d, "Baby Einstein - See and Spy Shapes.mp4")
        self._touch(d, "Baby Einstein - See and Spy Shapes.en.srt")

        class Srv(FakeServer):
            def section_items(self, key, t=None, *a_, **k):
                return iter([ET.fromstring('<Video ratingKey="1" title="Discovering Shapes" year="2007" guid="plex://x">'
                                           '<Media><Part file="%s"/></Media></Video>' % a),
                             ET.fromstring('<Video ratingKey="2" title="Discovering Shapes" year="2007" guid="plex://x">'
                                           '<Media><Part file="%s"/></Media></Video>' % b)])
        srv = Srv({}, ['<Directory key="2" type="movie"><Location path="%s"/></Directory>' % self.root])
        f = run_one("repair.split_not_separated", srv)
        self.assertEqual(len(f), 1)
        f[0].fix.apply(Context(srv, Config(Path("does-not-exist.json")), None, log=lambda *_: None))
        moved = os.path.join(self.root, "Baby Einstein - See and Spy Shapes")
        self.assertEqual(sorted(os.listdir(moved)), ["Baby Einstein - See and Spy Shapes.en.srt", "Baby Einstein - See and Spy Shapes.mp4"])
        self.assertEqual(os.listdir(d), ["Baby Einstein Discovering Shapes (2007).mp4"])

    def test_box_set_of_different_movies_left_alone(self):
        d = "Hitchcock Collection"
        a, b = self._touch(d, "Blackmail (1929).mp4"), self._touch(d, "Champagne (1928).mp4")

        class Srv(FakeServer):
            def section_items(self, key, t=None, *a_, **k):
                return iter([ET.fromstring('<Video ratingKey="1" title="Blackmail" guid="plex://a"><Media><Part file="%s"/></Media></Video>' % a),
                             ET.fromstring('<Video ratingKey="2" title="Champagne" guid="plex://b"><Media><Part file="%s"/></Media></Video>' % b)])
        srv = Srv({}, ['<Directory key="2" type="movie"><Location path="%s"/></Directory>' % self.root])
        self.assertEqual(run_one("repair.split_not_separated", srv), [])

    def test_lan_networks_repair_uses_real_setting(self):
        srv = FakeServer({"LanNetworksBandwidth": ""})
        f = run_one("repair.lan_networks", srv)
        f[0].fix.apply(type("Ctx", (), {"server": srv})())
        self.assertEqual(srv.pref("LanNetworksBandwidth"), "192.168.1.0/24")


class UpdateTests(unittest.TestCase):
    def setUp(self):
        import tempfile
        from unittest import mock
        from plexdoctor import update
        self.update = update
        self.tmpdir = tempfile.mkdtemp()
        self.root = Path(self.tmpdir) / "app"
        self.patches = [mock.patch.object(update, "ROOT", self.root),
                        mock.patch.object(update, "STAMP", self.root / ".plexdoctor-commit"),
                        mock.patch.object(update, "say", lambda *a, **k: None)]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()
        import shutil
        shutil.rmtree(self.tmpdir, onerror=lambda f, p, e: (os.chmod(p, 0o700), f(p)))   # git marks objects read-only on Windows

    def _write(self, base, files):
        for rel, text in files.items():
            p = Path(base) / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(text)

    def test_zip_update_replaces_package_and_records_commit(self):
        import io as _io
        import zipfile
        from unittest import mock
        self._write(self.root, {"plexdoctor/__init__.py": "v1", "plexdoctor/old.py": "stale", "plexdoctor-run.py": "x"})
        buf = _io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("plex-doctor-abc/plexdoctor/__init__.py", "v2")
            z.writestr("plex-doctor-abc/plexdoctor-run.py", "y")
        sha = "a" * 40
        from plexdoctor.util import HttpResult
        responses = {"api.github.com": HttpResult(200, sha.encode(), {}), "codeload": HttpResult(200, buf.getvalue(), {})}
        with mock.patch.object(self.update, "http", lambda m, url, **k: next(v for h, v in responses.items() if h in url)):
            self.assertEqual(self.update.zip_update(), "unknown -> aaaaaaa")
            self.assertIsNone(self.update.zip_update())          # already current
        self.assertEqual((self.root / "plexdoctor/__init__.py").read_text(), "v2")
        self.assertFalse((self.root / "plexdoctor/old.py").exists())
        self.assertEqual((self.root / ".plexdoctor-commit").read_text().strip(), sha)

    def test_git_update_fast_forwards_but_never_clobbers_local_changes(self):
        import shutil
        import subprocess
        if not shutil.which("git"):
            self.skipTest("git not installed")

        def git(cwd, *a):
            subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "-c", "init.defaultBranch=main", "-C", str(cwd)] + list(a),
                           check=True, capture_output=True)
        origin = Path(self.tmpdir) / "origin"
        origin.mkdir()
        git(origin, "init", "-q", "-b", "main")
        self._write(origin, {"plexdoctor/__init__.py": "v1", "plexdoctor-run.py": "x"})
        git(origin, "add", "-A")
        git(origin, "commit", "-qm", "v1")
        git(self.tmpdir, "clone", "-q", str(origin), str(self.root))
        self.assertIsNone(self.update.git_update())              # nothing new
        self._write(origin, {"plexdoctor/__init__.py": "v2"})
        git(origin, "commit", "-qam", "v2")
        (self.root / "plexdoctor/__init__.py").write_text("my edit")
        self.assertIsNone(self.update.git_update())              # local edits: skipped
        git(self.root, "checkout", "-q", "--", ".")
        self.assertIn("->", self.update.git_update())
        self.assertEqual((self.root / "plexdoctor/__init__.py").read_text(), "v2")

    def test_disabled_by_flag_env_and_config(self):
        from unittest import mock
        self._write(self.root, {"plexdoctor-run.py": "x"})
        self.assertTrue(self.update.disabled({}, True))
        self.assertTrue(self.update.disabled({"auto_update": False}, False))
        with mock.patch.dict(os.environ, {"PLEXDOCTOR_NO_UPDATE": "1"}):
            self.assertTrue(self.update.disabled({}, False))
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("PLEXDOCTOR_NO_UPDATE", None)
            os.environ.pop("PLEXDOCTOR_UPDATED", None)
            self.assertFalse(self.update.disabled({}, False))


if __name__ == "__main__":
    unittest.main()
