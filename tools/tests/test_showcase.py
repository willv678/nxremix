import sys
import tempfile
import unittest
from html.parser import HTMLParser
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import numpy as np  # noqa: E402
from PIL import Image  # noqa: E402

import showcase  # noqa: E402


class Tags(HTMLParser):
    def __init__(self):
        super().__init__()
        self.stack, self.errors, self.srcs = [], [], []

    void = {"meta", "img", "br", "link", "input"}

    def handle_starttag(self, t, a):
        for k, v in a:
            if k in ("src", "href"):
                self.srcs.append(v)
        if t not in self.void:
            self.stack.append(t)

    def handle_endtag(self, t):
        if not self.stack or self.stack.pop() != t:
            self.errors.append(t)


def synth(path, w, h, seed):
    rng = np.random.default_rng(seed)
    Image.fromarray(rng.integers(0, 255, (h, w, 3), dtype=np.uint8)).save(path)


class ShowcaseTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.t = Path(self.tmp.name)
        synth(self.t / "b.png", 192, 108, 1)
        synth(self.t / "a.png", 384, 216, 2)
        self.spec = {
            "title": "T <x>", "subtitle": "s", "out": str(self.t / "out"),
            "metrics": [{"label": "Render", "value": "384x216"}],
            "notes_md": "# Hi\n- **a** and `b`",
            "scenes": [{"name": "Stable", "note": "n",
                        "before": str(self.t / "b.png"), "after": str(self.t / "a.png"),
                        "crops": [{"x": 0.1, "y": 0.5, "w": 0.25, "h": 0.2, "label": "paving"}],
                        "metrics": {"fps": "49"}}],
        }

    def tearDown(self):
        self.tmp.cleanup()

    def test_build(self):
        idx = showcase.build(self.spec)
        out = idx.parent
        text = idx.read_text()
        p = Tags()
        p.feed(text)
        self.assertEqual(p.errors, [])
        self.assertEqual(p.stack, [])
        self.assertIn("T &lt;x&gt;", text)
        self.assertNotIn("http://", text)
        self.assertNotIn("https://", text)
        for s in p.srcs:
            self.assertTrue((out / s).exists(), s)
        a = Image.open(out / "img/01-stable-after.jpg")
        b = Image.open(out / "img/01-stable-before.jpg")
        self.assertEqual(a.size, b.size)
        crop = Image.open(out / "img/01-stable-crop1-before.png")
        self.assertEqual(crop.size, (96, 43))
        self.assertEqual(crop.size, Image.open(out / "img/01-stable-crop1-after.png").size)

    def test_refuses_repo(self):
        self.spec["out"] = str(showcase.REPO / "tmp-gallery")
        with self.assertRaises(SystemExit):
            showcase.build(self.spec)
        self.assertFalse((showcase.REPO / "tmp-gallery").exists())

    def test_bad_crop(self):
        self.spec["scenes"][0]["crops"][0]["x"] = 1.5
        with self.assertRaises(ValueError):
            showcase.build(self.spec)

    def test_wide_downscale(self):
        synth(self.t / "w.png", 3000, 100, 3)
        self.spec["scenes"][0]["after"] = str(self.t / "w.png")
        out = showcase.build(self.spec).parent
        self.assertEqual(Image.open(out / "img/01-stable-after.jpg").size, (2560, 85))


if __name__ == "__main__":
    unittest.main()
