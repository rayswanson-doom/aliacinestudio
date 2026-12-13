import asyncio
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from tests import _path  # noqa: F401
from tests import _images as img
from studio import api, frames, lang, multishot as ms
from studio.errors import StudioError
from studio.references import sniff_image

FFMPEG = shutil.which("ffmpeg")


class Env(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.svc = api.StudioService(Path(self.tmp.name), ms.ProviderCaps())
        self.f169 = self.svc.store.add("start_frame", img.png(320, 180, (1, 1, 1)), "wide.png")
        self.f169b = self.svc.store.add("start_frame", img.png(320, 180, (2, 2, 2)), "wide2.png")
        self.f43 = self.svc.store.add("start_frame", img.png(320, 240, (3, 3, 3)), "classic.png")
        self.imgs = [self.svc.store.add("character", img.png(128, 128, (9, i, 9)), f"c{i}.png") for i in range(8)]

    def tearDown(self):
        self.tmp.cleanup()

    def char(self, name, n_images=2, traits="distinct look"):
        views = ["face", "costume", "body", "body", "body"]
        images = [{"ref_id": self.imgs.pop(0).id, "view": views[i]} for i in range(n_images)]
        return self.svc.book.create({"name": name, "role": "lead", "traits": traits, "images": images})

    def project(self, **kw):
        base = {"title": "T", "aspect": "16:9", "opening_frame": None, "chain_last_frame": False,
                "auto_detect_characters": True, "shots": []}
        base.update(kw)
        return self.svc.put_project(base)

    def shot(self, prompt="A quiet street.", **kw):
        return {"title": "", "prompt": prompt, "start_frame": None, "characters": [], "seconds": 8, **kw}


class StartFrameTests(Env):
    def sources(self, composed):
        return [s["start_frame"]["source"] for s in composed["shots"]]

    def test_opening_frame_anchors_only_shot_one(self):
        self.project(opening_frame=self.f169.id, shots=[self.shot(), self.shot(), self.shot()])
        c = self.svc.compose()
        self.assertEqual(self.sources(c), ["opening", "none", "none"])
        self.assertEqual(c["shots"][0]["start_frame"]["ref_id"], self.f169.id)

    def test_chain_applies_from_shot_two_on(self):
        self.project(opening_frame=self.f169.id, chain_last_frame=True, shots=[self.shot(), self.shot(), self.shot()])
        c = self.svc.compose()
        self.assertEqual(self.sources(c), ["opening", "chain", "chain"])
        self.assertEqual([s["start_frame"]["from_shot"] for s in c["shots"]], [None, 1, 2])

    def test_scene_frame_beats_opening_and_chain(self):
        self.project(opening_frame=self.f169.id, chain_last_frame=True,
                     shots=[self.shot(start_frame=self.f169b.id), self.shot(), self.shot(start_frame=self.f169b.id)])
        c = self.svc.compose()
        self.assertEqual(self.sources(c), ["scene", "chain", "scene"])

    def test_no_frames_no_anchor(self):
        self.project(shots=[self.shot(), self.shot()])
        self.assertEqual(self.sources(self.svc.compose()), ["none", "none"])

    def test_aspect_mismatch_warns(self):
        self.project(shots=[self.shot(start_frame=self.f43.id)])
        c = self.svc.compose()
        self.assertTrue(any("4:3" in w and "16:9" in w for w in c["shots"][0]["warnings"]))
        self.project(aspect="4:3", shots=[self.shot(start_frame=self.f43.id)])
        self.assertFalse(self.svc.compose()["shots"][0]["warnings"])

    def test_deleted_frame_is_reported_not_fatal(self):
        self.project(shots=[self.shot(start_frame=self.f169b.id)])
        self.svc.store.delete(self.f169b.id)   # bypass the in-use guard to simulate a missing file
        c = self.svc.compose()
        self.assertEqual(c["shots"][0]["start_frame"]["source"], "none")
        self.assertTrue(any("deleted" in w for w in c["shots"][0]["warnings"]))

    def test_provider_without_start_frames(self):
        svc = api.StudioService(Path(self.tmp.name), ms.ProviderCaps(supports_start_frame=False))
        self.project(opening_frame=self.f169.id, shots=[self.shot()])
        c = svc.compose()
        self.assertEqual(c["shots"][0]["start_frame"]["source"], "none")
        self.assertTrue(any("does not support starting frames" in w for w in c["shots"][0]["warnings"]))

    def test_resolve_start_frame(self):
        self.project(opening_frame=self.f169.id, chain_last_frame=True, shots=[self.shot(), self.shot()])
        c = self.svc.compose()
        self.assertEqual(ms.resolve_start_frame(c["shots"][0], self.svc.store, {}), self.svc.store.path(self.f169.id))
        self.assertIsNone(ms.resolve_start_frame(c["shots"][1], self.svc.store, {}))
        last = Path(self.tmp.name) / "last.png"
        self.assertEqual(ms.resolve_start_frame(c["shots"][1], self.svc.store, {1: last}), last)


class CharacterInjectionTests(Env):
    def test_lock_block_is_appended_for_mentioned_characters_only(self):
        mara, jun = self.char("Mara"), self.char("Jun")
        self.project(shots=[self.shot("Mara enters the bar."), self.shot("An empty street."), self.shot("Jun and Mara talk.")])
        shots = self.svc.compose()["shots"]
        self.assertEqual([[c["name"] for c in s["characters"]] for s in shots], [["Mara"], [], ["Mara", "Jun"]])
        self.assertEqual(shots[1]["final_prompt"], "An empty street.")
        self.assertTrue(shots[0]["final_prompt"].startswith("Mara enters the bar.\n\n[CHARACTER LOCK - Mara (lead)]"))
        self.assertEqual(shots[2]["final_prompt"].count("[CHARACTER LOCK"), 2)
        self.assertLess(shots[2]["final_prompt"].index("Mara (lead)"), shots[2]["final_prompt"].index("Jun (lead)"))  # book order
        self.assertEqual(shots[0]["characters"][0]["source"], "mentioned")
        self.assertIn(mara["id"], {c["id"] for c in shots[2]["characters"]})
        self.assertIn(jun["id"], {c["id"] for c in shots[2]["characters"]})

    def test_explicit_assignment_and_auto_detect_switch(self):
        mara = self.char("Mara")
        self.project(shots=[self.shot("A figure walks away.", characters=[mara["id"]]), self.shot("Mara waits.")])
        shots = self.svc.compose()["shots"]
        self.assertEqual(shots[0]["characters"][0]["source"], "explicit")
        self.project(auto_detect_characters=False, shots=[self.shot("Mara waits.")])
        self.assertEqual(self.svc.compose()["shots"][0]["characters"], [])

    def test_output_is_deterministic(self):
        self.char("Mara"), self.char("Jun")
        self.project(shots=[self.shot("Jun and Mara talk."), self.shot("Mara alone.")])
        self.assertEqual(self.svc.compose(), self.svc.compose())

    def test_reference_images_face_first_then_fill_and_cap(self):
        a = self.char("Ava", n_images=3)
        b = self.char("Bo", n_images=3)
        self.project(shots=[self.shot("Ava and Bo.")])
        refs = self.svc.compose()["shots"][0]["reference_images"]
        self.assertEqual(len(refs), 5)                       # cap
        self.assertEqual([r["view"] for r in refs[:2]], ["face", "face"])   # one face per character first
        self.assertEqual([r["character_id"] for r in refs[:2]], [a["id"], b["id"]])
        shot = self.svc.compose()["shots"][0]
        self.assertTrue(any("only 5 fit" in w for w in shot["warnings"]))

    def test_custom_limit_and_reference_support_off(self):
        self.char("Ava", n_images=3)
        self.project(shots=[self.shot("Ava.")])
        svc3 = api.StudioService(Path(self.tmp.name), ms.ProviderCaps(max_reference_images=2))
        self.assertEqual(len(svc3.compose()["shots"][0]["reference_images"]), 2)
        off = api.StudioService(Path(self.tmp.name), ms.ProviderCaps(supports_reference_images=False))
        shot = off.compose()["shots"][0]
        self.assertEqual(shot["reference_images"], [])
        self.assertIn("[CHARACTER LOCK - Ava", shot["final_prompt"])     # the text lock still applies
        self.assertTrue(any("does not accept reference images" in w for w in shot["warnings"]))

    def test_character_without_images_warns(self):
        self.char("Zed", n_images=0)
        self.project(shots=[self.shot("Zed runs.")])
        self.assertTrue(any("no reference images" in w for w in self.svc.compose()["shots"][0]["warnings"]))

    def test_empty_prompt_warns(self):
        self.project(shots=[self.shot("")])
        self.assertIn("The prompt is empty.", self.svc.compose()["shots"][0]["warnings"])


class ProjectValidationTests(Env):
    def test_rejects_bad_projects(self):
        c = self.char("Mara")
        bad = [
            {"shots": [self.shot()] * (ms.MAX_SHOTS + 1)}, {"shots": "x"}, {"shots": [5]},
            {"shots": [self.shot(characters=["cdeadbeef"])]}, {"shots": [self.shot(seconds=3)]},
            {"shots": [self.shot(seconds=13)]}, {"shots": [self.shot(seconds="8")]}, {"aspect": "5:4"},
            {"opening_frame": "0" * 16}, {"opening_frame": self.imgs[0].id},                # not a start frame
            {"shots": [self.shot(start_frame="../../x")]}, {"shots": [self.shot(prompt="p" * 4001)]},
            {"title": "t" * 61},
        ]
        for raw in bad:
            with self.assertRaises(StudioError, msg=raw):
                self.svc.put_project(raw)
        self.assertIn(c["id"], self.svc.put_project({"shots": [self.shot(characters=[c["id"], c["id"]])]})["shots"][0]["characters"])

    def test_project_round_trip(self):
        saved = self.project(title=" My   film ", opening_frame=self.f169.id, shots=[self.shot("Hi")])
        self.assertEqual(saved["title"], "My film")
        self.assertEqual(self.svc.get_project(), saved)


class ServiceTests(Env):
    def test_check_client(self):
        ok = {"X-AliaCine-Client": "studio", "Host": "127.0.0.1:8765"}
        self.svc.check_client("POST", ok)
        self.svc.check_client("GET", {})
        self.svc.check_client("POST", {**ok, "Origin": "http://127.0.0.1:8765"})
        for headers in ({}, {"X-AliaCine-Client": "other"}, {**ok, "Origin": "https://evil.example"}):
            with self.assertRaises(StudioError) as cm:
                self.svc.check_client("DELETE", headers)
            self.assertEqual(cm.exception.status, 403)

    def test_delete_guard(self):
        self.project(opening_frame=self.f169.id, shots=[self.shot(start_frame=self.f43.id)])
        c = self.char("Mara")
        for ref in (self.f169.id, self.f43.id, c["images"][0]["ref_id"]):
            with self.assertRaises(StudioError) as cm:
                self.svc.delete_ref(ref)
            self.assertEqual(cm.exception.code, "in_use")
        self.svc.delete_ref(self.f169b.id)

    def test_capabilities_and_env(self):
        caps = self.svc.capabilities()
        self.assertEqual(caps["brand"], "AliaCineStudio")
        self.assertEqual(caps["limits"]["max_shots"], 30)
        self.assertEqual(api.caps_from_env({"ALIACINE_MAX_REFS": "8"}).max_reference_images, 8)
        self.assertEqual(api.caps_from_env({"ALIACINE_MAX_REFS": "99"}).max_reference_images, 8)
        self.assertEqual(api.caps_from_env({"ALIACINE_MAX_REFS": "zero"}).max_reference_images, 5)
        self.assertFalse(api.caps_from_env({"ALIACINE_START_FRAMES": "off"}).supports_start_frame)

    def test_preview_lock_matches_final_prompt(self):
        c = self.char("Mara")
        block = self.svc.preview_lock({k: c[k] for k in ("name", "role", "traits", "images")})["block"]
        self.project(shots=[self.shot("Mara smiles.")])
        self.assertTrue(self.svc.compose()["shots"][0]["final_prompt"].endswith(block))


class LangTests(unittest.TestCase):
    def test_env(self):
        self.assertEqual(lang.lang_from_env({}), "en")
        self.assertEqual(lang.lang_from_env({"ALIACINE_FORCE_UI_LANG": "pt-BR"}), "pt-BR")
        for off in ("", "off", "0", "NONE"):
            self.assertIsNone(lang.lang_from_env({"ALIACINE_FORCE_UI_LANG": off}))
        with self.assertRaises(ValueError):
            lang.lang_from_env({"ALIACINE_FORCE_UI_LANG": "en; drop"})

    def test_middleware_replaces_incoming_header(self):
        seen = {}

        async def inner(scope, receive, send):
            seen["headers"] = dict(scope["headers"])

        scope = {"type": "http", "headers": [(b"X-Agnes-UI-Lang", b"zh"), (b"host", b"x")]}
        asyncio.run(lang.ForceUiLangMiddleware(inner, "en")(scope, None, None))
        self.assertEqual(seen["headers"][b"x-agnes-ui-lang"], b"en")
        self.assertNotIn(b"X-Agnes-UI-Lang", seen["headers"])
        self.assertEqual(seen["headers"][b"host"], b"x")
        with self.assertRaises(ValueError):
            lang.ForceUiLangMiddleware(inner, "e n")


@unittest.skipUnless(FFMPEG, "needs a real ffmpeg binary")
class FrameExtractionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.clip = self.tmp / "clip.mp4"
        subprocess.run([FFMPEG, "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i",
                        "testsrc=s=128x96:r=10:d=2", "-pix_fmt", "yuv420p", str(self.clip)], check=True)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_extracts_a_valid_png_of_the_right_size(self):
        out = frames.extract_last_frame(FFMPEG, self.clip, self.tmp / "last.png")
        self.assertEqual(sniff_image(out.read_bytes()), ("png", 128, 96))

    def test_errors(self):
        for video, out in ((self.tmp / "missing.mp4", self.tmp / "a.png"), (self.clip, self.tmp / "a.jpg"),
                           (self.clip, self.tmp / "nodir" / "a.png")):
            with self.assertRaises(StudioError):
                frames.extract_last_frame(FFMPEG, video, out)

    def test_non_video_input_fails_cleanly(self):
        junk = self.tmp / "junk.mp4"
        junk.write_bytes(b"not a video")
        with self.assertRaises(StudioError) as cm:
            frames.extract_last_frame(FFMPEG, junk, self.tmp / "a.png")
        self.assertEqual(cm.exception.code, "ffmpeg_failed")


if __name__ == "__main__":
    unittest.main()
