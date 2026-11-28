import json
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from html.parser import HTMLParser
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import build_site as bs  # noqa: E402

P = "[dm] [nvn-mtl] [gpuprof] "


def rp(f, i, us, w, h, colors, depth, draws):
    return (f"{P}F{f} {i:4d} {us:8.1f} us render pass {9000 + i} {w}x{h} colors {colors} depth {depth} "
            f"loads 1 draws {draws} start +{i * 10}.0 seg 0 load 0 KB store 0 KB fmt 70/0")


def cc(f, i, us, dispatches=0):
    return (f"{P}F{f} {i:4d} {us:8.1f} us compute / copy after pass {9000 + i} start +{i * 10}.0 seg 0 "
            f"copies 1 (uniform updates 0) dispatches {dispatches}")


def frame(f, composite_us=8000.0, gbuf_draws=400, size=(3840, 2160)):
    """A frame shaped like FE3H's: shadow, G-buffer, compute, lighting, forward, chain, composite, UI."""
    w, h = size
    lines = [
        rp(f, 1, 70.0, w, h, 1, 0, 0),             # clear: other
        rp(f, 2, 500.0, 4096, 4096, 1, 1, 60),     # shadow
        rp(f, 4, 4500.0, w, h, 4, 1, gbuf_draws),  # gbuf
        cc(f, 5, 400.0, 2),                        # compute
        rp(f, 7, 300.0, w // 2, h // 2, 1, 0, 1),  # lone half-size pass: other
        rp(f, 9, 5600.0, w, h, 1, 1, 2),           # light
        rp(f, 10, 100.0, w, h, 1, 1, 25),          # forward
        rp(f, 18, 200.0, 960, 540, 1, 0, 1),       # chain (4 passes)
        rp(f, 19, 30.0, 64, 64, 1, 0, 1),
        rp(f, 20, 10.0, 1, 1, 1, 0, 1),
        rp(f, 21, 260.0, 960, 540, 1, 0, 1),
        rp(f, 34, composite_us, w, h, 1, 1, 1),    # composite
        rp(f, 35, 400.0, w, h, 1, 1, 10),          # ui
        rp(f, 36, 100.0, 4096, 1024, 1, 0, 4),     # ui (atlas after the composite)
        f"{P}frame {f}: render 20.00 ms, compute / copy 0.40 ms over 14 encoders (13 render passes), first start to last end 21.0 ms",
    ]
    return "\n".join(lines)


def menu(f):
    return rp(f, 1, 900.0, 3840, 2160, 1, 0, 12) + "\n" + f"{P}frame {f}: render 0.90 ms, compute / copy 0.00 ms over 1 encoders"


class GpuProf(unittest.TestCase):
    def test_parse_and_classify(self):
        frames = bs.parse_gpuprof("noise\n" + menu(300) + "\n" + frame(600))
        self.assertEqual([f["frame"] for f in frames], [300, 600])
        self.assertEqual(frames[1]["render_ms"], 20.0)
        self.assertIsNone(bs.classify_frame(frames[0]))
        self.assertEqual(bs.classify_frame(frames[1]), (3840, 2160))
        cats = {e["i"]: e["cat"] for e in frames[1]["encoders"]}
        self.assertEqual(cats, {1: "other", 2: "shadow", 4: "gbuf", 5: "compute", 7: "other", 9: "light",
                                10: "forward", 18: "chain", 19: "chain", 20: "chain", 21: "chain",
                                34: "composite", 35: "ui", 36: "ui"})
        got = bs.frame_cats(frames[1])
        self.assertAlmostEqual(got["composite"], 8.0)
        self.assertAlmostEqual(got["chain"], 0.5)
        self.assertAlmostEqual(sum(got.values()), 20.47)

    def test_summary_takes_the_scene_frames(self):
        text = "\n".join([menu(300), frame(600, gbuf_draws=90), frame(900, 8000), frame(1200, 9000), frame(1500, 10000)])
        s = bs.summarize_profile(bs.parse_gpuprof(text))
        self.assertEqual(s["frame_numbers"], [900, 1200, 1500])  # 600 has another camera (draw count)
        self.assertEqual(s["cats"]["composite"], 9.0)
        self.assertEqual(s["size"], [3840, 2160])
        self.assertEqual(s["ref_frame"], 1500)
        self.assertEqual([e["cat"] for e in s["encoders"]][:3], ["other", "shadow", "gbuf"])
        self.assertIsNone(bs.summarize_profile(bs.parse_gpuprof(text), size=(2560, 1440)))
        self.assertIsNone(bs.summarize_profile(bs.parse_gpuprof(menu(300))))

    def test_composite_split(self):
        base = bs.summarize_profile(bs.parse_gpuprof(frame(600, 17600)))
        nobloom = bs.summarize_profile(bs.parse_gpuprof(frame(600, 9400)))
        nogtao = bs.summarize_profile(bs.parse_gpuprof(frame(600, 10600)))
        split = bs.composite_split(base, [("bloom", nobloom), ("gtao", nogtao)])
        self.assertEqual([(s["name"], s["ms"]) for s in split],
                         [("bloom", 8.2), ("gtao", 7.0), ("everything else in the composite", 2.4)])
        self.assertEqual(bs.composite_split(base, []), [])


BENCH = """
intro | not a table

| scene | Phase 4 4K | Phase 5 4K | Phase 5 1800p | Phase 4 + Nano, 4K | fps |
|---|---|---|---|---|---|
| Stable | 36.8 (27 fps) | 26.1 (38) | | 38.2 ms (26) | 38 |
| **Marketplace** | 39.0 ms (26) | 30.7 ms | 22.0 (45) | 39.0 | 33 |

| tier | scene | GPU ms | fps |
|---|---|---|---|
| 1440p (`phase3_1440p`, pool 4096) | Marketplace | 15.3 | 55.6 |
| 4K | Greenhouse | 39.8 | 25.0 |
"""


class Bench(unittest.TestCase):
    def test_scene_tables(self):
        pts = bs.parse_bench(BENCH, "a.md")
        key = {(p["phase"], p["res"], p["scene"]): (p["ms"], p["fps"]) for p in pts}
        self.assertEqual(key, {(4, "4K", "Stable"): (36.8, 27.0), (5, "4K", "Stable"): (26.1, 38.0),
                               (4, "4K", "Marketplace"): (39.0, 26.0), (5, "4K", "Marketplace"): (30.7, 32.6),
                               (5, "1800p", "Marketplace"): (22.0, 45.0)})
        self.assertTrue(all(p["source"] == "a.md" for p in pts))

    def test_tier_table_and_merge(self):
        pts = bs.parse_bench(BENCH, "b.md", tier_phase=3)
        self.assertIn({"phase": 3, "res": "1440p", "scene": "Marketplace", "ms": 15.3, "fps": 55.6, "source": "b.md"}, pts)
        self.assertIn((3, "4K", "Greenhouse"), {(p["phase"], p["res"], p["scene"]) for p in pts})
        first = {"phase": 3, "res": "4K", "scene": "Greenhouse", "ms": 39.7, "fps": 25.0, "source": "first.md"}
        merged = bs.merge_bench([first] + pts)
        self.assertEqual([p["ms"] for p in merged if (p["phase"], p["scene"]) == (3, "Greenhouse")], [39.7])


SHOWCASE = """<!doctype html><html><head><title>t</title></head><body><main>
<div class="top"><h1>A &amp; B</h1><p>Sub</p></div>
<div class="strip"><div><i>Render</i><b>3840x2160</b></div><div><i>HUD</i><b>0 of 10</b></div></div>
<section class="scene" id="01-stable-stock-1080p-vs-phase-5">
<header><h2>Stable: stock 1080p vs Phase 5</h2><p>It&#x27;s a note.</p></header>
<div class="cmp" tabindex="0" style="aspect-ratio:2560/1440">
<img class="b" src="img/s-before.jpg" data-full="img/s-before-full.jpg" alt="stock 1080p"><img class="a" src="img/s-after.jpg" data-full="img/s-after-full.jpg" alt="Phase 5, 4K">
<span class="tag l">stock 1080p</span><div class="bar"><i></i></div></div>
<div class="tools"><button class="fs" type="button">Full</button><div class="m"></div></div>
<div class="crops"><figure class="crop"><figcaption>kerb <small>10x10 px</small></figcaption><div class="pair"><a href="x"><img src="img/s-c1-before.dat" alt="x"><b>stock</b></a><a href="y"><img src="img/s-c1-after.dat" alt="y"><b>p5</b></a></div></figure></div>
</section><section class="scene" id="02-stable-phase-4-vs-phase-5">
<header><h2>Stable: Phase 4 vs Phase 5</h2><p></p></header>
<div class="cmp" style="aspect-ratio:16/9"><img class="b" src="img/t-before.jpg" data-full="" alt="Phase 4, 4K"><img class="a" src="img/t-after.jpg" data-full="" alt="Phase 5, 4K"></div>
</section><section class="notes"><h4>Notes</h4><p>text</p></section></main></body></html>"""


class Balanced(HTMLParser):
    void = {"meta", "img", "br", "link", "input", "source"}

    def __init__(self):
        super().__init__()
        self.stack, self.errors, self.refs = [], [], []

    def handle_starttag(self, t, a):
        self.refs += [v for k, v in a if k in ("src", "href", "poster") and v]
        if t not in self.void:
            self.stack.append(t)

    def handle_endtag(self, t):
        if not self.stack or self.stack.pop() != t:
            self.errors.append(t)


class Site(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="nxr-site-test-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        sc = self.tmp / "showcase"
        (sc / "img").mkdir(parents=True)
        (sc / "index.html").write_text(SHOWCASE, encoding="utf-8")
        for n in ("s-before.jpg", "s-after.jpg", "s-before-full.jpg", "s-after-full.jpg", "t-before.jpg",
                  "t-after.jpg", "s-c1-before.dat", "s-c1-after.dat"):
            (sc / "img" / n).write_bytes(n.encode())
        vd = self.tmp / "video"
        (vd / "video").mkdir(parents=True)
        for n in ("01-stable-before.mp4", "01-stable-after.mp4", "01-stable-before.jpg", "01-stable-after.jpg"):
            (vd / "video" / n).write_bytes(n.encode())
        (vd / "manifest.json").write_text(json.dumps({"scenes": [{
            "id": "01-stable", "name": "Stable", "note": "", "before_label": "stock 1080p", "after_label": "Phase 5, 4K",
            "frames": 12, "fps": 6.0, "width": 2560, "height": 1440,
            "files": {"before": ["video/01-stable-before.mp4"], "after": ["video/01-stable-after.mp4"]},
            "posters": {"before": "video/01-stable-before.jpg", "after": "video/01-stable-after.jpg"}}]}))
        (self.tmp / "bench.md").write_text(BENCH)
        (self.tmp / "p4.log").write_text(frame(600, 17600))
        (self.tmp / "p4_nobloom.log").write_text(frame(600, 9400))
        (self.tmp / "p5.log").write_text(frame(600, 10000))
        self.inputs = {
            "work": str(self.tmp), "showcase": "{work}/showcase", "videos": ["{work}/video", "{work}/absent"],
            "hero": "stable-stock",
            "bench": [{"file": "{work}/bench.md"}, {"file": "{work}/bench.md", "tier_phase": 3}, {"file": "{work}/none.md"}],
            "profiles": [
                {"phase": 4, "scene": "Marketplace", "res": "4K", "log": "{work}/p4.log",
                 "without": [{"name": "bloom", "log": "{work}/p4_nobloom.log"}]},
                {"phase": 5, "scene": "Marketplace", "res": "4K", "log": "{work}/p5.log"},
                {"phase": 5, "scene": "Stable", "res": "1440p", "log": "{work}/p5.log"},
                {"phase": 5, "scene": "Stable", "res": "4K", "log": "{work}/missing.log"}],
        }

    def build(self, name="out", **kw):
        return bs.build(self.inputs, self.tmp / name, images=False, **kw)

    def test_parse_showcase(self):
        sc = bs.parse_showcase(self.tmp / "showcase")
        self.assertEqual((sc["title"], sc["subtitle"]), ("A & B", "Sub"))
        self.assertEqual(sc["metrics"], [{"label": "Render", "value": "3840x2160"}, {"label": "HUD", "value": "0 of 10"}])
        a, b = sc["scenes"]
        self.assertEqual((a["scene"], a["pair"], a["note"], a["aspect"]), ("Stable", "stock 1080p vs Phase 5", "It's a note.", [2560, 1440]))
        self.assertEqual((a["before_label"], a["after_label"], a["before"]), ("stock 1080p", "Phase 5, 4K", "img/s-before.jpg"))
        self.assertEqual(a["crops"], [{"label": "kerb", "size": "10x10 px", "before": "img/s-c1-before.dat", "after": "img/s-c1-after.dat"}])
        self.assertEqual((b["before_label"], b["crops"], b["aspect"]), ("Phase 4, 4K", [], [16, 9]))

    def test_build(self):
        r = self.build()
        out = self.tmp / "out"
        page = (out / "index.html").read_text(encoding="utf-8")
        self.assertNotRegex(page.split("<script", 1)[0].split("<style", 1)[0], r"\{\{[A-Z_]+\}\}")
        p = Balanced()
        p.feed(page)
        self.assertEqual((p.errors, p.stack), ([], []))
        for ref in p.refs:
            self.assertNotRegex(ref, r"^(https?:)?//", ref)
            if not ref.startswith("#"):
                self.assertTrue((out / ref).is_file(), ref)
        data = json.loads(re.search(r'<script type="application/json" id="data">(.*?)</script>', page, re.S)[1])
        self.assertEqual(data, json.loads(json.dumps(r["data"])))
        s0, s1 = data["scenes"]
        self.assertEqual(data["hero"], s0["id"])
        self.assertEqual(s0["video"]["frames"], 12)
        self.assertTrue((out / s0["video"]["after"][0]).is_file())
        self.assertIsNone(s1["video"])
        self.assertEqual(s0["before_full"], "")                      # full frames only with --full
        self.assertTrue((out / s0["crops"][0]["after"]).is_file())
        prof = {p["id"]: p for p in data["budget"]["profiles"]}
        self.assertEqual(sorted(prof), ["p4-marketplace-4k", "p5-marketplace-4k"])   # 1440p log holds a 4K frame: dropped
        self.assertEqual(prof["p4-marketplace-4k"]["split"][0], {"name": "bloom", "ms": 8.2})
        self.assertEqual(len(data["budget"]["bench"]), 7)
        self.assertIsNone(data["gate"])
        self.assertEqual(data["textures"], [])
        self.assertIn("<th scope=\"row\">Marketplace</th><td>1440p</td><td>15.3 ms", page)
        rep = json.loads((out / "build.json").read_text())
        why = " ".join(s["why"] for s in rep["skipped"])
        for word in ("absent", "none.md", "missing.log", "no profiled frame at 1440p"):
            self.assertIn(word, why)
        self.assertEqual(sum(rep["files"].values()), rep["bytes"])
        self.assertEqual(sorted(rep["files"]), sorted(str(f.relative_to(out)) for f in out.rglob("*") if f.is_file() and f.name != "build.json"))

    def test_deterministic_and_full(self):
        self.build("a")
        self.build("b")
        self.assertEqual((self.tmp / "a/index.html").read_bytes(), (self.tmp / "b/index.html").read_bytes())
        self.build("c", full=True)
        self.assertEqual((self.tmp / "c/img/01-stable-stock-1080p-vs-phase-5-after-full.jpg").read_bytes(), b"s-after-full.jpg")

    def test_no_showcase_still_builds(self):
        self.inputs["showcase"] = "{work}/nowhere"
        self.inputs["videos"] = []
        r = self.build()
        self.assertEqual(r["data"]["scenes"], [])
        self.assertIn("showcase", [s["section"] for s in r["report"]["skipped"]])

    def test_refuses_the_repo(self):
        for bad in (bs.REPO, bs.REPO / "dist"):
            with self.assertRaises(SystemExit):
                bs.build(self.inputs, bad, images=False)
        self.assertFalse((bs.REPO / "dist").exists())

    def test_cli(self):
        (self.tmp / "inputs.json").write_text(json.dumps(self.inputs))
        r = subprocess.run([sys.executable, str(Path(bs.__file__)), "--out", str(self.tmp / "cli"), "--inputs",
                            str(self.tmp / "inputs.json"), "--no-images"], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue((self.tmp / "cli/index.html").is_file())


class Sources(unittest.TestCase):
    def test_no_network_in_the_page_sources(self):
        for name in ("index.html", "site.css", "site.js"):
            text = (bs.SITE / name).read_text(encoding="utf-8").replace("http://www.w3.org/2000/svg", "")
            self.assertNotRegex(text, r"https?://|@import|url\(\s*['\"]?(?!#)", name)

    def test_inputs_and_content_agree(self):
        content = json.loads((bs.SITE / "content.json").read_text())
        inputs = json.loads((bs.SITE / "inputs.json").read_text())
        for c in bs.CATS + ["total", "staged"]:
            self.assertIn(c, content["passes"])
            self.assertTrue(content["passes"][c]["label"] and content["passes"][c]["short"])
        self.assertEqual(sorted(map(int, content["phases"])), content["phases_shown"])
        for n in content["pipeline"]:
            self.assertTrue(n["id"] in content["passes"] or n.get("text"), n["id"])
        self.assertTrue({p["phase"] for p in inputs["profiles"]} <= set(content["phases_shown"]))
        css = (bs.SITE / "site.css").read_text()
        for c in bs.CATS + ["total"]:
            self.assertEqual(css.count(f"--c-{c}:"), 2, c)   # dark and light step

    @unittest.skipUnless(shutil.which("node"), "node not installed")
    def test_js_parses(self):
        r = subprocess.run(["node", "--check", str(bs.SITE / "site.js")], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)


class Mask(unittest.TestCase):
    MASK = {"units": "norm", "scenes": {
        "n": {"boxes": [{"name": "a", "x": 0.1, "y": 0.1, "w": 0.105, "h": 0.2}]},
        "p": {"units": "px", "ref_size": [200, 100], "boxes": [{"name": "b", "x": 10, "y": 20, "w": 30, "h": 40}]}}}

    def test_boxes(self):
        self.assertEqual(bs.mask_boxes(self.MASK, "n", (100, 100)), [{"name": "a", "rect": [10, 10, 21, 30]}])  # outward
        self.assertEqual(bs.mask_boxes(self.MASK, "p", (200, 100))[0]["rect"], [10, 20, 40, 60])
        self.assertEqual(bs.mask_boxes(self.MASK, "p", (400, 200))[0]["rect"], [20, 40, 80, 120])

    @unittest.skipUnless(bs.pil(), "Pillow not installed")
    def test_gate_finds_the_matching_pair(self):
        Image, _ = bs.pil()
        tmp = Path(tempfile.mkdtemp(prefix="nxr-site-test-"))
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)

        def shot(name, hud, world):
            im = Image.new("RGB", (200, 100), world)
            im.paste(hud, (10, 20, 40, 60))
            im.save(tmp / name)

        shot("stock_b00.png", (10, 10, 10), (50, 50, 50))
        shot("cand_b00.png", (10, 12, 10), (90, 90, 90))    # HUD at another phase
        shot("cand_b01.png", (10, 10, 10), (90, 90, 90))    # same HUD, different 3D picture
        (tmp / "mask.json").write_text(json.dumps(self.MASK))
        a, b = Image.open(tmp / "stock_b00.png"), Image.open(tmp / "cand_b00.png")
        self.assertEqual(bs.diff_count(a.crop((10, 20, 40, 60)), b.crop((10, 20, 40, 60))), (1200, 2))
        out = bs.Out(tmp / "out")
        g = bs.build_gate({"mask": str(tmp / "mask.json"), "mask_scene": "p", "pairs": [
            {"scene": "S", "stock": str(tmp / "stock_b*.png"), "candidate": str(tmp / "cand_b*.png")},
            {"scene": "T", "stock": str(tmp / "nope*.png"), "candidate": str(tmp / "cand_b*.png")}]}, str, out)
        s, = g["scenes"]
        self.assertEqual((s["changed"], s["max_diff"], s["pixels"], s["candidate_name"], s["pairs_tried"]),
                         (0, 0, 1200, "cand_b01.png", 2))
        self.assertTrue((tmp / "out" / s["boxes"][0]["stock"]).is_file())
        self.assertEqual([x["section"] for x in out.skipped], ["gate"])



@unittest.skipUnless(bs.pil() and shutil.which("ffmpeg"), "Pillow and ffmpeg needed")
class Astro(unittest.TestCase):
    def setUp(self):
        Image, _ = bs.pil()
        self.tmp = Path(tempfile.mkdtemp(prefix="nxr-site-test-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        sc = self.tmp / "showcase"
        (sc / "img").mkdir(parents=True)
        (sc / "index.html").write_text(SHOWCASE, encoding="utf-8")
        for n, c in (("s-before.jpg", (200, 0, 0)), ("s-after.jpg", (0, 0, 200)), ("t-before.jpg", (0, 99, 0)), ("t-after.jpg", (9, 9, 9))):
            Image.new("RGB", (320, 180), c).save(sc / "img" / n)
        (self.tmp / "bench.md").write_text(BENCH)
        (self.tmp / "p5.log").write_text(frame(600, 10000))
        self.inputs = {"work": str(self.tmp), "showcase": "{work}/showcase", "videos": [],
                       "astro": {"pairs": "stock", "divider": {"stable": 0.25}},
                       "bench": [{"file": "{work}/bench.md"}],
                       "profiles": [{"phase": 5, "scene": "Marketplace", "res": "4K", "log": "{work}/p5.log"}]}
        self.assets = self.tmp / "site" / "public" / "projects" / "nxremix" / "fe3h"

    def test_sync(self):
        Image, _ = bs.pil()
        self.assets.mkdir(parents=True)
        (self.assets / "mine.txt").write_text("not the tool's")
        r = bs.sync_astro(self.inputs, self.assets)
        data_path = self.tmp / "site" / "src" / "data" / "nxremix-fe3h.json"
        self.assertEqual(r["data_path"], data_path.resolve())
        d = json.loads(data_path.read_text())
        s, = d["scenes"]                                    # the Phase 4 pair does not match "stock"
        self.assertEqual((s["slug"], s["src"], s["poster"], s["left"], s["clip"], s["divider"]),
                         ("stable", "/projects/nxremix/fe3h/stable.mp4", "/projects/nxremix/fe3h/stable.jpg", "stock 1080p", False, 0.25))
        self.assertEqual(sorted(d["files"]), ["stable.jpg", "stable.mp4"])
        with Image.open(self.assets / "stable.jpg") as im:
            self.assertEqual(im.size, (bs.ASTRO_W, bs.ASTRO_H))
            left, right = im.getpixel((100, 400)), im.getpixel((1000, 400))
        self.assertGreater(left[0], 150)                    # before, left of the divider at 25%
        self.assertGreater(right[2], 150)                   # after, right of it
        probe = subprocess.run(["ffprobe", "-v", "error", "-count_frames", "-show_entries", "stream=width,height,nb_read_frames",
                                "-of", "csv=p=0", str(self.assets / "stable.mp4")], capture_output=True, text=True).stdout.strip()
        self.assertEqual(probe, f"{bs.ASTRO_W},{bs.ASTRO_H * 2},2")      # the two versions stacked, two frames
        self.assertEqual(d["profiles"][0]["id"], "p5-marketplace-4k")
        self.assertIn("composite", d["passes"])
        self.assertIsNone(d["gate"])
        # a second sync with another selection removes what the first wrote, and nothing else
        self.inputs["astro"]["pairs"] = "nothing-matches"
        d2 = bs.sync_astro(self.inputs, self.assets)["data"]
        self.assertEqual((d2["scenes"], d2["files"]), ([], {}))
        self.assertEqual(sorted(f.name for f in self.assets.iterdir()), ["mine.txt"])

    def test_refusals(self):
        with self.assertRaises(SystemExit):
            bs.sync_astro(self.inputs, bs.REPO / "public" / "x")
        with self.assertRaises(SystemExit):
            bs.sync_astro(self.inputs, self.tmp / "loose")          # no public/ to find the site from
        self.assertFalse((bs.REPO / "public").exists())


if __name__ == "__main__":
    unittest.main()
