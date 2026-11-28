"""The studio page driven in a real browser: filters, sliders, staged diff, preset export, the critic view.

    python3 -m unittest tools/tests/test_studio_browser.py

Headless Chrome (or Chromium, Edge, Brave; $NXREMIX_CHROME names another) loads the page from a studio server started on
a stand-in recipe and work folder (test_studio.make_world), and the test clicks, types and drags through the DevTools
protocol, then checks both the page and the files the studio wrote. Standard library only: the DevTools connection is
a small WebSocket client below. Skipped where no such browser is installed. No game, no real work folder; the browser
gets its own empty profile in the temporary folder and is closed at the end.
"""
import base64, json, os, shutil, socket, struct, subprocess, sys, tempfile, threading, time, unittest, urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(REPO / 'tools/tests'), str(REPO / 'tools/studio'), str(REPO / 'tools/metal_replay')]
import model                                                     # noqa: E402
import server                                                    # noqa: E402
import test_studio as world                                      # noqa: E402

BROWSERS = ('/Applications/Google Chrome.app/Contents/MacOS/Google Chrome', '/Applications/Chromium.app/Contents/MacOS/Chromium',
            '/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge', '/Applications/Brave Browser.app/Contents/MacOS/Brave Browser')


def find_browser():
    for c in (os.environ.get('NXREMIX_CHROME'), *BROWSERS, shutil.which('chromium'), shutil.which('google-chrome'), shutil.which('chromium-browser')):
        if c and Path(c).is_file(): return c
    return None


