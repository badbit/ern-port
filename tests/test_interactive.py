#!/usr/bin/env python3
"""End-to-end interactive run: exercises the *real* wired handlers (button and
menu commands, easter eggs, Extraer-to-file, search-to-open), not just
rendering. This is the regression guard for the whole user flow.

Modal dialogs (messagebox, filedialog) are stubbed so they capture instead of
blocking. Session state is redirected to a temp dir so the user's real
~/.local/share/ernreader/state.json is never touched. Needs a DISPLAY; skips
cleanly (exit 0) if Tk cannot start, same as the other GUI tests.

Run:  python3 tests/test_interactive.py
"""

import os
import sys
import time
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

DATA_DIR = os.path.join(ROOT, "data")

# Redirect session state away from the real user dir BEFORE importing state.
os.environ["XDG_DATA_HOME"] = tempfile.mkdtemp(prefix="ern_test_state_")

try:
    import tkinter as tk                                  # noqa: E402
    from tkinter import filedialog, messagebox           # noqa: E402
except ImportError as exc:  # no Tk at all: skip cleanly (main only catches TclError)
    print(f"[skip] tkinter unavailable: {exc}")
    raise SystemExit(0)


_passed = 0
_failed = 0


def check(cond, label):
    global _passed, _failed
    if cond:
        _passed += 1
        print(f"  ok   {label}")
    else:
        _failed += 1
        print(f"  FAIL {label}")


# --- stub the modal dialogs so they capture instead of blocking --------------
_msgbox_calls = []
for _fn in ("showinfo", "showwarning", "showerror"):
    setattr(messagebox, _fn,
            lambda title=None, message=None, *a, **k:
            _msgbox_calls.append((title, message)))

_SAVE_PATH = os.path.join(os.environ["XDG_DATA_HOME"], "extraido.txt")
filedialog.asksaveasfilename = lambda *a, **k: _SAVE_PATH


def _pump(app, n=8):
    for _ in range(n):
        app.root.update()
        time.sleep(0.02)


def _issue(app, issue_id):
    return app.issues[[i["id"] for i in app.issues].index(issue_id)]


def _set_text(widget, val):
    try:
        widget.delete(0, "end")
        widget.insert(0, val)
    except tk.TclError:
        widget.delete("1.0", "end")
        widget.insert("1.0", val)


def _invoke_menu_label(menu, wanted):
    """Invoke a real Tk menu entry recursively by its displayed label."""
    end = menu.index("end")
    if end is None:
        return False
    for index in range(end + 1):
        kind = menu.type(index)
        if kind == "separator":
            continue
        label = menu.entrycget(index, "label")
        if label == wanted:
            menu.invoke(index)
            return True
        if kind == "cascade":
            child_name = menu.entrycget(index, "menu")
            child = menu.nametowidget(child_name)
            if _invoke_menu_label(child, wanted):
                return True
    return False


