"""Editorial persistence, progress, history and real Tk event bindings.

ERN_TEST_GUI=1 enables window tests. All writes stay in temporary directories.
"""
import csv
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from ernreader import state
from ernreader.editorial import (Article, DATABASE_NAME, EditorialStore, EditConflict,
    LANGUAGES, default_corrections_dir, effective_status, load_catalog, working_copy, spanish_reference)
from ernreader.launcher import Launcher
from ernreader.editor import EditorWindow

ROOT = Path(__file__).resolve().parents[1]


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.store = EditorialStore(self.directory.name)
        self.addCleanup(self.store.close)
        self.article = Article('ERNTEST', 'Article', 'Título', 'Original español.\n', {
            'en': {'title': 'Title', 'text': 'English draft.\n', 'status': 'draft'},
            'fr': {'title': 'Titre', 'text': 'Brouillon français.\n', 'status': 'draft'}})
        self.articles = [self.article]

    def change(self, code='es', **values):
        copy = working_copy(self.article, code, self.store.records())
        result = {key: copy[key] for key in ('title', 'text', 'status', 'notes')}
        result.update(issue_id=self.article.issue_id, form=self.article.form,
                      language=code, expected_revision=copy['revision'],
                      expected_reference_sha256=spanish_reference(self.article, self.store.records()))
        result.update(values)
        return result

    def test_default_three_languages_are_pending_without_writes(self):
        self.assertEqual(self.store.records(), {})
        for language in LANGUAGES:
            self.assertEqual(effective_status(self.article, language, {}), 'pending')
            self.assertTrue(working_copy(self.article, language, {})['text'])
        self.assertEqual(self.store.progress(self.articles)['es']['pending'], 1)

    def test_save_preserves_exact_text_and_metadata_and_survives_reopening(self):
        text = 'Ácido\t\x03ASCII  \r\n\nSin salto final'
        self.store.save_many(self.articles, [self.change(text=text, notes='Errata corregida', status='in_progress')])
        other = EditorialStore(self.directory.name)
        try:
            copy = other.records()[(*self.article.key, 'es')]
            self.assertEqual(copy['text'], text)
            self.assertEqual(copy['notes'], 'Errata corregida')
            self.assertEqual(copy['revision'], 1)
            self.assertTrue(copy['updated_at'].endswith('+00:00'))
        finally:
            other.close()
        self.assertEqual(self.article.original, 'Original español.\n')

    def test_history_retains_all_versions(self):
        self.store.save_many(self.articles, [self.change(text='Primera corrección')])
        self.store.save_many(self.articles, [self.change(text='Segunda corrección', status='reviewed')])
        revisions = self.store.history((*self.article.key, 'es'))
        self.assertEqual([r['revision'] for r in revisions], [2, 1])
        self.assertEqual([r['text'] for r in revisions], ['Segunda corrección', 'Primera corrección'])

    def test_spanish_corrections_invalidate_both_translations(self):
        self.store.save_many(self.articles, [self.change('en', status='reviewed'),
                                              self.change('fr', status='reviewed')])
        self.store.save_many(self.articles, [self.change(text='Español corregido', status='reviewed')])
        self.assertEqual(effective_status(self.article, 'en', self.store.records()), 'stale')
        self.assertEqual(effective_status(self.article, 'fr', self.store.records()), 'stale')
        self.assertEqual(self.store.progress(self.articles)['en']['reviewed'], 0)
        self.store.save_many(self.articles, [self.change('en', status='reviewed')])
        self.assertEqual(effective_status(self.article, 'en', self.store.records()), 'reviewed')
        self.assertEqual(effective_status(self.article, 'fr', self.store.records()), 'stale')

    def test_spanish_title_changes_also_invalidate_translations(self):
        self.store.save_many(self.articles, [self.change(title='Título corregido')])
        self.assertEqual(effective_status(self.article, 'en', self.store.records()), 'stale')

    def test_same_batch_translations_refer_to_new_spanish(self):
        self.store.save_many(self.articles, [self.change('en', status='reviewed'),
            self.change('es', text='Corregido'), self.change('fr', status='reviewed')])
        for language in ('en', 'fr'):
            self.assertEqual(effective_status(self.article, language, self.store.records()), 'reviewed')

    def test_base_changes_expire_review(self):
        self.store.save_many(self.articles, [self.change('en', status='reviewed')])
        self.article.translations['en']['text'] = 'New draft.'
        self.assertEqual(effective_status(self.article, 'en', self.store.records()), 'stale')
        self.article.original = 'Nuevo original.'
        self.assertEqual(effective_status(self.article, 'en', self.store.records()), 'stale')

    def test_stale_archival_draft_is_not_approved_by_default(self):
        self.article.translations['en'].update(stale=True, status='reviewed')
        self.assertEqual(effective_status(self.article, 'en', {}), 'stale')

    def test_conflicting_batch_rolls_back_without_overwriting(self):
        old_change = self.change('en', text='Obsoleto')
        self.store.save_many(self.articles, [self.change('en', text='Actual')])
        with self.assertRaises(EditConflict):
            self.store.save_many(self.articles, [self.change('es', text='No guardar'), old_change])
        records = self.store.records()
        self.assertNotIn((*self.article.key, 'es'), records)
        self.assertEqual(records[(*self.article.key, 'en')]['text'], 'Actual')
        self.assertEqual(len(self.store.history((*self.article.key, 'en'))), 1)

    def test_two_instances_detect_conflicts(self):
        other = EditorialStore(self.directory.name)
        try:
            update = self.change('fr')
            other.save_many(self.articles, [update])
            with self.assertRaises(EditConflict):
                self.store.save_many(self.articles, [update])
        finally:
            other.close()

    def test_changed_spanish_in_another_window_cannot_be_approved_unseen(self):
        old_translation = self.change('fr', status='reviewed')
        self.store.save_many(self.articles, [self.change('es', text='Español de otra ventana')])
        with self.assertRaises(EditConflict):
            self.store.save_many(self.articles, [old_translation])
        self.assertNotIn((*self.article.key, 'fr'), self.store.records())
        self.store.save_many(self.articles, [self.change('fr', status='reviewed')])
        self.assertEqual(effective_status(self.article, 'fr', self.store.records()), 'reviewed')

    def test_invalid_or_duplicate_changes_leave_no_partial_records(self):
        for value in ({'text': '  '}, {'title': ''}, {'status': 'unknown'},
                      {'language': 'de'}, {'notes': None}, {'expected_revision': -1}):
            with self.assertRaises(ValueError):
                self.store.save_many(self.articles, [self.change('es'), self.change('en', **value)])
            self.assertEqual(self.store.records(), {})
        with self.assertRaises(ValueError):
            self.store.save_many(self.articles, [self.change(), self.change()])

    def test_backup_keeps_history_and_cannot_replace_live_database(self):
        self.store.save_many(self.articles, [self.change(text='Primera')])
        self.store.save_many(self.articles, [self.change(text='Segunda')])
        directory = Path(self.directory.name) / 'backup'
        directory.mkdir()
        self.store.backup(directory / DATABASE_NAME)
        backup = EditorialStore(directory)
        try:
            self.assertEqual(backup.records(), self.store.records())
            self.assertEqual(len(backup.history((*self.article.key, 'es'))), 2)
        finally:
            backup.close()
        with self.assertRaises(ValueError):
            self.store.backup(self.store.path)

    def test_csv_is_complete_utf8_and_neutralizes_formulas(self):
        self.store.save_many(self.articles, [self.change('fr', title='=CMD()', notes='  @formula')])
        path = Path(self.directory.name) / 'report.csv'
        self.store.export_csv(self.articles, path)
        with path.open(encoding='utf-8-sig', newline='') as stream:
            rows = list(csv.DictReader(stream))
        self.assertEqual(len(rows), 3)
        self.assertEqual(rows[2]['titulo'], "'=CMD()")
        self.assertEqual(rows[2]['notas'], "'  @formula")
        self.assertEqual(rows[0]['titulo'], 'Título')
        with self.assertRaises(ValueError):
            self.store.export_csv(self.articles, self.store.path)

    def test_unknown_database_version_is_not_reinitialized(self):
        directory = Path(self.directory.name) / 'future'
        directory.mkdir()
        path = directory / DATABASE_NAME
        with sqlite3.connect(path) as db:
            db.execute('PRAGMA user_version=99')
        before = path.read_bytes()
        with self.assertRaises(ValueError):
            EditorialStore(directory)
        self.assertEqual(path.read_bytes(), before)

    def test_default_location_checkout_and_installed(self):
        parent = Path(self.directory.name)
        (parent / '.git').mkdir()
        (parent / 'ernreader').mkdir()
        self.assertEqual(default_corrections_dir(parent / 'data'), parent / 'correcciones')
        with patch.object(state, '_state_dir', return_value=str(parent / 'user')):
            self.assertEqual(default_corrections_dir(parent / 'package/data'), parent / 'user/correcciones')

    def test_collection_contains_245_articles_and_735_language_versions(self):
        catalog = load_catalog(ROOT / 'data')
        self.assertEqual(len(catalog), 245)
        self.assertTrue(all(a.base(l)['text'] for a in catalog for l in LANGUAGES))
        self.assertEqual(sum(sum(c.values()) for c in self.store.progress(catalog).values()), 735)


