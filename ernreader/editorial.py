"""Editorial working copies and revision history; archival data is read-only."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import csv
import json
import os
from pathlib import Path
import sqlite3
import tempfile

from . import state
from .translations import load_drafts, source_hash, source_text

LANGUAGES = ('es', 'en', 'fr')
STATUSES = ('pending', 'in_progress', 'reviewed')
DATABASE_NAME = 'correcciones.sqlite3'


def version_hash(title, text):
    return source_hash(json.dumps([title, text], ensure_ascii=False))


def default_corrections_dir(data_dir):
    """Keep checkout edits portable; installed applications use user data."""
    parent = Path(data_dir).resolve().parent
    if (parent / '.git').exists() and (parent / 'ernreader').is_dir():
        return parent / 'correcciones'
    return Path(state._state_dir()) / 'correcciones'


@dataclass
class Article:
    issue_id: str
    form: str
    title: str
    original: str
    translations: dict

    @property
    def key(self):
        return self.issue_id, self.form

    def base(self, language):
        if language == 'es':
            return {'title': self.title, 'text': self.original, 'status': 'pending'}
        draft = self.translations.get(language, {})
        return {'title': draft.get('title', self.title), 'text': draft.get('text', ''),
                'status': 'reviewed' if draft.get('status') == 'reviewed' else 'pending',
                'stale': draft.get('stale', False)}


def load_catalog(data_dir):
    drafts = {language: {(d['issue_id'], d['form']): d for d in load_drafts(data_dir, language)}
              for language in ('en', 'fr')}
    articles = []
    for folder in sorted(Path(data_dir).glob('*/manifest.json')):
        manifest = json.loads(folder.read_text(encoding='utf-8'))
        for form, definition in manifest['forms'].items():
            original = source_text(folder.parent, form)
            if original.strip():
                key = folder.parent.name, form
                articles.append(Article(key[0], form, definition.get('caption') or form,
                                        original, {language: values[key] for language, values
                                                   in drafts.items() if key in values}))
    return articles


def working_copy(article, language, records):
    saved = records.get((*article.key, language))
    if saved:
        return dict(saved)
    base = article.base(language)
    return {'title': base['title'], 'text': base['text'], 'status': base['status'],
            'notes': '', 'revision': 0, 'updated_at': ''}


def spanish_reference(article, records):
    copy = working_copy(article, 'es', records)
    return version_hash(copy['title'], copy['text'])


def effective_status(article, language, records):
    """Approval expires when its source, draft or corrected Spanish changes."""
    saved = records.get((*article.key, language))
    base = article.base(language)
    if saved:
        if (saved['source_sha256'] != source_hash(article.original)
                or saved['base_sha256'] != version_hash(base['title'], base['text'])):
            return 'stale'
    elif base.get('stale'):
        return 'stale'
    if language != 'es':
        original_reference = version_hash(article.title, article.original)
        expected = saved['reference_sha256'] if saved else original_reference
        if expected != spanish_reference(article, records):
            return 'stale'
    return saved['status'] if saved else base['status']


class EditConflict(ValueError):
    """Another editor saved this working copy since it was loaded."""


class EditorialStore:
    def __init__(self, directory):
        self.path = Path(directory).resolve() / DATABASE_NAME
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(self.path, timeout=10)
        try:
            version = self.db.execute('PRAGMA user_version').fetchone()[0]
            if version not in (0, 1):
                raise ValueError('Unsupported editorial database version')
            with self.db:
                self.db.execute('''CREATE TABLE IF NOT EXISTS current (
                    issue_id TEXT NOT NULL, form TEXT NOT NULL, language TEXT NOT NULL,
                    revision INTEGER NOT NULL, payload TEXT NOT NULL, updated_at TEXT NOT NULL,
                    PRIMARY KEY (issue_id, form, language))''')
                self.db.execute('''CREATE TABLE IF NOT EXISTS history (
                    issue_id TEXT NOT NULL, form TEXT NOT NULL, language TEXT NOT NULL,
                    revision INTEGER NOT NULL, payload TEXT NOT NULL, updated_at TEXT NOT NULL,
                    PRIMARY KEY (issue_id, form, language, revision))''')
                self.db.execute('PRAGMA user_version = 1')
        except Exception:
            self.db.close()
            raise

    def close(self):
        self.db.close()

    @staticmethod
    def _record(row):
        revision, payload, updated_at = row
        return dict(json.loads(payload), revision=revision, updated_at=updated_at)

    def records(self):
        return {(issue, form, language): self._record((revision, payload, updated))
                for issue, form, language, revision, payload, updated
                in self.db.execute('SELECT * FROM current')}

    def history(self, key):
        return [self._record(row) for row in self.db.execute(
            'SELECT revision, payload, updated_at FROM history '
            'WHERE issue_id=? AND form=? AND language=? ORDER BY revision DESC', key)]

    def save_many(self, articles, updates):
        """Validate and save an entire article atomically with optimistic locks."""
        catalog = {a.key: a for a in articles}
        keys = set()
        for change in updates:
            key = change['issue_id'], change['form'], change['language']
            if key[:2] not in catalog or key[2] not in LANGUAGES or key in keys:
                raise ValueError('Invalid or duplicate article/language')
            keys.add(key)
            if change['status'] not in STATUSES:
                raise ValueError('Invalid review status')
            if not all(isinstance(change.get(k), str) for k in ('title', 'text', 'notes')):
                raise ValueError('Title, text and notes must be strings')
            if not change['title'].strip() or not change['text'].strip():
                raise ValueError('Title and text cannot be empty')
            if type(change.get('expected_revision')) is not int or change['expected_revision'] < 0:
                raise ValueError('Invalid expected revision')
            if key[2] != 'es' and not isinstance(change.get('expected_reference_sha256'), str):
                raise ValueError('Missing expected Spanish reference')
        try:
            self.db.execute('BEGIN IMMEDIATE')
            saved = self.records()
            for change in updates:
                key = change['issue_id'], change['form'], change['language']
                if saved.get(key, {}).get('revision', 0) != change['expected_revision']:
                    raise EditConflict('/'.join(key))
                if (key[2] != 'es' and change['expected_reference_sha256'] !=
                        spanish_reference(catalog[key[:2]], saved)):
                    raise EditConflict('/'.join((*key[:2], 'es')))
            # All translations saved together refer to the NEW Spanish version.
            references = dict(saved)
            for change in updates:
                if change['language'] == 'es':
                    references[(change['issue_id'], change['form'], 'es')] = change
            updated_at = datetime.now(timezone.utc).isoformat(timespec='seconds')
            for change in updates:
                key = change['issue_id'], change['form'], change['language']
                article = catalog[key[:2]]
                base = article.base(key[2])
                payload = {k: change[k] for k in ('title', 'text', 'status', 'notes')}
                payload.update(source_sha256=source_hash(article.original),
                               base_sha256=version_hash(base['title'], base['text']),
                               reference_sha256=spanish_reference(article, references))
                row = (*key, change['expected_revision'] + 1,
                       json.dumps(payload, ensure_ascii=False), updated_at)
                self.db.execute('INSERT INTO history VALUES (?,?,?,?,?,?)', row)
                self.db.execute('INSERT OR REPLACE INTO current VALUES (?,?,?,?,?,?)', row)
            self.db.commit()
        except Exception:
            self.db.rollback()
            raise

    def progress(self, articles):
        records = self.records()
        return {language: {status: sum(effective_status(a, language, records) == status
                                      for a in articles)
                           for status in (*STATUSES, 'stale')}
                for language in LANGUAGES}

    def backup(self, destination):
        """SQLite's backup API gives a consistent copy, including all history."""
        destination = Path(destination).resolve()
        if destination == self.path:
            raise ValueError('Choose a different path for the backup')
        fd, temporary = tempfile.mkstemp(prefix='.ern-backup-', dir=destination.parent)
        os.close(fd)
        try:
            target = sqlite3.connect(temporary)
            try:
                self.db.backup(target)
            finally:
                target.close()
            os.replace(temporary, destination)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)

    def export_csv(self, articles, destination):
        destination = Path(destination).resolve()
        if destination == self.path:
            raise ValueError('The report cannot replace the editorial database')
        records = self.records()
        fd, temporary = tempfile.mkstemp(prefix='.ern-report-', dir=destination.parent)
        try:
            with os.fdopen(fd, 'w', encoding='utf-8-sig', newline='') as stream:
                writer = csv.writer(stream)
                writer.writerow(('numero', 'formulario', 'idioma', 'titulo', 'estado',
                                 'revision', 'ultima_modificacion', 'notas'))
                for article in articles:
                    for language in LANGUAGES:
                        copy = working_copy(article, language, records)
                        row = (article.issue_id, article.form, language, copy['title'],
                               effective_status(article, language, records), copy['revision'],
                               copy['updated_at'], copy['notes'])
                        # Neutralize spreadsheet formulas in user-authored cells.
                        writer.writerow(["'" + v if isinstance(v, str) and
                                         v.lstrip().startswith(('=', '+', '-', '@')) else v for v in row])
            os.replace(temporary, destination)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)
