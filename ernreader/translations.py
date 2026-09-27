"""Reviewable translations displayed alongside their untouched sources."""

import hashlib
import json
from pathlib import Path
import tkinter as tk
from tkinter import ttk
from tkinter.scrolledtext import ScrolledText

from . import i18n, theme


def source_text(issue_dir, form_name):
    """Extract article prose in visual reading order, including nested containers."""
    root = Path(issue_dir)
    manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
    parts = []

    def collect(controls):
        for control in sorted(controls, key=lambda c: (c.get("y") or 0, c.get("x") or 0)):
            if control.get("text_file"):
                parts.append((root / control["text_file"]).read_text(encoding="utf-8"))
            elif len(control.get("text") or "") > 200:
                parts.append(control["text"])
            collect(control.get("children") or [])

    collect(manifest["forms"][form_name].get("controls") or [])
    return "\n\n".join(parts)


def source_hash(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def load_drafts(data_dir, language):
    """Load valid drafts; malformed files never stop the collection browser."""
    if language not in ("en", "fr"):
        return []
    drafts = []
    for path in sorted(Path(data_dir).glob(f"*/translations/{language}/*.json")):
        try:
            record = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(record, dict):
                continue
            if not all(isinstance(record.get(k), str) and record[k].strip()
                       for k in ("form", "title", "text", "source_sha256")):
                continue
            if record.get("status") not in ("draft", "reviewed"):
                continue
            if not isinstance(record.get("notes", ""), str):
                continue
            issue_dir = path.parents[2]
            original = source_text(issue_dir, record["form"])
            drafts.append(dict(record, original=original, issue_id=issue_dir.name,
                               stale=source_hash(original) != record["source_sha256"]))
        except (OSError, ValueError, KeyError, TypeError):
            continue
    return drafts


class TranslationWindow:
    """Read-only side-by-side review; JSON drafts can be edited externally."""

    def __init__(self, master, data_dir, language):
        self.data_dir = data_dir
        self.language = language
        self.top = tk.Toplevel(master)
        self.top.title(i18n.tr("translations", language))
        self.top.configure(bg=theme.BUTTON_FACE)
        self.top.geometry(f"{theme.s(900)}x{theme.s(600)}")
        self.top.minsize(theme.s(560), theme.s(360))
        self.top.bind("<Escape>", lambda event: self.top.destroy())
        toolbar = tk.Frame(self.top, bg=theme.BUTTON_FACE)
        toolbar.pack(fill="x", padx=8, pady=8)
        self.language_var = tk.StringVar(value=language if language in ("en", "fr") else "en")
        language_menu = ttk.Combobox(toolbar, state="readonly", width=10,
                                    values=("en", "fr"), textvariable=self.language_var)
        language_menu.pack(side="left")
        language_menu.bind("<<ComboboxSelected>>", lambda event: self.reload())
        self.articles = ttk.Combobox(toolbar, state="readonly")
        self.articles.pack(side="left", fill="x", expand=True, padx=8)
        self.articles.bind("<<ComboboxSelected>>", lambda event: self.show())
        tk.Button(toolbar, text=i18n.tr("reload", language),
                  bg=theme.BUTTON_FACE, fg=theme.WINDOW_TEXT,
                  font=theme.ui_font(8), command=self.reload).pack(side="right")
        self.status = tk.Label(self.top, anchor="w", wraplength=800,
                               bg=theme.BUTTON_FACE, fg=theme.WINDOW_TEXT,
                               font=theme.ui_font(9))
        self.status.pack(fill="x", padx=8)
        self.wrap_var = tk.BooleanVar(value=True)
        self.wrap_check = tk.Checkbutton(
            self.top, text=i18n.tr("wrap_lines", language), variable=self.wrap_var,
            command=self._set_wrap, bg=theme.BUTTON_FACE, fg=theme.WINDOW_TEXT,
            font=theme.ui_font(8))
        self.wrap_check.pack(anchor="w", padx=8)
        self._horizontal_scrollbars = []
        panes = tk.PanedWindow(self.top, orient="horizontal", sashwidth=8, bg=theme.BUTTON_FACE)
        panes.pack(fill="both", expand=True, padx=8, pady=8)
        self.original = self._pane(panes, i18n.tr("original", language))
        self.translated = self._pane(panes, i18n.tr("translation", language))
        self.notes = ScrolledText(self.top, height=5, wrap="word", font=theme.ui_font(9),
                                  bg=theme.WINDOW, fg=theme.WINDOW_TEXT)
        self.notes.pack(fill="x", padx=8, pady=(0, 8))
        self.reload()

    def _pane(self, parent, title):
        frame = tk.Frame(parent, bg=theme.BUTTON_FACE)
        tk.Label(frame, text=title, anchor="w", bg=theme.BUTTON_FACE,
                 fg=theme.WINDOW_TEXT, font=theme.ui_font(9, bold=True)).pack(fill="x")
        text = ScrolledText(frame, wrap="word", width=40, font=theme.mono_font(theme.s(10)),
                            bg=theme.WINDOW, fg=theme.WINDOW_TEXT)
        horizontal = tk.Scrollbar(frame, orient="horizontal", command=text.xview)
        text.configure(xscrollcommand=horizontal.set)
        text.pack(fill="both", expand=True)
        self._horizontal_scrollbars.append(horizontal)
        parent.add(frame, stretch="always")
        return text

    def _set_wrap(self):
        wrap = self.wrap_var.get()
        for widget in (self.original, self.translated):
            widget.configure(wrap="word" if wrap else "none")
        for scrollbar in self._horizontal_scrollbars:
            if wrap:
                scrollbar.pack_forget()
            else:
                scrollbar.pack(side="bottom", fill="x")

    @staticmethod
    def _set(widget, value):
        widget.configure(state="normal")
        widget.delete("1.0", "end")
        widget.insert("1.0", value)
        widget.configure(state="disabled")

    def reload(self):
        selected = self.articles.current()
        self.records = load_drafts(self.data_dir, self.language_var.get())
        self.articles.configure(values=[f'{r["issue_id"]} · {r["title"]}' for r in self.records])
        if self.records:
            self.articles.current(max(0, min(selected, len(self.records) - 1)))
            self.show()
        else:
            self.articles.set("")
            self.status.configure(text=i18n.tr("no_drafts", self.language))
            for widget in (self.original, self.translated, self.notes):
                self._set(widget, "")

    def show(self):
        index = self.articles.current()
        if index < 0:
            return
        record = self.records[index]
        key = "stale" if record["stale"] else record["status"]
        self.status.configure(text=i18n.tr(key, self.language))
        self._set(self.original, record["original"])
        self._set(self.translated, record["text"])
        self._set(self.notes, i18n.tr("notes", self.language) + "\n" + record.get("notes", ""))
