"""Tkinter rendering engine: manifest.json form -> tk.Toplevel.

One :class:`IssueSession` owns all open forms of a single issue and the shared
behavior.json. Each :class:`FormWindow` renders one form with pixel-exact
``place`` geometry, matching the original VB layout as closely as Tk allows.
"""

from __future__ import annotations

import os
import re
import json
import tkinter as tk
from tkinter import ttk

try:
    from PIL import Image, ImageChops, ImageDraw, ImageTk
    _HAVE_PIL = True
except Exception:  # pragma: no cover - Pillow is a declared dependency
    _HAVE_PIL = False

from . import theme
from .actions import ActionContext, run_ops, log


# Border styles that allow resizing (2 Sizable, 5 Sizable ToolWindow).
_RESIZABLE_BORDERS = {2, 5}


def load_json(path):
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return json.load(fh)
    except FileNotFoundError:
        return None
    except (OSError, json.JSONDecodeError) as exc:
        log(f"could not read {path}: {exc}")
        return None


class IssueSession:
    """Manages the open forms of one issue and returns to the launcher."""

    def __init__(self, root, issue_dir, manifest, on_closed=None,
                 on_forms_changed=None):
        self.root = root
        self.issue_dir = issue_dir
        self.manifest = manifest
        self.on_closed = on_closed
        self.on_forms_changed = on_forms_changed
        # Malformed data must degrade to "no forms" instead of crashing the
        # session (callers may have already hidden the launcher window).
        if not isinstance(manifest, dict):
            log(f"manifest for {issue_dir!r} is not an object; ignoring it")
            manifest = {}
        self.manifest = manifest
        self.behavior = load_json(os.path.join(issue_dir, "behavior.json")) or {}
        if not isinstance(self.behavior, dict):
            log("behavior.json is not an object; rendering without actions")
            self.behavior = {}
        if not self.behavior:
            log(f"no behavior.json for {manifest.get('issue_id')}; "
                "rendering without actions")
        forms = manifest.get("forms", {})
        self.forms = forms if isinstance(forms, dict) else {}
        self.open_forms: dict[str, FormWindow] = {}
        self._closing = False

    # -- lifecycle -----------------------------------------------------------
    def start(self):
        startup = self.manifest.get("startup_form")
        order = self.manifest.get("form_order") or list(self.forms.keys())
        if not startup or startup not in self.forms:
            startup = order[0] if order else None
        if not startup:
            log("issue has no forms to show")
            self._notify_closed()
            return
        self.show_form(startup)

    def show_form(self, name, modal=False):
        if not name or name not in self.forms:
            log(f"show_form: unknown form {name!r}")
            return None
        existing = self.open_forms.get(name)
        if existing is not None:
            existing.top.deiconify()
            existing.top.lift()
            return existing
        fw = FormWindow(self, name, self.forms[name])
        self.open_forms[name] = fw
        try:
            fw.build()
        except Exception:
            self.open_forms.pop(name, None)
            fw.destroy()
            raise
        self._notify_forms_changed()
        if modal:
            try:
                fw.top.transient(self.root)
                fw.top.grab_set()
            except tk.TclError:
                pass
        return fw

    def close_form(self, name):
        fw = self.open_forms.get(name)
        if fw is None:
            return
        del self.open_forms[name]
        fw.destroy()
        self._notify_forms_changed()
        if not self.open_forms and not self._closing:
            self._notify_closed()

    def quit_issue(self):
        self._closing = True
        for fw in list(self.open_forms.values()):
            fw.destroy()
        self.open_forms.clear()
        self._notify_forms_changed()
        self._closing = False
        self._notify_closed()

    def _notify_closed(self):
        if self.on_closed:
            self.on_closed(self)

    def _notify_forms_changed(self):
        if self.on_forms_changed:
            self.on_forms_changed(self)

    def get_open_form(self, name):
        return self.open_forms.get(name)

    def behavior_for(self, form_name):
        return (self.behavior.get("forms", {}) or {}).get(form_name, {})


