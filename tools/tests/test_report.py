"""Unit tests for tools/report.py: the ladder, findings.json, REPORT.md and lookup."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / 'tools'))

import report  # noqa: E402

OK = {'id': 'x', 'area': 'fps', 'status': 'dead_end', 'title': 't', 'evidence': 'e', 'offsets': ['0x10']}


class Ladder(unittest.TestCase):
    def test_rows_are_unique_and_cover_every_feature(self):
        ids = [r[1] for r in report.ladder_rows()]
        self.assertGreater(len(ids), 30)
        self.assertEqual(len(ids), len(set(ids)))
        self.assertLessEqual(set(report.FEATURE_ROWS.values()), set(ids))

    def test_every_known_feature_has_a_row(self):
        import validate_recipes
        self.assertEqual(set(report.FEATURE_ROWS), set(validate_recipes.KNOWN_FEATURES))


class Findings(unittest.TestCase):
    def check(self, doc, features=()): return report.check_findings(doc, {'features': list(features)})

    def test_a_good_one_passes(self):
        self.assertEqual(self.check({'ladder': {'native_res': {'state': 'done'}}, 'findings': [OK]}, ['res_unlock']), [])

    def test_problems_are_named(self):
        for doc, want in (({'ladder': {'nope': {'state': 'done'}}}, 'nope'), ({'ladder': {'ao': {'state': 'maybe'}}}, 'ladder.ao.state'),
                          ({'ladder': {'ao': {'state': 'blocked'}}}, 'say why'), ({'findings': [{**OK, 'area': 'magic'}]}, 'area'),
                          ({'findings': [{**OK, 'offsets': ['10']}]}, 'offsets'), ({'findings': [OK, OK]}, 'used twice'),
                          ({'findings': [{**OK, 'evidence': ''}]}, 'evidence')):
            with self.subTest(want): self.assertIn(want, '\n'.join(self.check(doc)))

    def test_a_claimed_feature_needs_its_row(self):
        self.assertIn('claims `ao`', '\n'.join(self.check({'ladder': {}}, ['ao'])))


class Reports(unittest.TestCase):
    def test_reports_in_the_repository_are_current(self):
        for gj in sorted((REPO / 'recipes').glob('*/game.json')):
            with self.subTest(gj.parent.name): self.assertEqual((gj.parent / 'REPORT.md').read_text(), report.render(gj.parent))

    def test_a_report_lists_every_site_the_code_patches(self):
        text = (REPO / 'recipes/pikmin-1/REPORT.md').read_text()
        for off in ('0x155d60', '0x155d7c', '0x1cd170', '0x2d73b4'): self.assertIn(off, text)


class Lookup(unittest.TestCase):
    def test_by_title_build_and_name(self):
        for gj in sorted((REPO / 'recipes').glob('*/game.json')):
            c = json.loads(gj.read_text())
            for q in (c['title_id'], c['title_id'].lower(), c['build_id'], c['build_id'][:12], c['name'], gj.parent.name):
                with self.subTest(q): self.assertEqual(report.lookup(q, nxnative='/nowhere')['exact'], [gj.parent.name])

    def test_by_engine(self):
        r = report.lookup('sead', nxnative='/nowhere')
        self.assertEqual((r['exact'], r['engine']), ([], ['breath-of-the-wild', 'super-mario-odyssey', 'tears-of-the-kingdom']))

    def test_an_unknown_title_goes_through_nxnative_to_its_engine(self):
        with tempfile.TemporaryDirectory() as td:
            t = Path(td) / 'dm/games/README.md'; t.parent.mkdir(parents=True)
            t.write_text('| Game | Title ID | Build | SDK | Engine | Graphics |\n'
                         "| [Hopes](x/README.md) | `0100ABCDEF012000` | 1.0 | 7 | Koei Tecmo's KTGL | NVN |\n"
                         '| [Odd](y/README.md) | `0100ABCDEF013000` | 1.0 | 7 | the game\'s own engine | NVN |\n')
            r = report.lookup('0100abcdef012000', nxnative=td)
            self.assertEqual((r['exact'], r['engine'], r['known_as']['name']), ([], ['fire-emblem-three-houses'], 'Hopes'))
            self.assertEqual(report.lookup('0100ABCDEF013000', nxnative=td)['engine'], [])     # no engine name: no guess

    def test_unknown(self):
        r = report.lookup('0100FFFFFFFFF000', nxnative='/nowhere')
        self.assertEqual((r['exact'], r['engine'], r['known_as']), ([], [], None))


if __name__ == '__main__':
    unittest.main()