def run():
    from ernreader.launcher import Launcher
    from ernreader import state

    # [1] launcher discovers every issue
    print("[1] launcher")
    app = Launcher(DATA_DIR, scale="1", restore=False)
    _pump(app)
    check(len(app.issues) == 11, f"discovers 11 issues (found {len(app.issues)})")

    # [2] open an issue and navigate to an article
    print("[2] open issue + navigate")
    app.open_issue(_issue(app, "ERNSC2-5"))
    _pump(app)
    sess = app.session
    check(sess is not None and len(sess.open_forms) >= 1, "startup form opened")
    sess.show_form("anarquia")
    _pump(app)
    check("anarquia" in sess.open_forms, "article 'anarquia' opened")
    fw = sess.get_open_form("anarquia")

    # [3] Extraer article to a real .txt file
    print("[3] Extraer -> file")
    menu = fw.top.nametowidget(fw.top.cget("menu"))
    invoked = _invoke_menu_label(menu, "Extraer")
    _pump(app)
    check(invoked and os.path.exists(_SAVE_PATH),
          "real 'Extraer' menu command wrote the file")
    if os.path.exists(_SAVE_PATH):
        content = open(_SAVE_PATH, encoding="utf-8", errors="replace").read()
        check(len(content) > 500, f"extracted .txt has article content "
                                  f"({len(content)} chars)")

    # [4] password easter egg (Acerca of ERNSC1-5)
    print("[4] easter egg")
    app.session.quit_issue()
    _pump(app)
    app.open_issue(_issue(app, "ERNSC1-5"))
    _pump(app)
    s5 = app.session
    s5.show_form("Acerca")
    _pump(app)
    acer = s5.get_open_form("Acerca")
    w, _meta = acer.find_control("Text1")
    password_button, _ = acer.find_control("Command1")

    # wrong password first (window stays open, nothing revealed)
    _set_text(w, "xxx")
    _msgbox_calls.clear()
    password_button.invoke()
    _pump(app)
    check(len(_msgbox_calls) == 0, "wrong password reveals nothing")
    check("Acerca" in s5.open_forms, "wrong password keeps the window open")

    # correct password reveals the secret and closes the window (VB behaviour)
    _set_text(w, "Aquamosh")
    _msgbox_calls.clear()
    password_button.invoke()
    _pump(app)
    check(any("3E FF 98 A0" in str(m[1]) for m in _msgbox_calls),
          "correct password fires the secret MsgBox")
    check("Acerca" not in s5.open_forms, "revealing the secret closes Acerca")

    # [5] quit back to launcher
    print("[5] quit -> launcher")
    app.session.quit_issue()
    _pump(app)
    check(app.session is None or not app.session.open_forms,
          "issue windows closed")

    # [6] search then open a result
    print("[6] search -> open result")
    app.open_search()
    _pump(app)
    search_win = app._search_window
    search_win.entry.insert(0, "telnor")
    search_win.entry.event_generate("<Return>")
    _pump(app)
    check(search_win.listbox.size() >= 1,
          f"'telnor' finds result(s) ({search_win.listbox.size()})")
    search_win.listbox.selection_set(0)
    search_win.listbox.activate(0)
    search_win.listbox.focus_force()
    _pump(app, 1)
    search_win.listbox.event_generate("<Return>")
    _pump(app)
    first_issue = app._current_issue_id
    check(app.session is not None and search_win.top.state() == "normal",
          "search result opens while the search window remains visible")

    # Search into a different issue while one is already active.
    search_win.entry.delete(0, "end")
    search_win.entry.insert(0, "pedo historia")
    search_win.entry.focus_force()
    _pump(app, 1)
    search_win.entry.event_generate("<Return>")
    _pump(app)
    check(any(result.issue_id == "ERNSC2-5" and
              result.form_name == "anarquia"
              for result in search_win._results),
          "'pedo historia' (AND) finds the article")
    target_index = next((
        i for i, result in enumerate(search_win._results)
        if result.issue_id == "ERNSC2-5" and result.form_name == "anarquia"),
        None)
    if target_index is not None:
        search_win.listbox.selection_set(target_index)
        search_win.listbox.activate(target_index)
        search_win.listbox.focus_force()
        _pump(app, 1)
        search_win.listbox.event_generate("<Return>")
        _pump(app)
    check(app.session is not None and
          app._current_issue_id != first_issue and
          app._current_issue_id == "ERNSC2-5" and
          "anarquia" in app.session.open_forms,
          "a result from another issue replaces the active session")
    if app.session is not None:
        app.session.quit_issue()
        _pump(app)

    # [7] maximized forms grow to content; reader textbox follows resizes
    print("[7] maximized + resize")
    app.open_issue(_issue(app, "ERNSC1-1"))
    _pump(app)
    s1 = app.session
    s1.show_form("Form4")   # WindowState=2: design 385x302, content 617x425
    _pump(app)
    f4 = s1.get_open_form("Form4")
    check(f4.top.winfo_width() >= 617 and f4.top.winfo_height() >= 425,
          f"maximized Form4 grew to its content "
          f"({f4.top.winfo_width()}x{f4.top.winfo_height()})")
    s1.quit_issue()
    _pump(app)

    app.open_issue(_issue(app, "ERNSC2-5"))
    _pump(app)
    s25 = app.session
    s25.show_form("anarquia")
    _pump(app)
    fa = s25.get_open_form("anarquia")
    txt, meta = fa.find_control("txtEdit")
    outer = meta.get("_outer") or txt
    w0 = outer.winfo_width()
    check(abs(w0 - fa.top.winfo_width()) <= 4,
          f"reader textbox fills the window on open ({w0})")
    tw0 = fa.top.winfo_width()
    fa.top.geometry(f"{fa.top.winfo_width() + 150}"
                    f"x{fa.top.winfo_height() + 100}")
    _pump(app, 20)
    if fa.top.winfo_width() < tw0 + 140:
        # Some window managers (tiling WMs under XWayland, etc.) ignore
        # programmatic geometry() resizes entirely; there is nothing for
        # the autofill handler to follow, so this check cannot run there.
        check(True, "reader textbox resize check skipped: window manager "
                    f"ignored geometry() (top stays {fa.top.winfo_width()})")
    else:
        check(outer.winfo_width() >= w0 + 140,
              f"reader textbox follows window resize ({outer.winfo_width()})")
    check(fa.base_canvas.winfo_width() == fa.top.winfo_width() and
          fa.base_canvas.winfo_height() == fa.top.winfo_height(),
          "base canvas follows window resize")
    s25.quit_issue()
    _pump(app)

    # [8] session state persists closures, not only openings
    print("[8] session state")
    app.open_issue(_issue(app, "ERNSC2-5"))
    _pump(app)
    app.session.show_form("anarquia")
    app.session.show_form("Telnor")
    _pump(app)
    app.session.close_form("Telnor")
    _pump(app)
    st = state.load_state()
    check(st.get("last_issue") == "ERNSC2-5" and
          "anarquia" in st.get("open_forms", []) and
          "Telnor" not in st.get("open_forms", []),
          "closing a form removes it from persisted open_forms")
    app.session.quit_issue()
    _pump(app)

    # [9] legacy containers and previously unreachable events
    print("[9] controls + events")
    app.open_issue(_issue(app, "ERNSC1-2"))
    app.session.show_form("Config")
    _pump(app)
    config = app.session.get_open_form("Config")
    notebook, _ = config.find_control("SSTab1")
    check(notebook.winfo_class() == "TNotebook" and len(notebook.tabs()) == 2,
          "SSTab renders as a two-page Notebook")
    check(all(config.find_control(name)[0] is not None
              for name in ("Frame1", "Frame2", "Frame3", "Combo1", "Slider1")),
          "SSTab child controls are rendered")
    option1, _ = config.find_control("Option1")
    option2, _ = config.find_control("Option2")
    check(str(option1.cget("variable")) == str(option2.cget("variable")) and
          option1._ern_var.get() == option1.cget("value"),
          "OptionButtons share state and honor the initial Value")
    app.session.quit_issue()
    _pump(app)

    app.open_issue(_issue(app, "ERNSC1-4"))
    portada = app.session.get_open_form("Form1")
    color_menu = portada.top.nametowidget(portada.top.cget("menu"))
    check(_invoke_menu_label(color_menu, "Azul (clásico)") and
          portada.top.cget("bg") == "#000080",
          "a real color menu command updates the form")
    app.session.show_form("passwords")
    _pump(app)
    passwords = app.session.get_open_form("passwords")
    egg, _ = passwords.find_control("Label10")
    _msgbox_calls.clear()
    for _ in range(2):
        egg.event_generate("<ButtonPress-1>", x=1, y=1)
        egg.event_generate("<ButtonRelease-1>", x=1, y=1)
        _pump(app, 1)
    check(any("4563-3653" in str(call[1]) for call in _msgbox_calls),
          "real DblClick reaches the password easter egg")
    app.session.quit_issue()
    _pump(app)

    app.open_issue(_issue(app, "ERNSC2-5"))
    _pump(app)
    forma = app.session.get_open_form("Forma1")
    command2, _ = forma.find_control("Command2")
    status_label, _ = forma.find_control("Label2")
    command2.event_generate("<Motion>", x=1, y=1)
    check(status_label.cget("text") == "Editorial",
          "MouseMove behavior updates the status text")
    app.session.quit_issue()
    _pump(app)

    app.root.destroy()


def main():
    try:
        tk.Tk().destroy()
    except tk.TclError as exc:
        print(f"[skip] no DISPLAY / Tk unavailable: {exc}")
        return 0
    run()
    print(f"\n{_passed} passed, {_failed} failed")
    return 1 if _failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
