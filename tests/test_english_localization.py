import inspect
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tests import _path  # noqa: F401
import audit_localization as loc
import dump_api

ROOT = Path(__file__).resolve().parent.parent
HAN = "".join(chr(c) for c in (0x4E2D, 0x6587))          # two CJK ideographs, built from code points
CYR = "".join(chr(c) for c in (0x0420, 0x0443, 0x0441))
ARB = "".join(chr(c) for c in (0x0639, 0x0631, 0x0628))

EXCLUDED_DIRS = {
    "__pycache__",
    ".git",
    "build",
    "dist",
    ".venv",
    "venv",
    "node_modules",
    "backend/upstream",
    "upstream",
}


def _is_excluded_path(path: Path, root: Path = ROOT) -> bool:
    parts = set(path.parts)
    if parts & EXCLUDED_DIRS:
        return True
    try:
        rel = path.relative_to(root).as_posix()
    except ValueError:
        rel = path.as_posix()
    return any(
        rel == d or rel.startswith(f"{d}/") or f"/{d}/" in f"/{rel}/"
        for d in EXCLUDED_DIRS
    )


def _drop_excluded_entries(mapping):
    if not isinstance(mapping, dict):
        return mapping
    return {
        k: v for k, v in mapping.items()
        if not str(k).replace("\\", "/").startswith(("backend/upstream/", "upstream/"))
    }


class RepoIsEnglishOnly(unittest.TestCase):
    """The regex sweep: no non-ASCII character anywhere in this project (code, UI, Android, docs)."""

    def test_no_non_ascii_text_in_any_project_file(self):
        offenders = []
        for path in ROOT.rglob("*"):
            if (
                not path.is_file()
                or _is_excluded_path(path, ROOT)
                or path.suffix in (".png", ".jpg", ".jpeg", ".webp", ".zip", ".pyc", ".apk", ".exe")
            ):
                continue
            try:
                text = path.read_text(encoding="utf-8")
            except UnicodeDecodeError:
                offenders.append(f"{path.relative_to(ROOT)} (not UTF-8 text)")
                continue
            bad = [c for c in text if ord(c) > 127]
            if bad:
                offenders.append(f"{path.relative_to(ROOT)}: {sorted(set(bad))[:5]}")
        self.assertEqual(offenders, [])

    def test_the_project_passes_its_own_strict_scanner(self):
        sig = inspect.signature(loc.scan_tree)
        if "exclude_dirs" in sig.parameters:
            result = loc.scan_tree(ROOT, exclude_dirs=EXCLUDED_DIRS)
        else:
            result = loc.scan_tree(ROOT)
        files = _drop_excluded_entries(result.get("files", {}))
        hard_coded = _drop_excluded_entries(result.get("hard_coded", {}))
        self.assertEqual(files, {})
        self.assertEqual(hard_coded, {})


class ScannerTests(unittest.TestCase):
    def build(self, tmp):
        root = Path(tmp)
        (root / "static/i18n").mkdir(parents=True)
        (root / "core").mkdir()
        (root / "web/routes").mkdir(parents=True)
        (root / "static/i18n/zh.json").write_text(json.dumps({"title": HAN}, ensure_ascii=False), encoding="utf-8")
        (root / "static/app.js").write_text(
            f"const t='{HAN}';\nlocalStorage.getItem('ui_lang');\nfetch(u,{{headers:{{'X-Agnes-UI-Lang':l}}}});\n"
            "const l = navigator.language;\n", encoding="utf-8")
        (root / "core/api.py").write_text(f"# {CYR}\nimport os\nL = os.environ.get('UI_LANG')\n", encoding="utf-8")
        (root / "web/routes/ok.py").write_text("x = 'caf\u00e9'\n", encoding="utf-8")        # Latin accent: not a script
        (root / "core/tests").mkdir()
        (root / "core/tests/t.py").write_text(f"x='{HAN}'\n", encoding="utf-8")              # tests are skipped
        return root

    def test_classification(self):
        self.assertEqual(loc.classify(HAN[0]), "CJK")
        self.assertEqual(loc.classify(CYR[0]), "Cyrillic")
        self.assertEqual(loc.classify(ARB[0]), "Arabic-script")
        self.assertEqual(loc.classify("\u00e9"), "Latin-extended")
        self.assertEqual(loc.classify("\u2192"), "Symbols/punctuation")
        self.assertEqual(loc.scan_text("abc"), {})

    def test_catalogs_are_separated_from_hard_coded_text(self):
        with tempfile.TemporaryDirectory() as tmp:
            r = loc.scan_tree(self.build(tmp))
        self.assertTrue(r["files"]["static/i18n/zh.json"]["catalog"])
        self.assertEqual(sorted(r["hard_coded"]), ["core/api.py", "static/app.js"])
        self.assertNotIn("web/routes/ok.py", r["hard_coded"])
        self.assertNotIn("core/tests/t.py", r["files"])
        self.assertEqual(r["by_top_folder"]["static"], 2)

    def test_language_wiring_probes(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = loc.scan_tree(self.build(tmp))["probes"]
        self.assertEqual(p["ui_lang_header"], ["static/app.js"])
        self.assertEqual(p["storage_keys"], {"ui_lang": ["static/app.js"]})
        self.assertEqual(p["navigator_language"], ["static/app.js"])
        self.assertEqual(p["env_language"], ["core/api.py"])

    def test_cli_exit_codes_and_reports(self):
        script = str(ROOT / "scripts/audit_localization.py")
        with tempfile.TemporaryDirectory() as tmp:
            root, out = self.build(tmp), str(Path(tmp) / "rep")
            lax = subprocess.run([sys.executable, script, "--root", str(root), "--out", out], capture_output=True)
            strict = subprocess.run([sys.executable, script, "--root", str(root), "--out", out, "--strict"], capture_output=True)
            self.assertEqual((lax.returncode, strict.returncode), (0, 1))
            report = Path(out + ".md").read_text(encoding="utf-8")
            self.assertIn("hard-coded outside catalogs: **2**", report)
            self.assertIn("`ui_lang`", report)
            self.assertTrue(json.loads(Path(out + ".json").read_text(encoding="utf-8"))["hard_coded"])
            self.assertEqual(subprocess.run([sys.executable, script, "--root", str(Path(tmp) / "nope")], capture_output=True).returncode, 2)


class DumpApiTests(unittest.TestCase):
    SPEC = {"paths": {
        "/api/health": {"get": {"summary": "Health"}},
        "/api/tasks/creative": {"post": {"summary": "Create creative task",
                                         "requestBody": {"content": {"application/json": {"schema": {"$ref": "#/components/schemas/CreativeReq"}}}}}},
        "/api/misc": {"get": {"summary": "Other"}, "parameters": []}},
        "components": {"schemas": {"CreativeReq": {}}}}

    def test_render(self):
        text = dump_api.render_routes(self.SPEC)
        self.assertIn("| POST | `/api/tasks/creative` | Create creative task | application/json CreativeReq |", text)
        self.assertIn("- `POST /api/tasks/creative`", text)
        self.assertIn("1 request/response schemas", text)
        self.assertNotIn("parameters", text)

    def test_fallback_listing(self):
        class R:
            path, methods, name = "/x", {"GET"}, "handler"
            endpoint = staticmethod(lambda a, b=1: None)

        spec = dump_api.fallback_listing(type("A", (), {"routes": [R(), object()]})())
        self.assertIn("/x", spec["paths"])
        self.assertIn("handler", spec["paths"]["/x"]["get"]["summary"])


if __name__ == "__main__":
    unittest.main()