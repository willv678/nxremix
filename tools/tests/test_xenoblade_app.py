"""recipes/xenoblade-chronicles-de/make_app.py: the word table and the settings file. No game data is needed."""
import importlib.util, json, struct, unittest
from pathlib import Path

DIR = Path(__file__).resolve().parents[2] / 'recipes/xenoblade-chronicles-de'
spec = importlib.util.spec_from_file_location('xenoblade_make_app', DIR / 'make_app.py')
app = importlib.util.module_from_spec(spec); spec.loader.exec_module(app)


def stock(table):
    data = bytearray(max(r[0] for r in table) + 4)
    for off, old, _, _ in table: struct.pack_into('<I', data, off, old)
    return bytes(data)


def branch(word, at):
    """The target of an unconditional `b` at `at`, or None."""
    if word >> 26 != 5: return None
    imm = word & 0x3ffffff
    return at + 4 * (imm - (1 << 26) if imm >> 25 else imm)


class Words(unittest.TestCase):
    def test_each_shape_writes_every_word_once(self):
        for shape in app.SHAPES:
            t = app.rows(shape); offs = [r[0] for r in t]
            self.assertEqual(len(offs), len(set(offs)), shape)
            self.assertTrue(all(o % 4 == 0 for o in offs))
            out = app.patch(stock(t), t)
            for off, _, new, _ in t: self.assertEqual(struct.unpack_from('<I', out, off)[0], new)

    def test_shapes_differ_only_in_width_and_aspect(self):
        a, b = ({r[0]: r[2] for r in app.rows(s)} for s in ('16x9', '16x10'))
        self.assertEqual({o for o in a.keys() | b.keys() if a.get(o) != b.get(o)}, {0xa0e110, 0xa05d98})
        self.assertEqual((a[0xa0e110], b[0xa0e110], a[0xa0e114]), (2560, 2304, 1440))
        self.assertAlmostEqual(struct.unpack('<f', struct.pack('<I', b[0xa05d98]))[0], 2304 / 1440, places=5)

    def test_an_unknown_or_patched_binary_is_refused(self):
        t = app.rows('16x9'); data = stock(t)
        with self.assertRaises(SystemExit): app.patch(app.patch(data, t), t)
        with self.assertRaises(SystemExit): app.patch(data[:0x1000], t)

    def test_added_code_returns_after_its_call(self):
        new = {r[0]: r[2] for r in app.rows('16x9')}
        for site in (0x6a6f28, 0x69f860, 0x6a7110, 0x6a7430):
            at = branch(new[site], site)
            while branch(new[at], at) is None: at += 4
            self.assertEqual(branch(new[at], at), site + 4)


class Settings(unittest.TestCase):
    def test_only_the_value_changes(self):
        text = 'a=1\r\ntssaoRadius = 1.0 ; note\r\nb = 2\r\n'
        self.assertEqual(app.change_ini(text, {'tssaoRadius': '1.6'}), 'a=1\r\ntssaoRadius = 1.6 ; note\r\nb = 2\r\n')
        with self.assertRaises(SystemExit): app.change_ini(text, {'missing': '1'})

    def test_a_new_default_stays_a_choice(self):
        have = {'settings': [{'env': 'DM_FULLSCREEN', 'default': '0', 'options': [['0', 'Window'], ['1', 'Fullscreen']]}]}
        new = app.change_defaults(have, {'DM_FULLSCREEN': '1'})
        self.assertEqual((new['settings'][0]['default'], have['settings'][0]['default'], len(new['settings'][0]['options'])), ('1', '0', 2))
        for bad in ({'DM_FULLSCREEN': '2'}, {'DM_OTHER': '1'}):
            with self.assertRaises(SystemExit): app.change_defaults(have, bad)

    def test_file(self):
        cfg = json.loads((DIR / 'settings.json').read_text())
        self.assertEqual(cfg['env']['DM_NVN_GPU_TS'], 'segment_gaps')   # without it the dynamic resolution misses frames in fights


if __name__ == '__main__': unittest.main()
