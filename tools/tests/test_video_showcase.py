import contextlib
import io
import json
import math
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from fractions import Fraction
from html.parser import HTMLParser
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import numpy as np  # noqa: E402
from PIL import Image  # noqa: E402

import video_showcase as vs  # noqa: E402


def find(name):
    try:
        return vs.tool(name)
    except SystemExit:
        return None


FFMPEG, FFPROBE, NODE = find("ffmpeg"), find("ffprobe"), shutil.which("node")
HAVE_FF = bool(FFMPEG and FFPROBE)
BITS = 6


class Tags(HTMLParser):
    def __init__(self):
        super().__init__()
        self.stack, self.errors, self.srcs, self.ids, self.videos = [], [], [], [], []

    void = {"meta", "img", "br", "link", "input", "source"}

    def handle_starttag(self, t, a):
        a = dict(a)
        self.srcs += [a[k] for k in ("src", "href", "poster") if k in a]
        if "id" in a:
            self.ids.append(a["id"])
        if t == "video":
            self.videos.append(a)
        if t not in self.void:
            self.stack.append(t)

    def handle_endtag(self, t):
        if not self.stack or self.stack.pop() != t:
            self.errors.append(t)


def parse(text):
    p = Tags()
    p.feed(text)
    return p


# Synthetic frames only. Frame i carries i as six black/white blocks across the top band,
# so a decoded frame says which source frame it is, whatever the scaling or codec did.
def frame(i, w, h, shade):
    im = np.full((h, w, 3), shade, np.uint8)
    im[h // 2:, :, 1] = np.linspace(40, 200, w, dtype=np.uint8)
    im[h // 2:, (i * 7) % w:(i * 7) % w + 6, :] = 250
    for j in range(BITS):
        im[:h // 3, (j + 1) * w // 8:(j + 2) * w // 8] = 235 if i >> j & 1 else 16
    return Image.fromarray(im)


def burst(folder, n, w, h, shade, name="frame_{:04d}.png", first=0):
    folder.mkdir(parents=True)
    files = []
    for i in range(n):
        files.append(folder / name.format(first + i))
        frame(first + i, w, h, shade).save(files[-1])
    return files


def marker(g):
    h, w = g.shape
    return sum(1 << j for j in range(BITS)
               if g[h // 12:h // 4, (2 * j + 3) * w // 16 - w // 40:(2 * j + 3) * w // 16 + w // 40].mean() > 128)


def sh(*cmd):
    r = subprocess.run([str(c) for c in cmd], capture_output=True)
    if r.returncode:
        raise AssertionError(r.stderr.decode()[-1500:])
    return r.stdout


def gray(path, w, h, *pre):
    raw = sh(FFMPEG, "-v", "error", *pre, "-f", "rawvideo", "-pix_fmt", "gray", "-")
    return np.frombuffer(raw, np.uint8).reshape(-1, h, w)


def markers(path, w, h):
    return [marker(g) for g in gray(path, w, h, "-i", path)]


def marker_at(path, w, h, t):
    """Marker of the frame on screen at time t: the last one whose container timestamp is <= t."""
    pts = [float(p["pts_time"]) for p in packets(path)]
    return markers(path, w, h)[max(k for k, p in enumerate(pts) if p <= t)]


def to_mp4(files, dst, fps=30):
    """A source clip with B-frames and an audio track, so the tool has both to remove."""
    with tempfile.TemporaryDirectory() as tmp:
        sh(FFMPEG, "-v", "error", "-y", "-framerate", fps, "-i", vs.link_frames(files, Path(tmp)),
           "-f", "lavfi", "-i", f"sine=frequency=440:duration={len(files) / fps:.4f}",
           "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "12", "-bf", "2", "-g", "30", "-c:a", "aac", dst)
    return dst


def packets(path):
    out = sh(FFPROBE, "-v", "error", "-select_streams", "v:0", "-show_entries", "packet=pts_time,flags", "-of", "json", path)
    return json.loads(out)["packets"]


def quiet(fn, *a, **k):
    """Runs fn, returning (result, what it printed to stderr)."""
    err = io.StringIO()
    with contextlib.redirect_stderr(err):
        r = fn(*a, **k)
    return r, err.getvalue()


# The page's sync math, mirrored in Python. The same cases run against the page's own JS under node.
def timeOf(i, fps):
    return (i + 0.5) / fps


def frameOf(t, fps, n):
    return max(0, min(n - 1, math.floor(t * fps + 1e-6)))


def wrapFrame(i, n):
    return i % n


def wrapTime(t, dur):
    return t % dur if dur > 0 else t


def drift(tA, tB, dur=None):
    d = tB - tA
    if dur and dur > 0:
        d = d - dur if d > dur / 2 else d + dur if d < -dur / 2 else d
    return d


def needsResync(tA, tB, fps, dur=None):
    return abs(drift(tA, tB, dur)) > 0.5 / fps


def wrapped(prev, now, dur):
    return dur > 0 and prev - now > dur / 2


MIRROR = {f.__name__: f for f in (timeOf, frameOf, wrapFrame, wrapTime, drift, needsResync, wrapped)}


def sync_cases():
    c = []
    for fps, n in ((30, 24), (60, 600), (24, 1), (29.97002997, 90), (0.5, 3)):
        dur = n / fps
        for i in sorted({0, min(1, n - 1), n // 2, n - 1}):
            c.append(("frameOf", [timeOf(i, fps), fps, n], i))            # round trip at the frame centre
            c.append(("frameOf", [i / fps, fps, n], i))                   # frame start belongs to the frame
            c.append(("frameOf", [(i + 0.999) / fps, fps, n], i))
        c += [("frameOf", [-1, fps, n], 0), ("frameOf", [dur + 5, fps, n], n - 1),
              ("wrapFrame", [-1, n], n - 1), ("wrapFrame", [n, n], 0), ("wrapFrame", [n + 10, n], 10 % n),
              ("timeOf", [0, fps], 0.5 / fps), ("timeOf", [n - 1, fps], dur - 0.5 / fps)]
        f = 1 / fps
        c += [("needsResync", [1.0, 1.0, fps, None], False),
              ("needsResync", [1.0, 1.0 + 0.49 * f, fps, None], False),   # under half a frame: leave alone
              ("needsResync", [1.0, 1.0 + 0.51 * f, fps, None], True),    # over half a frame: resync
              ("needsResync", [1.0, 1.0 - 0.51 * f, fps, None], True)]
        if n >= 4:
            c += [("drift", [0.2 * f, dur - 0.2 * f, dur], -0.4 * f),     # follower just behind the loop wrap
                  ("drift", [dur - 0.2 * f, 0.2 * f, dur], 0.4 * f),      # follower just past it
                  ("needsResync", [0.2 * f, dur - 0.2 * f, fps, dur], False),
                  ("needsResync", [0.2 * f, dur - 0.2 * f, fps, None], True),   # same times, no wrap awareness
                  ("needsResync", [0.4 * f, dur - 0.4 * f, fps, dur], True),
                  ("wrapped", [dur - f, 0.0, dur], True), ("wrapped", [f, 2 * f, dur], False),
                  ("wrapped", [2 * f, f, dur], False),
                  ("wrapTime", [dur + 0.25 * f, dur], 0.25 * f), ("wrapTime", [-0.25 * f, dur], dur - 0.25 * f)]
    return c


def same(got, want):
    if isinstance(want, bool) or isinstance(got, bool):
        return got is want
    return abs(got - want) < 1e-9


NODE_PURE = """
const cases = JSON.parse(process.argv[2]); let bad = [];
const fns = {timeOf, frameOf, wrapFrame, wrapTime, drift, needsResync, wrapped};
for (const [name, args, want] of cases) {
  const got = fns[name](...args.map(x => x === null ? undefined : x));
  const ok = typeof want === 'boolean' ? got === want : Math.abs(got - want) < 1e-9;
  if (!ok) bad.push([name, args, want, got]);
}
if (bad.length) { console.error(JSON.stringify(bad)); process.exit(1); }
console.log(cases.length);
"""

# A minimal stand-in for the DOM, enough to run the page script and drive one scene.
NODE_DOM = r"""
const assert = require('assert'), fs = require('fs');
class El {
  constructor(tag) { this.tagName = tag; this.dataset = {}; this.h = {}; this.attrs = {}; this.kids = {}; this.css = {};
    this.cls = new Set(); this.textContent = ''; this.value = '0'; this.scene = null;
    this.style = { setProperty: (k, v) => { this.css[k] = v; } };
    this.classList = { add: c => this.cls.add(c), remove: c => this.cls.delete(c), contains: c => this.cls.has(c) }; }
  addEventListener(t, f) { (this.h[t] = this.h[t] || []).push(f); }
  fire(t, e) { const ev = Object.assign({ type: t, target: this, prevented: false, preventDefault() { this.prevented = true; } }, e || {});
    (this.h[t] || []).forEach(f => f(ev)); return ev; }
  setAttribute(k, v) { this.attrs[k] = String(v); }
  querySelector(s) { return this.kids[s] || null; }
  closest() { return this.scene; }
  focus() {} setPointerCapture() {} getBoundingClientRect() { return { left: 0, width: 200 }; }
}
class Vid extends El {
  constructor() { super('VIDEO'); this.t = 0; this.paused = true; this.seeking = false; this.readyState = 4; this.playbackRate = 1; this.seeks = 0; this.cb = null; }
  get currentTime() { return this.t; }
  set currentTime(v) { this.t = v; this.seeks++; this.seeking = true; }
  done() { if (this.seeking) { this.seeking = false; this.fire('seeked'); } }
  play() { this.paused = false; return Promise.resolve(); }
  pause() { this.paused = true; }
  requestVideoFrameCallback(f) { this.cb = f; }
}
const sc = new El('SECTION'); sc.dataset = { fps: '30', frames: '24', autoplay: '0' }; sc.scene = sc;
const a = new Vid(), b = new Vid(), names = ['.vs-stage', '.vs-play', '.vs-slow', '.vs-prev', '.vs-next', '.vs-scrub', '.vs-count', '.vs-sync'];
sc.kids = { '.vs-a': a, '.vs-b': b };
for (const s of names) { sc.kids[s] = new El(s === '.vs-scrub' ? 'INPUT' : s === '.vs-stage' ? 'DIV' : 'BUTTON'); sc.kids[s].scene = sc; }
const stage = sc.kids['.vs-stage'], count = sc.kids['.vs-count'], sync = sc.kids['.vs-sync'], scrub = sc.kids['.vs-scrub'];
const doc = new El('#document'); doc.activeElement = null; doc.querySelectorAll = () => [sc];
let io = null, now = 1000;
global.window = global; global.document = doc;
Object.defineProperty(global, 'performance', { value: { now: () => now }, configurable: true });
global.IntersectionObserver = class { constructor(f) { io = f; } observe() {} };
eval(fs.readFileSync(process.argv[2], 'utf8'));
const api = sc.vsApi, st = api.state, fps = 30, dur = 24 / fps, C = i => (i + 0.5) / fps;
const near = (x, y, m) => assert(Math.abs(x - y) < 1e-9, (m || '') + ': ' + x + ' vs ' + y);
const settle = () => { a.done(); b.done(); };
const frameTick = () => { const f = a.cb; a.cb = null; f(); };
const press = (key, extra) => doc.fire('keydown', Object.assign({ key, target: stage }, extra || {}));

assert(api, 'scene initialised');
assert.strictEqual(count.textContent, 'frame 1 / 24');
assert.strictEqual(stage.css['--p'], '50%');
// nothing on screen yet: keys are not taken
assert.strictEqual(press(' ').prevented, false); assert.strictEqual(st.playing, false);
io([{ isIntersecting: true, intersectionRatio: 1 }]);
a.fire('loadedmetadata'); b.fire('loadedmetadata'); settle();
near(a.t, C(0)); near(b.t, C(0));

// play starts both; in step, no resync
assert.strictEqual(press(' ').prevented, true);
assert(st.playing && !a.paused && !b.paused && a.cb, 'both playing');
a.t = b.t = 0.5; frameTick();
assert.strictEqual(st.resyncs, 0); assert.strictEqual(count.textContent, 'frame 16 / 24');
// under half a frame of drift: left alone
const seeks = b.seeks; b.t = 0.5 - 0.4 / fps; frameTick(); assert.strictEqual(st.resyncs, 0); assert.strictEqual(b.seeks, seeks);
assert.strictEqual(sc.dataset.drift, '-13.3');
// two frames behind: follower is re-seeked to the master
now += 1000; b.t = 0.5 - 2 / fps; frameTick();
assert.strictEqual(st.resyncs, 1); near(b.t, 0.5); assert(b.seeking); assert(!a.seeking, 'master is never seeked by a resync');
// while that seek runs, no second seek; after it, the 250 ms spacing holds
b.t = 0.4; frameTick(); assert.strictEqual(st.resyncs, 1);
now += 40; b.seeking = false; b.fire('seeked'); assert(st.lead > 0.019 && st.lead < 0.021, 'seek latency measured: ' + st.lead);
now += 10; b.t = 0.4; frameTick(); assert.strictEqual(st.resyncs, 1, 'cooldown');
now += 300; frameTick(); assert.strictEqual(st.resyncs, 2); near(b.t, 0.5 + st.lead, 'aims ahead by the measured latency'); b.done();
// loop wrap: master back at the start, follower still at the end. Within half a frame across the wrap: fine.
now += 1000; a.t = 0.7; b.t = 0.7; frameTick();
a.t = 0.2 / fps; b.t = dur - 0.2 / fps; frameTick(); assert.strictEqual(st.resyncs, 2);
// wrap with real drift: re-aligned at once, cooldown or not
a.t = 0.7; b.t = 0.7; frameTick(); now += 300; b.t = 0.6; frameTick(); assert.strictEqual(st.resyncs, 3); b.done(); b.t = 0.7;
now += 5; a.t = 0.01; b.t = dur - 0.03; frameTick(); assert.strictEqual(st.resyncs, 4, 'forced at the wrap'); b.done();
// master seeked (the loop's own seek) while the follower lags: re-aligned
now += 5; a.t = 0.1; b.t = 0.3; a.fire('seeked'); assert.strictEqual(st.resyncs, 5); b.done();
// slow motion sets both rates
press('s'); assert.strictEqual(a.playbackRate, 0.5); assert.strictEqual(b.playbackRate, 0.5);
press('S'); assert.strictEqual(a.playbackRate, 1); assert.strictEqual(b.playbackRate, 1);

// pause snaps both to the same frame centre
a.t = 0.3401; b.t = 0.3455; press(' ');
assert(!st.playing && a.paused && b.paused); near(a.t, C(10)); near(b.t, C(10)); settle();
assert.strictEqual(sc.dataset.drift, '0.0'); assert.strictEqual(count.textContent, 'frame 11 / 24');
const r = st.resyncs;
// stepping: one frame, ten frames, wrap, first frame
press('ArrowRight'); near(a.t, C(11)); near(b.t, C(11)); settle();
press('ArrowLeft'); press('ArrowLeft'); near(a.t, C(9)); near(b.t, C(9)); settle();
press('ArrowRight', { shiftKey: true }); near(a.t, C(19)); settle();
press('ArrowRight', { shiftKey: true }); near(a.t, C(5), 'wraps forward'); near(b.t, C(5)); settle();
press('ArrowLeft', { shiftKey: true }); near(a.t, C(19), 'wraps back'); settle();
press('Home'); near(a.t, C(0)); near(b.t, C(0)); settle(); assert.strictEqual(count.textContent, 'frame 1 / 24');
assert.strictEqual(st.resyncs, r, 'stepping is not a resync');
// stepping while playing pauses first
press(' '); assert(st.playing); a.t = b.t = C(3) + 0.004; press('ArrowRight');
assert(!st.playing && a.paused && b.paused); near(a.t, C(4)); near(b.t, C(4)); settle();
// buttons and scrub bar
sc.kids['.vs-next'].fire('click'); near(a.t, C(5)); settle();
sc.kids['.vs-prev'].fire('click'); near(b.t, C(4)); settle();
scrub.value = '17'; scrub.fire('input'); near(a.t, C(17)); near(b.t, C(17)); settle(); assert.strictEqual(count.textContent, 'frame 18 / 24');
sc.kids['.vs-slow'].fire('click'); assert.strictEqual(sc.kids['.vs-slow'].attrs['aria-pressed'], 'true'); sc.kids['.vs-slow'].fire('click');
// wipe keys and drag
press('1'); assert.strictEqual(stage.css['--p'], '100%'); press('3'); assert.strictEqual(stage.css['--p'], '0%');
press(']'); assert.strictEqual(stage.css['--p'], '2%'); press('['); press('['); assert.strictEqual(stage.css['--p'], '0%');
press('2'); assert.strictEqual(stage.css['--p'], '50%');
stage.fire('pointerdown', { clientX: 50, pointerId: 1 }); assert.strictEqual(stage.css['--p'], '25%');
stage.fire('pointermove', { clientX: 150 }); assert.strictEqual(stage.css['--p'], '75%');
stage.fire('pointerup'); stage.fire('pointermove', { clientX: 10 }); assert.strictEqual(stage.css['--p'], '75%');
// keys are left alone in a text field, with a modifier, or for keys we do not use
const field = new El('INPUT');
assert.strictEqual(doc.fire('keydown', { key: ' ', target: field }).prevented, false); assert(!st.playing);
assert.strictEqual(press(' ', { metaKey: true }).prevented, false); assert(!st.playing);
assert.strictEqual(press('x').prevented, false);
// play waits until both sides can play
b.readyState = 1; press(' '); assert(st.playing && a.paused && b.paused, 'held until ready'); assert(sc.cls.has('vs-wait'));
b.readyState = 4; b.fire('canplay'); assert(!a.paused && !b.paused); assert(!sc.cls.has('vs-wait'));
// a buffer underrun on one side stops both, and they restart together, aligned
a.t = 0.5; b.t = 0.5; b.readyState = 2; b.fire('waiting'); assert(st.playing && a.paused && b.paused);
b.t = 0.45; b.readyState = 4; b.fire('canplay'); near(b.t, 0.5); assert(a.paused, 'not started before the follower lands');
b.done(); assert(!a.paused && !b.paused);
// scrolled out of view: paused; back in view: resumes
io([{ isIntersecting: false, intersectionRatio: 0 }]); assert(!st.playing && a.paused && b.paused); settle();
assert.strictEqual(press(' ').prevented, false, 'no keys for an off-screen scene');
io([{ isIntersecting: true, intersectionRatio: 0.6 }]); assert(st.playing && !a.paused && !b.paused);
press(' '); settle(); io([{ isIntersecting: false, intersectionRatio: 0 }]); io([{ isIntersecting: true, intersectionRatio: 1 }]);
assert(!st.playing, 'a user pause is not undone by scrolling');
console.log('ok');
"""


def page_js(text):
    return text.split("<script>", 1)[1].split("</script>", 1)[0]


class PureTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.t = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_natural_sort(self):
        names = ["frame_10.png", "frame_2.png", "Frame_1.png", "frame_02b.png", "a9.png", "a10.png"]
        self.assertEqual(sorted(names, key=vs.natural_key),
                         ["a9.png", "a10.png", "Frame_1.png", "frame_2.png", "frame_02b.png", "frame_10.png"])

    def test_input_kinds(self):
        d = self.t / "shots"
        d.mkdir()
        for n in ("f_10.png", "f_2.png", "f_1.PNG", "notes.txt", "g_3.jpg"):
            (d / n).touch()
        (self.t / "clip.MP4").touch()
        (self.t / "odd [1].mov").touch()
        r = vs.resolve_input(str(d))
        self.assertEqual((r["kind"], [f.name for f in r["files"]]), ("frames", ["f_1.PNG", "f_2.png", "f_10.png", "g_3.jpg"]))
        r = vs.resolve_input("shots/f_*.png", self.t)
        self.assertEqual([f.name for f in r["files"]], ["f_2.png", "f_10.png"])
        r = vs.resolve_input(["shots/f_10.png", "shots/f_2.png"], self.t)
        self.assertEqual([f.name for f in r["files"]], ["f_10.png", "f_2.png"])  # a list keeps its order
        self.assertEqual(vs.resolve_input("clip.MP4", self.t), {"kind": "video", "path": self.t / "clip.MP4"})
        self.assertEqual(vs.resolve_input("odd [1].mov", self.t)["kind"], "video")  # a real file wins over glob syntax
        self.assertEqual(len(vs.resolve_input(str(d / "g_3.jpg"))["files"]), 1)
        for bad in ("missing.mp4", "shots/*.gif", "shots/notes.txt", ["shots/notes.txt"], ["shots/nope.png"], [], "", 7):
            with self.assertRaises(SystemExit, msg=repr(bad)):
                vs.resolve_input(bad, self.t)
        (self.t / "empty").mkdir()
        with self.assertRaises(SystemExit):
            vs.resolve_input("empty", self.t)

    def test_mixed_burst_refused(self):
        files = [self.t / "a.png", self.t / "b.jpg"]
        for f in files:
            f.touch()
        with self.assertRaises(SystemExit):
            vs.link_frames(files, self.t)

    def test_link_frames_any_names(self):
        (self.t / "in").mkdir()
        (self.t / "tmp").mkdir()
        files = [self.t / "in" / n for n in ("it's 100% [b].jpeg", "a b.jpg")]
        for k, f in enumerate(files):
            f.write_text(str(k))
        pat = vs.link_frames(files, self.t / "tmp")
        self.assertEqual(Path(pat).name, "%06d.jpg")
        self.assertEqual([(self.t / "tmp" / f"{k:06d}.jpg").read_text() for k in range(2)], ["0", "1"])

    def test_spec_validation(self):
        ok = {"scenes": [{"before": "a", "after": ["b.png"]}]}
        vs.validate(ok)
        vs.validate({"fps": "30000/1001", "crf": 20, "height": 720, "gop": 15,
                     "scenes": [{"before": "a", "after": "b", "fps": 59.94, "start": 0, "frames": 1}]})
        bad = [[], {}, {"scenes": []}, {"scenes": "x"}, {"scenes": [[]]},
               {"scenes": [{"before": "a"}]}, {"scenes": [{"before": "a", "after": ""}]},
               {"scenes": [{"before": "a", "after": []}]}, {"scenes": [{"before": "a", "after": [1]}]},
               dict(ok, fps=0), dict(ok, fps="fast"), dict(ok, fps=-30), dict(ok, fps=True), dict(ok, crf=52),
               dict(ok, crf="18"), dict(ok, height=1), dict(ok, height=720.5), dict(ok, gop=0),
               {"scenes": [{"before": "a", "after": "b", "start": -1}]},
               {"scenes": [{"before": "a", "after": "b", "frames": 0}]},
               {"scenes": [{"before": "a", "after": "b", "frames": True}]},
               {"scenes": [{"before": "a", "after": "b", "fps": "1/0"}]}]
        for spec in bad:
            with self.assertRaises(SystemExit, msg=repr(spec)):
                vs.validate(spec)

    def test_refuses_repo(self):
        spec = {"out": str(vs.REPO / "tmp-video"), "scenes": [{"before": "a.mp4", "after": "b.mp4"}]}
        with self.assertRaises(SystemExit) as cm:
            vs.build(spec)
        self.assertIn("refusing", str(cm.exception))
        self.assertFalse((vs.REPO / "tmp-video").exists())
        with self.assertRaises(SystemExit):
            vs.check_out(vs.REPO)
        with self.assertRaises(SystemExit):
            vs.build({"scenes": [{"before": "a.mp4", "after": "b.mp4"}]})  # no out at all
        self.assertEqual(vs.check_out(self.t / "x"), (self.t / "x").resolve())

    def test_ffmpeg_missing(self):
        with mock.patch.object(vs.shutil, "which", return_value=None), mock.patch.object(vs, "TOOL_DIRS", [str(self.t)]):
            with self.assertRaises(SystemExit) as cm:
                vs.tool("ffmpeg")
            self.assertIn("ffmpeg not found", str(cm.exception))
            with self.assertRaises(SystemExit):
                vs.build({"out": str(self.t / "o"), "scenes": [{"before": "a.mp4", "after": "b.mp4"}]})
            (self.t / "ffprobe").touch()
            self.assertEqual(vs.tool("ffprobe"), str(self.t / "ffprobe"))
        self.assertFalse((self.t / "o").exists())

    def test_sizes_and_gop(self):
        self.assertEqual(vs.out_size((3840, 2160)), (3840, 2160))
        self.assertEqual(vs.out_size((3840, 2160), 1080), (1920, 1080))
        self.assertEqual(vs.out_size((1280, 720), 1080), (1280, 720))
        self.assertEqual(vs.out_size((163, 91)), (162, 90))
        self.assertEqual(vs.out_size((1000, 563), 281), (498, 280))
        self.assertEqual(vs.out_size((1, 1)), (2, 2))
        self.assertEqual(vs.gop_for(60, Fraction(30)), 1)
        self.assertEqual(vs.gop_for(61, Fraction(30)), 15)
        self.assertEqual(vs.gop_for(600, Fraction(60000, 1001)), 30)
        self.assertEqual(vs.gop_for(600, Fraction(1)), 1)
        self.assertEqual(vs.gop_for(20, Fraction(30), 4), 4)
        self.assertEqual(vs.parse_fps("29.97"), Fraction(2997, 100))
        self.assertEqual(vs.slug("Stable: Sun!", 2), "03-stable-sun")

    def test_sync_math_mirror(self):
        cases = sync_cases()
        self.assertGreater(len(cases), 100)
        for name, args, want in cases:
            self.assertTrue(same(MIRROR[name](*args), want), (name, args, want, MIRROR[name](*args)))
        # every time inside frame i maps back to i, and frame centres sit half a frame from both edges
        for fps, n in ((30, 24), (59.94, 500)):
            for i in range(n):
                for u in (0.0, 0.25, 0.5, 0.99):
                    self.assertEqual(frameOf((i + u) / fps, fps, n), i)
                self.assertFalse(needsResync(timeOf(i, fps), (i + 0.02) / fps, fps))

    def test_cli_usage_errors(self):
        for argv in ([], ["--before", "a.mp4"], ["--before", "a", "--after", "b"],
                     ["spec.json", "--before", "a"], ["spec.json", "--name", "x"]):
            with self.assertRaises(SystemExit, msg=argv), contextlib.redirect_stderr(io.StringIO()):
                vs.main(argv)


@unittest.skipUnless(HAVE_FF, "ffmpeg/ffprobe not found")
class BuildTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.t = t = Path(cls.tmp.name)
        cls.after = burst(t / "after", 16, 320, 180, 110)                     # 16 frames, 320x180
        cls.before = burst(t / "before it's", 20, 160, 90, 60, "shot {}.png")  # 20 frames, smaller, awkward names
        cls.odd = burst(t / "odd", 12, 163, 91, 90, "o{:02d}.jpg")            # odd size, jpg
        cls.a_mp4 = to_mp4(cls.after, t / "a.mp4")
        cls.b_mp4 = to_mp4(sorted(cls.before, key=lambda f: vs.natural_key(f.name)), t / "b clip.mp4")
        cls.spec = {"title": "T <x>", "subtitle": "s & s", "out": str(t / "out"), "fragment": True,
                    "scenes": [{"name": "Bursts", "note": "n", "before": "before it's", "after": "after"},
                               {"name": "Clips", "before": "b clip.mp4", "after": "a.mp4",
                                "before_label": "Old <b>", "after_label": "New"}]}
        (cls.page, cls.log) = quiet(vs.build, cls.spec, base=t)
        cls.out = cls.page.parent
        cls.man = json.loads((cls.out / "manifest.json").read_text())

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def build(self, name, scene, **spec):
        spec = dict({"out": str(self.t / name), "scenes": [scene]}, **spec)
        page, log = quiet(vs.build, spec, base=self.t)
        man = json.loads((page.parent / "manifest.json").read_text())
        return page.parent, man["scenes"][0], log

    def check_pair(self, out, s, n, size, fps="30/1", shown=None):
        """Both sides: n frames, same even size, yuv420p, no audio, no B-frames, constant fps, right frames."""
        self.assertEqual((s["frames"], s["width"], s["height"]), (n, *size))
        self.assertAlmostEqual(s["duration"], n / Fraction(fps))
        probes = []
        for side in ("before", "after"):
            f = out / s["files"][side][0]
            self.assertTrue(f.exists(), f)
            v = vs.probe(f, count=True)
            probes.append((int(v["nb_read_frames"]), v["width"], v["height"]))
            self.assertEqual(probes[-1], (n, *size), side)
            self.assertEqual((v["width"] % 2, v["height"] % 2), (0, 0))
            self.assertEqual((v["codec_name"], v["pix_fmt"], v["has_b_frames"], v["audio"]), ("h264", "yuv420p", 0, 0), side)
            self.assertEqual((v["r_frame_rate"], v["avg_frame_rate"]), (fps, fps), side)
            pk = packets(f)
            pts = [float(p["pts_time"]) for p in pk]
            self.assertEqual(len(pk), n)
            self.assertEqual(pts, sorted(pts))                       # no reordering: decode order is display order
            for k, p in enumerate(pts):
                self.assertAlmostEqual(p, k / Fraction(fps), places=3, msg=side)
            self.assertEqual(markers(f, *size), list(shown if shown is not None else range(n)), side)
            self.assertTrue((out / s["posters"][side]).exists())
        self.assertEqual(probes[0], probes[1])
        return [packets(out / s["files"][side][0]) for side in ("before", "after")]

    def test_synthetic_sources(self):
        self.assertEqual(marker(np.asarray(frame(37, 320, 180, 90).convert("L"))), 37)
        self.assertEqual(marker(np.asarray(frame(21, 163, 91, 90).convert("L"))), 21)
        v = vs.probe(self.a_mp4)
        self.assertEqual((v["audio"], v["has_b_frames"] > 0), (1, True))  # the tool must strip both

    def test_two_bursts(self):
        s = self.man["scenes"][0]
        pk = self.check_pair(self.out, s, 16, (320, 180))
        self.assertTrue(all("K" in p["flags"] for side in pk for p in side))  # short loop: every frame keyed
        self.assertEqual((s["source_frames"], s["truncated"], s["gop"]), ({"before": 20, "after": 16}, ["before"], 1))
        self.assertEqual(s["inputs"], {"before": "frames", "after": "frames"})
        self.assertIn("before cut to 16", self.log)

    def test_two_videos(self):
        s = self.man["scenes"][1]
        self.check_pair(self.out, s, 16, (320, 180))
        self.assertEqual((s["truncated"], s["inputs"]), (["before"], {"before": "video", "after": "video"}))
        self.assertEqual((s["before_label"], s["after_label"]), ("Old <b>", "New"))

    def test_mixed_list_and_video(self):
        out, s, log = self.build("mix1", {"before": [str(f) for f in self.odd], "after": "a.mp4"})
        self.check_pair(out, s, 12, (320, 180))
        self.assertEqual(s["truncated"], ["after"])
        self.assertIn("after cut to 12", log)

    def test_mixed_video_and_glob_odd_size(self):
        out, s, _ = self.build("mix2", {"before": "b clip.mp4", "after": "odd/o*.jpg"})
        self.check_pair(out, s, 12, (162, 90))
        self.assertEqual(s["source_frames"], {"before": 20, "after": 12})

    def test_trim(self):
        out, s, log = self.build("trim", {"before": "b clip.mp4", "after": "after", "start": 3, "frames": 8})
        self.check_pair(out, s, 8, (320, 180), shown=range(3, 11))
        self.assertEqual((s["truncated"], log), ([], ""))  # both sides had enough: nothing to report
        out, s, _ = self.build("trim2", {"before": "before it's", "after": "a.mp4", "start": 10, "frames": 50})
        self.check_pair(out, s, 6, (320, 180), shown=range(10, 16))
        self.assertEqual(s["truncated"], ["before"])
        with self.assertRaises(SystemExit):
            self.build("trim3", {"before": "before it's", "after": "after", "start": 16})

    def test_height_fps_gop(self):
        out, s, _ = self.build("small", {"before": "before it's", "after": "after", "fps": 24}, height=90, gop=4)
        pk = self.check_pair(out, s, 16, (160, 90), fps="24/1")
        for side in pk:
            self.assertEqual([k for k, p in enumerate(side) if "K" in p["flags"]], [0, 4, 8, 12])
        self.assertEqual((s["fps"], s["gop"]), (24.0, 4))

    def test_video_resampled_by_time(self):
        out, s, log = self.build("half", {"before": "b clip.mp4", "after": "a.mp4"}, fps=15)
        self.assertEqual((s["frames"], s["source_frames"]), (8, {"before": 10, "after": 8}))
        self.assertIn("resampled", log)
        sides = [markers(out / s["files"][t][0], 320, 180) for t in ("before", "after")]
        self.assertEqual(sides[0], sides[1])                            # still the same source frame on both sides
        self.assertEqual({y - x for x, y in zip(sides[0], sides[0][1:])}, {2})
        for t in ("before", "after"):
            v = vs.probe(out / s["files"][t][0], count=True)
            self.assertEqual((v["nb_read_frames"], v["r_frame_rate"], v["avg_frame_rate"]), ("8", "15/1", "15/1"))

    def test_seek_lands_on_frame(self):
        # the page seeks to frame centres (i + 0.5) / fps; by the files' own timestamps that is frame i on both sides
        for s in self.man["scenes"]:
            for side in ("before", "after"):
                f = self.out / s["files"][side][0]
                for i in (0, 1, 7, 15):
                    self.assertEqual(marker_at(f, 320, 180, timeOf(i, s["fps"])), i, (s["id"], side, i))

    def test_verify_fails_loudly(self):
        f = self.out / self.man["scenes"][0]["files"]["after"][0]
        self.assertEqual(vs.verify(f, 16, (320, 180), Fraction(30)), (16, 320, 180))
        for n, size, fps in ((15, (320, 180), 30), (16, (320, 182), 30), (16, (320, 180), 25)):
            with self.assertRaises(SystemExit, msg=(n, size, fps)):
                vs.verify(f, n, size, Fraction(fps))
        for src, why in ((self.a_mp4, "audio"), (self.t / "after" / "frame_0000.png", "pix_fmt")):
            v = vs.probe(src, count=True)
            with self.assertRaises(SystemExit, msg=why):
                vs.verify(src, int(v["nb_read_frames"]), (v["width"], v["height"]), Fraction(v["r_frame_rate"]))

    def test_manifest(self):
        self.assertEqual((self.man["title"], self.man["page"], self.man["fragment"]), ("T <x>", "index.html", "fragment.html"))
        self.assertEqual([s["id"] for s in self.man["scenes"]], ["01-bursts", "02-clips"])
        for s in self.man["scenes"]:
            self.assertEqual({k: s[k] for k in ("frames", "fps", "width", "height", "rate")},
                             {"frames": 16, "fps": 30.0, "width": 320, "height": 180, "rate": "30"})
            self.assertAlmostEqual(s["duration"], 16 / 30)
            self.assertEqual(s["files"], {t: [f"video/{s['id']}-{t}.mp4"] for t in ("before", "after")})

    def test_html(self):
        text = self.page.read_text()
        p = parse(text)
        self.assertEqual((p.errors, p.stack), ([], []))
        self.assertIn("T &lt;x&gt;", text)
        self.assertIn("Old &lt;b&gt;", text)
        self.assertIn("s &amp; s", text)
        self.assertNotIn("http://", text)
        self.assertNotIn("https://", text)
        self.assertNotIn("//cdn", text)
        self.assertEqual(len(p.srcs), 8)  # per scene: 2 sources + 2 posters
        for s in p.srcs:
            self.assertTrue((self.out / s).is_file(), s)
        self.assertEqual(len(p.videos), 4)
        for v in p.videos:
            for attr in ("muted", "loop", "playsinline"):
                self.assertIn(attr, v)
            self.assertEqual(v["preload"], "auto")
            self.assertNotIn("autoplay", v)
            self.assertNotIn("controls", v)
        for sid in ("01-bursts", "02-clips"):
            for part in ("", "-play", "-slow", "-prev", "-next", "-scrub", "-count", "-drift"):
                self.assertIn(sid + part, p.ids)
        self.assertEqual(len(p.ids), len(set(p.ids)))
        for need in ('data-fps="30"', 'data-frames="16"', "frame 1 / 16", 'max="15"', "aspect-ratio:320/180",
                     "clip-path:inset(0 0 0 var(--p))", "requestVideoFrameCallback", "requestAnimationFrame",
                     "timeupdate", "IntersectionObserver", "pointerdown", "playbackRate", "canplay", "waiting",
                     "stalled", "ratechange", "seeked", "ArrowLeft", "Home", "resyncs", "function frameOf(t,fps,n)",
                     "function timeOf(i,fps)", "function needsResync(tA,tB,fps,dur)"):
            self.assertIn(need, text, need)

    def test_fragment(self):
        text = (self.out / "fragment.html").read_text()
        p = parse(text)
        self.assertEqual((p.errors, p.stack), ([], []))
        self.assertIsNone(re.search(r"<(html|head|body|!doctype|title|meta)[\s>]", text, re.I))
        for need in ('<div class="vs">', "<style>", "<script>", 'id="01-bursts"', 'id="02-clips-scrub"'):
            self.assertIn(need, text)
        self.assertIn(text, self.page.read_text())          # the page is the shell around the same fragment
        for s in p.srcs:
            self.assertTrue((self.out / s).is_file(), s)
        self.assertNotIn("\nbody{", text)                    # nothing in it styles the host page
        self.assertNotIn("html{", text)
        moved = parse(vs.render_fragment(self.man["scenes"], prefix="clips/demo/"))
        self.assertTrue(moved.srcs and all(s.startswith("clips/demo/video/") for s in moved.srcs))

    def test_autoplay_flag(self):
        s = dict(self.man["scenes"][0])
        self.assertIn('data-autoplay="0"', vs.render_scene(s))
        self.assertIn('data-autoplay="1"', vs.render_scene(dict(s, autoplay=True)))

    @unittest.skipUnless(NODE, "node not on PATH: the page's JS was not run (the Python mirror of the sync math still is)")
    def test_node_sync_math(self):
        js = page_js(self.page.read_text())
        pure = js.split("/*vs-pure-begin*/", 1)[1].split("/*vs-pure-end*/", 1)[0]
        self.assertNotIn("document", pure)
        self.assertNotIn("window", pure)
        script = self.t / "pure.js"
        script.write_text(pure + NODE_PURE)
        cases = sync_cases()
        out = sh(NODE, script, json.dumps(cases))
        self.assertEqual(int(out), len(cases))

    @unittest.skipUnless(NODE, "node not on PATH: the page's JS was not run")
    def test_node_page_logic(self):
        # the whole page script against a stub DOM: sync, stepping, keys, readiness, visibility
        (self.t / "page.js").write_text(page_js(self.page.read_text()))
        (self.t / "dom.js").write_text(NODE_DOM)
        sh(NODE, "--check", self.t / "page.js")
        self.assertEqual(sh(NODE, self.t / "dom.js", self.t / "page.js").decode().strip(), "ok")

    def test_cli_pair(self):
        out = self.t / "cli pair"
        argv = ["--before", str(self.b_mp4), "--after", str(self.t / "after"), "--out", str(out), "--name", "Gate",
                "--title", "CLI", "--before-label", "Was", "--after-label", "Is", "--fps", "30", "--height", "90",
                "--crf", "24", "--frames", "10", "--fragment"]
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(io.StringIO()):
            vs.main(argv)
        self.assertEqual(Path(buf.getvalue().strip()), (out / "index.html").resolve())
        s = json.loads((out / "manifest.json").read_text())["scenes"][0]
        self.check_pair(out, s, 10, (160, 90))
        text = (out / "index.html").read_text()
        for need in ("<title>CLI</title>", ">Was<", ">Is<", ">Gate<", 'id="01-gate"'):
            self.assertIn(need, text)
        self.assertTrue((out / "fragment.html").exists())
        # several image paths on the command line (a shell-expanded glob) are a burst, in the order given
        out2 = self.t / "cli list"
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            vs.main(["--before", *map(str, self.odd[:5]), "--after", *map(str, self.after[:5]), "--out", str(out2)])
        s = json.loads((out2 / "manifest.json").read_text())["scenes"][0]
        self.check_pair(out2, s, 5, (320, 180))
        self.assertEqual((s["before_label"], s["after_label"]), ("Stock", "Remastered"))

    def test_cli_spec(self):
        spec = dict(self.spec, out=str(self.t / "unused"), scenes=self.spec["scenes"][:1])
        (self.t / "spec.json").write_text(json.dumps(spec))
        out = self.t / "cli spec"
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            vs.main([str(self.t / "spec.json"), "--out", str(out), "--fps", "60", "--after-label", "4K"])
        s = json.loads((out / "manifest.json").read_text())["scenes"][0]
        self.check_pair(out, s, 16, (320, 180), fps="60/1")  # paths resolved against the spec's folder
        self.assertEqual(s["after_label"], "4K")
        self.assertFalse((self.t / "unused").exists())
        with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
            vs.main([str(self.t / "spec.json"), "--out", str(vs.REPO / "tmp-video")])
        self.assertFalse((vs.REPO / "tmp-video").exists())

    def test_webm(self):
        if not vs.has_encoder("libvpx-vp9"):
            self.skipTest("this ffmpeg has no libvpx-vp9 encoder")
        out, s, _ = self.build("webm", {"before": "b clip.mp4", "after": "after", "frames": 12}, webm=True)
        self.check_pair(out, s, 12, (320, 180))
        for side in ("before", "after"):
            self.assertEqual(s["files"][side], [f"video/01-scene-{side}.mp4", f"video/01-scene-{side}.webm"])
            f = out / s["files"][side][1]
            v = vs.probe(f, count=True)
            self.assertEqual((v["codec_name"], v["nb_read_frames"], v["width"], v["height"], v["pix_fmt"], v["audio"]),
                             ("vp9", "12", 320, 180, "yuv420p", 0))
            self.assertEqual(markers(f, 320, 180), list(range(12)))
        text = (out / "index.html").read_text()
        p = parse(text)
        self.assertEqual((p.errors, p.stack), ([], []))
        self.assertEqual(text.count('type="video/webm"'), 2)
        self.assertLess(text.index('type="video/mp4"'), text.index('type="video/webm"'))
        for src in p.srcs:
            self.assertTrue((out / src).is_file(), src)

    def test_no_encoder_no_webm(self):
        with mock.patch.object(vs, "has_encoder", return_value=False):
            with self.assertRaises(SystemExit) as cm:
                self.build("nowebm", {"before": "after", "after": "after"}, webm=True)
        self.assertIn("libvpx-vp9", str(cm.exception))


if __name__ == "__main__":
    unittest.main()
