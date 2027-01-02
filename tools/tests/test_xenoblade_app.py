"""recipes/xenoblade-chronicles-de/make_app.py: the word table, the settings file and the choices. No game data is needed."""
import importlib.util, itertools, json, plistlib, shutil, struct, subprocess, sys, tempfile, unittest
from pathlib import Path
from unittest import mock

DIR = Path(__file__).resolve().parents[2] / 'recipes/xenoblade-chronicles-de'
spec = importlib.util.spec_from_file_location('xenoblade_make_app', DIR / 'make_app.py')
app = importlib.util.module_from_spec(spec); spec.loader.exec_module(app)
CFG = json.loads((DIR / 'settings.json').read_text())
LIB = '0123456789ab'
HOST = b'x\0' + LIB.encode() + b'\0%s.words.tsv\0DM_NVN_STEPS\0expected watch <name> depth <key>\0'     # what a host says that knows all this recipe needs


def choose(**over): return app.chosen(app.rows(), {**{o['env']: o['default'] for o in CFG['options']}, **over})


def branch(word, at):
    """The target of an unconditional `b` at `at`, or None."""
    if word >> 26 != 5: return None
    imm = word & 0x3ffffff
    return at + 4 * (imm - (1 << 26) if imm >> 25 else imm)


class Words(unittest.TestCase):
    def test_every_condition_is_an_offered_choice(self):
        offered = {(o['env'], v[0]) for o in CFG['options'] for v in o['options']}
        for when, *_ in app.rows():
            if when != '-':
                for t in when.split(','): self.assertIn(tuple(t.split('=')), offered)

    def test_every_combination_writes_each_word_once(self):
        envs = [o['env'] for o in CFG['options']]
        for values in itertools.product(*([v[0] for v in o['options']] for o in CFG['options'])):
            self.assertTrue(all(o % 4 == 0 for o in app.chosen(app.rows(), dict(zip(envs, values)))))   # raises on a word chosen twice

    def test_sizes_and_shape(self):
        for res, shape, w, h in (('1440', '16x9', 2560, 1440), ('1440', '16x10', 2304, 1440), ('1080', '16x9', 1920, 1080), ('1080', '16x10', 1728, 1080)):
            c = choose(NXR_RES=res, DM_PRESENT_SHAPE=shape)
            self.assertEqual((c[0xa0e110], c[0xa0e114]), (w, h))
            aspect = struct.unpack('<f', struct.pack('<I', c.get(0xa05d98, 0x3fe38e39)))[0]
            self.assertAlmostEqual(aspect, w / h, places=5)

    def test_original_choices_leave_the_game_alone(self):
        c = choose(NXR_SHADOWS='stock', NXR_GRASS='stock')
        self.assertFalse({0x6a3c6c, 0x6a6f28, 0x70bb24, 0x6f9aec} & set(c))

    def test_an_unknown_or_patched_binary_is_refused(self):
        t = app.rows(); data = bytearray(max(r[1] for r in t) + 4)
        for _, off, old, _, _ in t: struct.pack_into('<I', data, off, old)
        app.check(bytes(data), t)
        struct.pack_into('<I', data, t[-1][1], t[-1][3])
        for bad in (bytes(data), bytes(data[:0x1000])):
            with self.assertRaises(SystemExit): app.check(bad, t)

    def test_a_host_that_cannot_draw_the_new_light_is_refused(self):
        steps = app.added_files()['steps.txt']; more = steps.replace(' size 2 ', ' size 2 most 900 ')
        with tempfile.TemporaryDirectory() as t:
            x, host = Path(t) / 'x.app', Path(t) / 'dmhost'; x.mkdir()
            def refused(data, steps, why):
                host.write_bytes(data)
                with self.assertRaisesRegex(SystemExit, why): app.check_host(x, host, steps)
            refused(HOST, steps, 'no shader library')
            lib = x / 'Contents/PlugIns/ShaderLibraries.bundle/Contents/Resources/msl'; lib.mkdir(parents=True); (lib / f'b-{LIB}.img').write_bytes(b'')
            host.write_bytes(HOST); app.check_host(x, host, steps)
            refused(HOST.replace(LIB.encode(), b'ba9876543210'), steps, 'another shader library')
            refused(HOST.split(b'DM_NVN')[0], steps, 'too old for the new light.*added passes')
            refused(HOST.replace(b'depth', b'later'), steps, 'does not know: depth')
            refused(HOST, more, 'does not know: most')
            host.write_bytes(HOST + b'most is a height in pixels\0'); app.check_host(x, host, more)

    def test_a_swap_never_leaves_the_place_empty(self):
        with tempfile.TemporaryDirectory() as t:
            out, new, old = Path(t) / 'x.app', Path(t) / 'x.app.partial', Path(t) / 'x.app.old'
            def make(p, text): p.mkdir(); (p / 'f').write_text(text)
            make(out, '1'); make(new, '2'); app.swap(new, out)
            self.assertEqual((out / 'f').read_text(), '2'); self.assertFalse(old.exists() or new.exists())
            with self.assertRaises(OSError): app.swap(new, out)          # nothing to put there: the app that was stays
            self.assertEqual((out / 'f').read_text(), '2')
            out.rename(old); app.recover(out)                            # cut short between the two renames
            self.assertEqual((out / 'f').read_text(), '2'); self.assertFalse(old.exists())
            make(old, '1'); app.recover(out); self.assertEqual((out / 'f').read_text(), '2')

    def test_a_running_app_is_seen(self):
        out = Path('/x/Xenoblade Remastered.app')
        self.assertTrue(app.in_use(out, ['/bin/zsh', f'{out}/Contents/MacOS/dmhost --x']))
        self.assertTrue(app.in_use(out, [f'{out}/Contents/MacOS/nxnative'.replace('/x/', '/X/')]))   # the same folder, spelled another way
        self.assertFalse(app.in_use(out, [f'grep {out}/Contents/MacOS/', '/x/Other.app/Contents/MacOS/dmhost']))

    def test_added_code_returns_after_its_call(self):
        new = choose()
        for site in (0x6a6f28, 0x69f860, 0x6a7110, 0x6a7430):
            at = branch(new[site], site)
            while branch(new[at], at) is None: at += 4
            self.assertEqual(branch(new[at], at), site + 4)


    def test_16_9_keeps_the_games_hud(self):
        hud = {0x1db1c4, 0xa05e04, 0x79e968}
        self.assertFalse(hud & set(choose(DM_PRESENT_SHAPE='16x9')))
        c = choose(DM_PRESENT_SHAPE='16x10')
        self.assertEqual((c[0x1db1c4] >> 5 & 0xffff, c[0xa05e04]), (0x4496, 0x44160000))   # 1200.0 and 600.0

    def test_hud_code_returns_after_its_call(self):
        new = choose(DM_PRESENT_SHAPE='16x10')
        for site, back in ((0x79e968, 0x79e99c), (0x7a1c70, 0x7a1ca4), (0x7a3950, 0x7a3990), (0x7a4748, 0x7a474c), (0x7a48b0, 0x7a48b4), (0x7a76f8, 0x7a7754), (0x7aead0, 0x7aeb28)):
            at = branch(new[site], site); self.assertIn(new[at], (0x1f010c41, 0x1f060821))
            while branch(new[at], at) is None: at += 4
            self.assertEqual(branch(new[at], at), back)


