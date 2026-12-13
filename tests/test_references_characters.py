import tempfile
import unittest
from pathlib import Path

from tests import _path  # noqa: F401
from tests import _images as img
from studio import characters as ch
from studio import references as refs
from studio.errors import StudioError


def code(exc_info):
    return exc_info.exception.code


class SniffTests(unittest.TestCase):
    def test_png(self):
        self.assertEqual(refs.sniff_image(img.png(320, 180)), ("png", 320, 180))

    @unittest.skipUnless(img.Image, "needs Pillow")
    def test_jpeg_webp_match_pillow(self):
        self.assertEqual(refs.sniff_image(img.pil("JPEG", 321, 241, quality=80)), ("jpeg", 321, 241))
        self.assertEqual(refs.sniff_image(img.pil("WEBP", 300, 200)), ("webp", 300, 200))                    # lossy
        self.assertEqual(refs.sniff_image(img.pil("WEBP", 300, 200, lossless=True)), ("webp", 300, 200))     # VP8L
        self.assertEqual(refs.sniff_image(img.pil("WEBP", 300, 200, mode="RGBA")), ("webp", 300, 200))      # VP8X

    @unittest.skipUnless(img.Image, "needs Pillow")
    def test_progressive_jpeg(self):
        self.assertEqual(refs.sniff_image(img.pil("JPEG", 200, 150, progressive=True)), ("jpeg", 200, 150))

    def test_rejects_other_formats_and_garbage(self):
        samples = [b"", b"GIF89a" + b"\0" * 20, b"<svg xmlns='http://www.w3.org/2000/svg'/>", b"\x89PNG\r\n\x1a\n",
                   b"\xff\xd8\xff", b"RIFF\0\0\0\0WEBPVP8 ", bytes(range(256)) * 4, img.png(64, 64)[:20]]
        if img.Image:
            samples.append(img.pil("GIF", 64, 64, mode="P") or b"x")
        for data in samples:
            with self.assertRaises(StudioError, msg=data[:12]) as cm:
                refs.sniff_image(data)
            self.assertEqual(cm.exception.status, 415)

    def test_aspect_labels(self):
        for (w, h), label in {(1280, 720): "16:9", (720, 1280): "9:16", (1000, 1000): "1:1", (1280, 721): "16:9",
                              (1024, 768): "4:3", (1000, 333): "3.00:1"}.items():
            self.assertEqual(refs.aspect_label(w, h), label, (w, h))


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = refs.ReferenceStore(Path(self.tmp.name) / "references")

    def tearDown(self):
        self.tmp.cleanup()

    def test_add_get_read_list_delete(self):
        data = img.png(320, 180)
        r = self.store.add("start_frame", data, "My Frame.png")
        self.assertEqual((r.width, r.height, r.aspect, r.format, r.size), (320, 180, "16:9", "png", len(data)))
        self.assertTrue(r.as_dict()["url"].endswith(r.id))
        stored = self.store.path(r.id)
        self.assertEqual(stored.parent.name, "start_frame")
        self.assertEqual(stored.name, f"{r.id}.png")
        self.assertEqual(self.store.read(r.id), (data, "image/png"))
        self.assertEqual([x.id for x in self.store.list("start_frame")], [r.id])
        self.assertEqual(self.store.list("character"), [])
        self.store.delete(r.id)
        self.assertFalse(stored.exists())
        with self.assertRaises(StudioError):
            self.store.get(r.id)

    def test_content_addressed_and_kind_scoped(self):
        data = img.png(128, 128)
        a, b = self.store.add("start_frame", data), self.store.add("start_frame", data)
        c = self.store.add("character", data)
        self.assertEqual(a.id, b.id)
        self.assertNotEqual(a.id, c.id)
        self.assertEqual(len(self.store.list()), 2)

    def test_display_names_are_sanitised_and_never_become_paths(self):
        for raw, want in {"../../evil.png": "evil.png", "C:\\x\\y z.png": "y z.png", "a<b>|c.png": "a_b__c.png",
                          "": "image", None: "image", "...": "image"}.items():
            self.assertEqual(refs.clean_display_name(raw), want, raw)
        r = self.store.add("start_frame", img.png(64, 64), "../../../etc/passwd")
        root = Path(self.tmp.name).resolve()
        for f in root.rglob("*"):
            self.assertTrue(str(f.resolve()).startswith(str(root)))
        self.assertEqual(r.name, "passwd")

    def test_ids_cannot_escape_the_store(self):
        for bad in ("../../etc/passwd", "..", "a" * 16 + "/x", "ZZZZZZZZZZZZZZZZ", "", None, 5):
            self.assertFalse(refs.valid_id(bad))
            with self.assertRaises(StudioError) as cm:
                self.store.get(bad)
            self.assertEqual(cm.exception.status, 404)

    def test_limits(self):
        with self.assertRaises(StudioError) as cm:
            self.store.add("start_frame", b"\x89PNG\r\n\x1a\n" + b"0" * (refs.MAX_BYTES + 1))
        self.assertEqual(cm.exception.status, 413)
        for w, h in ((32, 64), (64, 32), (9000, 64), (64, 9000)):
            with self.assertRaises(StudioError, msg=(w, h)) as cm:
                self.store.add("start_frame", img.png(w, h))
            self.assertEqual(cm.exception.status, 422)
        with self.assertRaises(StudioError) as cm:
            self.store.add("start_frame", b"")
        self.assertEqual(cm.exception.code, "empty_upload")
        with self.assertRaises(StudioError) as cm:
            self.store.add("avatar", img.png(64, 64))
        self.assertEqual(cm.exception.code, "bad_kind")

    def test_file_count_limit(self):
        old = dict(refs.MAX_FILES)
        refs.MAX_FILES["start_frame"] = 2
        try:
            self.store.add("start_frame", img.png(64, 64, (1, 2, 3)))
            self.store.add("start_frame", img.png(64, 64, (4, 5, 6)))
            with self.assertRaises(StudioError) as cm:
                self.store.add("start_frame", img.png(64, 64, (7, 8, 9)))
            self.assertEqual(cm.exception.code, "limit_reached")
            self.store.add("start_frame", img.png(64, 64, (1, 2, 3)))  # duplicate: still fine
        finally:
            refs.MAX_FILES.update(old)

    def test_corrupt_index_is_survivable(self):
        (Path(self.tmp.name) / "references" / "index.json").write_text("{not json")
        self.assertEqual(self.store.list(), [])
        self.store.add("start_frame", img.png(64, 64))
        self.assertEqual(len(self.store.list()), 1)


class CharacterTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name) / "references"
        self.store = refs.ReferenceStore(root)
        self.book = ch.CharacterBook(root, self.store)
        self.face = self.store.add("character", img.png(128, 128, (1, 1, 1)), "face.png")
        self.body = self.store.add("character", img.png(128, 256, (2, 2, 2)), "body.png")
        self.frame = self.store.add("start_frame", img.png(128, 128, (3, 3, 3)))

    def tearDown(self):
        self.tmp.cleanup()

    def make(self, **kw):
        data = {"name": "Mara", "role": "protagonist", "traits": "short silver hair, olive jacket",
                "images": [{"ref_id": self.face.id, "view": "face"}]}
        data.update(kw)
        return self.book.create(data)

    def test_crud_and_persistence(self):
        c = self.make()
        self.assertRegex(c["id"], r"^c[a-f0-9]{8}$")
        again = ch.CharacterBook(Path(self.tmp.name) / "references", self.store)
        self.assertEqual(again.list(), [c])
        updated = self.book.update(c["id"], {"name": "Mara", "role": "captain", "traits": "x", "images": []})
        self.assertEqual((updated["role"], updated["images"]), ("captain", []))
        self.book.delete(c["id"])
        self.assertEqual(self.book.list(), [])
        for fn in (lambda: self.book.get(c["id"]), lambda: self.book.delete(c["id"])):
            with self.assertRaises(StudioError) as cm:
                fn()
            self.assertEqual(cm.exception.status, 404)

    def test_validation(self):
        bad = [
            {"name": ""}, {"name": "x" * 41}, {"name": "<script>"}, {"name": "Mara", "traits": "t" * 601},
            {"name": "Mara", "role": "r" * 41}, {"name": 5}, {"name": "Mara", "traits": 5},
            {"name": "Mara", "images": "face"},
            {"name": "Mara", "images": [{"ref_id": self.face.id, "view": "profile"}]},
            {"name": "Mara", "images": [{"ref_id": "../../x", "view": "face"}]},
            {"name": "Mara", "images": [{"ref_id": "0" * 16, "view": "face"}]},
            {"name": "Mara", "images": [{"ref_id": self.frame.id, "view": "face"}]},   # wrong kind
            {"name": "Mara", "images": [{"ref_id": self.face.id, "view": "face"}] * 6},
        ]
        for raw in bad:
            with self.assertRaises(StudioError, msg=raw) as cm:
                self.book.create(raw)
            self.assertEqual(cm.exception.status, 422, raw)
        with self.assertRaises(StudioError):
            self.book.create("nope")

    def test_text_is_normalised(self):
        c = self.make(name="  Mara  ", traits="line one\n\tline\x00two   end")
        self.assertEqual((c["name"], c["traits"]), ("Mara", "line one line two end"))

    def test_duplicates_and_limits(self):
        c = self.make()
        with self.assertRaises(StudioError) as cm:
            self.make(name="mara")
        self.assertEqual(cm.exception.code, "duplicate_name")
        other = self.make(name="Jun")
        with self.assertRaises(StudioError):
            self.book.update(other["id"], {"name": "MARA"})
        old = ch.MAX_CHARACTERS
        ch.MAX_CHARACTERS = 2
        try:
            with self.assertRaises(StudioError) as cm:
                self.make(name="Third")
            self.assertEqual(cm.exception.code, "limit_reached")
        finally:
            ch.MAX_CHARACTERS = old
        self.assertEqual(c["name"], "Mara")

    def test_lock_block_is_deterministic_and_exact(self):
        c = self.make(images=[{"ref_id": self.body.id, "view": "body"}, {"ref_id": self.face.id, "view": "face"}])
        expected = (
            "[CHARACTER LOCK - Mara (protagonist)]\n"
            "Locked visual traits: short silver hair, olive jacket\n"
            "Reference images attached: face, body\n"
            "Render this character with the same face, hair, outfit, colors and build in every shot. "
            "Do not restyle or substitute them.\n"
            "[/CHARACTER LOCK]")
        self.assertEqual(ch.lock_block(c), expected)
        self.assertEqual(ch.lock_block(c), ch.lock_block(dict(c)))
        bare = ch.lock_block({"name": "Jun", "role": "", "traits": "", "images": []})
        self.assertNotIn("Locked visual traits", bare)
        self.assertNotIn("Reference images", bare)
        self.assertTrue(bare.startswith("[CHARACTER LOCK - Jun]"))

    def test_find_in_prompt(self):
        mara, jun = {"name": "Mara"}, {"name": "Jun-ho"}
        found = ch.find_in_prompt("MARA meets jun-ho. Maraud!", [mara, jun])
        self.assertEqual([c["name"] for c in found], ["Mara", "Jun-ho"])
        self.assertEqual(ch.find_in_prompt("Marauders and Amara", [mara]), [])
        self.assertEqual(ch.find_in_prompt("Mara's coat", [mara]), [mara])


if __name__ == "__main__":
    unittest.main()
