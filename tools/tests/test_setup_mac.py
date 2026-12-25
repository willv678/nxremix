"""Unit tests for tools/setup_mac.py: which game a file is, and which nxnative its recipe is built with."""
import struct
import sys
import tempfile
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

    def test_a_folder_with_only_an_update_named(self):
        f = self.d / 'folder'; f.mkdir(); (f / 'Update [01007EF00011E800].nsp').write_bytes(b'')
        self.assertEqual(setup_mac.recipe_for(f)[0], 'breath-of-the-wild')


class Trees(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory(); self.addCleanup(t.cleanup); self.nxn = Path(t.name) / 'nxnative'
        (self.nxn / 'scripts').mkdir(parents=True); (self.nxn / '.git').mkdir(); (self.nxn / '.git/HEAD').write_text('ref: refs/heads/nxremaster-host\n')

    def test_the_main_one_serves_most_recipes(self):
        for cfg in ({}, {'host_ref': {'branch': 'nxremaster-host'}, 'nxnative': '/nowhere'}):
            self.assertEqual(setup_mac.host_tree(cfg, self.nxn), self.nxn)

    def test_another_branch_gets_its_own_folder(self):
        ran = []
        with mock.patch.object(setup_mac.subprocess, 'run', side_effect=lambda c, **k: ran.append(c)):
            tree = setup_mac.host_tree({'host_ref': {'branch': 'special'}, 'nxnative': '/nowhere'}, self.nxn)
        self.assertEqual(tree, self.nxn.with_name('nxnative-special')); self.assertIn('worktree', ran[1])


if __name__ == '__main__':
    unittest.main()