class Settings(unittest.TestCase):
    def test_only_the_value_changes(self):
        text = 'a=1\r\ntssaoRadius = 1.0 ; note\r\nb = 2\r\n'
        self.assertEqual(app.change_ini(text, {'tssaoRadius': '1.6'}), 'a=1\r\ntssaoRadius = 1.6 ; note\r\nb = 2\r\n')
        with self.assertRaises(SystemExit): app.change_ini(text, {'missing': '1'})

    def test_choices_go_into_the_launcher(self):
        have = {'settings': [{'env': 'DM_FULLSCREEN', 'kind': 'choice', 'default': '0', 'options': [['0', 'Window'], ['1', 'Fullscreen']]},
                             {'env': 'DM_METAL_HUD', 'kind': 'toggle', 'default': '0'}, {'env': 'DM_AUDIO_MUTE', 'kind': 'toggle', 'default': '0'}]}
        new = {s['env']: s for s in app.add_options(have, CFG['options'])['settings']}
        self.assertEqual(have['settings'][0]['default'], '0')
        self.assertEqual({e: s['default'] for e, s in new.items()}, {o['env']: o['default'] for o in CFG['options']})
        with self.assertRaises(SystemExit): app.add_options(have, [{'env': 'DM_FULLSCREEN', 'default': '2', 'options': [['2', 'x']]}])

    def test_the_build_passes_the_pack_on(self):
        import sys; from unittest import mock
        with mock.patch.object(app, 'build', return_value='') as b, mock.patch.object(sys, 'argv', ['x', '--app', 'a', '--host', 'h', '--textures', 't.nxtp']):
            app.main()
        self.assertEqual(b.call_args.args[-1], Path('t.nxtp'))

    def test_file(self):
        self.assertEqual(CFG['env']['DM_NVN_GPU_TS'], 'segment_gaps')   # without it the dynamic resolution misses frames in fights
        self.assertFalse({o['env'] for o in CFG['options']} & set(CFG['env']))   # a baked switch would win over the player's choice


