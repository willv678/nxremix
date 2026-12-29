"""recipes/xenoblade-chronicles-de/make_app.py: the word table, the settings file and the choices. No game data is needed."""
import importlib.util, itertools, json, struct, unittest
from pathlib import Path

DIR = Path(__file__).resolve().parents[2] / 'recipes/xenoblade-chronicles-de'
spec = importlib.util.spec_from_file_location('xenoblade_make_app', DIR / 'make_app.py')
app = importlib.util.module_from_spec(spec); spec.loader.exec_module(app)
CFG = json.loads((DIR / 'settings.json').read_text())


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

    def test_a_host_for_another_shader_library_is_refused(self):
        import tempfile
        with tempfile.TemporaryDirectory() as t:
            lib = Path(t) / 'x.app/Contents/PlugIns/ShaderLibraries.bundle/Contents/Resources/msl'; lib.mkdir(parents=True); (lib / 'b-0123456789ab.img').write_bytes(b'')
            host = Path(t) / 'dmhost'; host.write_bytes(b'x\0' + b'0123456789ab\0DM_NVN_STEPS\0'); app.check_library(Path(t) / 'x.app', host)
            host.write_bytes(b'x\0' + b'ba9876543210\0')
            with self.assertRaises(SystemExit): app.check_library(Path(t) / 'x.app', host)

    def test_a_host_without_added_passes_or_an_app_without_shaders_is_refused(self):
        import tempfile
        with tempfile.TemporaryDirectory() as t:
            x, host = Path(t) / 'x.app', Path(t) / 'dmhost'; x.mkdir(); host.write_bytes(b'x\0' + b'0123456789ab\0DM_NVN_STEPS\0')
            with self.assertRaises(SystemExit): app.check_library(x, host)
            lib = x / 'Contents/Resources/msl'; lib.mkdir(parents=True); (lib / 'b-0123456789ab.img').write_bytes(b''); app.check_library(x, host)
            host.write_bytes(b'x\0' + b'0123456789ab\0')
            with self.assertRaises(SystemExit): app.check_library(x, host)

    def test_a_swap_never_leaves_the_place_empty(self):
        import tempfile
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


if __name__ == '__main__': unittest.main()