class DevTools:
    """One page of a headless browser, over the DevTools protocol."""

    def __init__(self, exe, profile: Path):
        self.proc = subprocess.Popen([exe, '--headless=new', '--remote-debugging-port=0', f'--user-data-dir={profile}', '--no-first-run', '--no-default-browser-check',
                                      '--disable-gpu', '--disable-extensions', '--disable-background-networking', '--window-size=1600,1000', 'about:blank'],
                                     stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
        port, deadline = None, time.time() + 30
        while time.time() < deadline and port is None:
            line = self.proc.stderr.readline()
            if not line and self.proc.poll() is not None: break
            if 'DevTools listening on ws://' in line: port = int(line.split('ws://')[1].split('/')[0].rsplit(':', 1)[1])
        if port is None: self.close(); raise unittest.SkipTest('the browser did not open a DevTools port')
        threading.Thread(target=lambda: [None for _ in self.proc.stderr], daemon=True).start()        # keep its stderr drained
        page = None
        for _ in range(100):
            with urllib.request.urlopen(f'http://127.0.0.1:{port}/json/list', timeout=5) as r:
                page = next((t for t in json.loads(r.read()) if t.get('type') == 'page'), None)
            if page: break
            time.sleep(0.1)
        if not page: self.close(); raise unittest.SkipTest('the browser has no page')
        path = page['webSocketDebuggerUrl'].split(f':{port}', 1)[1]
        self.sock = socket.create_connection(('127.0.0.1', port), timeout=30)
        key = base64.b64encode(os.urandom(16)).decode()
        self.sock.sendall(f'GET {path} HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n'.encode())
        head = b''
        while b'\r\n\r\n' not in head: head += self.sock.recv(1)
        if b' 101 ' not in head.split(b'\r\n')[0]: self.close(); raise unittest.SkipTest('the DevTools socket refused the connection')
        self.n, self.errors = 0, []
        self.call('Runtime.enable'); self.call('Page.enable')

    def _send(self, text: str):
        data, mask = text.encode(), os.urandom(4)
        n = len(data)
        head = bytes([0x81]) + (bytes([0x80 | n]) if n < 126 else bytes([0x80 | 126]) + struct.pack('>H', n) if n < 65536 else bytes([0x80 | 127]) + struct.pack('>Q', n))
        self.sock.sendall(head + mask + bytes(b ^ mask[i & 3] for i, b in enumerate(data)))

    def _read(self, n: int) -> bytes:
        buf = b''
        while len(buf) < n:
            part = self.sock.recv(n - len(buf))
            if not part: raise ConnectionError('the browser closed the DevTools socket')
            buf += part
        return buf

    def _recv(self) -> str:
        text = b''
        while True:
            b0, b1 = self._read(2)
            n = b1 & 0x7f
            if n == 126: n = struct.unpack('>H', self._read(2))[0]
            elif n == 127: n = struct.unpack('>Q', self._read(8))[0]
            data = self._read(n)
            op = b0 & 0x0f
            if op == 9: continue                                                # ping
            if op == 8: raise ConnectionError('the browser closed the DevTools socket')
            text += data
            if b0 & 0x80: return text.decode()

    def call(self, method, **params):
        self.n += 1
        self._send(json.dumps({'id': self.n, 'method': method, 'params': params}))
        while True:
            m = json.loads(self._recv())
            if m.get('method') == 'Runtime.exceptionThrown': self.errors.append(m['params']['exceptionDetails'].get('exception', {}).get('description') or m['params']['exceptionDetails'].get('text'))
            if m.get('method') == 'Runtime.consoleAPICalled' and m['params']['type'] == 'error': self.errors.append(' '.join(str(a.get('value', a.get('description'))) for a in m['params']['args']))
            if m.get('id') == self.n:
                if 'error' in m: raise RuntimeError(f'{method}: {m["error"]}')
                return m.get('result', {})

    def js(self, expr):
        """The value of a JavaScript expression in the page (a promise is awaited)."""
        r = self.call('Runtime.evaluate', expression=expr, awaitPromise=True, returnByValue=True)
        if r.get('exceptionDetails'): raise AssertionError(f'page script failed: {expr}\n{r["exceptionDetails"].get("exception", {}).get("description", r["exceptionDetails"])}')
        return r['result'].get('value')

    def wait(self, expr, what=None, timeout=15):
        """Until the expression is truthy. -> its value."""
        end = time.time() + timeout
        while True:
            v = self.js(expr)
            if v: return v
            if time.time() > end: raise AssertionError(f'timed out waiting for: {what or expr}\npage errors: {self.errors}\ntoast: {self.js("document.querySelector(`#toast`).hidden ? null : document.querySelector(`#toast`).textContent")}')
            time.sleep(0.05)

    def close(self):
        try: self.sock.close()
        except (AttributeError, OSError): pass
        self.proc.terminate()
        try: self.proc.wait(10)
        except subprocess.TimeoutExpired: self.proc.kill()
        try: self.proc.stderr.close()
        except OSError: pass


# Helpers that live in the page for the length of the test: find by text, set a control the way a person would.
PAGE_HELPERS = '''
window.T = {
  q: (s, r) => [...(r || document).querySelectorAll(s)],
  byText: (s, text, r) => T.q(s, r).find(e => e.textContent.trim().startsWith(text)),
  click: e => { if (!e) throw new Error('nothing to click'); e.click(); return true; },
  set: (e, v) => { if (!e) throw new Error('no such control'); e.value = v; e.dispatchEvent(new Event('input', {bubbles: true})); e.dispatchEvent(new Event('change', {bubbles: true})); return e.value; },
  tiles: () => T.q('#tex-grid .tile').map(e => e.dataset.hash),
  row: (define) => T.q('#sh-patches .row').find(r => r.querySelector('small') && r.querySelector('small').textContent.startsWith(define)),
  texRow: (label) => T.q('#tex-inspector .row').find(r => r.querySelector('label').textContent.startsWith(label)),
};
true
'''


@unittest.skipUnless(find_browser(), 'no Chrome, Chromium, Edge or Brave to drive (set NXREMIX_CHROME)')
class BrowserTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.t = Path(cls.tmp.name).resolve()
        cls.recipes, cls.work, cls.doc = world.make_world(cls.t)
        cap = cls.work / 'captures'; cap.mkdir()
        (cap / 'frame.png').write_bytes(world.png_bytes(64, 36, (120, 120, 120, 255)))
        cls.rec, cls.stage = cls.recipes / 'demo-game', cls.work / 'studio'
        cls.frozen = {f: world.sha(f) for f in [*cls.rec.iterdir(), cap / 'frame.png']}
        cls.studio = model.Studio(cls.recipes, docs=[cls.doc], replay_build=cls.t / 'replay-build')
        cls.httpd = server.serve(cls.studio, 0)
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()
        cls.url = f'http://127.0.0.1:{cls.httpd.server_address[1]}/'
        try: cls.b = DevTools(find_browser(), cls.t / 'browser-profile')
        except BaseException:
            cls.httpd.shutdown(); cls.httpd.server_close(); cls.tmp.cleanup(); raise

    @classmethod
    def tearDownClass(cls):
        cls.b.close(); cls.httpd.shutdown(); cls.httpd.server_close(); cls.tmp.cleanup()

    def staged(self): return (self.stage / 'texture_rules.staged.yaml').read_text()

    def open(self, fragment=''):
        self.b.call('Page.navigate', url='about:blank')
        self.b.call('Page.navigate', url=self.url + fragment)
        self.b.wait('document.readyState === "complete" && !!document.querySelector("#game option")', 'the page to load')
        self.b.js(PAGE_HELPERS)

    def test_studio_end_to_end(self):
        b, H2, HNEW, HSKIP = self.b, world.H_ENV2, world.H_NEW, world.H_SKIP
        self.open()
        b.wait('T.tiles().length === 6', 'six texture tiles')
        self.assertEqual(b.js('document.querySelector("#tex-count").textContent'), '6 of 6 textures')

        # ---- filters -------------------------------------------------------------------------------------------
        self.assertEqual(b.js('document.querySelector("#tex-unclassified").textContent'), 'Unclassified (1)')
        b.js('T.click(document.querySelector("#tex-unclassified"))')
        b.wait('T.tiles().length === 1', 'the one-click Unclassified filter')
        self.assertEqual(b.js('T.tiles()'), [HNEW])
        self.assertEqual(b.js('document.querySelector("#tex-unclassified").textContent'), 'Show all textures')
        b.js('T.click(document.querySelector("#tex-unclassified"))'); b.wait('T.tiles().length === 6', 'all textures again')
        b.js('T.click(T.byText("#tex-filters .chip", "ENV_PBR"))'); b.wait('T.tiles().length === 3', 'the ENV_PBR class filter')
        b.js('T.click(T.byText("#tex-filters .chip", "skip: true"))'); b.wait('T.tiles().length === 1', 'class and skip together')
        self.assertEqual(b.js('T.tiles()'), [HSKIP])
        self.assertTrue(b.js('document.querySelector("#tex-grid .tile").classList.contains("skip")'))
        b.js('T.click(T.byText("#tex-filters .chip", "skip: true"))'); b.wait('T.tiles().length === 3')
        b.js('T.click(T.byText("#tex-filters .chip", "All"))'); b.wait('T.tiles().length === 6')
        b.js('T.set(document.querySelector("#tex-q"), "0283")'); b.wait('T.tiles().length === 1', 'the search box')
        self.assertEqual(b.js('T.tiles()'), [H2])
        b.js('T.set(document.querySelector("#tex-q"), "")'); b.wait('T.tiles().length === 6')
        b.js('T.click(T.byText("#tex-filters .chip", "has PBR maps"))'); b.wait('T.tiles().length === 2', 'the has-maps filter')
        b.js('T.click(T.byText("#tex-filters .chip", "has PBR maps"))'); b.wait('T.tiles().length === 6')

        # ---- inspector: relief slider, skip switch, re-classify -------------------------------------------------
        b.js(f'T.click(document.querySelector(\'.tile[data-hash="{H2}"]\'))')
        b.wait(f'(document.querySelector("#tex-inspector .head") || {{}}).textContent?.includes("{H2}")', 'the inspector')
        text = b.js('document.querySelector("#tex-inspector").textContent')
        self.assertIn('relief', text); self.assertNotIn('pom_scale', text)
        self.assertEqual(b.js('T.q("#tex-inspector .maps figure").length'), 5)
        b.js('T.set(T.texRow("relief").querySelector("input[type=range]"), "0.5")')
        b.wait('document.querySelector("#stagebar").textContent.includes("1 staged edit")', 'the staged edit count')
        self.assertIn(f'"{H2}": {{class: ENV_PBR, source: manual, relief: 0.5}}', self.staged())
        b.wait('T.texRow("relief") && T.texRow("relief").querySelector("input[type=number]").value === "0.5"', 'the number box to follow the slider')
        b.js('T.set(T.texRow("normal_strength").querySelector("input[type=number]"), "1.5")')
        b.wait('!!document.querySelector("#tex-inspector .pill.acc") && T.texRow("normal_strength").classList.contains("changed")')
        self.assertIn('relief: 0.5, normal_strength: 1.5}', self.staged())
        b.js('T.click(T.texRow("normal_strength").querySelector(".reset"))')
        b.wait('!T.texRow("normal_strength").classList.contains("changed")', 'the unset button')
        self.assertNotIn('normal_strength: 1.5', self.staged())
        b.js('T.click(document.querySelector("#tex-inspector input[type=checkbox]"))')
        b.wait(f'document.querySelector(\'.tile[data-hash="{H2}"]\').classList.contains("skip")', 'the tile to show skip')
        self.assertIn(f'"{H2}": {{class: ENV_PBR, source: manual, relief: 0.5, skip: true}}', self.staged())
        self.assertTrue(b.js(f'!!document.querySelector(\'.tile[data-hash="{H2}"] .flag.staged\')'))
        b.js('T.click(T.byText("#tex-inspector .seg .btn", "ANIME_CHAR"))')
        b.wait(f'document.querySelector(\'.tile[data-hash="{H2}"] .badge\').textContent === "ANIME_CHAR"', 'the tile to show the new class')
        line = f'"{H2}": {{class: ANIME_CHAR, source: manual, relief: 0.5, skip: true}}'
        self.assertIn(line, self.staged()); self.assertIn('counts: {UI_FONT: 1, ANIME_CHAR: 2, ENV_PBR: 2}', self.staged())

        # ---- staged diff export ---------------------------------------------------------------------------------
        b.js('T.click(document.querySelector("#stage-diff"))')
        b.wait('!document.querySelector("#modal").hidden && !!document.querySelector("#modal pre")', 'the diff sheet')
        shown = b.js('document.querySelector("#modal pre").textContent')
        on_disk = (self.stage / 'texture_rules.staged.diff').read_text()
        self.assertEqual(shown.rstrip('\n'), on_disk.rstrip('\n'))
        self.assertIn('+  ' + line, shown); self.assertIn(f'-  "{H2}": {{class: ENV_PBR, source: vlm}}', shown)
        self.assertIn('git apply', b.js('document.querySelector("#modal code").textContent'))
        self.assertGreater(b.js('T.q("#modal pre .add").length'), 1); self.assertGreater(b.js('T.q("#modal pre .del").length'), 1)
        if shutil.which('git'):
            d = self.t / 'apply'; d.mkdir(); (d / 'texture_rules.yaml').write_text(world.RULES)
            r = subprocess.run(['git', 'apply', '-p1', str(self.stage / 'texture_rules.staged.diff')], cwd=d, capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr); self.assertEqual((d / 'texture_rules.yaml').read_text(), self.staged())
        b.js('T.click(document.querySelector("#modal .x"))'); b.wait('document.querySelector("#modal").hidden')
        b.js('T.click(T.byText("#tex-filters .chip", "staged edits"))'); b.wait('T.tiles().length === 1', 'the staged filter')
        self.assertEqual(b.js('T.tiles()'), [H2])
        b.js('T.click(T.byText("#tex-inspector .btn", "revert"))')
        b.wait('document.querySelector("#stagebar").textContent.includes("No staged edits")', 'the revert button')
        self.assertFalse((self.stage / 'texture_rules.staged.yaml').exists())

        # ---- shaders: sliders, changes, preset export -----------------------------------------------------------
        b.js('T.click(document.querySelector(\'#tabs button[data-tab="shaders"]\'))')
        b.wait('T.q("#sh-patches .patch").length === 4', 'the four patches of the last set')
        self.assertEqual(b.js('document.querySelector("#sh-set").value'), 'full')
        self.assertTrue(b.js('document.querySelector("#sh-export").disabled'))
        self.assertEqual(b.js('T.row("NXR_AGX_EXPOSURE").querySelector("input[type=number]").value'), '0.78')
        b.js('T.set(T.row("NXR_AGX_EXPOSURE").querySelector("input[type=range]"), "0.9")')
        b.wait('T.q("#sh-side .changes li").length === 1', 'one change listed')
        self.assertEqual(b.js('T.row("NXR_AGX_EXPOSURE").querySelector("input[type=number]").value'), '0.9')
        self.assertTrue(b.js('T.row("NXR_AGX_EXPOSURE").classList.contains("changed")'))
        b.js('T.set(T.row("NXR_SUN_HAZE_START").querySelector("input[type=number]"), "1500")')
        b.js('T.set(T.row("NXR_POM_SCALE").querySelector("input[type=range]"), "0.03")')
        b.wait('T.q("#sh-side .changes li").length === 3', 'three changes listed')
        changes = b.js('document.querySelector("#sh-side .changes").textContent')
        for s in ('agx_hdr', 'NXR_AGX_EXPOSURE', '0.78', '0.9', 'sun_post', '4500.0', '1500.0', 'env_pbr', '0.015', '0.03'): self.assertIn(s, changes)
        b.js('T.set(T.row("NXR_SUN_HAZE_START").querySelector("input[type=number]"), "4500")')          # back to the recipe's value: no change
        b.wait('T.q("#sh-side .changes li").length === 2', 'a value set back is not a change')
        b.js('T.set(document.querySelector("#sh-all"), ""); document.querySelector("#sh-all").click()')
        b.wait('!!T.row("NXR_AGX_SATURATION")', 'every tunable')
        self.assertEqual(b.js('T.q("#sh-side .changes li").length'), 2)
        self.assertEqual(b.js('T.row("NXR_AGX_EXPOSURE").querySelector("input[type=number]").value'), '0.9')      # the edit survives the redraw
        b.js('T.set(document.querySelector(\'#sh-side input[type="text"]\'), "browser-test")')
        self.assertFalse(b.js('document.querySelector("#sh-export").disabled'))
        b.js('T.click(document.querySelector("#sh-export"))')
        b.wait('!document.querySelector("#modal").hidden && document.querySelector("#modal").textContent.includes("Preset browser-test")', 'the preset sheet')
        d = self.stage / 'presets/browser-test'
        doc = {p['id']: p for p in json.loads((d / 'shader_patches.json').read_text())['patches']}
        self.assertEqual(doc['agx_hdr']['defines']['NXR_AGX_EXPOSURE'], '0.9'); self.assertEqual(doc['env_pbr']['params']['pom_scale'], 0.03)
        self.assertEqual(doc['sun_post'], world.PATCHES['patches'][2])
        self.assertEqual(json.loads((d / 'preset.json').read_text())['changes'], {'agx_hdr': {'NXR_AGX_EXPOSURE': '0.9'}, 'env_pbr': {'NXR_POM_SCALE': '0.03'}})
        self.assertIn('NXR_AGX_EXPOSURE', b.js('document.querySelector("#modal pre").textContent'))
        self.assertIn(str(d / 'shader_patches.diff'), b.js('document.querySelector("#modal").textContent'))
        b.js('T.click(document.querySelector("#modal .x"))')
        b.wait('!!T.byText("#presets b", "browser-test")', 'the exported preset in the list')

        # ---- offline preview, on the test card and on a captured frame (needs the native Metal tool) ------------
        if self.studio.game('demo-game').native():
            b.js('T.set(document.querySelector(\'#sh-side select[aria-label="Harness"]\'), "agx_hdr")')
            b.js('T.set(document.querySelector(\'#sh-side select[aria-label="Size"]\'), "1080p")')
            b.js('T.click(document.querySelector("#sh-replay"))')
            b.wait('T.q("#sh-side .replay figure").length === 2', 'the recipe and edited pictures', 40)
            caps = b.js('T.q("#sh-side .replay figcaption").map(e => e.textContent)')
            self.assertTrue(caps[0].startswith('recipe') and caps[0].endswith(' ms'), caps); self.assertTrue(caps[1].startswith('edited'), caps)
            b.wait('T.q("#sh-side .replay img").every(i => i.complete && i.naturalWidth === 1920)', 'both pictures to load at 1080p', 20)
            b.js('T.set(document.querySelector("#sh-capture"), "captures/frame.png")')
            b.wait('document.querySelector("#sh-capture").value === "captures/frame.png"')
            b.js('T.click(document.querySelector("#sh-replay"))')
            b.wait('document.querySelector("#sh-side").textContent.includes("Input captures/frame.png")', 'a replay on the captured frame', 40)
            self.assertIn('AgX inverted with exposure 0.78', b.js('document.querySelector("#sh-side").textContent'))

        # ---- showcase: gate tiles, critic rows, tone histogram --------------------------------------------------
        b.js('T.click(document.querySelector(\'#tabs button[data-tab="showcase"]\'))')
        b.wait('T.q("#rep .stat").length === 5', 'the summary tiles')
        self.assertEqual(b.js('document.querySelector("#rep .stat .v").textContent'), '1 / 2')
        self.assertEqual(b.js('T.q("#rep tr.click").length'), 2)
        self.assertEqual(b.js('T.q("#rep tr.click .zero").length'), 1); self.assertEqual(b.js('T.q("#rep tr.click .nonzero").length'), 1)
        b.js('T.click(T.q("#rep tr.click").find(r => r.textContent.includes("ui_stable")))')
        b.wait('T.q("#rep .detail svg path.bar").length === 32', 'the 16-bin histogram of two series')
        detail = b.js('document.querySelector("#rep .detail").textContent')
        for s in ('0 of 1,000 HUD pixels changed', 'PASS', 'stock', 'candidate'): self.assertIn(s, detail)
        self.assertTrue(b.js('document.querySelector("#rep .detail img.sheet").getAttribute("src").endsWith("report/final/ui_stable.png")'))
        self.assertEqual(b.js('document.querySelector("#rep a.card").getAttribute("href")'), '/work/demo-game/report/morning/index.html')
        b.js('T.click(T.byText("#rep .groupsel .btn", "prof1"))')
        b.wait('document.querySelector("#rep").textContent.includes("14.00 ms")', 'the per-pass GPU profile')
        self.assertIn('Performance (GPU ms)', b.js('document.querySelector("#rep").textContent'))

        # ---- nothing went wrong on the page, nothing but the stage folder changed --------------------------------
        self.assertEqual(b.errors, [])
        self.assertTrue(b.js('document.querySelector("#toast").hidden || !document.querySelector("#toast").classList.contains("err")'))
        for f, digest in self.frozen.items(): self.assertEqual(world.sha(f), digest, f'{f.name} was changed')
        self.assertEqual(sorted(p.name for p in self.rec.iterdir()), ['game.json', 'shader_patches.json', 'texture_rules.yaml'])

    def test_deep_links(self):
        self.open(f'#game=demo-game&tab=textures&class=UNCLASSIFIED&sel={world.H_NEW}')
        self.b.wait('T.tiles().length === 1', 'a link to the unclassified textures')
        self.b.wait(f'(document.querySelector("#tex-inspector .head") || {{}}).textContent?.includes("{world.H_NEW}")', 'the linked texture in the inspector')
        self.assertIn('Pick a class first', self.b.js('document.querySelector("#tex-inspector").textContent'))
        self.open('#game=demo-game&tab=showcase&critic=report/final/ui_minimap.json')
        self.b.wait('T.q("#rep .detail svg path.bar").length === 32', 'a link to one critic result')
        self.assertIn('7337 of 1,000', self.b.js('document.querySelector("#rep .detail").textContent'))


if __name__ == '__main__':
    unittest.main()
