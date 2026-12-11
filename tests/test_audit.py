import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tests import _path  # noqa: F401
import audit_upstream as audit

SAMPLE_UTIL = '''
import os, subprocess, importlib
BASE = os.path.join(os.path.dirname(__file__), ".working_dir")
def bad(name):
    os.system("convert " + name)
    subprocess.run(f"ffmpeg -i {name} out.mp4", shell=True)
def meh(a):
    subprocess.run(f"ffprobe {a}")
def good(src, dst):
    subprocess.run(["ffmpeg", "-y", "-i", src, dst], check=True)
    subprocess.check_output(["ffprobe", "-v", "error", src])
importlib.import_module("x")
eval("1+1")
'''

SAMPLE_ROUTES = '''
from fastapi import APIRouter
from fastapi.responses import FileResponse
import os
router = APIRouter()

@router.get("/api/files/{name}")
async def leak(name: str):
    return FileResponse(os.path.join("/data", name))

@router.get("/api/safe/{name}")
async def safe(name: str):
    p = os.path.realpath(os.path.join("/data", name))
    if not p.startswith("/data"):
        raise ValueError
    return FileResponse(p)
'''


class AuditTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        (root / "utils").mkdir()
        (root / "web/routes").mkdir(parents=True)
        (root / "utils/v.py").write_text(SAMPLE_UTIL)
        (root / "web/routes/f.py").write_text(SAMPLE_ROUTES)
        (root / "utils/tests").mkdir()
        (root / "utils/tests/t.py").write_text("import os\nos.system('x')\n")  # must be skipped
        self.root = root
        self.f = audit.audit(root)

    def tearDown(self):
        self.tmp.cleanup()

    def cats(self, sev):
        return [x["category"] for x in self.f if x["severity"] == sev]

    def test_hard_findings(self):
        self.assertEqual(self.cats("FAIL").count("shell"), 2)  # os.system + shell=True
        self.assertFalse(any("tests" in x["where"] for x in self.f))

    def test_command_string_and_eval_warned(self):
        self.assertIn("command-string", self.cats("WARN"))
        self.assertIn("eval", self.cats("WARN"))

    def test_ffprobe_detected(self):
        runs = [x for x in self.f if x["category"] == "ffprobe" and x["detail"].startswith("runs ffprobe")]
        self.assertGreaterEqual(len(runs), 2)

    def test_data_dir_and_file_relative(self):
        cats = {x["category"] for x in self.f}
        self.assertTrue({"file-relative-path", "data-dir", "dynamic-import"} <= cats)

    def test_route_param_heuristic(self):
        hits = [x for x in self.f if x["category"] == "path-param"]
        self.assertEqual(len(hits), 1)
        self.assertIn("leak", hits[0]["detail"])

    def test_cli_strict_exit_codes(self):
        script = str(Path(__file__).resolve().parent.parent / "scripts/audit_upstream.py")
        out = str(Path(self.tmp.name) / "rep")
        lax = subprocess.run([sys.executable, script, "--root", str(self.root), "--out", out], capture_output=True, text=True)
        strict = subprocess.run([sys.executable, script, "--root", str(self.root), "--out", out, "--strict"],
                                capture_output=True, text=True)
        self.assertEqual(lax.returncode, 0)
        self.assertEqual(strict.returncode, 1)
        self.assertTrue(json.loads(Path(out + ".json").read_text()))
        self.assertIn("ffprobe executed by upstream code: **yes", Path(out + ".md").read_text())


if __name__ == "__main__":
    unittest.main()
