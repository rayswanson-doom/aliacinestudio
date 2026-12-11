import json
import os
import shutil
import subprocess
import sys
import tempfile
import types
import unittest
from pathlib import Path

from tests import _path  # noqa: F401
from studio import ffprobe_shim as shim
from studio import modules, pathfix

FFMPEG = shutil.which("ffmpeg")
FFPROBE = shutil.which("ffprobe")

BANNER = """Input #0, mov,mp4,m4a,3gp,3g2,mj2, from 'x.mp4':
  Duration: 00:00:05.04, start: 0.000000, bitrate: 1234 kb/s
  Stream #0:0[0x1](und): Video: h264 (High) (avc1 / 0x31637661), yuv420p(tv, bt709, progressive), 1280x720 [SAR 1:1 DAR 16:9], 1100 kb/s, 24 fps, 24 tbr, 12288 tbn (default)
  Stream #0:1[0x2](und): Audio: aac (LC) (mp4a / 0x6134706D), 44100 Hz, stereo, fltp, 128 kb/s (default)
"""


class ParseTests(unittest.TestCase):
    def test_banner(self):
        info = shim.parse_info(BANNER)
        self.assertAlmostEqual(info["duration"], 5.04)
        v, a = info["streams"]
        self.assertEqual((v["codec_name"], v["width"], v["height"], v["pix_fmt"]), ("h264", 1280, 720, "yuv420p"))
        self.assertEqual(v["r_frame_rate"], "24/1")
        self.assertEqual((a["codec_name"], a["sample_rate"], a["channels"]), ("aac", 44100, 2))

    def test_hex_codec_tag_is_not_a_resolution(self):
        info = shim.parse_info(BANNER)
        self.assertEqual((info["streams"][0]["width"], info["streams"][0]["height"]), (1280, 720))

    def test_unsupported_option_fails_loudly(self):
        rc, _, err = shim.emulate(["ffprobe", "-show_frames", "x.mp4"], "ffmpeg")
        self.assertEqual(rc, 1)
        self.assertIn("unsupported", err)

    def test_is_ffprobe(self):
        for name in ("ffprobe", "/usr/bin/ffprobe", r"C:\x\ffprobe.exe", "FFPROBE.EXE"):
            self.assertTrue(shim.is_ffprobe(name))
        self.assertFalse(shim.is_ffprobe("ffmpeg"))

    def test_run_wrapper_passes_other_commands_through(self):
        calls = []
        wrapped = shim.make_run(lambda *a, **k: calls.append(a) or "real", "ffmpeg")
        self.assertEqual(wrapped(["echo", "hi"]), "real")
        self.assertEqual(wrapped("ffprobe x", shell=True), "real")
        self.assertEqual(len(calls), 2)


