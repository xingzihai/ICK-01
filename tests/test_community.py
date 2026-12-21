"""Keep both landing pages, the film captions and the offline examples usable."""

import contextlib
import io
import json
from pathlib import Path
import re
import unittest

from community import check_release, film_check
from ick.spine import assign_resident

ROOT = Path(__file__).resolve().parents[1]


class CommunityChecks(unittest.TestCase):
    def test_film_figures_match_the_published_walkthrough(self):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            film_check.main()
        guide = (ROOT / 'docs/film/README.md').read_text(encoding='utf-8')
        self.assertIn('```text\n' + output.getvalue() + '```', guide)

    def test_different_route_budgets_are_not_comparable(self):
        data = json.loads((ROOT / 'results/spine.json').read_text())['summary']
        maps = json.loads((ROOT / 'results/spine_grid.json').read_text())['designs']
        data['runs']['control'] = data['runs']['refined']
        with self.assertRaisesRegex(ValueError, 'five-iteration'):
            film_check.compare(data, maps)

    def test_subtitle_cues_are_paired_and_fit_the_edit(self):
        languages = []
        for name in ('ICK-01.en.srt', 'ICK-01.zh.srt', 'ICK-01-EN.srt'):
            content = (ROOT / 'docs/film' / name).read_text(encoding='utf-8')
            stamps = []
            last = 0
            for i, cue in enumerate(content.strip().split('\n\n'), 1):
                number, timing, line = cue.splitlines()
                self.assertEqual(str(i), number)
                self.assertTrue(line.strip())
                parts = timing.split(' --> ')
                for stamp in parts:
                    self.assertRegex(stamp, r'^00:0[0-3]:[0-5]\d,\d{3}$')
                start, end = [sum(int(val) * scale for val, scale in
                                  zip(re.split('[:,]', stamp), (3600000, 60000, 1000, 1), strict=True))
                              for stamp in parts]
                self.assertLessEqual(last, start)
                self.assertLess(start, end)
                self.assertLessEqual(end, 180000)
                stamps.append(timing)
                last = end
            self.assertEqual(72, len(stamps))
            languages.append(stamps)
        original, chinese, english = languages
        self.assertEqual(original, chinese)
        self.assertEqual(chinese[:68], english[:68])  # The English closing cards have new timings.

    def test_all_editions_are_linked_and_posters_match_the_language(self):
        base = 'https://github.com/xingzihai/ICK-01/raw/film-v2/ICK-01-'
        for name in ('README.md', 'README.zh-CN.md', 'docs/film/README.md'):
            text = (ROOT / name).read_text(encoding='utf-8')
            for edition in ('', 'EN-'):
                for shape in ('16x9', '9x16'):
                    self.assertIn('](' + base + edition + shape + '.mp4)', text)
            cover, edition = ('cover.jpg', '') if name == 'README.zh-CN.md' else ('cover-en.jpg', 'EN-')
            self.assertIn(cover + ')](' + base + edition + '16x9.mp4)', text)

    def test_scheduler_walkthrough(self):
        runs = json.loads((ROOT / 'results/spine.json').read_text())['summary']['runs']
        cost = runs['compact']['profile_nJ'][12]
        self.assertEqual([assign_resident([1, b], cost['west'], cost['east']) for b in (20, 4, 1)],
                         [dict(mask=17, lanes=[0, 4]), dict(mask=5, lanes=[0, 2]), None])

    def test_dangling_heading_or_form_is_rejected(self):
        page = ROOT / 'README.md'
        for link in ('#no-such-section',
                     'https://github.com/xingzihai/ICK-01/issues/new?template=missing.yml'):
            with self.assertRaisesRegex(ValueError, 'missing'):
                check_release.check_links(page, f'[link]({link})', {page})
