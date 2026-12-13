import json
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from tests import _path  # noqa: F401
from tests import _images as img
from studio import api, multishot as ms

UI = Path(__file__).resolve().parent.parent / "backend/studio/ui"
NODE = shutil.which("node")
HTML = (UI / "index.html").read_text()
JS = (UI / "studio.js").read_text()
CSS = (UI / "studio.css").read_text()


class UiIntegrityTests(unittest.TestCase):
    def test_files_exist_and_brand_is_consistent(self):
        for name in ("index.html", "studio.css", "studio.js", "favicon.svg"):
            self.assertTrue((UI / name).is_file(), name)
        self.assertIn("<title>AliaCineStudio", HTML)
        self.assertIn('lang="en"', HTML)
        for text in (HTML, JS, CSS):
            self.assertNotRegex(text, r"(?i)agnes\s*video\s*studio|aliacine studio")

    def test_every_element_id_used_by_the_script_exists(self):
        ids = set(re.findall(r'\bid="([^"]+)"', HTML))
        used = set(re.findall(r'\$\("([\w-]+)"\)', JS))
        self.assertEqual(sorted(used - ids), [])
        self.assertGreater(len(used), 40)

    def test_element_ids_are_unique(self):
        ids = re.findall(r'\bid="([^"]+)"', HTML)
        self.assertEqual(len(ids), len(set(ids)))

    def test_html_is_csp_friendly(self):
        self.assertNotRegex(HTML, r"(?i)\sstyle=")
        self.assertNotRegex(HTML, r"(?i)\son[a-z]+=")
        self.assertNotRegex(HTML, r"(?i)<script(?![^>]*\ssrc=)")
        self.assertNotIn("javascript:", HTML.lower())
        self.assertNotRegex(JS, r"\.innerHTML|\.outerHTML|insertAdjacentHTML|document\.write|\beval\(|new Function")
        self.assertNotRegex(JS, r"setAttribute\(\s*[\"']style")

    def test_no_external_dependencies(self):
        for name, text in (("html", HTML), ("css", CSS), ("js", JS)):
            urls = re.findall(r"(?i)(?:https?:)?//[a-z0-9][a-z0-9.-]*\.[a-z]{2,}[^\s\"')]*", text)
            self.assertEqual(urls, [], name)
        self.assertNotIn("@import", CSS)
        self.assertNotRegex(CSS, r"url\(\s*['\"]?https?:")
        for tag in re.findall(r"<(?:link|script|img)[^>]+>", HTML):
            for ref in re.findall(r'(?:src|href)="([^"]+)"', tag):
                self.assertTrue(ref.startswith("/studio/") or ref.startswith("/"), ref)

    def test_every_shortcut_is_documented(self):
        for key in ("Ctrl", "Enter", "N", "[", "]", "Delete", "1", "4", "I", "G", "?", "Esc"):
            self.assertIn(f"<kbd>{key}</kbd>", HTML, key)

    def test_all_four_panels_and_nav(self):
        for panel in ("storyboard", "frames", "characters", "pipeline"):
            self.assertIn(f'id="panel-{panel}"', HTML)
            self.assertIn(f'data-panel="{panel}"', HTML)
        for stage in ("Script / Storyboard", "Keyframes", "Clip synthesis", "Audio / Subtitles", "Final stitch"):
            self.assertIn(stage, JS)

    def test_responsive_and_accessible_basics(self):
        self.assertIn("@media (max-width: 760px)", CSS)
        self.assertIn("env(safe-area-inset-bottom)", CSS)
        self.assertIn("prefers-reduced-motion", CSS)
        self.assertIn(":focus-visible", CSS)
        self.assertIn("viewport-fit=cover", HTML)

    def test_ui_text_is_ascii_english(self):
        for text in (HTML, JS, CSS):
            self.assertTrue(text.isascii())


@unittest.skipUnless(NODE, "needs node")
class JsTests(unittest.TestCase):
    def node(self, code):
        out = subprocess.run([NODE, "-e", f'const h=require({json.dumps(str(UI / "studio.js"))});{code}'],
                             capture_output=True, text=True, timeout=30)
        self.assertEqual(out.returncode, 0, out.stderr)
        return json.loads(out.stdout)

    def test_syntax(self):
        done = subprocess.run([NODE, "--check", str(UI / "studio.js")], capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stderr)

    def test_helpers(self):
        self.assertEqual(self.node("console.log(JSON.stringify([h.fmtTime(0),h.fmtTime(75),h.fmtTime(3599)]))"),
                         ["00:00", "01:15", "59:59"])
        self.assertEqual(self.node('console.log(JSON.stringify([h.mentioned("Mara walks","mara"),h.mentioned("Maraud","Mara"),'
                                   'h.mentioned("Mara\'s hat","Mara"),h.mentioned("x","")]))'), [True, False, True, False])
        self.assertEqual(self.node('console.log(h.runtime({shots:[{seconds:4},{},{seconds:12}]}))'), 24)

    def test_pipeline_stages(self):
        stages = self.node('''console.log(JSON.stringify(h.pipelineStages({opening_frame:"a",chain_last_frame:false,
            shots:[{prompt:"x"},{prompt:"y"}]})))''')
        self.assertEqual([s["state"] for s in stages], ["done", "active", "external", "external", "external"])
        self.assertEqual(stages[1]["detail"], "1 of 2 shots anchored")
        empty = self.node('console.log(JSON.stringify(h.pipelineStages({shots:[]})))')
        self.assertEqual([s["state"] for s in empty][:2], ["idle", "idle"])

    def test_client_frame_source_matches_the_server_rule(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        svc = api.StudioService(Path(tmp.name), ms.ProviderCaps())
        a = svc.store.add("start_frame", img.png(64, 64, (1, 1, 1))).id
        b = svc.store.add("start_frame", img.png(64, 64, (2, 2, 2))).id
        shot = lambda **kw: {"title": "", "prompt": "p", "start_frame": None, "characters": [], "seconds": 8, **kw}  # noqa: E731
        cases = [
            {"opening_frame": None, "chain_last_frame": False, "shots": [shot(), shot()]},
            {"opening_frame": a, "chain_last_frame": False, "shots": [shot(), shot(), shot(start_frame=b)]},
            {"opening_frame": a, "chain_last_frame": True, "shots": [shot(), shot(), shot(start_frame=b), shot()]},
            {"opening_frame": None, "chain_last_frame": True, "shots": [shot(), shot(start_frame=a), shot()]},
            {"opening_frame": a, "chain_last_frame": True, "shots": [shot(start_frame=b)]},
        ]
        for project in cases:
            project = {"title": "", "aspect": "16:9", "auto_detect_characters": True, **project}
            server = [s["start_frame"]["source"] for s in svc.compose(project)["shots"]]
            client = self.node(f'''const p={json.dumps(project)};
                console.log(JSON.stringify(p.shots.map((_,i)=>h.frameSource(p,i).source)))''')
            self.assertEqual(client, server, project)


if __name__ == "__main__":
    unittest.main()
