"""Run with python -m unittest discover -s tests -p test_languages.py.

Set ERN_TEST_GUI=1 to also exercise the Tk windows with a display.
"""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from ernreader import i18n, state
from ernreader.launcher import Launcher, issue_label
from ernreader.translations import load_drafts, source_text
from ernreader.search import build_index

ROOT = Path(__file__).resolve().parents[1]


class LanguageTests(unittest.TestCase):
    def test_preference_is_independent_of_reading_session(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(state, '_state_dir', return_value=directory):
            self.assertEqual(i18n.load_language(), 'es')
            state.save_state({'last_issue': 'ERNSC1-1', 'open_forms': ['Form3']})
            i18n.save_language('fr')
            self.assertEqual(i18n.load_language(), 'fr')
            self.assertEqual(state.load_state()['open_forms'], ['Form3'])
            for data in ({'language': []}, {'language': 'de'}, [], None):
                Path(directory, 'preferences.json').write_text(json.dumps(data))
                self.assertEqual(i18n.load_language(), 'es')

    def test_labels_and_dates(self):
        self.assertEqual(issue_label('ERNSC1-3', 'en')[0], 'Year I, No. 3')
        self.assertEqual(issue_label('ERNSC1-3', 'fr')[0], 'Année I, Nº 3')
        self.assertEqual(i18n.translate_date('Agosto 1998', 'fr'), 'août 1998')
        self.assertEqual(i18n.translate_date('1998', 'en'), '1998')
        for language in i18n.LANGUAGES:
            for key in i18n._MESSAGES:
                self.assertTrue(i18n.tr(key, language, count=2, year='I', number=1, path='data'))

    def test_bundled_drafts_match_originals(self):
        expected = {(d.issue_id, d.form_name) for d in build_index(str(ROOT / 'data'))}
        self.assertEqual(len(expected), 245)
        for language in ('en', 'fr'):
            drafts = load_drafts(ROOT / 'data', language)
            self.assertEqual({(d['issue_id'], d['form']) for d in drafts}, expected)
            self.assertEqual(len(drafts), len(expected))
            self.assertTrue(all(not d['stale'] for d in drafts))
            self.assertTrue(all(d['status'] in ('draft', 'reviewed') for d in drafts))
            self.assertTrue(all(d['notes'] for d in drafts))
        # VB serializes controls in reverse order; read from top to bottom.
        source = source_text(ROOT / 'data/ERNSC1-1', 'Form3')
        self.assertLess(source.index('Bueno'), source.index('Podría'))

    def test_missing_malformed_and_stale_drafts(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / 'TEST'
            folder = root / 'translations/en'
            folder.mkdir(parents=True)
            (root / 'manifest.json').write_text(json.dumps({'forms': {'Article': {
                'controls': [{'text': 'source ' * 40, 'x': None, 'y': None}]}}}))
            (folder / 'broken.json').write_text('{broken')
            self.assertEqual(load_drafts(directory, 'en'), [])
            (folder / 'article.json').write_text(json.dumps({
                'form': 'Article', 'title': 'Title', 'text': 'Translation',
                'source_sha256': 'outdated', 'status': 'draft'}))
            self.assertTrue(load_drafts(directory, 'en')[0]['stale'])
            self.assertEqual(load_drafts(directory, 'es'), [])


@unittest.skipUnless(os.environ.get('ERN_TEST_GUI') == '1', 'requires a display')
class LanguageGUITests(unittest.TestCase):
    def test_switch_search_review_and_persistence(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(state, '_state_dir', return_value=directory):
            app = Launcher(str(ROOT / 'data'), restore=False, language='es')
            try:
                app.root.update()
                app.open_search()
                search = app._search_window
                search.entry.insert(0, 'telnor')
                search._do_search()
                count = len(search._results)
                app._change_language('English')
                app.root.update()
                self.assertEqual(search.top.title(), 'Search the collection')
                self.assertEqual(search.entry.get(), 'telnor')
                self.assertEqual(len(search._results), count)
                self.assertTrue(search.status.cget('text').endswith('results'))
                self.assertEqual(len(app._focus_rows), 11)
                app.open_translations()
                window = app._translation_window
                app.root.update()
                self.assertEqual(len(window.records), 245)
                self.assertIn('awaiting review', window.status.cget('text'))
                window.wrap_check.invoke()
                app.root.update()
                self.assertEqual(window.original.cget('wrap'), 'none')
                self.assertEqual(window.translated.cget('wrap'), 'none')
                self.assertTrue(all(bar.winfo_ismapped() for bar in window._horizontal_scrollbars))
                window.wrap_check.invoke()
                self.assertEqual(window.translated.cget('wrap'), 'word')
                window.language_var.set('fr')
                window.reload()
                self.assertEqual(len(window.records), 245)
                app._change_language('Français')
                app.root.update()
                self.assertEqual(search.top.title(), 'Rechercher dans la collection')
                self.assertEqual(i18n.load_language(), 'fr')
                # Archival windows still open with the original Spanish text.
                app.open_issue_form('ERNSC1-1', 'Form3')
                app.root.update()
                self.assertEqual(app.session.open_forms['Form3'].top.title(), 'Editorial balazo')
                app.session.quit_issue()
            finally:
                app.root.destroy()
            restored = Launcher(str(ROOT / 'data'), restore=False)
            try:
                self.assertEqual(restored.language, 'fr')
            finally:
                restored.root.destroy()


if __name__ == '__main__':
    unittest.main()
