"""Simple three-language correction desk with saved progress and history."""
from __future__ import annotations

from pathlib import Path
import sqlite3
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
from tkinter.scrolledtext import ScrolledText
import unicodedata

from . import i18n, theme
from .editorial import (EditorialStore, EditConflict, LANGUAGES, STATUSES,
                        default_corrections_dir, effective_status, load_catalog,
                        working_copy, version_hash)

FIELDS = ('title', 'text', 'status', 'notes')


def folded(text):
    return ''.join(c for c in unicodedata.normalize('NFD', text.casefold())
                   if not unicodedata.combining(c))


class EditorWindow:
    def __init__(self, master, data_dir, language='es', corrections_dir=None):
        self.language = language
        self.catalog_dir = Path(data_dir).resolve()
        self.catalog = load_catalog(data_dir)
        directory = Path(corrections_dir or default_corrections_dir(data_dir)).resolve()
        if directory.is_relative_to(self.catalog_dir):
            raise ValueError(self.tr('editor_protected'))
        self.store = EditorialStore(directory)
        try:
            self.records = self.store.records()
        except Exception:
            self.store.close()
            raise
        self.current = None
        self.loaded = {}
        self.panels = {}
        self.force_save = set()
        self._loading = False
        self._refreshing = False
        self._closed = False
        self._filter_job = None
        self.top = tk.Toplevel(master)
        self.top.title('El Radiaktivo Newz — ' + self.tr('corrections'))
        self.top.configure(bg=theme.BUTTON_FACE)
        width = min(theme.s(1080), self.top.winfo_screenwidth() - 80)
        height = min(theme.s(760), self.top.winfo_screenheight() - 100)
        self.top.geometry(f'{width}x{height}')
        self.top.minsize(min(theme.s(820), width), min(theme.s(640), height))
        self.top.protocol('WM_DELETE_WINDOW', self.close)
        self.top.bind('<Escape>', lambda event: self.close())
        self.top.bind('<Control-s>', self._save_event)
        self.top.bind('<Control-S>', self._save_event)
        self.top.bind('<Destroy>', self._destroyed, add='+')
        self._build()
        self.refresh()
        if self.catalog:
            self.tree.selection_set('0')
            self._load_article(0)
        else:
            self.notice.configure(text=self.tr('editor_empty'))

    def tr(self, key):
        return i18n.tr(key, self.language)

    def status_label(self, status):
        return self.tr('editor_' + status)

    def _button(self, parent, key, command):
        button = tk.Button(parent, text=self.tr(key), command=command,
                           font=theme.ui_font(8), bg=theme.BUTTON_FACE, fg=theme.WINDOW_TEXT)
        button.pack(side='left', padx=3)
        return button

    def _build(self):
        filters = tk.Frame(self.top, bg=theme.BUTTON_FACE)
        filters.pack(fill='x', padx=8, pady=6)
        tk.Label(filters, text=self.tr('search_label'), bg=theme.BUTTON_FACE).pack(side='left')
        self.query = tk.StringVar()
        self.search_entry = ttk.Entry(filters, textvariable=self.query, width=24)
        self.search_entry.pack(side='left', fill='x', expand=True, padx=4)
        self.query.trace_add('write', self._schedule_filter)
        self.issue_filter = ttk.Combobox(filters, state='readonly', width=13,
                                       values=[self.tr('editor_issue') + ': ' + self.tr('editor_all')] +
                                              sorted({a.issue_id for a in self.catalog}))
        self.issue_filter.current(0)
        self.issue_filter.pack(side='left', padx=4)
        self.language_filter = ttk.Combobox(filters, state='readonly', width=12,
                                         values=[self.tr('language') + ' ' + self.tr('editor_all')] +
                                                list(i18n.LANGUAGES.values()))
        self.language_filter.current(0)
        self.language_filter.pack(side='left', padx=4)
        self.state_filter = ttk.Combobox(filters, state='readonly', width=18,
                                       values=[self.tr('editor_state') + ': ' + self.tr('editor_all')] +
                                              [self.status_label(s) for s in (*STATUSES, 'stale')])
        self.state_filter.current(0)
        self.state_filter.pack(side='left', padx=4)
        for widget in (self.issue_filter, self.language_filter, self.state_filter):
            widget.bind('<<ComboboxSelected>>', lambda event: self.refresh())
        self._button(filters, 'reload', self.reload)
        self.progress = tk.Label(self.top, anchor='w', bg=theme.BUTTON_FACE, font=theme.ui_font(9))
        self.progress.pack(fill='x', padx=8)
        listing = tk.Frame(self.top)
        listing.pack(fill='x', padx=8, pady=4)
        self.tree = ttk.Treeview(listing, columns=('issue', 'title', *LANGUAGES),
                                 show='headings', height=6, selectmode='browse')
        for column, label, width in (('issue', self.tr('editor_issue'), 100),
                                     ('title', self.tr('editor_title'), 360),
                                     *((code, name, 135) for code, name in i18n.LANGUAGES.items())):
            self.tree.heading(column, text=label)
            self.tree.column(column, width=theme.s(width), minwidth=60, stretch=column == 'title')
        scrollbar = ttk.Scrollbar(listing, command=self.tree.yview)
        self.tree.configure(yscrollcommand=scrollbar.set)
        self.tree.pack(side='left', fill='both', expand=True)
        scrollbar.pack(side='right', fill='y')
        self.tree.bind('<<TreeviewSelect>>', self._selected)
        self.article_label = tk.Label(self.top, anchor='w', bg=theme.BUTTON_FACE,
                                      font=theme.ui_font(9, bold=True))
        self.article_label.pack(fill='x', padx=8)
        self.wrap_var = tk.BooleanVar(value=True)
        tk.Checkbutton(self.top, text=self.tr('wrap_lines'), variable=self.wrap_var,
                       command=self._set_wrap, bg=theme.BUTTON_FACE).pack(anchor='w', padx=8)
        panes = tk.PanedWindow(self.top, orient='horizontal', sashwidth=8, bg=theme.BUTTON_FACE)
        panes.pack(fill='both', expand=True, padx=8, pady=4)
        reference = tk.Frame(panes, bg=theme.BUTTON_FACE)
        reference_bar = tk.Frame(reference, bg=theme.BUTTON_FACE)
        reference_bar.pack(fill='x')
        tk.Label(reference_bar, text=self.tr('editor_reference'), bg=theme.BUTTON_FACE).pack(side='left')
        self.reference_language = ttk.Combobox(reference_bar, state='readonly', width=10,
                                             values=list(i18n.LANGUAGES.values()))
        self.reference_language.current(0)
        self.reference_language.pack(side='right')
        self.reference_language.bind('<<ComboboxSelected>>', lambda event: self._reference())
        self.reference, self.reference_scroll = self._text(reference, readonly=True)
        panes.add(reference, stretch='always')
        edit_frame = tk.Frame(panes, bg=theme.BUTTON_FACE)
        self.tabs = ttk.Notebook(edit_frame)
        self.tabs.pack(fill='both', expand=True)
        for language, label in i18n.LANGUAGES.items():
            frame = tk.Frame(self.tabs, bg=theme.BUTTON_FACE)
            self.tabs.add(frame, text=label)
            notes_box = tk.Frame(frame, bg=theme.BUTTON_FACE)
            notes_box.pack(side='bottom', fill='x')
            tk.Label(notes_box, text=self.tr('editor_notes'), anchor='w', bg=theme.BUTTON_FACE).pack(fill='x', padx=4)
            notes = ScrolledText(notes_box, height=2, wrap='word', undo=True, font=theme.ui_font(9))
            notes.pack(fill='x', padx=4, pady=(0, 4))
            title = tk.StringVar()
            ttk.Entry(frame, textvariable=title).pack(fill='x', padx=4, pady=4)
            status_row = tk.Frame(frame, bg=theme.BUTTON_FACE)
            status_row.pack(fill='x', padx=4)
            tk.Label(status_row, text=self.tr('editor_state'), bg=theme.BUTTON_FACE).pack(side='left')
            status = tk.StringVar()
            combo = ttk.Combobox(status_row, state='readonly', textvariable=status,
                                 values=[self.status_label(s) for s in STATUSES], width=16)
            combo.pack(side='left', padx=4)
            combo.bind('<<ComboboxSelected>>', lambda event, code=language: self._status_chosen(code))
            info = tk.Label(frame, anchor='w', justify='left', wraplength=430,
                            bg=theme.BUTTON_FACE, fg='#8B4513', font=theme.ui_font(8))
            info.pack(fill='x', padx=4)
            info.bind('<Configure>', lambda event, label=info: label.configure(
                wraplength=max(120, event.width - 8)))
            text, horizontal = self._text(frame)
            self.panels[language] = dict(title=title, status=status, combo=combo, text=text,
                                         notes=notes, info=info, horizontal=horizontal)
            title.trace_add('write', lambda *args, code=language: self._changed(code, content=True))
            status.trace_add('write', lambda *args, code=language: self._changed(code))
            text.bind('<<Modified>>', lambda event, code=language: self._modified(code, 'text'))
            notes.bind('<<Modified>>', lambda event, code=language: self._modified(code, 'notes'))
        panes.add(edit_frame, stretch='always')
        footer = tk.Frame(self.top, bg=theme.BUTTON_FACE)
        # Allocate controls before the expanding text area, even at minimum size.
        footer.pack(side='bottom', fill='x', before=filters)
        actions = tk.Frame(footer, bg=theme.BUTTON_FACE)
        actions.pack(fill='x', padx=5, pady=4)
        self.save_button = self._button(actions, 'editor_save', self.save)
        self.review_button = self._button(actions, 'editor_mark', self.mark_reviewed)
        self.history_button = self._button(actions, 'editor_history', self.open_history)
        exports = tk.Frame(footer, bg=theme.BUTTON_FACE)
        exports.pack(fill='x', padx=5, pady=(0, 4))
        self.report_button = self._button(exports, 'editor_report', self.export_csv)
        self.backup_button = self._button(exports, 'editor_backup', self.backup)
        self.notice = tk.Label(footer, anchor='w', bg=theme.BUTTON_FACE, font=theme.ui_font(8))
        self.notice.pack(fill='x', padx=8)
        tk.Label(footer, text=str(self.store.path), anchor='w', bg=theme.BUTTON_FACE,
                 font=theme.ui_font(8)).pack(fill='x', padx=8, pady=(0, 4))

    @staticmethod
    def _text(parent, readonly=False):
        box = tk.Frame(parent)
        box.pack(fill='both', expand=True, padx=4, pady=4)
        text = ScrolledText(box, wrap='word', width=40, height=10, undo=not readonly,
                            font=theme.mono_font(theme.s(10)), bg=theme.WINDOW, fg=theme.WINDOW_TEXT)
        text.pack(fill='both', expand=True)
        horizontal = ttk.Scrollbar(box, orient='horizontal', command=text.xview)
        text.configure(xscrollcommand=horizontal.set)
        if readonly:
            text.configure(state='disabled')
        return text, horizontal

    def _set_wrap(self):
        widgets = [(self.reference, self.reference_scroll)]
        widgets += [(p['text'], p['horizontal']) for p in self.panels.values()]
        for text, scrollbar in widgets:
            text.configure(wrap='word' if self.wrap_var.get() else 'none')
            if self.wrap_var.get():
                scrollbar.pack_forget()
            else:
                scrollbar.pack(fill='x', side='bottom')

    def _schedule_filter(self, *args):
        if self._filter_job:
            self.top.after_cancel(self._filter_job)
        self._filter_job = self.top.after(150, self.refresh)

    def refresh(self):
        if self._filter_job:
            self.top.after_cancel(self._filter_job)
        self._filter_job = None
        self._refreshing = True
        try:
            self.tree.delete(*self.tree.get_children())
            query = folded(self.query.get().strip())
            selected_issue = self.issue_filter.get() if self.issue_filter.current() > 0 else None
            languages = LANGUAGES if self.language_filter.current() == 0 else (LANGUAGES[self.language_filter.current() - 1],)
            chosen = self.state_filter.current()
            status_filter = (*STATUSES, 'stale')[chosen - 1] if chosen > 0 else None
            for index, article in enumerate(self.catalog):
                statuses = {code: effective_status(article, code, self.records) for code in LANGUAGES}
                if selected_issue and article.issue_id != selected_issue:
                    continue
                if query and query not in folded(f'{article.issue_id} {article.form} {article.title}'):
                    continue
                if status_filter and not any(statuses[code] == status_filter for code in languages):
                    continue
                self.tree.insert('', 'end', iid=str(index), values=(article.issue_id, article.title,
                                 *(self.status_label(statuses[code]) for code in LANGUAGES)))
            if self.current is not None and self.tree.exists(str(self.current)):
                self.tree.selection_set(str(self.current))
            counts = {code: sum(effective_status(a, code, self.records) == 'reviewed' for a in self.catalog)
                      for code in LANGUAGES}
            self.progress.configure(text=self.tr('editor_progress') + ': ' + '  ·  '.join(
                f'{i18n.LANGUAGES[code]} {counts[code]}/{len(self.catalog)}' for code in LANGUAGES))
        finally:
            self._refreshing = False

    def _selected(self, event=None):
        selection = self.tree.selection()
        if self._refreshing or not selection:
            return
        index = int(selection[0])
        if index == self.current:
            return
        if not self.can_leave():
            if self.current is not None and self.tree.exists(str(self.current)):
                self.tree.selection_set(str(self.current))
            else:
                self.tree.selection_remove(*selection)
            return
        self._load_article(index)
        if self.tree.exists(str(index)):
            self.tree.selection_set(str(index))

    @staticmethod
    def _replace(widget, text, readonly=False):
        widget.configure(state='normal')
        widget.delete('1.0', 'end')
        widget.insert('1.0', text)
        widget.edit_reset()
        widget.edit_modified(False)
        if readonly:
            widget.configure(state='disabled')

    def _load_article(self, index):
        self._loading = True
        try:
            self.current = index
            self.force_save.clear()
            article = self.catalog[index]
            self.article_label.configure(text=f'{article.issue_id} · {article.form} · {article.title}')
            self.loaded = {code: working_copy(article, code, self.records) for code in LANGUAGES}
            for code, copy in self.loaded.items():
                panel = self.panels[code]
                panel['title'].set(copy['title'])
                panel['status'].set(self.status_label(copy['status']))
                self._replace(panel['text'], copy['text'])
                self._replace(panel['notes'], copy['notes'])
                stale = effective_status(article, code, self.records) == 'stale'
                panel['info'].configure(text=self.tr('editor_warning') if stale else
                                         self.tr('editor_missing') if not copy['text'] else '')
            self._reference()
            self.notice.configure(text='')
        finally:
            self._loading = False

    def _reference(self):
        if self.current is not None:
            language = LANGUAGES[max(0, self.reference_language.current())]
            self._replace(self.reference, self.catalog[self.current].base(language)['text'], readonly=True)

    def payload(self, language):
        panel = self.panels[language]
        return {'title': panel['title'].get(), 'text': panel['text'].get('1.0', 'end-1c'),
                'notes': panel['notes'].get('1.0', 'end-1c'),
                'status': STATUSES[[self.status_label(s) for s in STATUSES].index(panel['status'].get())]}

    def dirty_languages(self):
        return [code for code in LANGUAGES if code in self.loaded and
                (code in self.force_save or any(self.payload(code)[k] != self.loaded[code][k] for k in FIELDS))]

    def _changed(self, language, content=False):
        if self._loading or language not in self.loaded:
            return
        if content:
            copy = self.payload(language)
            if copy['status'] in ('pending', 'reviewed') and any(copy[k] != self.loaded[language][k] for k in ('title', 'text')):
                self.panels[language]['status'].set(self.status_label('in_progress'))
        self.notice.configure(text=self.tr('editor_dirty') if self.dirty_languages() else '')

    def _modified(self, language, name):
        widget = self.panels[language][name]
        if widget.edit_modified():
            widget.edit_modified(False)
            self._changed(language, content=name == 'text')

    def _status_chosen(self, language):
        if not self._loading:
            # Selecting the SAME status explicitly can reaffirm a stale review.
            self.force_save.add(language)
            self._changed(language)

    def _save_event(self, event):
        self.save()
        return 'break'

    def save(self):
        changed = self.dirty_languages()
        if not changed or self.current is None:
            self.notice.configure(text=self.tr('editor_no_changes'))
            return True
        article = self.catalog[self.current]
        updates = [dict(self.payload(code), issue_id=article.issue_id, form=article.form,
                        language=code, expected_revision=self.loaded[code]['revision'],
                        expected_reference_sha256=version_hash(self.loaded['es']['title'], self.loaded['es']['text']))
                   for code in changed]
        try:
            self.store.save_many(self.catalog, updates)
            self.records = self.store.records()
            self._load_article(self.current)
            self.refresh()
            self.notice.configure(text=self.tr('editor_saved'))
            return True
        except EditConflict:
            messagebox.showerror(self.tr('corrections'), self.tr('editor_conflict'), parent=self.top)
        except (OSError, sqlite3.Error, ValueError) as exc:
            self._error(exc)
        return False

    def mark_reviewed(self):
        if self.current is not None:
            code = LANGUAGES[self.tabs.index('current')]
            self.panels[code]['status'].set(self.status_label('reviewed'))
            self.force_save.add(code)
            self.save()

    def can_leave(self):
        if not self.dirty_languages():
            return True
        answer = messagebox.askyesnocancel(self.tr('corrections'), self.tr('editor_confirm'), parent=self.top)
        return self.save() if answer is True else answer is False

    def reload(self):
        if self.can_leave():
            try:
                # Also re-read external changes to archival drafts; never change them.
                current_key = self.catalog[self.current].key if self.current is not None else None
                catalog = load_catalog(self.catalog_dir)
                records = self.store.records()
                self.catalog, self.records = catalog, records
                index = next((i for i, a in enumerate(catalog) if a.key == current_key), 0)
                if catalog:
                    self._load_article(index)
                else:
                    self.current, self.loaded = None, {}
                    self.force_save.clear()
                    self.article_label.configure(text='')
                    self._replace(self.reference, '', readonly=True)
                    self._loading = True
                    try:
                        for panel in self.panels.values():
                            panel['title'].set('')
                            panel['status'].set(self.status_label('pending'))
                            for field in ('text', 'notes'):
                                self._replace(panel[field], '')
                            panel['info'].configure(text='')
                    finally:
                        self._loading = False
                    self.notice.configure(text=self.tr('editor_empty'))
                issues = [self.tr('editor_issue') + ': ' + self.tr('editor_all')] + sorted({a.issue_id for a in catalog})
                old_issue = self.issue_filter.get()
                self.issue_filter.configure(values=issues)
                self.issue_filter.current(issues.index(old_issue) if old_issue in issues else 0)
                self.refresh()
            except (OSError, sqlite3.Error, ValueError) as exc:
                self._error(exc)

    def _error(self, exc):
        messagebox.showerror(self.tr('editor_error'), str(exc), parent=self.top)

    def open_history(self):
        if self.current is None:
            return
        code = LANGUAGES[self.tabs.index('current')]
        rows = self.store.history((*self.catalog[self.current].key, code))
        if not rows:
            messagebox.showinfo(self.tr('editor_history'), self.tr('editor_no_history'), parent=self.top)
            return
        self.history_window = HistoryWindow(self, code, rows)

    def _export(self, backup=False):
        if not self.can_leave():
            return
        path = filedialog.asksaveasfilename(parent=self.top,
            title=self.tr('editor_backup' if backup else 'editor_report'),
            defaultextension='.sqlite3' if backup else '.csv',
            initialfile='correcciones-respaldo.sqlite3' if backup else 'control-correcciones.csv',
            filetypes=[('SQLite' if backup else 'CSV', '*.sqlite3' if backup else '*.csv')])
        if path:
            try:
                if Path(path).resolve().is_relative_to(self.catalog_dir):
                    raise ValueError(self.tr('editor_protected'))
                if backup:
                    self.store.backup(path)
                else:
                    self.store.export_csv(self.catalog, path)
                self.notice.configure(text=self.tr('editor_exported') + ': ' + path)
            except (OSError, sqlite3.Error, ValueError) as exc:
                self._error(exc)

    def export_csv(self):
        self._export()

    def backup(self):
        self._export(backup=True)

    def close(self):
        if self.can_leave():
            self.top.destroy()

    def _destroyed(self, event):
        if event.widget is self.top and not self._closed:
            self._closed = True
            if self._filter_job:
                self.top.after_cancel(self._filter_job)
            self.store.close()


