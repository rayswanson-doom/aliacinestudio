import importlib.util
import os
import stat
import tempfile
import unittest
from pathlib import Path

from tests import _path  # noqa: F401
import _lock
from studio import ffmpeg

ROOT = Path(__file__).resolve().parent.parent


class FfmpegTests(unittest.TestCase):
    def test_missing_binary(self):
        status = ffmpeg.configure_ffmpeg({}, finder=lambda: None)
        self.assertFalse(status.ok)

    def test_configure_sets_env_only_when_verified(self):
        env = {}
        ffmpeg.configure_ffmpeg(env, finder=lambda: Path("/x/ffmpeg"), verifier=lambda p: (False, "bad"))
        self.assertNotIn("IMAGEIO_FFMPEG_EXE", env)
        ffmpeg.configure_ffmpeg(env, finder=lambda: Path("/x/ffmpeg"), verifier=lambda p: (True, "ffmpeg version 7"))
        self.assertEqual(env["IMAGEIO_FFMPEG_EXE"], "/x/ffmpeg")

    def test_existing_override_is_kept(self):
        env = {"IMAGEIO_FFMPEG_EXE": "/custom"}
        ffmpeg.configure_ffmpeg(env, finder=lambda: Path("/x/ffmpeg"), verifier=lambda p: (True, "ffmpeg version 7"))
        self.assertEqual(env["IMAGEIO_FFMPEG_EXE"], "/custom")

    @unittest.skipUnless(os.name == "posix", "needs a POSIX shell script")
    def test_verify_with_fake_binary(self):
        with tempfile.TemporaryDirectory() as tmp:
            good, bad = Path(tmp) / "good", Path(tmp) / "bad"
            good.write_text("#!/bin/sh\necho 'ffmpeg version 7.1 Copyright'\n")
            bad.write_text("#!/bin/sh\necho 'something else'\n")
            for f in (good, bad):
                f.chmod(f.stat().st_mode | stat.S_IXUSR)
            self.assertTrue(ffmpeg.verify_ffmpeg(good)[0])
            self.assertFalse(ffmpeg.verify_ffmpeg(bad)[0])
            self.assertFalse(ffmpeg.verify_ffmpeg(Path(tmp) / "absent")[0])


class LockTests(unittest.TestCase):
    GOOD = "repo=https://github.com/lcy362/agnes-video-generator.git\nbranch=master\nsha=" + "a" * 40

    def test_valid(self):
        self.assertEqual(_lock.validate(_lock.parse_lock(self.GOOD))["branch"], "master")

    def test_unpinned_rejected(self):
        data = _lock.parse_lock(self.GOOD.replace("a" * 40, "UNPINNED"))
        with self.assertRaises(ValueError):
            _lock.validate(data)
        _lock.validate(data, require_sha=False)

    def test_repo_allowlist(self):
        for repo in ("https://evil.example/x.git", "https://github.com/a/b", "https://github.com/a/b.git;rm"):
            with self.assertRaises(ValueError, msg=repo):
                _lock.validate({"repo": repo, "branch": "master", "sha": "a" * 40})

    def test_if_unpinned_leaves_a_pinned_lock_alone(self):
        import shutil, subprocess, sys, tempfile
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "scripts").mkdir()
            for name in ("pin_upstream.py", "_lock.py"):
                shutil.copy(ROOT / "scripts" / name, Path(tmp) / "scripts" / name)
            lock = Path(tmp) / "upstream.lock"
            lock.write_text(self.GOOD + "\n")
            done = subprocess.run([sys.executable, str(Path(tmp) / "scripts/pin_upstream.py"), "--if-unpinned"],
                                  capture_output=True, text=True)
            self.assertEqual(done.returncode, 0, done.stderr)
            self.assertIn("Already pinned", done.stdout)
            self.assertEqual(lock.read_text(), self.GOOD + "\n")

    def test_shipped_lock_parses(self):
        _lock.validate(_lock.parse_lock((ROOT / "upstream.lock").read_text()), require_sha=False)


def load_prepare():
    spec = importlib.util.spec_from_file_location("prepare_android", ROOT / "mobile/scripts/prepare_android.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class AndroidPatchTests(unittest.TestCase):
    MANIFEST = '<manifest><application android:allowBackup="true" android:label="x"><activity/></application></manifest>'

    def test_manifest(self):
        m = load_prepare()
        out = m.patch_manifest(self.MANIFEST, cleartext=True)
        self.assertIn('allowBackup="false"', out)
        self.assertIn('usesCleartextTraffic="true"', out)
        self.assertEqual(out, m.patch_manifest(out, cleartext=True))  # idempotent
        self.assertNotIn("usesCleartextTraffic", m.patch_manifest(self.MANIFEST, cleartext=False))
        with self.assertRaises(ValueError):
            m.patch_manifest("<manifest/>", True)

    def test_internet_permission(self):
        m = load_prepare()
        out = m.ensure_permission("<manifest>\n</manifest>", "android.permission.INTERNET")
        self.assertIn("android.permission.INTERNET", out)
        self.assertEqual(out, m.ensure_permission(out, "android.permission.INTERNET"))

    def test_native_sources_are_consistent(self):
        m = load_prepare()
        files = m.check_native_sources(ROOT / "mobile/native")
        self.assertEqual({f.name for f in files},
                         {"MainActivity.java", "FileSaver.java", "DownloadHandler.java", "BlobBridge.java"})
        for f in files:  # every top-level class matches its file name
            text = f.read_text()
            self.assertRegex(text, r"(class|interface) " + f.stem + r"\b")

    def test_native_sources_never_use_download_manager(self):
        for f in (ROOT / "mobile/native").glob("*.java"):
            text = f.read_text()
            self.assertNotIn("import android.app.DownloadManager", text, f.name)
            self.assertNotIn("DownloadManager.Request", text, f.name)

    def test_native_braces_balance(self):
        for f in (ROOT / "mobile/native").glob("*.java"):
            text = f.read_text()
            self.assertEqual(text.count("{"), text.count("}"), f.name)
            self.assertEqual(text.count("("), text.count(")"), f.name)

    def test_min_sdk(self):
        m = load_prepare()
        self.assertIn("minSdkVersion = 29", m.patch_min_sdk("ext {\n minSdkVersion = 23\n}"))
        self.assertIn("minSdkVersion = 33", m.patch_min_sdk("minSdkVersion = 33"))
        with self.assertRaises(ValueError):
            m.patch_min_sdk("ext {}")


if __name__ == "__main__":
    unittest.main()