class FormWindow:
    """Renders a single form dict into a tk.Toplevel."""

    def __init__(self, session: IssueSession, name: str, form: dict):
        self.session = session
        self.name = name
        self.form = form
        self.top = tk.Toplevel(session.root)
        self.controls: dict[str, tuple] = {}     # name -> (widget, meta)
        self._images = []                        # keep PhotoImage refs alive
        self._timers = set()                     # pending after() ids only
        self._option_vars = {}                   # one radio variable per parent
        self._action_state = {}                  # stateful translated VB effects
        self._menu_shortcuts = set()             # accelerator bindings in use
        self._behavior = session.behavior_for(name)
        self._events = self._behavior.get("events", {}) or {}
        self.ctx = ActionContext(session, self, session.root)

    # -- helpers -------------------------------------------------------------
    def find_control(self, name):
        return self.controls.get(name, (None, None))

    def _asset(self, rel):
        if not rel:
            return None
        path = os.path.join(self.session.issue_dir, rel)
        if not os.path.exists(path):
            log(f"missing asset: {rel}")
            return None
        if not _HAVE_PIL:
            return None
        try:
            return Image.open(path)
        except Exception as exc:
            log(f"could not load image {rel}: {exc}")
            return None

    def _photo(self, rel, size=None):
        img = self._asset(rel)
        if img is None:
            return None
        try:
            if size:
                # ``size`` is given in design pixels (e.g. a stretched Image
                # control's w/h). Resize to that design size with the default
                # resampler first so SCALE=1 stays byte-identical to before...
                img = img.resize((int(size[0]), int(size[1])))
            return self._photo_from_image(img)
        except Exception as exc:
            log(f"could not convert image {rel}: {exc}")
            return None

    def _photo_from_image(self, img):
        """Create and retain a Tk image from an already prepared PIL image."""
        # Scale to real pixels with NEAREST to keep the deliberately pixelated
        # artwork crisp (2x2 blocks, no smoothing). Identity when SCALE == 1.
        img = self._scale_img(img)
        photo = ImageTk.PhotoImage(img)
        self._images.append(photo)
        return photo

    @staticmethod
    def _scale_img(img):
        """Upscale a PIL image by the global SCALE with nearest-neighbour so
        pixel art stays sharp. No-op at SCALE == 1 (byte-identical output)."""
        if theme.SCALE == 1.0:
            return img
        return img.resize((theme.s(img.width), theme.s(img.height)),
                          Image.NEAREST)

    def _events_for(self, ctrl_name, event="Click"):
        return self._events.get(f"{ctrl_name}.{event}")

    def _fire(self, ops):
        run_ops(ops, self.ctx)

    # -- build ---------------------------------------------------------------
    def build(self):
        f = self.form
        # SCALING CONVENTION (HiDPI, docs/FEATURES.md §1):
        #  * w/h/client_* below are DESIGN pixels (manifest, 96dpi).
        #  * Everything placed on screen is scaled through theme.s(): the
        #    Toplevel geometry, the base canvas, and every control's _place
        #    kwargs (see _place_kwargs). Therefore meta["_place"] holds REAL
        #    (already-scaled) pixels, and any threshold that compares against a
        #    _place value must use scaled client dims too (see _wire_autofill,
        #    which we call with cw/ch = the scaled client size).
        #  * _bg_pil (background sampling for BackStyle=0) stays in DESIGN
        #    pixels because _sample_bg reads design x/y/w/h from the manifest.
        w = int(f.get("client_w") or 320)
        h = int(f.get("client_h") or 240)
        # WindowState=2: the original form started maximized, so its layout
        # targets the full 640x480-era screen, not the saved design size.
        # Grow the client to the content's bounding box so nothing is cut off.
        if str((f.get("raw") or {}).get("WindowState", "")).strip() == "2":
            bw, bh = _content_extent(f)
            w, h = max(w, bw + 8), max(h, bh + 8)
        cw, ch = theme.s(w), theme.s(h)
        cw = min(cw, self.top.winfo_screenwidth() - 16)
        ch = min(ch, self.top.winfo_screenheight() - 80)
        self.top.title(f.get("caption") or self.name)
        # VB forms centered themselves on load (Top/Left = Screen.Height/2 -
        # Height/2 boilerplate); make that the default placement.
        sx = max((self.top.winfo_screenwidth() - cw) // 2, 0)
        sy = max((self.top.winfo_screenheight() - ch) // 2 - 20, 0)
        self.top.geometry(f"{cw}x{ch}+{sx}+{sy}")
        self.top.minsize(1, 1)
        border = f.get("border_style")
        resizable = border in _RESIZABLE_BORDERS
        self.top.resizable(resizable, resizable)
        back_color = f.get("back_color") or theme.BUTTON_FACE
        self.top.configure(bg=back_color)

        # window icon
        icon_photo = self._photo(f.get("icon"))
        if icon_photo is not None:
            try:
                self.top.iconphoto(False, icon_photo)
            except tk.TclError:
                pass

        # base canvas = background + shapes layer
        self.base_canvas = tk.Canvas(self.top, width=cw, height=ch,
                                     highlightthickness=0, bd=0, bg=back_color)
        self.base_canvas.place(x=0, y=0, relwidth=1, relheight=1)
        # VB renders a Form.Picture using the metafile's logical extent, not
        # the raster dimensions chosen by LibreOffice when it was converted
        # to PNG. Prepare that legacy background before handing it to Tk and
        # recover any transparent area flattened by the conversion.
        pic_pil = self._asset(f.get("picture")) if f.get("picture") else None
        if pic_pil is not None:
            pic_pil = _prepare_form_picture(pic_pil, f, w, h)
        pic = self._photo_from_image(pic_pil) if pic_pil is not None else None
        if pic is not None:
            self.base_canvas.create_image(0, 0, anchor="nw", image=pic)
        # keep a PIL copy of the background clipped to the client area, so
        # transparent (BackStyle=0) controls can sample the pixels behind them
        self._bg_pil = None
        if _HAVE_PIL and pic_pil is not None:
            try:
                # Compose exactly what the canvas shows in DESIGN pixels.  It
                # is used to approximate transparent VB Labels without losing
                # the cover color behind an RGBA metafile.
                base = Image.new("RGBA", (w, h), back_color)
                overlay = pic_pil.convert("RGBA")
                base.alpha_composite(overlay, (0, 0))
                self._bg_pil = base.convert("RGB")
            except Exception:
                self._bg_pil = None

        # controls (z-order = order in list)
        self._render_controls(self.top, f.get("controls", []), self.base_canvas)
        self._wire_form_events()

        # menu
        if f.get("menu"):
            self._build_menu(f["menu"])

        # article readers resized their big TextBox to fill the form
        # (txtEdit.Width = ScaleWidth boilerplate); replicate for resizable
        # forms on any near-full-size multiline TextBox.
        if resizable:
            self._wire_autofill(cw, ch)

        # window close protocol -> behaves like closing this form
        self.top.protocol("WM_DELETE_WINDOW", self._on_wm_close)

        # on_load actions. Track the after id so destroy() can cancel it if
        # the window is closed before the idle callback runs.
        on_load = self._behavior.get("on_load")
        if on_load:
            holder = {}

            def _fire_on_load(_ops=on_load, _holder=holder):
                self._timers.discard(_holder.get("id"))
                if self.session.open_forms.get(self.name) is not self:
                    return
                self._fire(_ops)

            holder["id"] = self.top.after(0, _fire_on_load)
            self._timers.add(holder["id"])

    def _wire_autofill(self, client_w, client_h):
        candidates = []
        seen = set()
        for _name, (widget, meta) in self.controls.items():
            # Control arrays register the same widget under several keys.
            if id(widget) in seen or widget is None:
                continue
            seen.add(id(widget))
            target = meta.get("_outer") or widget
            pl = meta.get("_place") or {}
            if (meta.get("type") == "TextBox" and target is not None
                    and target.master is self.top
                    and pl.get("width", 0) >= 0.7 * client_w
                    and pl.get("height", 0) >= 0.7 * client_h):
                candidates.append((target, pl))
        if not candidates:
            return

        def on_configure(event):
            if event.widget is not self.top:
                return
            for widget, pl in candidates:
                try:
                    widget.place_configure(
                        width=max(event.width - pl.get("x", 0), 10),
                        height=max(event.height - pl.get("y", 0), 10))
                except tk.TclError:
                    pass

        self.top.bind("<Configure>", on_configure, add="+")

    def _on_wm_close(self):
        # closing a window == closing that form; session handles returning to
        # the launcher when the last one goes.
        self.session.close_form(self.name)

    # -- control rendering ---------------------------------------------------
    def _render_controls(self, parent, controls, canvas):
        # VB writes controls from front to back in .frm files, whereas Tk's
        # most recently created sibling is the frontmost one. Build in reverse
        # so overlapping pictures/buttons preserve the original Z-order.
        for ctrl in reversed(controls or []):
            try:
                self._build_control(parent, ctrl, canvas)
            except Exception as exc:
                log(f"failed to build control {ctrl.get('name')!r}: {exc}")
        # VB transparent labels remain above Shape/Line controls regardless
        # of declaration order. They share the canvas, so restore that z-order
        # after the full control collection has been drawn.
        if canvas is not None:
            try:
                canvas.tag_raise("ern_transparent_label")
            except tk.TclError:
                pass

    def _build_control(self, parent, ctrl, canvas):
        ctype = ctrl.get("type")
        builder = _BUILDERS.get(ctype)
        if builder is None:
            log(f"unsupported control type {ctype!r} ({ctrl.get('name')}); "
                "rendering placeholder")
            builder = _build_placeholder
        builder(self, parent, ctrl, canvas)

    def _register(self, ctrl, widget, place_kwargs, outer=None):
        # ``outer`` is the *placed* widget when it differs from the logical
        # one (multiline TextBox: the Text lives packed inside a placed
        # holder Frame). Geometry/visibility must act on it, not the Text.
        meta = {
            "type": ctrl.get("type"),
            "_visible": _flag(ctrl, "visible"),
            "_place": dict(place_kwargs) if place_kwargs else None,
            "_outer": outer,
        }
        name = ctrl.get("name")
        if name:
            self.controls[name] = (widget, meta)
            # VB control arrays share a name and differ only by Index
            # (e.g. Number(0)..Number(9)); keep every element addressable
            # instead of letting the last one overwrite the rest. The plain
            # name above keeps the legacy last-wins behaviour.
            index = ctrl.get("index")
            if index is not None:
                self.controls[f"{name}({index})"] = (widget, meta)
                self.controls[f"{name}[{index}]"] = (widget, meta)
        if not _flag(ctrl, "visible") and widget is not None:
            (outer or widget).place_forget()
        self._wire_widget_events(widget, ctrl)
        return meta

    def _wire_click(self, widget, ctrl, kind="command"):
        ops = self._events_for(ctrl.get("name"), "Click")
        if not ops:
            return
        if kind == "command":
            widget.config(command=lambda o=ops: self._fire(o))
        else:
            widget.bind("<Button-1>", lambda e, o=ops: self._fire(o), add="+")

    def _wire_widget_events(self, widget, ctrl):
        """Connect non-command VB events declared in ``behavior.json``.

        Click for command-like widgets remains handled by ``_wire_click`` so
        keyboard activation and Tk's native state changes keep working.
        """
        if widget is None:
            return
        name = ctrl.get("name")
        bindings = {
            "DblClick": "<Double-Button-1>",
            "MouseMove": "<Motion>",
            "KeyPress": "<KeyPress>",
        }
        for vb_event, tk_event in bindings.items():
            ops = self._events_for(name, vb_event)
            if ops:
                widget.bind(tk_event, lambda e, o=ops: self._fire(o), add="+")

        change_ops = self._events_for(name, "Change")
        if change_ops:
            if isinstance(widget, ttk.Combobox):
                widget.bind("<<ComboboxSelected>>",
                            lambda e, o=change_ops: self._fire(o), add="+")
                widget.bind("<KeyRelease>",
                            lambda e, o=change_ops: self._fire(o), add="+")
            elif isinstance(widget, tk.Listbox):
                widget.bind("<<ListboxSelect>>",
                            lambda e, o=change_ops: self._fire(o), add="+")
            else:
                widget.bind("<KeyRelease>",
                            lambda e, o=change_ops: self._fire(o), add="+")

    def _wire_form_events(self):
        resize_ops = self._events.get("Form.Resize")
        if resize_ops:
            def on_resize(event, ops=resize_ops):
                if event.widget is self.top:
                    self._fire(ops)
            self.top.bind("<Configure>", on_resize, add="+")

        key_ops = self._events.get("Form.KeyPress")
        if key_ops:
            self.top.bind("<KeyPress>",
                          lambda e, o=key_ops: self._fire(o), add="+")

        surface_bindings = {
            "Form.Click": "<Button-1>",
            "Form.DblClick": "<Double-Button-1>",
            "Form.MouseMove": "<Motion>",
        }
        for event_key, tk_event in surface_bindings.items():
            ops = self._events.get(event_key)
            if ops:
                self.base_canvas.bind(
                    tk_event, lambda e, o=ops: self._fire(o), add="+")

    # -- menu ----------------------------------------------------------------
    def _build_menu(self, menu_list):
        menubar = tk.Menu(self.top, tearoff=0)
        for item in menu_list:
            self._add_menu_item(menubar, item, top_level=True)
        try:
            self.top.config(menu=menubar)
        except tk.TclError as exc:
            log(f"could not attach menu: {exc}")

    def _add_menu_item(self, parent_menu, item, top_level=False):
        caption = item.get("caption", "")
        children = item.get("children") or []
        label, underline = _parse_amp(caption)
        if caption == "-":
            parent_menu.add_separator()
            return
        if children:
            submenu = tk.Menu(parent_menu, tearoff=0)
            for child in children:
                self._add_menu_item(submenu, child)
            parent_menu.add_cascade(label=label, underline=underline,
                                    menu=submenu)
        else:
            ops = self._events_for(item.get("name"), "Click")
            accel, binding = _parse_shortcut(item.get("shortcut"))
            if binding and binding in self._menu_shortcuts:
                # A second bind() would silently replace the first handler
                # while both items still display the same accelerator.
                log(f"duplicate menu shortcut {accel!r} on {self.name}; "
                    f"keeping the first binding")
                accel, binding = None, None
            if binding:
                self._menu_shortcuts.add(binding)
            parent_menu.add_command(
                label=label, underline=underline, accelerator=accel,
                command=(lambda o=ops: self._fire(o)) if ops else _noop,
            )
            if binding and ops:
                self.top.bind(binding, lambda e, o=ops: self._fire(o), add="+")

    # -- destruction ---------------------------------------------------------
    def destroy(self):
        for tid in tuple(self._timers):
            try:
                self.top.after_cancel(tid)
            except Exception:
                pass
        self._timers.clear()
        self._images.clear()
        self.controls.clear()
        try:
            self.top.destroy()
        except tk.TclError:
            pass


# --- control builders --------------------------------------------------------
# Each takes (FormWindow self, parent widget, ctrl dict, base canvas).

def _flag(ctrl, key, default=True):
    """VB omits properties left at their default, so the manifest carries
    null; only an explicit false means false."""
    val = ctrl.get(key)
    return default if val is None else bool(val)


def _prepare_form_picture(img, form, client_w, client_h):
    """Return a Form.Picture at the logical size VB used on screen.

    ``convert_emf.py`` rasterizes the legacy cover metafile at its 878x660
    device extent. Its logical extent in the original forms is the client area
    minus the one-pixel VB drawing margins. The grayscale conversions also
    have an opaque white canvas even though the right-hand component of the
    metafile was transparent; recover that component so Form.BackColor remains
    visible, as it is in the Windows reference captures.

    The size guard keeps ordinary bitmap form pictures byte-for-byte unchanged.
    """
    raw = form.get("raw") or {}
    is_legacy_metafile = (
        bool(raw.get("_picture_frx"))
        and img.width >= max(int(client_w * 1.75), 1)
        and img.height >= max(int(client_h * 1.75), 1)
    )
    if not is_legacy_metafile:
        return img

    rgba = img.convert("RGBA")
    red, green, blue, source_alpha = rgba.split()
    is_monochrome = (
        ImageChops.difference(red, green).getbbox() is None
        and ImageChops.difference(red, blue).getbbox() is None
    )
    if is_monochrome:
        # GDI drew the monochrome metafile without antialiasing. LibreOffice's
        # rasterizer introduces gray edge pixels, so restore the hard palette.
        mono = rgba.convert("L").point(lambda value: 255 if value >= 128 else 0)
        rgba = Image.merge("RGBA", (mono, mono, mono, source_alpha))

        # LibreOffice flattened the transparent EMF canvas to white. The
        # outside canvas is the white component connected to the right edge;
        # the disk's white body is enclosed by black and remains untouched.
        marker = (1, 2, 3, 4)
        marked = rgba.copy()
        for py in range(marked.height):
            if marked.getpixel((marked.width - 1, py))[:3] == (255, 255, 255):
                ImageDraw.floodfill(marked, (marked.width - 1, py), marker)
        alpha = rgba.getchannel("A")
        marked_px = marked.load()
        alpha_px = alpha.load()
        for py in range(marked.height):
            for px in range(marked.width):
                if marked_px[px, py] == marker:
                    alpha_px[px, py] = 0
        rgba.putalpha(alpha)

    # The reference application leaves one row above/below and two columns at
    # either side of this Form.Picture. Returning a client-sized transparent
    # canvas also makes background sampling use exactly the pixels Tk draws.
    logical_size = (max(1, int(client_w) - 4),
                    max(1, int(client_h) - 2))
    picture = rgba.resize(logical_size, Image.Resampling.NEAREST)
    prepared = Image.new("RGBA", (int(client_w), int(client_h)), (0, 0, 0, 0))
    prepared.alpha_composite(picture, (2, 1))
    # Nearest-neighbour rounding loses one column of the metafile's outline.
    # GDI keeps it, and it is visible at x=1 in every original capture.
    ImageDraw.Draw(prepared).line((1, 1, 1, max(int(client_h) - 2, 1)),
                                  fill=(0, 0, 0, 255))
    return prepared


def _content_extent(form):
    """Bounding box (design px) of the visible controls. Maximized VB forms
    (raw WindowState=2) laid out content beyond the saved design size."""
    mx = my = 0
    for c in form.get("controls") or []:
        if c.get("type") == "Timer" or c.get("visible") is False:
            continue
        mx = max(mx, int(c.get("x") or 0) + int(c.get("w") or 0))
        my = max(my, int(c.get("y") or 0) + int(c.get("h") or 0))
    return mx, my


def _place_kwargs(ctrl):
    # Manifest coords are design pixels; scale to real pixels here so this is
    # the single point where control geometry is scaled. meta["_place"]
    # therefore always holds real (scaled) pixels. s() is identity at SCALE==1.
    kw = {"x": theme.s(int(ctrl.get("x", 0) or 0)),
          "y": theme.s(int(ctrl.get("y", 0) or 0))}
    if ctrl.get("w"):
        kw["width"] = theme.s(int(ctrl["w"]))
    if ctrl.get("h"):
        kw["height"] = theme.s(int(ctrl["h"]))
    return kw


def _control_text(fw: FormWindow, ctrl):
    """Return inline text/caption or the contents of text_file."""
    if ctrl.get("text_file"):
        path = os.path.join(fw.session.issue_dir, ctrl["text_file"])
        try:
            with open(path, "r", encoding="utf-8") as f:
                return f.read()
        except (OSError, UnicodeDecodeError) as exc:
            log(f"missing text file {ctrl['text_file']}: {exc}")
            return ""
    val = ctrl.get("text")
    if val is None:
        val = ctrl.get("caption")
    return val or ""


def _bg_for(fw: FormWindow, ctrl, parent, default):
    """Approximate BackStyle=0 (transparent). When the form has a background
    picture, sample the pixels the control sits over so it blends in; otherwise
    inherit the parent bg color."""
    if ctrl.get("back_style") == 0:
        sampled = _sample_bg(fw, ctrl)
        if sampled:
            return sampled
        try:
            return parent.cget("bg")
        except tk.TclError:
            return default
    return ctrl.get("back_color") or default


def _sample_bg(fw, ctrl):
    """Average color of the background picture under a control's rect, as hex,
    or None if there is no picture / the region is not uniform enough."""
    pil = getattr(fw, "_bg_pil", None)
    if pil is None or parent_is_nested(ctrl):
        return None
    try:
        x = int(ctrl.get("x", 0) or 0)
        y = int(ctrl.get("y", 0) or 0)
        w = max(int(ctrl.get("w", 1) or 1), 1)
        h = max(int(ctrl.get("h", 1) or 1), 1)
        box = (max(x, 0), max(y, 0),
               min(x + w, pil.width), min(y + h, pil.height))
        if box[2] <= box[0] or box[3] <= box[1]:
            return None
        region = pil.crop(box)
        # extrema per channel; if the region is roughly uniform, use its
        # average — otherwise sampling would smear text over detailed art.
        ex = region.getextrema()
        if max(hi - lo for lo, hi in ex) > 60:
            return None
        px = region.resize((1, 1))
        r, g, b = px.getpixel((0, 0))
        return f"#{r:02x}{g:02x}{b:02x}"
    except Exception:
        return None


def parent_is_nested(ctrl):
    return False


def _parent_bg(parent, default=theme.BUTTON_FACE):
    """Return a usable background color for a child widget."""
    try:
        return parent.cget("bg") or default
    except (AttributeError, tk.TclError):
        return default


class _CanvasLabel:
    """Small Label-compatible facade for a transparent Canvas text item.

    Tk labels always paint an opaque rectangular window. VB ``BackStyle=0``
    labels do not, which matters on the covers' artwork and line grids. This
    facade keeps the widget methods used by actions/tests while the text is
    actually drawn into the same canvas as the background.
    """

    def __init__(self, canvas, parent, ctrl, **options):
        self.canvas = canvas
        self.master = parent
        self._ctrl = ctrl
        self._place = _place_kwargs(ctrl)
        self._options = dict(options)
        self._options.setdefault("state", "normal")
        self._visible = True
        self._bindings = {}
        self._tag = f"ern_label_{id(self)}"
        self._item = canvas.create_text(
            0, 0, tags=(self._tag, "ern_transparent_label"))
        self._redraw()

    def _redraw(self):
        x = int(self._place.get("x", 0))
        y = int(self._place.get("y", 0))
        width = int(self._place.get("width", 0) or 0)
        align = self._options.get("anchor", "nw")
        if align == "ne":
            tx, anchor = x + width - theme.s(2), "ne"
        elif align == "n":
            tx, anchor = x + width // 2, "n"
        else:
            tx, anchor = x + theme.s(2), "nw"
        kwargs = {
            "text": self._options.get("text", ""),
            "font": self._options.get("font"),
            "fill": self._options.get("fg", theme.WINDOW_TEXT),
            "anchor": anchor,
            "justify": self._options.get("justify", "left"),
            "state": ("hidden" if not self._visible else
                      "disabled" if self._options.get("state") == "disabled"
                      else "normal"),
        }
        wrap = int(self._options.get("wraplength", 0) or 0)
        if wrap:
            kwargs["width"] = wrap
        self.canvas.coords(self._item, tx, y + theme.s(1))
        self.canvas.itemconfigure(self._item, **kwargs)

    def config(self, **kwargs):
        aliases = {"foreground": "fg", "background": "bg"}
        for key, value in kwargs.items():
            key = aliases.get(key, key)
            if key == "state":
                self._options[key] = value
                self.canvas.itemconfigure(
                    self._item, state="disabled" if value == "disabled"
                    else ("normal" if self._visible else "hidden"))
            elif key != "bg":
                self._options[key] = value
        self._redraw()

    configure = config

    def cget(self, key):
        key = {"foreground": "fg", "background": "bg"}.get(key, key)
        if key == "bg":
            return _parent_bg(self.master)
        return self._options.get(key, "")

    def bind(self, sequence=None, func=None, add=None):
        if sequence is None:
            return tuple(self._bindings)
        if func is None:
            return self._bindings.get(sequence, "")

        def dispatch(event, callback=func):
            if not self._visible or self._options.get("state") == "disabled":
                return None
            x = int(self._place.get("x", 0))
            y = int(self._place.get("y", 0))
            w = int(self._place.get("width", 0) or 0)
            h = int(self._place.get("height", 0) or 0)
            if x <= event.x < x + w and y <= event.y < y + h:
                callback(event)
                return "break"
            return None

        bind_id = self.canvas.bind(sequence, dispatch, add="+")
        self._bindings[sequence] = bind_id or self._tag
        return bind_id

    def event_generate(self, sequence, **kwargs):
        kwargs["x"] = int(self._place.get("x", 0)) + int(kwargs.get("x", 0))
        kwargs["y"] = int(self._place.get("y", 0)) + int(kwargs.get("y", 0))
        return self.canvas.event_generate(sequence, **kwargs)

    def place(self, **kwargs):
        if kwargs:
            self._place.update(kwargs)
        self._visible = True
        self._redraw()

    def place_configure(self, **kwargs):
        self.place(**kwargs)

    def place_forget(self):
        self._visible = False
        self.canvas.itemconfigure(self._item, state="hidden")

    def place_info(self):
        return {key: str(value) for key, value in self._place.items()}

    def winfo_class(self):
        return "Label"

    def winfo_x(self):
        return int(self._place.get("x", 0))

    def winfo_y(self):
        return int(self._place.get("y", 0))

    def winfo_width(self):
        return int(self._place.get("width", 0) or 0)

    def winfo_height(self):
        return int(self._place.get("height", 0) or 0)


class _CanvasImage(_CanvasLabel):
    """Label-compatible facade for a VB Image drawn on its parent canvas."""

    def __init__(self, canvas, parent, ctrl, photo):
        self.canvas = canvas
        self.master = parent
        self._ctrl = ctrl
        self._place = _place_kwargs(ctrl)
        if not ctrl.get("stretch"):
            # A VB Image with Stretch=False assumes the bitmap's natural
            # extent; it may extend beyond the design-time control rectangle.
            self._place["width"] = photo.width()
            self._place["height"] = photo.height()
        self._options = {"image": photo, "state": "normal"}
        self._visible = True
        self._bindings = {}
        self._tag = f"ern_image_{id(self)}"
        self._item = canvas.create_image(
            0, 0, anchor="nw", image=photo, tags=(self._tag,))
        self._redraw()

    def _redraw(self):
        self.canvas.coords(self._item,
                           int(self._place.get("x", 0)),
                           int(self._place.get("y", 0)))
        self.canvas.itemconfigure(
            self._item,
            image=self._options.get("image"),
            state=("hidden" if not self._visible else
                   "disabled" if self._options.get("state") == "disabled"
                   else "normal"))

    def config(self, **kwargs):
        if "state" in kwargs:
            self._options["state"] = kwargs["state"]
        if "image" in kwargs:
            self._options["image"] = kwargs["image"]
        self._redraw()

    configure = config

    def cget(self, key):
        return self._options.get(key, "")


def _build_button(fw, parent, ctrl, canvas):
    kw = _place_kwargs(ctrl)
    photo = fw._photo(ctrl.get("picture")) if ctrl.get("picture") else None
    caption = ctrl.get("caption") or ""
    label, underline = _parse_amp(caption)
    # ERNSC2-5's ``&&`` Wingdings caption is blank in the original Windows
    # capture (the command-control mnemonic processing consumes it).  Keep
    # that compatibility quirk instead of inventing a visible book glyph.
    is_wingdings = str((ctrl.get("font") or {}).get("name") or "").casefold() \
        == "wingdings"
    label = "" if is_wingdings and caption == "&&" else \
        _map_legacy_symbols(label, ctrl.get("font"))
    btn = tk.Button(
        parent, text=label, underline=underline,
        font=theme.resolve_font(ctrl.get("font")),
        fg=ctrl.get("fore_color") or theme.BUTTON_TEXT,
        bg=ctrl.get("back_color") or theme.BUTTON_FACE,
        activebackground=theme.BUTTON_FACE,
        relief="raised", bd=2, highlightthickness=1,
        takefocus=1,
    )
    if photo is not None:
        btn.config(image=photo, compound="center")
    # VB wraps long button captions within the control width (real pixels)
    if ctrl.get("w") and int(ctrl["w"]) > 12:
        btn.config(wraplength=theme.s(int(ctrl["w"]) - 12))
    if not _flag(ctrl, "enabled"):
        btn.config(state="disabled")
    btn.place(**kw)
    fw._register(ctrl, btn, kw)
    fw._wire_click(btn, ctrl, "command")


def _build_label(fw, parent, ctrl, canvas):
    kw = _place_kwargs(ctrl)
    align = ctrl.get("alignment") or 0
    anchor = {0: "nw", 1: "ne", 2: "n"}.get(align, "nw")
    justify = {0: "left", 1: "right", 2: "center"}.get(align, "left")
    options = {
        "text": _map_legacy_symbols(_control_text(fw, ctrl), ctrl.get("font")),
        "font": theme.resolve_font(ctrl.get("font")),
        "fg": ctrl.get("fore_color") or theme.WINDOW_TEXT,
        "bg": _bg_for(fw, ctrl, parent, theme.BUTTON_FACE),
        "anchor": anchor,
        "justify": justify,
        "bd": (1 if ctrl.get("border_style") else 0),
        "relief": ("solid" if ctrl.get("border_style") else "flat"),
    }
    transparent_canvas = (
        ctrl.get("back_style") == 0
        and canvas is not None
        and getattr(canvas, "master", None) is parent
        and not ctrl.get("border_style")
    )
    lbl = (_CanvasLabel(canvas, parent, ctrl, **options)
           if transparent_canvas else tk.Label(parent, **options))
    # VB labels always wrap at the control width (WordWrap only affects
    # vertical autosizing), except when AutoSize grows them horizontally.
    if ctrl.get("w") and not (ctrl.get("auto_size") and not ctrl.get("word_wrap")):
        lbl.config(wraplength=theme.s(int(ctrl["w"])))
    if not _flag(ctrl, "enabled"):
        lbl.config(state="disabled")
    if not transparent_canvas:
        lbl.place(**kw)
    fw._register(ctrl, lbl, kw)
    fw._wire_click(lbl, ctrl, "bind")


def _build_textbox(fw, parent, ctrl, canvas):
    kw = _place_kwargs(ctrl)
    font = theme.resolve_font(ctrl.get("font"))
    fg = ctrl.get("fore_color") or theme.WINDOW_TEXT
    bg = ctrl.get("back_color") or theme.WINDOW
    if not ctrl.get("multiline"):
        entry = tk.Entry(parent, font=font, fg=fg, bg=bg,
                         relief="sunken", bd=2)
        entry.insert(0, _control_text(fw, ctrl))
        if ctrl.get("locked"):
            entry.config(state="readonly")
        if not _flag(ctrl, "enabled"):
            entry.config(state="disabled")
        entry.place(**kw)
        fw._register(ctrl, entry, kw)
        fw._wire_click(entry, ctrl, "bind")
        return

    # multiline -> Text + scrollbars inside a placed frame
    holder = tk.Frame(parent, bd=2, relief="sunken", bg=bg)
    holder.place(**kw)
    scrollbars = ctrl.get("scrollbars") or 0
    # takefocus=1: keep the (usually disabled/read-only) article Text in the
    # Tab order so keyboard users can reach it and scroll with PgUp/PgDn.
    text = tk.Text(holder, font=font, fg=fg, bg=bg,
                   wrap=("word" if ctrl.get("word_wrap") else "none"),
                   bd=0, highlightthickness=0, takefocus=1,
                   insertbackground=fg)
    if scrollbars in (2, 3):
        vsb = tk.Scrollbar(holder, orient="vertical", command=text.yview)
        vsb.pack(side="right", fill="y")
        text.config(yscrollcommand=vsb.set)
    if scrollbars in (1, 3):
        hsb = tk.Scrollbar(holder, orient="horizontal", command=text.xview)
        hsb.pack(side="bottom", fill="x")
        text.config(xscrollcommand=hsb.set, wrap="none")
    text.pack(side="left", fill="both", expand=True)
    text.insert("1.0", _control_text(fw, ctrl))
    if ctrl.get("locked"):
        text.config(state="disabled")
    # register the Text widget itself (so save_text/set_prop reach it) but
    # keep the placed holder as the geometry target (_outer)
    fw._register(ctrl, text, kw, outer=holder)
    fw._wire_click(text, ctrl, "bind")


def _build_image(fw, parent, ctrl, canvas):
    kw = _place_kwargs(ctrl)
    # Stretch=True uses the design-time control extent. With Stretch=False VB
    # paints the bitmap at its natural size (which can exceed that rectangle).
    # Drawing Images on the Canvas preserves both that overflow and alpha.
    size = None
    if ctrl.get("stretch") and ctrl.get("w") and ctrl.get("h"):
        size = (int(ctrl["w"]), int(ctrl["h"]))
    photo = fw._photo(ctrl.get("picture"), size=size) if ctrl.get("picture") else None
    if (photo is not None and canvas is not None
            and getattr(canvas, "master", None) is parent):
        image = _CanvasImage(canvas, parent, ctrl, photo)
        fw._register(ctrl, image, image._place)
        fw._wire_click(image, ctrl, "bind")
        return
    lbl = tk.Label(parent, image=photo, bd=0,
                   bg=_bg_for(fw, ctrl, parent, _parent_bg(parent)))
    if photo is None:
        lbl.config(text=ctrl.get("caption") or "", compound="center")
    place_kw = dict(kw)
    if not ctrl.get("stretch"):
        place_kw.pop("width", None)
        place_kw.pop("height", None)
    lbl.place(**place_kw)
    fw._register(ctrl, lbl, place_kw)
    fw._wire_click(lbl, ctrl, "bind")


def _build_picturebox(fw, parent, ctrl, canvas):
    kw = _place_kwargs(ctrl)
    bg = ctrl.get("back_color") or theme.BUTTON_FACE
    children = ctrl.get("children") or []
    has_shapes = any(c.get("type") in ("Line", "Shape") for c in children)
    frame = tk.Frame(parent, bg=bg, bd=2, relief="sunken",
                     width=theme.s(int(ctrl.get("w", 0) or 0)),
                     height=theme.s(int(ctrl.get("h", 0) or 0)))
    frame.place(**kw)
    frame.pack_propagate(False)
    frame.grid_propagate(False)
    inner_canvas = canvas
    photo_size = None
    if ctrl.get("picture") and ctrl.get("w") and ctrl.get("h"):
        # PictureBox dimensions include its classic two-pixel sunken border.
        photo_size = (max(int(ctrl["w"]) - 4, 1),
                      max(int(ctrl["h"]) - 4, 1))
    photo = fw._photo(ctrl.get("picture"), size=photo_size) if ctrl.get("picture") else None
    if photo is not None or has_shapes:
        inner_canvas = tk.Canvas(frame, highlightthickness=0, bd=0, bg=bg,
                                 width=theme.s(int(ctrl.get("w", 0) or 0)),
                                 height=theme.s(int(ctrl.get("h", 0) or 0)))
        inner_canvas.place(x=0, y=0, relwidth=1, relheight=1)
        if photo is not None:
            inner_canvas.create_image(0, 0, anchor="nw", image=photo)
    fw._register(ctrl, frame, kw)
    fw._wire_click(frame, ctrl, "bind")
    fw._render_controls(frame, children, inner_canvas)


def _build_frame(fw, parent, ctrl, canvas):
    kw = _place_kwargs(ctrl)
    lf = tk.LabelFrame(parent, text=ctrl.get("caption") or "",
                       font=theme.resolve_font(ctrl.get("font")),
                       fg=ctrl.get("fore_color") or theme.WINDOW_TEXT,
                       bg=ctrl.get("back_color") or theme.BUTTON_FACE)
    lf.place(**kw)
    children = ctrl.get("children") or []
    has_shapes = any(c.get("type") in ("Line", "Shape") for c in children)
    inner = canvas
    if has_shapes:
        inner = tk.Canvas(lf, highlightthickness=0, bd=0,
                          bg=ctrl.get("back_color") or theme.BUTTON_FACE)
        inner.place(x=0, y=0, relwidth=1, relheight=1)
    fw._register(ctrl, lf, kw)
    fw._wire_click(lf, ctrl, "bind")
    fw._render_controls(lf, children, inner)


def _build_timer(fw, parent, ctrl, canvas):
    interval = ctrl.get("interval")
    if not _flag(ctrl, "enabled") or not interval:
        # still register so set_prop(enabled) could reference it
        fw._register(ctrl, None, None)
        return
    ops = fw._events_for(ctrl.get("name"), "Timer")
    interval = int(interval)

    timer_id = None

    def loop():
        nonlocal timer_id
        fw._timers.discard(timer_id)
        # Identity, not just name: if this form was closed and a new form
        # with the same name opened, this stale loop must not keep firing.
        if fw.session.open_forms.get(fw.name) is not fw:
            return
        if ops:
            fw._fire(ops)
        if fw.session.open_forms.get(fw.name) is not fw:
            return
        timer_id = fw.top.after(interval, loop)
        fw._timers.add(timer_id)

    timer_id = fw.top.after(interval, loop)
    fw._timers.add(timer_id)
    fw._register(ctrl, None, None)


def _vb_color(value, default=None):
    """Convert a VB &H00BBGGRR& color literal to #RRGGBB. Already-hex passes
    through. Returns default on anything unparseable."""
    if not value:
        return default
    s = str(value).strip()
    if s.startswith("#"):
        return s
    m = re.match(r"&[Hh]([0-9A-Fa-f]{1,8})&?$", s)
    if not m:
        return default
    n = int(m.group(1), 16) & 0xFFFFFF
    b, g, r = (n >> 16) & 0xFF, (n >> 8) & 0xFF, n & 0xFF
    return f"#{r:02x}{g:02x}{b:02x}"


def _build_line(fw, parent, ctrl, canvas):
    # Register with no widget (canvas item) so actions resolving this name
    # find a control instead of falling back to form-level properties.
    fw._register(ctrl, None, _place_kwargs(ctrl))
    raw = ctrl.get("raw") or {}
    try:
        x1 = float(raw.get("X1", raw.get("_x1", ctrl.get("x", 0))))
        y1 = float(raw.get("Y1", raw.get("_y1", ctrl.get("y", 0))))
        x2 = float(raw.get("X2", raw.get("_x2", ctrl.get("x", 0))))
        y2 = float(raw.get("Y2", raw.get("_y2", ctrl.get("y", 0))))
    except (TypeError, ValueError):
        return
    x_scale, y_scale = _vb_line_scales(fw.form)
    x1, x2 = round(x1 * x_scale), round(x2 * x_scale)
    y1, y2 = round(y1 * y_scale), round(y2 * y_scale)
    color = (ctrl.get("fore_color") or _vb_color(raw.get("BorderColor"))
             or "#000000")
    try:
        width = max(theme.s(int(float(raw.get("BorderWidth", 1)))), 1)
    except (TypeError, ValueError):
        width = max(theme.s(1), 1)
    if canvas is not None:
        canvas.create_line(theme.s(x1), theme.s(y1), theme.s(x2), theme.s(y2),
                           fill=color, width=width)


def _vb_line_scales(form):
    """Convert VB Line coordinates to the manifest's design-pixel space.

    Line.X1/Y1/X2/Y2 are expressed in the form's ``ScaleMode`` rather than in
    twips like a control's Left/Top.  Several ERN covers use ScaleMode=Pixel
    with a 120-DPI logical canvas (for example 501 units across a 401-pixel
    client).  Applying the client/logical ratio reproduces the coordinates
    that VB6 rasterized on the Windows reference system.
    """
    raw = form.get("raw") or {}
    if str(raw.get("ScaleMode", "")).strip() != "3":
        return 1.0, 1.0
    try:
        logical_w = float(raw.get("ScaleWidth"))
        logical_h = float(raw.get("ScaleHeight"))
        client_w = float(form.get("client_w"))
        client_h = float(form.get("client_h"))
    except (TypeError, ValueError):
        return 1.0, 1.0
    if logical_w <= 0 or logical_h <= 0 or client_w <= 0 or client_h <= 0:
        return 1.0, 1.0
    return client_w / logical_w, client_h / logical_h


# VB Shape property: 0 Rect, 1 Square, 2 Oval, 3 Circle, 4 RoundedRect,
# 5 RoundedSquare.
def _rounded_rect(canvas, x, y, w, h, r, **kw):
    r = max(0, min(r, w // 2, h // 2))
    x2, y2 = x + w, y + h
    pts = [x + r, y, x2 - r, y, x2, y, x2, y + r, x2, y2 - r, x2, y2,
           x2 - r, y2, x + r, y2, x, y2, x, y2 - r, x, y + r, x, y]
    return canvas.create_polygon(pts, smooth=True, **kw)


def _build_shape(fw, parent, ctrl, canvas):
    fw._register(ctrl, None, _place_kwargs(ctrl))
    if canvas is None:
        return
    # design pixels -> real pixels (radius computed in design space, then scaled)
    x = theme.s(int(ctrl.get("x", 0) or 0))
    y = theme.s(int(ctrl.get("y", 0) or 0))
    dw = int(ctrl.get("w", 0) or 0)
    dh = int(ctrl.get("h", 0) or 0)
    w = theme.s(dw)
    h = theme.s(dh)
    raw = ctrl.get("raw") or {}
    shape = str(raw.get("Shape", raw.get("shape", "0")))
    outline = (ctrl.get("fore_color") or _vb_color(raw.get("BorderColor"))
               or "#000000")
    try:
        width = max(theme.s(int(float(raw.get("BorderWidth", 1)))), 1)
    except (TypeError, ValueError):
        width = max(theme.s(1), 1)
    fill = ""
    if ctrl.get("back_style") == 1 or str(raw.get("FillStyle")) == "0":
        fill = ctrl.get("back_color") or _vb_color(raw.get("FillColor")) or ""
    if shape in ("2", "3"):        # oval / circle
        canvas.create_oval(x, y, x + w, y + h, outline=outline, fill=fill,
                           width=width)
    elif shape in ("4", "5"):      # rounded rectangle / rounded square
        _rounded_rect(canvas, x, y, w, h, r=theme.s(min(dw, dh) // 5 + 6),
                      outline=outline, fill=fill or "", width=width)
    else:                          # rectangle / square
        canvas.create_rectangle(x, y, x + w, y + h, outline=outline,
                                fill=fill, width=width)


def _build_checkbox(fw, parent, ctrl, canvas):
    kw = _place_kwargs(ctrl)
    value = ctrl.get("value")
    if value is None:
        value = (ctrl.get("raw") or {}).get("Value")
    checked = value is True or str(value).strip().lower() in ("-1", "1", "true")
    var = tk.IntVar(value=1 if checked else 0)
    _lbl, _und = _parse_amp(ctrl.get("caption") or "")
    cb = tk.Checkbutton(parent, text=_lbl, underline=_und, variable=var,
                        font=theme.resolve_font(ctrl.get("font")),
                        bg=_bg_for(fw, ctrl, parent, theme.BUTTON_FACE),
                        fg=ctrl.get("fore_color") or theme.WINDOW_TEXT,
                        activebackground=theme.BUTTON_FACE,
                        anchor="w", relief="flat", highlightthickness=0)
    cb._ern_var = var  # keep ref
    if not _flag(ctrl, "enabled"):
        cb.config(state="disabled")
    cb.place(**kw)
    fw._register(ctrl, cb, kw)
    fw._wire_click(cb, ctrl, "command")


def _build_option(fw, parent, ctrl, canvas):
    kw = _place_kwargs(ctrl)
    var = fw._option_vars.get(parent)
    if var is None:
        var = tk.StringVar(master=parent, value="")
        fw._option_vars[parent] = var
    index = ctrl.get("index")
    option_value = (f"{ctrl.get('name')}:{index}" if index is not None
                    else ctrl.get("name"))
    raw_value = ctrl.get("value")
    if raw_value is None:
        raw_value = (ctrl.get("raw") or {}).get("Value")
    selected = (raw_value is True or
                str(raw_value).strip().lower() in ("-1", "1", "true"))
    if selected:
        var.set(option_value)
    _lbl, _und = _parse_amp(ctrl.get("caption") or "")
    rb = tk.Radiobutton(parent, text=_lbl, underline=_und,
                        variable=var, value=option_value,
                        font=theme.resolve_font(ctrl.get("font")),
                        bg=_bg_for(fw, ctrl, parent, theme.BUTTON_FACE),
                        fg=ctrl.get("fore_color") or theme.WINDOW_TEXT,
                        activebackground=theme.BUTTON_FACE,
                        anchor="w", relief="flat", highlightthickness=0)
    rb._ern_var = var
    if not _flag(ctrl, "enabled"):
        rb.config(state="disabled")
    rb.place(**kw)
    fw._register(ctrl, rb, kw)
    fw._wire_click(rb, ctrl, "command")


def _build_listbox(fw, parent, ctrl, canvas):
    kw = _place_kwargs(ctrl)
    lb = tk.Listbox(parent, font=theme.resolve_font(ctrl.get("font")),
                    fg=ctrl.get("fore_color") or theme.WINDOW_TEXT,
                    bg=ctrl.get("back_color") or theme.WINDOW,
                    relief="sunken", bd=2, highlightthickness=0)
    lb.place(**kw)
    fw._register(ctrl, lb, kw)
    fw._wire_click(lb, ctrl, "bind")


def _build_combo(fw, parent, ctrl, canvas):
    kw = _place_kwargs(ctrl)
    combo = ttk.Combobox(parent, font=theme.resolve_font(ctrl.get("font")))
    text = _control_text(fw, ctrl)
    if text:
        combo.set(text)
    if not _flag(ctrl, "enabled"):
        combo.configure(state="disabled")
    combo.place(**kw)
    fw._register(ctrl, combo, kw)
    fw._wire_click(combo, ctrl, "bind")


def _build_scrollbar(fw, parent, ctrl, canvas):
    kw = _place_kwargs(ctrl)
    raw = ctrl.get("raw") or {}
    orient = "horizontal" if ctrl.get("type") == "HScrollBar" else "vertical"
    try:
        minimum = int(raw.get("Min", 0))
        maximum = int(raw.get("Max", 32767))
        value = int(raw.get("Value", minimum))
    except (TypeError, ValueError):
        minimum, maximum, value = 0, 32767, 0
    scale = tk.Scale(parent, orient=orient, from_=minimum, to=maximum,
                     showvalue=False, bd=1, relief="sunken",
                     highlightthickness=0, bg=theme.BUTTON_FACE,
                     troughcolor=theme.WINDOW)
    scale.set(value)
    scale.place(**kw)
    fw._register(ctrl, scale, kw)
    fw._wire_click(scale, ctrl, "bind")


def _build_slider(fw, parent, ctrl, canvas):
    kw = _place_kwargs(ctrl)
    raw = ctrl.get("raw") or {}
    try:
        minimum = int(raw.get("Min", 0))
        maximum = int(raw.get("Max", 10))
        value = int(raw.get("Value", minimum))
    except (TypeError, ValueError):
        minimum, maximum, value = 0, 10, 0
    orient = "vertical" if str(raw.get("Orientation", "0")) == "1" else "horizontal"
    slider = tk.Scale(parent, orient=orient, from_=minimum, to=maximum,
                      showvalue=False, highlightthickness=0,
                      bg=theme.BUTTON_FACE, troughcolor=theme.WINDOW)
    slider.set(value)
    slider.place(**kw)
    fw._register(ctrl, slider, kw)
    fw._wire_click(slider, ctrl, "bind")


def _build_progressbar(fw, parent, ctrl, canvas):
    kw = _place_kwargs(ctrl)
    raw = ctrl.get("raw") or {}
    try:
        maximum = max(float(raw.get("Max", 100)), 1)
        value = float(raw.get("Value", 0))
    except (TypeError, ValueError):
        maximum, value = 100, 0
    bar = ttk.Progressbar(parent, orient="horizontal", mode="determinate",
                          maximum=maximum, value=value)
    bar.place(**kw)
    fw._register(ctrl, bar, kw)


def _build_statusbar(fw, parent, ctrl, canvas):
    kw = _place_kwargs(ctrl)
    status = tk.Label(parent, text=ctrl.get("caption") or "", anchor="w",
                      bd=1, relief="sunken", bg=theme.BUTTON_FACE,
                      fg=theme.WINDOW_TEXT,
                      font=theme.resolve_font(ctrl.get("font")))
    status.place(**kw)
    fw._register(ctrl, status, kw)


def _sstab_pages(ctrl):
    """Return ``[(caption, children)]`` reconstructed from SSTab raw props."""
    raw = ctrl.get("raw") or {}
    try:
        count = max(int(raw.get("Tabs", 1)), 1)
    except (TypeError, ValueError):
        count = 1
    pages = []
    by_name = {c.get("name"): c for c in ctrl.get("children") or []}
    assigned = set()
    for tab_index in range(count):
        caption = raw.get(f"TabCaption({tab_index})") or f"Pestaña {tab_index + 1}"
        children = []
        control_index = 0
        while True:
            key = f"Tab({tab_index}).Control({control_index})"
            if key not in raw:
                break
            name = raw[key]
            child = by_name.get(name)
            if child is not None:
                children.append(child)
                assigned.add(id(child))
            control_index += 1
        pages.append((caption, children))
    leftovers = [c for c in ctrl.get("children") or [] if id(c) not in assigned]
    if leftovers:
        pages[0][1].extend(leftovers)
    return pages


def _build_sstab(fw, parent, ctrl, canvas):
    kw = _place_kwargs(ctrl)
    style = ttk.Style(fw.top)
    style.configure("ERN.TNotebook", background=theme.BUTTON_FACE,
                    borderwidth=2)
    style.configure("ERN.TNotebook.Tab", font=theme.resolve_font(ctrl.get("font")),
                    padding=(theme.s(6), theme.s(2)))
    notebook = ttk.Notebook(parent, style="ERN.TNotebook")
    notebook.place(**kw)

    raw = ctrl.get("raw") or {}
    try:
        tab_height = twips_to_px_compat(raw.get("TabHeight", 0))
    except (TypeError, ValueError):
        tab_height = 0
    pages = _sstab_pages(ctrl)
    page_frames = []
    for caption, children in pages:
        page = tk.Frame(notebook, bg=theme.BUTTON_FACE)
        notebook.add(page, text=caption)
        page_frames.append(page)
        adjusted = []
        for child in children:
            copy = dict(child)
            x = int(copy.get("x") or 0)
            y = int(copy.get("y") or 0)
            if x < -1000:
                x += 5000
            copy["x"] = x
            copy["y"] = max(0, y - tab_height)
            adjusted.append(copy)
        has_shapes = any(c.get("type") in ("Line", "Shape") for c in adjusted)
        page_canvas = canvas
        if has_shapes:
            page_canvas = tk.Canvas(page, highlightthickness=0, bd=0,
                                    bg=theme.BUTTON_FACE)
            page_canvas.place(x=0, y=0, relwidth=1, relheight=1)
        fw._render_controls(page, adjusted, page_canvas)
    try:
        selected = int(raw.get("Tab", 0))
        if 0 <= selected < len(page_frames):
            notebook.select(selected)
    except (TypeError, ValueError, tk.TclError):
        pass
    fw._register(ctrl, notebook, kw)


def twips_to_px_compat(value):
    """Convert a raw OCX twip value without importing the extractor."""
    return int(round(float(value) / 15.0))


def _build_placeholder(fw, parent, ctrl, canvas):
    """Unknown/unsupported control: visible marker, never crashes."""
    kw = _place_kwargs(ctrl)
    lbl = tk.Label(parent, text=f"[{ctrl.get('type')}]",
                   font=theme.ui_font(7), fg="#606060",
                   bg=_bg_for(fw, ctrl, parent, theme.BUTTON_FACE),
                   bd=1, relief="groove")
    lbl.place(**kw)
    fw._register(ctrl, lbl, kw)


_BUILDERS = {
    "CommandButton": _build_button,
    "Label": _build_label,
    "TextBox": _build_textbox,
    "Image": _build_image,
    "PictureBox": _build_picturebox,
    "Frame": _build_frame,
    "Timer": _build_timer,
    "Line": _build_line,
    "Shape": _build_shape,
    "CheckBox": _build_checkbox,
    "OptionButton": _build_option,
    "ListBox": _build_listbox,
    "ComboBox": _build_combo,
    "HScrollBar": _build_scrollbar,
    "VScrollBar": _build_scrollbar,
    "Slider": _build_slider,
    "ProgressBar": _build_progressbar,
    "StatusBar": _build_statusbar,
    "SSTab": _build_sstab,
}


# --- small parsing utilities -------------------------------------------------

def _noop():
    pass


def _parse_amp(caption):
    """VB '&X' accelerator -> (clean_label, underline_index or -1)."""
    if not caption:
        return "", -1
    out = []
    underline = -1
    i = 0
    while i < len(caption):
        ch = caption[i]
        if ch == "&" and i + 1 < len(caption):
            nxt = caption[i + 1]
            if nxt == "&":
                out.append("&")
                i += 2
                continue
            if underline == -1:
                underline = len(out)
            out.append(nxt)
            i += 2
            continue
        out.append(ch)
        i += 1
    return "".join(out), underline


# Microsoft/Unicode Wingdings mappings used by the preserved magazines.  VB
# stored these as CP1252 characters and selected the symbol font at render
# time; displaying the raw letters under a fallback sans-serif font changes
# both their meaning and the look of the ERNSC2-5 cover.
_WINGDINGS_TO_UNICODE = {
    # U+1F4D6 is the formal mapping for Wingdings 0x26, but on common Linux
    # desktops it is available only as a colored emoji.  U+1F56E is the
    # monochrome book glyph from the same Dings repertoire and is visually
    # much closer to the original Windows button.
    "&": "\U0001F56E",  # monochrome book
    "/": "\U0001F4ED",  # open mailbox with lowered flag
    ">": "\u2707",      # tape drive
    "?": "\u270D",      # writing hand
    "B": "\U0001F58F",  # turned OK hand sign
    "E": "\u261C",      # left pointing index
    "F": "\u261E",      # right pointing index
    "N": "\U0001F56D",  # skull and crossbones
    "ý": "\U0001F5F7",  # ballot box with bold script X
    "ÿ": "\u229E",      # Windows logo has no Unicode mapping; close proxy
}


def _map_legacy_symbols(text, font_dict):
    """Translate the Wingdings byte encoding when that font is unavailable."""
    if str((font_dict or {}).get("name") or "").strip().casefold() != "wingdings":
        return text
    if theme.font_available("Wingdings"):
        return text
    return "".join(_WINGDINGS_TO_UNICODE.get(ch, ch) for ch in text)


# VB menu shortcut codes -> (accelerator label, tk binding)
_KEYNAMES = {
    "^": ("Ctrl", "Control"),
}


def _parse_shortcut(shortcut):
    """'^E' -> ('Ctrl+E', '<Control-e>'). Best-effort for common cases."""
    if not shortcut:
        return None, None
    s = shortcut.strip()
    mods_label = []
    mods_bind = []
    while s and s[0] in "^+%":
        if s[0] == "^":
            mods_label.append("Ctrl")
            mods_bind.append("Control")
        elif s[0] == "+":
            mods_label.append("Shift")
            mods_bind.append("Shift")
        elif s[0] == "%":
            mods_label.append("Alt")
            mods_bind.append("Alt")
        s = s[1:]
    key = s.strip()
    if not key:
        return None, None
    # function keys like {F1}
    if key.startswith("{") and key.endswith("}"):
        key = key[1:-1]
        bind_key = key
        label_key = key
    else:
        label_key = key.upper()
        bind_key = key.lower() if len(key) == 1 else key
    accel = "+".join(mods_label + [label_key])
    binding = "<" + "-".join(mods_bind + [bind_key]) + ">"
    return accel, binding