class HistoryWindow:
    def __init__(self, editor, language, records):
        self.editor, self.language, self.records = editor, language, records
        self.top = tk.Toplevel(editor.top)
        self.top.title(editor.tr('editor_history') + ' — ' + i18n.LANGUAGES[language])
        self.top.geometry(f'{theme.s(740)}x{theme.s(530)}')
        self.top.transient(editor.top)
        self.top.grab_set()
        self.versions = ttk.Combobox(self.top, state='readonly', values=[
            f'{r["revision"]} · {r["updated_at"]} · {editor.status_label(r["status"])}' for r in records])
        self.versions.pack(fill='x', padx=8, pady=8)
        self.versions.current(0)
        self.versions.bind('<<ComboboxSelected>>', lambda event: self.show())
        footer = tk.Frame(self.top)
        footer.pack(side='bottom', fill='x')
        tk.Label(footer, text=editor.tr('editor_restore_hint'), wraplength=680, justify='left').pack(fill='x', padx=8, pady=4)
        buttons = tk.Frame(footer)
        buttons.pack(fill='x', padx=8, pady=8)
        self.restore_button = editor._button(buttons, 'editor_restore', self.restore)
        editor._button(buttons, 'editor_close', self.top.destroy)
        self.preview = ScrolledText(self.top, wrap='word', font=theme.mono_font(theme.s(10)))
        self.preview.pack(fill='both', expand=True, padx=8)
        self.show()

    def show(self):
        record = self.records[self.versions.current()]
        self.editor._replace(self.preview, record['title'] + '\n\n' + record['text'] +
                             '\n\n' + self.editor.tr('editor_notes') + ':\n' + record['notes'], readonly=True)

    def restore(self):
        editor = self.editor
        if self.language in editor.dirty_languages() and not messagebox.askyesno(
                editor.tr('editor_history'), editor.tr('editor_restore_confirm'), parent=self.top):
            return
        record = self.records[self.versions.current()]
        panel = editor.panels[self.language]
        editor._loading = True
        try:
            panel['title'].set(record['title'])
            panel['status'].set(editor.status_label('in_progress'))
            editor._replace(panel['text'], record['text'])
            editor._replace(panel['notes'], record['notes'])
        finally:
            editor._loading = False
        editor._changed(self.language)
        self.top.destroy()