@unittest.skipUnless(os.environ.get('ERN_TEST_GUI') == '1', 'requires a display')
class EditorGUITests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.state_patch = patch.object(state, '_state_dir', return_value=self.directory.name)
        self.state_patch.start()
        self.addCleanup(self.state_patch.stop)
        self.error_patch = patch('ernreader.editor.messagebox.showerror')
        self.errors = self.error_patch.start()
        self.addCleanup(self.error_patch.stop)
        self.app = Launcher(str(ROOT / 'data'), scale='1', restore=False, language='es',
                            corrections_dir=Path(self.directory.name) / 'edits')
        self.app.root.update()
        self.app.editor_button.invoke()
        self.app.root.update()
        self.editor = self.app._editor_window
        self.assertIsNotNone(self.editor)

    def tearDown(self):
        if self.app.root.winfo_exists():
            self.app.root.destroy()

    def edit(self, language, text):
        widget = self.editor.panels[language]['text']
        widget.delete('1.0', 'end')
        widget.insert('1.0', text)
        self.app.root.update()  # Fires the real <<Modified>> binding.

    def test_save_all_three_languages_reopen_and_preserve_bases(self):
        originals = {p: p.read_bytes() for p in (ROOT / 'data/ERNSC1-1').glob('translations/*/*.json')}
        first = self.editor.catalog[0]
        source = first.original
        for language in LANGUAGES:
            self.edit(language, f'Corrección {language}.\n\n  ASCII intacto  ')
            self.editor.panels[language]['notes'].insert('1.0', f'Nota {language}')
        self.editor.save_button.invoke()
        self.app.root.update()
        self.assertEqual(len(self.editor.store.records()), 3)
        self.assertEqual(self.editor.dirty_languages(), [])
        self.assertEqual(first.original, source)
        self.assertEqual(originals, {p: p.read_bytes() for p in originals})
        self.editor.close()
        self.app.editor_button.invoke()
        self.app.root.update()
        reopened = self.app._editor_window
        for language in LANGUAGES:
            self.assertEqual(reopened.payload(language)['text'], f'Corrección {language}.\n\n  ASCII intacto  ')
            self.assertEqual(reopened.payload(language)['notes'], f'Nota {language}')
        self.errors.assert_not_called()

    def test_ctrl_s_binding_and_review_confirmation(self):
        self.edit('es', 'Español corregido')
        text = self.editor.panels['es']['text']
        text.focus_force()
        self.app.root.update()
        text.event_generate('<Control-s>')
        self.app.root.update()
        self.assertEqual(len(self.editor.store.records()), 1)
        self.editor.review_button.invoke()
        self.app.root.update()
        article = self.editor.catalog[0]
        self.assertEqual(effective_status(article, 'es', self.editor.records), 'reviewed')
        self.edit('es', 'Nueva corrección')
        self.assertEqual(self.editor.payload('es')['status'], 'in_progress')

    def test_selection_cancel_keeps_edits_and_save_moves_to_target(self):
        self.edit('es', 'Sin perder')
        with patch('ernreader.editor.messagebox.askyesnocancel', return_value=None):
            self.editor.tree.selection_set('1')
            self.app.root.update()
        self.assertEqual(self.editor.current, 0)
        self.assertEqual(self.editor.payload('es')['text'], 'Sin perder')
        with patch('ernreader.editor.messagebox.askyesnocancel', return_value=True):
            self.editor.tree.selection_set('1')
            self.app.root.update()
        self.assertEqual(self.editor.current, 1)
        self.assertEqual(self.editor.tree.selection(), ('1',))
        self.assertEqual(self.editor.store.records()[(*self.editor.catalog[0].key, 'es')]['text'], 'Sin perder')

    def test_filter_events_and_reference_language(self):
        self.editor.issue_filter.current(1)
        self.editor.issue_filter.event_generate('<<ComboboxSelected>>')
        self.app.root.update()
        self.assertEqual(len(self.editor.tree.get_children()), 20)
        self.editor.reference_language.current(2)
        self.editor.reference_language.event_generate('<<ComboboxSelected>>')
        self.app.root.update()
        self.assertEqual(self.editor.reference.get('1.0', 'end-1c'), self.editor.catalog[0].base('fr')['text'])
        self.assertEqual(self.editor.reference.cget('state'), 'disabled')
        self.editor.tabs.select(1)
        self.editor.review_button.invoke()
        self.app.root.update()
        self.editor.language_filter.current(2)  # English
        self.editor.state_filter.current(3)  # Reviewed
        self.editor.state_filter.event_generate('<<ComboboxSelected>>')
        self.app.root.update()
        self.assertEqual(len(self.editor.tree.get_children()), 1)
        self.assertIn('English 1/245', self.editor.progress.cget('text'))

    def test_history_restore_does_not_delete_versions(self):
        self.edit('es', 'Primera corrección')
        self.editor.save_button.invoke()
        self.edit('es', 'Segunda corrección')
        self.editor.save_button.invoke()
        self.editor.history_button.invoke()
        self.app.root.update()
        history = self.editor.history_window
        history.versions.current(1)
        history.versions.event_generate('<<ComboboxSelected>>')
        self.app.root.update()
        self.assertIn('Primera corrección', history.preview.get('1.0', 'end'))
        history.restore_button.invoke()
        self.app.root.update()
        self.assertEqual(self.editor.payload('es')['text'], 'Primera corrección')
        self.assertEqual(self.editor.payload('es')['status'], 'in_progress')
        self.editor.save_button.invoke()
        self.app.root.update()
        rows = self.editor.store.history((*self.editor.catalog[0].key, 'es'))
        self.assertEqual([r['text'] for r in rows], ['Primera corrección', 'Segunda corrección', 'Primera corrección'])

    def test_root_and_editor_close_can_be_cancelled(self):
        self.edit('es', 'Sin guardar')
        with patch('ernreader.editor.messagebox.askyesnocancel', return_value=None):
            self.editor.top.event_generate('<Escape>')
            self.app.root.update()
            self.assertTrue(self.editor.top.winfo_exists())
            self.app._on_app_close()
            self.assertTrue(self.app.root.winfo_exists())

    def test_conflicts_do_not_discard_local_edits(self):
        article = self.editor.catalog[0]
        # The second handle deliberately opens the SAME editorial database.
        other = EditorialStore(self.editor.store.path.parent)
        try:
            base = working_copy(article, 'es', {})
            other.save_many(self.editor.catalog, [dict(base, issue_id=article.issue_id,
                form=article.form, language='es', expected_revision=0, text='Otra ventana')])
        finally:
            other.close()
        self.edit('es', 'Mis cambios')
        self.editor.save_button.invoke()
        self.app.root.update()
        self.errors.assert_called_once()
        self.assertEqual(self.editor.payload('es')['text'], 'Mis cambios')
        self.assertEqual(self.editor.store.records()[(*article.key, 'es')]['text'], 'Otra ventana')

    def test_export_buttons_write_report_and_consistent_backup(self):
        self.edit('es', 'Corregido')
        self.editor.save_button.invoke()
        report = Path(self.directory.name) / 'control.csv'
        backup = Path(self.directory.name) / 'backup.sqlite3'
        with patch('ernreader.editor.filedialog.asksaveasfilename', return_value=str(report)):
            self.editor.report_button.invoke()
        with patch('ernreader.editor.filedialog.asksaveasfilename', return_value=str(backup)):
            self.editor.backup_button.invoke()
        with report.open(encoding='utf-8-sig') as stream:
            self.assertEqual(len(list(csv.DictReader(stream))), 735)
        with sqlite3.connect(backup) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM history').fetchone()[0], 1)
        self.errors.assert_not_called()

    def test_export_rejects_archival_data_without_overwriting(self):
        original = ROOT / 'data/ERNSC1-1/manifest.json'
        before = original.read_bytes()
        with patch('ernreader.editor.filedialog.asksaveasfilename', return_value=str(original)):
            self.editor.report_button.invoke()
        self.errors.assert_called_once()
        self.assertEqual(original.read_bytes(), before)

    def test_reviewed_translation_is_flagged_after_spanish_save(self):
        self.editor.tabs.select(1)
        self.editor.review_button.invoke()
        self.app.root.update()
        self.edit('es', 'Español corregido después de revisar el inglés')
        self.editor.save_button.invoke()
        self.app.root.update()
        self.assertEqual(effective_status(self.editor.catalog[0], 'en', self.editor.records), 'stale')
        self.assertIn('Por actualizar', self.editor.tree.item('0', 'values')[3])
        self.assertIn('Vuelve a comprobar', self.editor.panels['en']['info'].cget('text'))
        self.editor.review_button.invoke()  # Explicitly reaffirms the same Reviewed status.
        self.app.root.update()
        self.assertEqual(effective_status(self.editor.catalog[0], 'en', self.editor.records), 'reviewed')

    def test_controls_remain_visible_at_minimum_size_in_all_ui_languages(self):
        self.app.root.geometry('360x320')
        self.app.root.update()
        self.assertTrue(self.app.editor_button.winfo_ismapped())
        for language in LANGUAGES:
            window = self.editor if language == 'es' else EditorWindow(
                self.app.root, ROOT / 'data', language, Path(self.directory.name) / language)
            try:
                window.top.geometry('820x640')
                self.app.root.update()
                window.review_button.invoke()  # Approve Spanish, then edit it to show warnings.
                window.panels['es']['text'].insert('end', '\nCorrección española.')
                self.app.root.update()
                window.save_button.invoke()
                self.app.root.update()
                for button in (window.save_button, window.review_button, window.history_button,
                               window.report_button, window.backup_button):
                    self.assertTrue(button.winfo_ismapped(), (language, button.cget('text')))
                    right = button.winfo_rootx() - window.top.winfo_rootx() + button.winfo_width()
                    self.assertLessEqual(right, window.top.winfo_width())
                for index, code in enumerate(LANGUAGES):
                    window.tabs.select(index)
                    self.app.root.update()
                    self.assertTrue(window.panels[code]['notes'].winfo_ismapped())
                    self.assertGreater(window.panels[code]['text'].winfo_height(), 20)
            finally:
                if window is not self.editor:
                    window.top.destroy()


if __name__ == '__main__':
    unittest.main()
