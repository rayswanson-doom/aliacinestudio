"""End-to-end `launcher.py --check` against a stub upstream and the real ffmpeg binary."""
import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FFMPEG = shutil.which("ffmpeg")

STUB_SERVER = '''
import threading
shutdown_event = threading.Event()
class _R:
    def __init__(self, path): self.path = path
class _App:
    routes = [_R("/api/health"), _R("/")]
    def add_middleware(self, *a, **k): pass
app = _App()
'''


@unittest.skipUnless(FFMPEG, "needs a real ffmpeg binary")
class LauncherCheckTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        up = self.tmp / "upstream"
        (up / "core").mkdir(parents=True)
        (up / "server.py").write_text(STUB_SERVER)
        (up / "core/__init__.py").write_text("")
        (up / "core/config.py").write_text(
            "import os\nWORKING_DIR = os.path.join(os.path.dirname(os.path.dirname(__file__)), '.working_dir')\n")
        stubs = self.tmp / "stubs"
        stubs.mkdir()
        (stubs / "imageio_ffmpeg.py").write_text(f"def get_ffmpeg_exe():\n    return {FFMPEG!r}\n")
        self.up, self.stubs = up, stubs

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def run_check(self, extra_files=None):
        for rel, body in (extra_files or {}).items():
            (self.up / rel).write_text(body)
        env = {k: v for k, v in os.environ.items() if k != "IMAGEIO_FFMPEG_EXE"}
        env.update(ALIACINE_STUDIO_HOME=str(self.tmp / "home"), ALIACINE_STUDIO_UPSTREAM=str(self.up),
                   PYTHONPATH=str(self.stubs), PATH="/usr/bin:/bin", ALIACINE_STUDIO_UI="off")
        # hide any real ffprobe so the shim is exercised
        shim_dir = self.tmp / "nobin"
        shim_dir.mkdir(exist_ok=True)
        for tool in ("sh", "env"):
            if shutil.which(tool):
                os.symlink(shutil.which(tool), shim_dir / tool) if not (shim_dir / tool).exists() else None
        env["PATH"] = str(shim_dir)
        return subprocess.run([sys.executable, str(ROOT / "backend/launcher.py"), "--check"],
                              capture_output=True, text=True, env=env, timeout=120)

    def test_ok_and_redirects_data_dir(self):
        done = self.run_check()
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertIn("CHECK OK", done.stdout)
        self.assertIn("1 path constants redirected", done.stdout)
        self.assertIn("ffprobe active", done.stdout)
        self.assertTrue((self.tmp / "home/.working_dir").is_dir())
        self.assertFalse((self.up / ".working_dir").exists())

    def test_missing_dependency_is_reported(self):
        done = self.run_check({"core/needs.py": "import not_bundled_dep_xyz\n"})
        self.assertEqual(done.returncode, 1)
        self.assertIn("missing module: core.needs", done.stdout)

    def test_non_loopback_host_is_ignored(self):
        done = self.run_check()
        self.assertNotIn("0.0.0.0", done.stdout)


if __name__ == "__main__":
    unittest.main()