@unittest.skipUnless(FFMPEG and FFPROBE, "needs real ffmpeg and ffprobe")
class AgainstRealBinaries(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        cls.clip = os.path.join(cls.tmp, "c.mp4")
        subprocess.run(
            [FFMPEG, "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc=s=320x240:r=25:d=2",
             "-f", "lavfi", "-i", "sine=frequency=440:d=2", "-shortest", "-pix_fmt", "yuv420p", cls.clip],
            check=True)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def real(self, *args):
        return subprocess.run([FFPROBE, *args, self.clip], capture_output=True, text=True, check=True).stdout

    def fake(self, *args):
        rc, out, err = shim.emulate(["ffprobe", *args, self.clip], FFMPEG, subprocess.run)
        self.assertEqual(rc, 0, err)
        return out

    def test_json_matches_real_ffprobe(self):
        args = ("-v", "error", "-show_streams", "-show_format", "-of", "json")
        real, fake = json.loads(self.real(*args)), json.loads(self.fake(*args))
        rv = next(s for s in real["streams"] if s["codec_type"] == "video")
        fv = next(s for s in fake["streams"] if s["codec_type"] == "video")
        for key in ("codec_name", "width", "height", "pix_fmt", "r_frame_rate"):
            self.assertEqual(fv[key], rv[key], key)
        ra = next(s for s in real["streams"] if s["codec_type"] == "audio")
        fa = next(s for s in fake["streams"] if s["codec_type"] == "audio")
        for key in ("codec_name", "sample_rate", "channels"):
            self.assertEqual(str(fa[key]), str(ra[key]), key)
        self.assertAlmostEqual(float(fake["format"]["duration"]), float(real["format"]["duration"]), delta=0.05)
        self.assertEqual(fake["format"]["size"], real["format"]["size"])

    def test_common_entry_queries_match(self):
        for args in (
            ("-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height", "-of", "csv=p=0"),
            ("-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height",
             "-of", "default=noprint_wrappers=1:nokey=1"),
            ("-v", "error", "-select_streams", "a:0", "-show_entries", "stream=sample_rate,channels",
             "-of", "csv=p=0"),
        ):
            self.assertEqual(self.fake(*args).strip(), self.real(*args).strip(), args)

    def test_duration_entry_close_to_real(self):
        args = ("-v", "error", "-show_entries", "format=duration", "-of", "default=noprint_wrappers=1:nokey=1")
        self.assertAlmostEqual(float(self.fake(*args)), float(self.real(*args)), delta=0.05)

    def test_missing_file(self):
        rc, _, err = shim.emulate(["ffprobe", os.path.join(self.tmp, "nope.mp4")], FFMPEG, subprocess.run)
        self.assertEqual(rc, 1)
        self.assertIn("No such file", err)

    def test_selftest(self):
        ok, detail = shim.selftest(Path(FFMPEG))
        self.assertTrue(ok, detail)


class PathfixTests(unittest.TestCase):
    def test_rewrites_only_bundle_data_dirs(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, data = Path(tmp) / "bundle", Path(tmp) / "data"
            mod = types.ModuleType("core.fake_cfg")
            mod.WORKING_DIR = str(root / ".working_dir")
            mod.UPLOADS = root / ".working_dir" / "uploads"
            mod.CONFIG = str(root / ".agnes_config" / "x.json")
            mod.STATIC = str(root / "static")           # code asset: must stay
            mod.REL = ".working_dir"                    # cwd-relative: must stay
            mod.NOT_PATH = 42
            sys.modules["core.fake_cfg"] = mod
            try:
                changed = pathfix.rewrite_constants(data, roots=[root])
            finally:
                del sys.modules["core.fake_cfg"]
            self.assertEqual(mod.WORKING_DIR, str(data / ".working_dir"))
            self.assertEqual(mod.UPLOADS, data / ".working_dir" / "uploads")
            self.assertIsInstance(mod.UPLOADS, Path)
            self.assertEqual(mod.CONFIG, str(data / ".agnes_config" / "x.json"))
            self.assertEqual(mod.STATIC, str(root / "static"))
            self.assertEqual(mod.REL, ".working_dir")
            self.assertEqual(len(changed), 3)

    def test_ignores_non_upstream_modules(self):
        with tempfile.TemporaryDirectory() as tmp:
            mod = types.ModuleType("thirdparty")
            mod.X = str(Path(tmp) / ".working_dir")
            sys.modules["thirdparty"] = mod
            try:
                self.assertEqual(pathfix.rewrite_constants(Path(tmp) / "d", roots=[Path(tmp)]), [])
            finally:
                del sys.modules["thirdparty"]


class ModulesTests(unittest.TestCase):
    def test_discovery_and_import(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "core").mkdir()
            (root / "core/__init__.py").write_text("")
            (root / "core/good.py").write_text("X = 1\n")
            (root / "core/needs_dep.py").write_text("import definitely_not_installed_pkg\n")
            (root / "core/boom.py").write_text("raise RuntimeError('side effect')\n")
            (root / "core/bad-name.py").write_text("")
            (root / "core/tests").mkdir()
            (root / "core/tests/test_x.py").write_text("")
            (root / "server.py").write_text("app = 1\n")
            names = modules.discover_modules(root)
            self.assertEqual(names, ["core", "core.boom", "core.good", "core.needs_dep", "server"])
            sys.path.insert(0, str(root))
            try:
                ok, missing, other = modules.import_all(names)
            finally:
                sys.path.remove(str(root))
                for n in names:
                    sys.modules.pop(n, None)
            self.assertEqual(ok, 3)
            self.assertEqual(len(missing), 1)
            self.assertIn("definitely_not_installed_pkg", missing[0])
            self.assertEqual(len(other), 1)
            self.assertIn("RuntimeError", other[0])


if __name__ == "__main__":
    unittest.main()