@unittest.skipUnless(sys.platform == 'darwin', 'copies and signs as macOS does')
class Making(unittest.TestCase):
    """build() from start to end on a stand-in of a few files. Only the settings file is handed to it, not read from a game."""

    def setUp(self):
        t = tempfile.TemporaryDirectory(); self.addCleanup(t.cleanup); self.tmp = Path(t.name).resolve()
        self.app, self.host, self.out = self.tmp / 'Packed.app', self.tmp / 'dmhost', self.tmp / 'made/Xenoblade Remastered.app'
        c, words = self.app / 'Contents', app.rows(); lib = c / 'PlugIns/ShaderLibraries.bundle/Contents/Resources/msl'
        for d in (c / 'MacOS', c / 'Resources/dm', lib): d.mkdir(parents=True)
        (c / 'Info.plist').write_bytes(plistlib.dumps({'DMTitleID': app.TITLE, 'CFBundleIdentifier': 'org.nxnative.x', 'CFBundleExecutable': 'nxnative', 'CFBundlePackageType': 'APPL'}))
        (c / 'PlugIns/ShaderLibraries.bundle/Contents/Info.plist').write_bytes(plistlib.dumps({'CFBundleIdentifier': 'org.nxnative.x.lib', 'CFBundlePackageType': 'BNDL'}))
        shutil.copy('/usr/bin/true', c / 'MacOS/nxnative'); (c / 'MacOS/dmhost').write_bytes(HOST); self.host.write_bytes(HOST); (lib / f'b-{LIB}.img').write_bytes(b'')
        subprocess.run(['codesign', '--force', '--sign', '-', str(c / 'PlugIns/ShaderLibraries.bundle')], check=True, capture_output=True)
        with open(c / 'Resources/dm/main.patched.bin', 'wb') as f:
            for _, off, stock, _, _ in words: f.seek(off); f.write(struct.pack('<I', stock))
        (c / 'Resources/dm/launcher.json').write_text(json.dumps({'settings': [{'env': 'DM_KEEP', 'kind': 'toggle', 'default': '1'}]}))
        p = mock.patch.object(app, 'stock_ini', lambda a: ''.join(f'{k} = 1 ; x\n' for k in CFG['ini'])); p.start(); self.addCleanup(p.stop)

    def files(self, root): return {str(f.relative_to(root)): f.read_bytes() for f in root.rglob('*') if f.is_file()}

    def test_the_first_time_and_again(self):
        before = self.files(self.app); app.build(self.app, self.app / 'Contents/MacOS/dmhost', self.out)
        dm = self.out / 'Contents/Resources/dm'
        for n, text in app.added_files().items(): self.assertEqual((dm / n).read_text(), text)
        offered = lambda: {s['env'] for s in json.loads((dm / 'launcher.json').read_text())['settings']}; every = {o['env'] for o in CFG['options']} | {'DM_KEEP'}
        self.assertEqual(offered(), every - {'DM_NVN_TEXPACK'})      # no texture pack, so no choice that does nothing
        subprocess.run(['codesign', '--verify', '--deep', str(self.out)], check=True, capture_output=True)
        with self.assertRaisesRegex(SystemExit, 'exists'): app.build(self.app, self.host, self.out)
        (dm / 'characters.nxtp').write_bytes(b'NXTP mine'); (dm / 'old').write_text('')
        app.build(self.app, self.host, self.out, replace=True)
        self.assertEqual(offered(), every)
        self.assertFalse((dm / 'old').exists()); self.assertEqual((dm / 'characters.nxtp').read_bytes(), b'NXTP mine')      # the player's texture pack comes along
        self.assertEqual([p.name for p in self.out.parent.iterdir()], [self.out.name]); self.assertEqual(self.files(self.app), before)

    def test_what_goes_wrong_leaves_the_app_as_it_was(self):
        app.build(self.app, self.host, self.out); before = self.files(self.out)
        def fails(why, **over):
            with self.assertRaises((SystemExit, OSError, subprocess.CalledProcessError)) as e: app.build(self.app, self.host, over.pop('out', self.out), replace=True, **over)
            self.assertIn(why, str(e.exception)); self.assertEqual(self.files(self.out), before)
        self.host.write_bytes(b'x\0' + LIB.encode() + b'\0'); fails('too old for the new light'); self.host.write_bytes(HOST)
        with mock.patch.object(app, 'in_use', side_effect=[False, True]): fails('started meanwhile')
        with mock.patch.object(app, 'in_use', return_value=True): fails('is running')
        with mock.patch.object(app, 'sign', side_effect=OSError('no codesign')): fails('no codesign')
        fails('is the packed app itself', out=self.app)
        info = self.out / 'Contents/Info.plist'; info.write_bytes(plistlib.dumps({'CFBundleIdentifier': 'org.other'})); before = self.files(self.out); fails('not an app this script made')


if __name__ == '__main__': unittest.main()
