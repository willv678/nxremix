"""Unit tests for tools/setup_mac.py: which game a file is, and which nxnative its recipe is built with."""
import struct
import sys
import tempfile
import subprocess
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import setup_mac  # noqa: E402


class Files(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory(); self.addCleanup(t.cleanup); self.d = Path(t.name)

    def nsp(self, name, *inside):
        names = b''.join(n.encode() + b'\0' for n in inside)
        (self.d / name).write_bytes(struct.pack('<4sII4x', b'PFS0', len(inside), len(names)) + bytes(24 * len(inside)) + names)
        return self.d / name

    def test_base_title(self):
        for t, want in (('01007EF00011E000', '01007EF00011E000'), ('01007EF00011E800', '01007EF00011E000'), ('01007EF00011F001', '01007EF00011E000')):
            self.assertEqual(setup_mac.base_title(t), want)

    def test_by_name_and_by_ticket(self):
        self.assertEqual(setup_mac.recipe_for(self.nsp('Game [0100AA80194B0000][v0].nsp'))[0], 'pikmin-1')
        self.assertEqual(setup_mac.recipe_for(self.nsp('game.nsp', 'a.nca', '01000000000100000000000000000003.tik'))[0], 'super-mario-odyssey')
        self.assertIsNone(setup_mac.recipe_for(self.nsp('unknown.nsp', 'a.nca')))
        (self.d / 'broken.nsp').write_bytes(b'x'); self.assertIsNone(setup_mac.recipe_for(self.d / 'broken.nsp'))

    def test_files_sorted_into_folders(self):
        for n in ('base/Game [01007EF00011E000].nsp', 'update/Game [01007EF00011E800].nsp', 'dlc/a/One [01007EF00011F001].nsp', 'other/Mario [0100000000010000].nsp', 'base/note.txt'):
            f = self.d / n; f.parent.mkdir(parents=True, exist_ok=True); f.write_bytes(b'')
        self.assertEqual([f.parent.name for f in setup_mac.packages_in(self.d, '01007EF00011E000')], ['base', 'a', 'update'])
        self.assertEqual(len(setup_mac.packages_in(self.d)), 4)
        (self.d / 'xeno').mkdir(); (self.d / 'xeno' / 'x[0400FF500E34A001].nsp').write_bytes(b'')          # a title ID that ends in 001
        self.assertEqual([f.parent.name for f in setup_mac.packages_in(self.d, '0400FF500E34A001')], ['xeno'])

    def test_the_python_packages_are_not_game_files(self):
        with mock.patch.object(setup_mac, 'ok', return_value=False):
            row = next(r for r in setup_mac.checks(self.d / 'nxnative') if r['id'] == 'packages')
        self.assertIn('lz4', row['fix'][1]); self.assertFalse([w for w in row['fix'][1] if w.startswith('.')])

    def test_a_folder_with_only_an_update_named(self):
        f = self.d / 'folder'; f.mkdir(); (f / 'Update [01007EF00011E800].nsp').write_bytes(b'')
        self.assertEqual(setup_mac.recipe_for(f)[0], 'breath-of-the-wild')

    def test_what_is_locked_and_what_is_no_game(self):
        f = self.d / 'in'; f.mkdir(); (f / 'readme.txt').write_text('x')
        self.assertTrue(setup_mac.no_game_in(f)); self.assertFalse(setup_mac.needs_keys(f))
        (f / 'base/exefs').mkdir(parents=True); self.assertFalse(setup_mac.no_game_in(f)); self.assertFalse(setup_mac.needs_keys(f))      # a dump
        (f / 'g.nsp').write_bytes(b''); self.assertTrue(setup_mac.needs_keys(f)); self.assertTrue(setup_mac.needs_keys(f / 'g.nsp'))
        (f / 'g.nup').write_bytes(b''); self.assertFalse(setup_mac.needs_keys(f)); self.assertFalse(setup_mac.needs_keys(f / 'g.nup'))

    def test_an_update_beside_the_game(self):
        mario = '0100000000010000'
        self.assertFalse(setup_mac.has_update(self.nsp(f'Mario [{mario}].nsp'), mario))
        self.nsp('Mario [0100000000010800].nsp'); self.assertTrue(setup_mac.has_update(self.d, mario)); self.assertFalse(setup_mac.has_update(self.d, '01007EF00011E000'))

    def test_xcode_that_is_there_but_not_chosen(self):
        x = self.d / 'Xcode.app/Contents/Developer/usr/bin'; x.mkdir(parents=True); (x / 'xcodebuild').write_text('')
        found = setup_mac.unused_xcode(self.d); self.assertEqual(found, self.d / 'Xcode.app'); self.assertIsNone(setup_mac.unused_xcode(self.d / 'none'))
        for there, fix in ((found, [['sudo', 'xcode-select', '-s', f'{found}/Contents/Developer']]), (None, [])):
            with mock.patch.object(setup_mac, 'ok', return_value=False), mock.patch.object(setup_mac, 'out', return_value='/Library/Developer/CommandLineTools'), mock.patch.object(setup_mac, 'unused_xcode', return_value=there):
                row = next(r for r in setup_mac.checks(self.d / 'nxnative') if r['id'] == 'xcode')
            self.assertEqual((row['ok'], row['fix'], bool(row['by_hand'])), (False, fix, not there))


class Trees(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory(); self.addCleanup(t.cleanup); self.nxn = Path(t.name) / 'nxnative'
        (self.nxn / 'scripts').mkdir(parents=True); (self.nxn / '.git').mkdir(); (self.nxn / '.git/HEAD').write_text('ref: refs/heads/nxremaster-host\n')

    def test_the_main_one_serves_most_recipes(self):
        for cfg in ({}, {'host_ref': {'branch': 'nxremaster-host'}, 'nxnative': '/nowhere'}):
            self.assertEqual(setup_mac.host_tree(cfg, self.nxn), self.nxn)

    def test_another_branch_gets_its_own_folder(self):
        ran = []
        with mock.patch.object(setup_mac.stoppable, 'run', side_effect=lambda c, **k: ran.append(c)):
            tree = setup_mac.host_tree({'host_ref': {'branch': 'special'}, 'nxnative': '/nowhere'}, self.nxn)
        self.assertEqual(tree, self.nxn.with_name('nxnative-special')); self.assertIn('worktree', ran[1])


class OldPython(unittest.TestCase):
    """A new Mac's own Python is 3.9. The first command of the README and the launcher have to start on it."""
    def run_old(self, code):
        old = '/usr/bin/python3'
        if not Path(old).is_file(): self.skipTest('no system Python')
        r = subprocess.run([old, '-c', 'import sys; sys.exit(sys.version_info >= (3, 12))'])
        if r.returncode: self.skipTest('the system Python is not old')
        return subprocess.run([old, '-c', 'import sys; sys.path.insert(0, "tools"); import setup_mac; setup_mac.python_for_venv = lambda: None; ' + code],
                              cwd=setup_mac.REPO, capture_output=True, text=True)

    def test_setup_says_what_is_missing(self):
        r = self.run_old('sys.exit(setup_mac.on_old_python("x", ["setup", "--check"]))')
        self.assertIn('Python 3.12 or later', r.stdout, r.stderr[-600:])

    def test_other_commands_name_setup(self):
        r = self.run_old('sys.exit(setup_mac.on_old_python("x", ["status"]))')
        self.assertEqual(r.returncode, 1); self.assertIn('nxremix.py setup', r.stderr)

    def test_the_launcher_starts(self):
        r = self.run_old('import launcher')
        self.assertEqual(r.returncode, 0, r.stderr[-600:])


if __name__ == '__main__':
    unittest.main()
