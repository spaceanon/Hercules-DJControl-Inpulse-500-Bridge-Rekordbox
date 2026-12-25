"""The controls of the window in its own dark look: tkinter only, drawn on small canvases, all usable with the keyboard.

Sizes are given for 100 percent Windows scaling and multiplied (`px`). Round corners and icons are small pictures
computed here with smooth edges and kept, so nothing is drawn twice. The controls know the few words of ttk the window
uses (`configure(text=)`, `cget`, `state([...])`, `instate`, `invoke`, `current`, `<<ComboboxSelected>>`).
"""

import ctypes
import struct
import tkinter as tk
import zlib
from math import hypot
from pathlib import Path
from tkinter import font as tkfont

BG, CARD, FIELD, BUTTON = "#161618", "#212124", "#2E2E33", "#2A2A2E"
TEXT, MUTED, ACCENT, GREEN = "#F5F5F6", "#ABABB3", "#FFB454", "#58D68D"
RED, GREY = "#FF7468", "#7A7A82"
HOVER, SELECTED, LINE, DARK = "#38383E", "#3A3A40", "#45454C", "#1A1205"
FONTS = Path(__file__).resolve().parent / "fonts"
FONT_FILES = ("Barlow-Regular.ttf", "Barlow-Medium.ttf", "Barlow-SemiBold.ttf")


# ---- measures, fonts, pictures -------------------------------------------------------------------
def load_fonts():
    """Barlow for this program only (nothing is installed). Without it the window uses Segoe UI."""
    try:
        add = ctypes.windll.gdi32.AddFontResourceExW
        return sum(add(str(FONTS / name), 0x10, None) for name in FONT_FILES)          # FR_PRIVATE
    except (AttributeError, OSError):
        return 0


class Look:
    """What all controls of one window share: scaling, fonts, pictures, the open list, how the focus moves."""

    def __init__(self, root):
        self.factor = float(root.tk.call("tk", "scaling")) * 72 / 96
        self.pictures = {}
        self.popup = None
        self.by_keyboard = False
        self.dialogs = []
        load_fonts()
        names = set(tkfont.families(root))
        self.barlow = {"Barlow", "Barlow Medium", "Barlow SemiBold"} <= names
        plain, medium, strong = (("Barlow", "Barlow Medium", "Barlow SemiBold") if self.barlow
                                 else ("Segoe UI", "Segoe UI", "Segoe UI Semibold"))

        def font(family, size):
            return tkfont.Font(root=root, family=family, size=-self.px(size))

        self.title, self.strong = font(strong, 24), font(strong, 16)
        self.text, self.medium, self.small = font(plain, 15), font(medium, 15), font(plain, 13)
        self.caption, self.mono = font(medium, 11.5), font("Consolas", 13)
        root.bind_all("<MouseWheel>", _wheel)
        root.bind_all("<FocusIn>", _focus_seen)
        watch_keyboard(root)

    def px(self, value):
        return max(1, round(value * self.factor))


def look(widget):
    root = widget._root()
    if not hasattr(root, "rekordjog_look"):
        root.rekordjog_look = Look(root)
    return root.rekordjog_look


def between(widget, gap, column, columns):
    """`padx` for columns of the same width with a gap between them."""
    gap = px(widget, gap)
    return gap * column // columns, gap * (columns - 1 - column) // columns


def px(widget, value):
    return look(widget).px(value)


def watch_keyboard(window):
    """The focus frame is only shown to someone who uses the keyboard."""
    def used(on):
        return lambda _event: setattr(look(window), "by_keyboard", on)
    window.bind("<Key>", used(True), add="+")
    window.bind("<Button>", used(False), add="+")


def _wheel(event):
    widget = event.widget
    while isinstance(widget, tk.Misc):
        if isinstance(widget, ScrollArea) or isinstance(widget, ListPopup):
            widget.wheel(-1 if event.delta > 0 else 1)
            return
        widget = widget.master


def _focus_seen(event):
    """The control that gets the focus is scrolled into view."""
    widget = event.widget
    area = widget
    while isinstance(area, tk.Misc) and not isinstance(area, ScrollArea):
        area = area.master
    if isinstance(area, ScrollArea) and look(area).by_keyboard:
        area.see(widget)


def rgb(color):
    return tuple(int(color[i:i + 2], 16) for i in (1, 3, 5))


def png(width, height, color, cover):
    """A picture file: one color, `cover(x, y)` says how solid it is (0 to 1) at the middle of each point."""
    front = bytes(rgb(color))
    rows = bytearray()
    for y in range(height):
        rows.append(0)
        for x in range(width):
            rows += front
            rows.append(round(255 * min(1., max(0., cover(x + .5, y + .5)))))

    def part(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    return (b"\x89PNG\r\n\x1a\n" + part(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0))
            + part(b"IDAT", zlib.compress(bytes(rows), 1)) + part(b"IEND", b""))


def picture(widget, name, size, color, cover):
    kept, key = look(widget).pictures, (name, size, color)
    if key not in kept:
        kept[key] = tk.PhotoImage(master=widget._root(), format="png", data=png(size, size, color, cover))
    return kept[key]


def corner(widget, name, radius, color):
    cx, cy = (radius if "w" in name else 0), (radius if "n" in name else 0)
    return picture(widget, name, radius, color, lambda x, y: radius - hypot(x - cx, y - cy) + .5)


ICONS = {"chevron": ((.22, .38, .5, .66), (.5, .66, .78, .38)), "plus": ((.5, .16, .5, .84), (.16, .5, .84, .5)),
         "more": ((.12, .5, .12, .5), (.5, .5, .5, .5), (.88, .5, .88, .5)), "check": ((.18, .54, .42, .76), (.42, .76, .84, .26))}


def icon(widget, name, size, color):
    thick = size * (.19 if name == "more" else .11)
    lines = [[value * size for value in line] for line in ICONS[name]]

    def cover(x, y):
        best = 0.
        for x0, y0, x1, y1 in lines:
            dx, dy = x1 - x0, y1 - y0
            length = dx * dx + dy * dy
            at = min(1., max(0., ((x - x0) * dx + (y - y0) * dy) / length)) if length else 0.
            best = max(best, thick / 2 - hypot(x - x0 - at * dx, y - y0 - at * dy) + .5)
        return best
    return picture(widget, name, size, color, cover)


def shorten(font, text, width):
    """The text, or its beginning with dots when it is wider than `width`."""
    if font.measure(text) <= width:
        return text
    while text and font.measure(text + "\u2026") > width:
        text = text[:-1]
    return text.rstrip() + "\u2026"


# ---- plain parts ---------------------------------------------------------------------------------
class Label(tk.Label):
    def __init__(self, parent, font="text", color=TEXT, **options):
        super().__init__(parent, bg=parent.cget("bg"), fg=color, font=getattr(look(parent), font), bd=0, padx=0, pady=0,
                         highlightthickness=0, anchor="w", justify="left", **options)


class WrapLabel(Label):
    """A text that breaks its lines at the width it gets (grid it with sticky="ew" in a column with a weight).

    It never asks for a width of its own (`width=1`). Otherwise the line breaks change the column, the column changes
    the line breaks, and on a page not shown yet that went on for ever: every dialog then waited without end (0.9.18).
    """

    def __init__(self, parent, font="text", color=TEXT, **options):
        super().__init__(parent, font, color, **{"wraplength": px(parent, 160), "width": 1, **options})
        self.bind("<Configure>", self.fit)

    def fit(self, event):
        if event.width > 1 and event.width != int(str(self.cget("wraplength"))):
            self.configure(wraplength=event.width)


class Card(tk.Frame):
    """A surface with round corners; the children are gridded into it as into any frame."""

    def __init__(self, parent, color=CARD, radius=14, pad=(20, 16)):
        super().__init__(parent, bg=color, bd=0, padx=px(parent, pad[0]), pady=px(parent, pad[1]))
        radius, back = px(parent, radius), parent.cget("bg")
        for name, x, y in (("nw", 0, 0), ("ne", 1, 0), ("sw", 0, 1), ("se", 1, 1)):
            part = tk.Label(self, image=corner(self, name, radius, color), bg=back, bd=0, padx=0, pady=0, highlightthickness=0)
            part.place(relx=x, rely=y, x=(2 * x - 1) * px(parent, pad[0]), y=(2 * y - 1) * px(parent, pad[1]), anchor=name)


class Drawn(tk.Canvas):
    """Base of the drawn controls. Own options live in `options`, everything else is a normal canvas option."""

    options = {"text": "", "state": "normal", "command": None}

    def __init__(self, parent, width, height, takefocus=1, **options):
        self.own = {**self.options, **options}
        self.hover = self.pressed = False
        super().__init__(parent, width=width, height=height, bg=parent.cget("bg"), bd=0, highlightthickness=0,
                         takefocus=takefocus)
        self.look = look(self)
        for name in ("<Configure>", "<FocusIn>", "<FocusOut>"):
            self.bind(name, lambda _event: self.draw())
        self.bind("<Enter>", lambda _event: self.over(True))
        self.bind("<Leave>", lambda _event: self.over(False))

    # the few words of ttk
    def configure(self, cnf=None, **options):
        options = {**(cnf or {}), **options}
        mine = {name: options.pop(name) for name in list(options) if name in self.own}
        if options:
            super().configure(**options)
        if mine:
            self.own.update(mine)
            self.changed()
            self.draw()

    config = configure

    def cget(self, key):
        return self.own[key] if key in self.own else super().cget(key)

    __getitem__ = cget

    def __setitem__(self, key, value):
        self.configure(**{key: value})

    def state(self, words):
        for word in words:
            self.configure(state="normal" if word == "!disabled" else "disabled")

    def instate(self, words):
        return all((self.enabled if word == "!disabled" else not self.enabled) for word in words)

    @property
    def enabled(self):
        return self.own.get("state") != "disabled"

    # drawing
    def changed(self):
        """An own option has another value (size may follow)."""

    def draw(self):
        if self.winfo_width() > 1:
            self.delete("all")
            self.paint(self.winfo_width(), self.winfo_height())

    def paint(self, width, height):
        raise NotImplementedError

    def over(self, on):
        self.hover = on
        self.draw()

    @property
    def ring(self):
        return self.look.by_keyboard and self.enabled and self.focus_displayof() is self

    def px(self, value):
        return self.look.px(value)

    def round(self, x0, y0, x1, y1, radius, color):
        radius = min(radius, (x1 - x0) // 2, (y1 - y0) // 2)
        if radius > 0:
            for name, x, y in (("nw", x0, y0), ("ne", x1, y0), ("sw", x0, y1), ("se", x1, y1)):
                self.create_image(x, y, image=corner(self, name, radius, color), anchor=name)
        self.create_rectangle(x0 + radius, y0, x1 - radius, y1, fill=color, width=0)
        self.create_rectangle(x0, y0 + radius, x1, y1 - radius, fill=color, width=0)

    def surface(self, width, height, radius, color, marked=False):
        """The body of a control, with the frame for the focus (or a marked place)."""
        if self.ring or marked:
            line = self.px(2)
            self.round(0, 0, width, height, radius, ACCENT)
            self.round(line, line, width - line, height - line, radius - line, color)
        else:
            self.round(0, 0, width, height, radius, color)


class Dot(Drawn):
    options = {"fg": GREY}

    def __init__(self, parent, size=10):
        super().__init__(parent, px(parent, size), px(parent, size), takefocus=0)

    def paint(self, width, height):
        self.round(0, 0, width, height, width // 2, self.own["fg"])


class Button(Drawn):
    """`kind`: normal, accent (the one main button) or quiet (on a surface)."""

    options = {**Drawn.options, "kind": "normal", "icon": None}

    def __init__(self, parent, text="", command=None, height=40, padding=20, minwidth=0, radius=12, font="medium", **options):
        self.padding, self.minwidth, self.radius = padding, minwidth, radius
        super().__init__(parent, 1, px(parent, height), text=text, command=command, **options)
        self.font = getattr(self.look, font)
        self.bind("<ButtonPress-1>", self.press)
        self.bind("<ButtonRelease-1>", self.let_go)
        for key in ("<Return>", "<space>", "<KP_Enter>"):
            self.bind(key, lambda _event: self.invoke())
        self.changed()

    def changed(self):
        wide = 0 if self.own["icon"] else self.font.measure(self.own["text"]) + 2 * self.px(self.padding)
        super().configure(width=max(wide, self.px(self.minwidth)))

    def press(self, _event):
        if self.enabled:
            self.pressed = True
            self.focus_set()
            self.draw()

    def let_go(self, event):
        inside = 0 <= event.x < self.winfo_width() and 0 <= event.y < self.winfo_height()
        was, self.pressed = self.pressed, False
        self.draw()
        if was and inside:
            self.invoke()

    def invoke(self):
        if self.enabled and self.own["command"] is not None:
            return self.own["command"]()

    def paint(self, width, height):
        accent = self.own["kind"] == "accent" and self.enabled
        color = ("#E69D3F" if self.pressed else "#FFC172" if self.hover else ACCENT) if accent else (
            FIELD if self.own["kind"] == "quiet" else BUTTON)
        if self.enabled and not accent and (self.hover or self.pressed):
            color = SELECTED if self.pressed else HOVER
        front = DARK if accent else TEXT if self.enabled else GREY
        if accent and self.ring:                       # an accent frame would not be seen on the accent color
            self.round(0, 0, width, height, self.px(self.radius), TEXT)
            line = self.px(3)
            self.round(line, line, width - line, height - line, self.px(self.radius) - line, color)
        else:
            self.surface(width, height, self.px(self.radius), color)
        if self.own["icon"]:
            self.create_image(width // 2, height // 2, image=icon(self, self.own["icon"], self.px(18), front))
        else:
            self.create_text(width // 2, height // 2, text=self.own["text"], fill=front, font=self.font)


class Switch(Drawn):
    options = {**Drawn.options, "variable": None}

    def __init__(self, parent, variable, command=None, text=""):
        super().__init__(parent, 1, px(parent, 28), text=text, command=command, variable=variable)
        self.trace = variable.trace_add("write", lambda *_: self.draw())
        self.bind("<ButtonRelease-1>", lambda _event: self.clicked())
        self.bind("<space>", lambda _event: self.invoke())
        self.bind("<Return>", lambda _event: self.invoke())
        self.changed()

    def changed(self):
        words = self.own["text"]
        super().configure(width=self.px(56) + self.look.text.measure(words) + 2 if words else self.px(42) + 2 * self.px(2))

    def clicked(self):
        if self.enabled:
            self.focus_set()
            self.invoke()

    def invoke(self):
        if self.enabled:
            self.own["variable"].set(not self.own["variable"].get())
            if self.own["command"] is not None:
                self.own["command"]()

    def destroy(self):
        try:
            self.own["variable"].trace_remove("write", self.trace)
        except (tk.TclError, AttributeError):
            pass
        super().destroy()

    def paint(self, width, height):
        on, wide, high = bool(self.own["variable"].get()), self.px(42), self.px(24)
        top, line = (height - high) // 2, self.px(2)
        color = (ACCENT if on else GREY) if self.enabled else FIELD
        if self.ring:
            self.round(0, top - line, wide + 2 * line, top + high + line, high // 2 + line, TEXT)
        x = line if self.ring else 0
        self.round(x, top, x + wide, top + high, high // 2, color)
        gap = self.px(4)
        size = high - 2 * gap
        left = x + (wide - gap - size if on else gap)
        self.round(left, top + gap, left + size, top + gap + size, size // 2, BG if self.enabled else GREY)
        self.create_text(self.px(54), height // 2, text=self.own["text"], anchor="w", font=self.look.text,
                         fill=TEXT if self.enabled else GREY)


# ---- choosing from a list ------------------------------------------------------------------------
class ListPopup(tk.Frame):
    """A list over the window. `items`: (text, enabled). `done(index)` is called for a choice."""

    ROW = 36

    def __init__(self, owner, items, chosen, done, width=0, right=False):
        self.window = owner.winfo_toplevel()
        super().__init__(self.window, bg=LINE, bd=0, padx=1, pady=1)
        self.owner, self.items, self.chosen, self.done = owner, items, chosen, done
        self.look = shared = look(owner)
        if shared.popup is not None:
            shared.popup.close()
        shared.popup = self
        self.at = chosen if chosen is not None else next((i for i, (_t, on) in enumerate(items) if on), 0)
        self.row = shared.px(self.ROW)
        edge = shared.px(8)
        self.window.update_idletasks()
        room = (self.window.winfo_width() - 2 * edge, self.window.winfo_height() - 2 * edge)
        wide = min(room[0], max(width, max(shared.text.measure(text) for text, _on in items) + shared.px(56)))
        high = min(room[1], len(items) * self.row + 2 * shared.px(6))
        self.canvas = tk.Canvas(self, width=wide - 2, height=high - 2, bg=FIELD, bd=0, highlightthickness=0, takefocus=1,
                                scrollregion=(0, 0, wide, len(items) * self.row + 2 * shared.px(6)),
                                yscrollincrement=1)
        self.canvas.pack()
        x = owner.winfo_rootx() - self.window.winfo_rootx() + (owner.winfo_width() - wide if right else 0)
        y = owner.winfo_rooty() - self.window.winfo_rooty() + owner.winfo_height() + shared.px(4)
        above = owner.winfo_rooty() - self.window.winfo_rooty() - high - shared.px(4)
        if y + high > self.window.winfo_height() - edge:
            y = above if above >= edge else self.window.winfo_height() - edge - high
        self.place(x=min(max(edge, x), self.window.winfo_width() - edge - wide), y=max(edge, y))
        tk.Misc.lift(self)
        for key, step in (("<Up>", -1), ("<Down>", 1)):
            self.canvas.bind(key, lambda _event, step=step: self.move(step))
        self.canvas.bind("<Home>", lambda _event: self.jump(0, 1))
        self.canvas.bind("<End>", lambda _event: self.jump(len(items) - 1, -1))
        for key in ("<Return>", "<space>", "<KP_Enter>"):
            self.canvas.bind(key, lambda _event: self.choose(self.at))
        self.canvas.bind("<Key>", self.letter)
        self.canvas.bind("<Escape>", lambda _event: self.close(True))
        self.canvas.bind("<Tab>", lambda _event: self.close(True))
        self.canvas.bind("<Motion>", lambda event: self.point(event.y))
        self.canvas.bind("<ButtonRelease-1>", lambda event: self.choose(self.index_at(event.y)))
        self.canvas.bind("<FocusOut>", lambda _event: self.close())
        self.click = self.window.bind("<Button-1>", self.clicked, add="+")
        self.size = self.window.winfo_width(), self.window.winfo_height()
        self.window_change = self.window.bind("<Configure>", self.resized, add="+")
        self.draw()
        self.show_row()
        self.canvas.focus_set()

    def index_at(self, y):
        index = int(self.canvas.canvasy(y) - self.look.px(6)) // self.row
        return index if 0 <= index < len(self.items) else None

    def draw(self):
        canvas, wide = self.canvas, int(str(self.canvas.cget("width")))
        canvas.delete("all")
        for index, (text, on) in enumerate(self.items):
            y = self.look.px(6) + index * self.row
            if index == self.at and on:
                canvas.create_rectangle(self.look.px(5), y, wide - self.look.px(5), y + self.row, fill=SELECTED, width=0)
            canvas.create_text(self.look.px(16), y + self.row // 2, text=shorten(self.look.text, text, wide - self.look.px(52)),
                               anchor="w", font=self.look.text, fill=TEXT if on else GREY)
            if index == self.chosen:
                canvas.create_image(wide - self.look.px(20), y + self.row // 2, image=icon(
                    self, "check", self.look.px(16), ACCENT))

    def show_row(self):
        top, high = self.canvas.canvasy(0), int(str(self.canvas.cget("height")))
        y = self.look.px(6) + self.at * self.row
        if y < top:
            self.canvas.yview_scroll(int(y - top - self.look.px(6)), "units")
        elif y + self.row > top + high:
            self.canvas.yview_scroll(int(y + self.row - top - high + self.look.px(6)), "units")

    def wheel(self, step):
        self.canvas.yview_scroll(step * self.row * 2, "units")

    def jump(self, index, step):
        while 0 <= index < len(self.items):
            if self.items[index][1]:
                self.at = index
                self.draw()
                self.show_row()
                return
            index += step

    def move(self, step):
        self.jump(self.at + step, step)

    def letter(self, event):
        if event.char and event.char.isprintable():
            order = [*range(self.at + 1, len(self.items)), *range(self.at + 1)]
            found = next((i for i in order if self.items[i][1] and self.items[i][0].casefold().startswith(event.char.casefold())), None)
            if found is not None:
                self.jump(found, 1)

    def point(self, y):
        index = self.index_at(y)
        if index is not None and index != self.at and self.items[index][1]:
            self.at = index
            self.draw()

    def choose(self, index):
        if index is None or not self.items[index][1]:
            return
        self.close(True)
        self.done(index)

    def clicked(self, event):
        if event.widget is not self.canvas and event.widget is not self.owner:
            self.close()

    def resized(self, event):
        if event.widget is self.window and (event.width, event.height) != self.size:
            self.close()

    def close(self, back=False):
        if self.look.popup is not self:
            return
        self.look.popup = None
        for name, function in (("<Button-1>", self.click), ("<Configure>", self.window_change)):
            _unbind_one(self.window, name, function)
        if back:
            self.owner.focus_set()
        self.destroy()


def _unbind_one(window, sequence, function):
    """Remove one of several bindings (`unbind` of older Python versions removes all of them)."""
    lines = window.tk.call("bind", window._w, sequence).split("\n")
    window.tk.call("bind", window._w, sequence, "\n".join(line for line in lines if function not in line))
    window.deletecommand(function)


class Select(Drawn):
    """A field that opens a list. With `caption` it is the tall one of the pad groups."""

    options = {**Drawn.options, "values": (), "caption": "", "marked": False}

    def __init__(self, parent, width, values=(), caption="", **options):
        self.index, self.value = -1, ""
        super().__init__(parent, px(parent, width), px(parent, 62 if caption else 44), values=tuple(values),
                         caption=caption, **options)
        self.bind("<Button-1>", lambda _event: self.clicked())
        for key in ("<Return>", "<space>", "<Down>", "<Up>", "<KP_Enter>"):
            self.bind(key, lambda _event: self.open())

    def get(self):
        return self.value

    def set(self, value):
        self.value = value
        values = tuple(self.own["values"])
        self.index = values.index(value) if value in values else -1
        self.draw()

    def current(self, index=None):
        if index is None:
            return self.index
        self.index, self.value = index, self.own["values"][index]
        self.draw()

    def clicked(self):
        if self.look.popup is not None and self.look.popup.owner is self:
            self.look.popup.close(True)
        elif self.enabled:
            self.focus_set()
            self.open()

    def open(self):
        if self.enabled and self.own["values"]:
            ListPopup(self, [(text, True) for text in self.own["values"]], self.index if self.index >= 0 else None,
                      self.chosen, width=self.winfo_width())
        return "break"

    def chosen(self, index):
        if index != self.index:
            self.current(index)
            self.event_generate("<<ComboboxSelected>>")

    def room(self):
        """Width the text may have."""
        return self.winfo_width() - self.px(16 + 38)

    def paint(self, width, height):
        color = HOVER if self.hover and self.enabled else FIELD
        self.surface(width, height, self.px(12), color, self.own["marked"])
        front = TEXT if self.enabled else GREY
        text = shorten(self.look.strong, self.value, self.room())
        if self.own["caption"]:
            self.create_text(self.px(16), self.px(17), text=self.own["caption"], anchor="w", font=self.look.caption, fill=MUTED)
        self.create_text(self.px(16), self.px(42) if self.own["caption"] else height // 2, text=text, anchor="w",
                         font=self.look.strong, fill=front)
        self.create_image(width - self.px(21), height // 2, image=icon(self, "chevron", self.px(18), MUTED))


class Slider(Drawn):
    options = {**Drawn.options, "from": 0., "to": 100., "resolution": 5, "variable": None}

    def __init__(self, parent, variable, low, high, step, command):
        super().__init__(parent, px(parent, 260), px(parent, 32), variable=variable, command=command,
                         **{"from": float(low), "to": float(high)}, resolution=step)
        self.trace = variable.trace_add("write", lambda *_: self.draw())
        for name in ("<Button-1>", "<B1-Motion>"):
            self.bind(name, self.drag)
        for keys, step_count in ((("<Left>", "<Down>"), -1), (("<Right>", "<Up>"), 1), (("<Next>",), -4), (("<Prior>",), 4)):
            for key in keys:
                self.bind(key, lambda _event, count=step_count: self.put(self.own["variable"].get() + count * self.own["resolution"]))
        self.bind("<Home>", lambda _event: self.put(self.own["from"]))
        self.bind("<End>", lambda _event: self.put(self.own["to"]))

    def destroy(self):
        try:
            self.own["variable"].trace_remove("write", self.trace)
        except (tk.TclError, AttributeError):
            pass
        super().destroy()

    def put(self, value):
        step = self.own["resolution"]
        value = int(min(self.own["to"], max(self.own["from"], round(value / step) * step)))
        if value != self.own["variable"].get():
            self.own["variable"].set(value)
            self.own["command"](value)
        return "break"

    def drag(self, event):
        self.focus_set()
        edge = self.px(12)
        part = (event.x - edge) / max(1, self.winfo_width() - 2 * edge)
        self.put(self.own["from"] + part * (self.own["to"] - self.own["from"]))

    def paint(self, width, height):
        edge, middle, line = self.px(12), height // 2, self.px(3)
        part = (self.own["variable"].get() - self.own["from"]) / (self.own["to"] - self.own["from"])
        x = round(edge + min(1., max(0., part)) * (width - 2 * edge))
        self.round(edge - line, middle - line, width - edge + line, middle + line, line, LINE)
        if x > edge + line:
            self.round(edge - line, middle - line, x, middle + line, line, ACCENT)
        size = self.px(10)
        if self.ring:
            self.round(x - size - self.px(2), middle - size - self.px(2), x + size + self.px(2), middle + size + self.px(2),
                       size + self.px(2), ACCENT)
        self.round(x - size, middle - size, x + size, middle + size, size, TEXT)


class Field(Drawn):
    """One line to type in."""

    options = {}

    def __init__(self, parent, variable, width=200):
        super().__init__(parent, px(parent, width), px(parent, 40), takefocus=0)
        self.entry = tk.Entry(self, textvariable=variable, bg=FIELD, fg=TEXT, insertbackground=TEXT, relief="flat", bd=0,
                              highlightthickness=0, font=self.look.text, selectbackground=ACCENT, selectforeground=DARK)
        self.entry.place(x=self.px(14), rely=.5, anchor="w", relwidth=1, width=-2 * self.px(14))
        for name in ("<FocusIn>", "<FocusOut>"):
            self.entry.bind(name, lambda _event: self.draw())

    @property
    def ring(self):
        return self.focus_displayof() is self.entry

    def paint(self, width, height):
        self.surface(width, height, self.px(12), FIELD)


# ---- tabs, scrolling -----------------------------------------------------------------------------
class Tabs(Drawn):
    """The bar with the names; the pages lie in `host`, only the chosen one is shown."""

    options = {}

    def __init__(self, parent, host):
        self.host, self.pages, self.names, self.at, self.spans = host, [], {}, 0, []
        super().__init__(parent, 1, px(parent, 48))
        self.bind("<Button-1>", self.clicked)
        self.bind("<Motion>", lambda event: self.point(event.x))
        for key, step in (("<Left>", -1), ("<Right>", 1)):
            self.bind(key, lambda _event, step=step: self.turn(step))
        self.over_index = None

    def add(self, page):
        self.pages.append(page)
        self.names[str(page)] = ""
        if len(self.pages) == 1:
            self.show(page)

    def show(self, page):
        """`place`, not `grid`: with grid, Tk sometimes did not show a page again (its host kept its size)."""
        page.place(x=0, y=0, relwidth=1, relheight=1)

    def tabs(self):
        return [str(page) for page in self.pages]

    def tab(self, page, option=None, text=None):
        if text is None:
            return self.names[str(page)]
        self.names[str(page)] = text
        x, self.spans = self.px(4), []
        for name in self.names.values():
            wide = self.look.medium.measure(name) + 2 * self.px(20)
            self.spans.append((x, x + wide))
            x += wide + self.px(2)
        super().configure(width=x + self.px(2))
        self.draw()

    def select(self, page=None):
        if page is None:
            return str(self.pages[self.at])
        index = page if isinstance(page, int) else self.tabs().index(str(page))
        if index != self.at:
            self.pages[self.at].place_forget()
            self.at = index
            self.show(self.pages[index])
        self.draw()

    def turn(self, step):
        self.select((self.at + step) % len(self.pages))
        return "break"

    def index_at(self, x):
        return next((i for i, (left, right) in enumerate(self.spans) if left <= x < right), None)

    def clicked(self, event):
        self.focus_set()
        index = self.index_at(event.x)
        if index is not None:
            self.select(index)

    def point(self, x):
        index = self.index_at(x)
        if index != self.over_index:
            self.over_index = index
            self.draw()

    def over(self, on):
        if not on:
            self.over_index = None
        super().over(on)

    def paint(self, width, height):
        self.round(0, 0, width, height, height // 2, CARD)
        gap = self.px(4)
        for index, ((left, right), name) in enumerate(zip(self.spans, self.names.values())):
            chosen = index == self.at
            if chosen:
                radius = (height - 2 * gap) // 2
                self.round(left, gap, right, height - gap, radius, ACCENT if self.ring else SELECTED)
                if self.ring:
                    line = self.px(2)
                    self.round(left + line, gap + line, right - line, height - gap - line, radius - line, SELECTED)
            self.create_text((left + right) // 2, height // 2, text=name, font=self.look.medium,
                             fill=TEXT if chosen or index == self.over_index else MUTED)


class Scrollbar(Drawn):
    """Thin, for the mouse; the keyboard moves the focus or the text itself."""

    options = {}

    def __init__(self, parent, command):
        self.move, self.first, self.last, self.grip = command, 0., 1., 0.
        super().__init__(parent, px(parent, 10), 1, takefocus=0)
        self.bind("<Button-1>", self.press)
        self.bind("<B1-Motion>", lambda event: self.move("moveto", event.y / max(1, self.winfo_height()) - self.grip))

    def set(self, first, last):
        if (float(first), float(last)) != (self.first, self.last):
            self.first, self.last = float(first), float(last)
            self.draw()

    def press(self, event):
        at = event.y / max(1, self.winfo_height())
        inside = self.first <= at <= self.last
        self.grip = at - self.first if inside else (self.last - self.first) / 2
        if not inside:
            self.move("moveto", at - self.grip)

    def paint(self, width, height):
        if self.last - self.first < .999:
            top = round(self.first * height)
            bottom = max(top + 2 * width, round(self.last * height))
            wide = self.px(6)
            left = (width - wide) // 2
            self.round(left, min(top, height - 2 * width), left + wide, min(bottom, height), wide // 2, GREY if self.hover else LINE)


class ScrollArea(tk.Frame):
    """A page that can be scrolled when the window is too small for it. Put the content into `inner`."""

    def __init__(self, parent):
        super().__init__(parent, bg=BG, bd=0)
        self.grid_propagate(False)                  # the place it gets counts, never what it would like to have
        self.columnconfigure(0, weight=1)
        self.rowconfigure(0, weight=1)
        self.job = None
        self.canvas = tk.Canvas(self, bg=BG, bd=0, highlightthickness=0, width=1, height=1, yscrollincrement=1, takefocus=0)
        self.canvas.grid(row=0, column=0, sticky="nsew")
        self.bar = Scrollbar(self, self.canvas.yview)
        self.canvas.configure(yscrollcommand=self.bar.set)
        self.inner = tk.Frame(self.canvas, bg=BG, bd=0)
        self.item = self.canvas.create_window(0, 0, window=self.inner, anchor="nw")
        self.canvas.bind("<Configure>", lambda event: (self.canvas.itemconfigure(self.item, width=event.width), self.fit_soon()))
        self.inner.bind("<Configure>", lambda _event: self.fit_soon())

    def fit_soon(self):
        """Not inside the event: showing the bar while Tk is still placing this page would stop the placing."""
        if self.job is None:
            self.job = self.after_idle(self.fit)

    def fit(self):
        self.job = None
        high, room = self.inner.winfo_reqheight(), self.canvas.winfo_height()
        self.canvas.configure(scrollregion=(0, 0, self.inner.winfo_width(), max(high, room)))
        needed = high > room > 1
        if needed != bool(self.bar.winfo_manager()):
            if needed:
                self.bar.grid(row=0, column=1, sticky="ns", padx=(px(self, 6), 0))
            else:
                self.bar.grid_remove()
                self.canvas.yview_moveto(0)

    def wheel(self, step):
        if self.bar.winfo_manager():
            self.canvas.yview_scroll(step * px(self, 60), "units")

    def see(self, widget):
        self.update_idletasks()
        if not self.bar.winfo_manager() or widget is self:
            return
        top = widget.winfo_rooty() - self.canvas.winfo_rooty()
        bottom, room, gap = top + widget.winfo_height(), self.canvas.winfo_height(), px(self, 12)
        if top < 0 or widget.winfo_height() > room:
            self.canvas.yview_scroll(top - gap, "units")
        elif bottom > room:
            self.canvas.yview_scroll(min(bottom - room + gap, top), "units")


class Flow(tk.Frame):
    """Children in a row that goes on in the next line when the width is too small."""

    def __init__(self, parent, gap=28, line_gap=8):
        super().__init__(parent, bg=parent.cget("bg"), bd=0, width=1, height=1)
        self.gap, self.line_gap, self.parts = px(parent, gap), px(parent, line_gap), []
        self.bind("<Configure>", lambda _event: self.arrange())

    def add(self, widget):
        self.parts.append(widget)
        widget.bind("<Configure>", lambda _event: self.arrange(), add="+")
        return widget

    def arrange(self):
        x = y = high = 0
        room = self.winfo_width()
        for part in self.parts:
            wide, tall = part.winfo_reqwidth(), part.winfo_reqheight()
            if x and x + wide > room:
                x, y, high = 0, y + high + self.line_gap, 0
            part.place(x=x, y=y, width=wide, height=tall)
            x, high = x + wide + self.gap, max(high, tall)
        if y + high != int(str(self.cget("height"))):
            self.configure(height=y + high)


# ---- windows -------------------------------------------------------------------------------------
def dark_title(window):
    """The title bar of Windows in dark, where Windows can do that."""
    try:
        window.update_idletasks()
        user32 = ctypes.windll.user32
        handle = user32.GetParent(window.winfo_id()) or window.winfo_id()
        on = ctypes.c_int(1)
        for number in (20, 19):
            if ctypes.windll.dwmapi.DwmSetWindowAttribute(handle, number, ctypes.byref(on), 4) == 0:
                return
    except (AttributeError, OSError, tk.TclError):
        pass


def work_area(window):
    """(left, top, width, height) of the screen without the taskbar."""
    try:
        area = (ctypes.c_long * 4)()
        if ctypes.windll.user32.SystemParametersInfoW(0x30, 0, area, 0):
            return area[0], area[1], area[2] - area[0], area[3] - area[1]
    except (AttributeError, OSError):
        pass
    return 0, 0, window.winfo_screenwidth(), window.winfo_screenheight()


class Dialog(tk.Toplevel):
    """A message or question. `buttons`: (text, result, kind); the last one has the focus, Escape means `escape`.
    `tick`: (text, variable) of a switch above the buttons."""

    def __init__(self, root, title, text, buttons, escape=None, entry=None, tick=None):
        shared = look(root)
        self.root, self.result, self.escape = root, escape, escape
        super().__init__(root, bg=BG)
        self.withdraw()
        self.title(title)
        self.resizable(False, False)
        watch_keyboard(self)
        body = tk.Frame(self, bg=BG, padx=shared.px(28), pady=shared.px(24))
        body.pack(fill="both", expand=True)
        Label(body, "strong", text=title, wraplength=shared.px(420)).pack(anchor="w")
        Label(body, text=text, wraplength=shared.px(420)).pack(anchor="w", pady=(shared.px(10), 0))
        self.field = None
        if entry is not None:
            self.value = tk.StringVar(self, value=entry)
            self.field = Field(body, self.value, 420)
            self.field.pack(anchor="w", pady=(shared.px(10), 0))
            self.field.entry.bind("<Return>", lambda _event: self.end(True))
            self.field.entry.select_range(0, "end")
            self.field.entry.icursor("end")
        self.tick = None
        if tick is not None:
            self.tick = Switch(body, tick[1], text=tick[0])
            self.tick.pack(anchor="w", pady=(shared.px(18), 0))
        row = tk.Frame(body, bg=BG)
        row.pack(anchor="e", pady=(shared.px(22), 0))
        self.buttons = [Button(row, label, lambda result=result: self.end(result), minwidth=96, kind=kind)
                        for label, result, kind in buttons]
        for index, button in enumerate(self.buttons):
            button.pack(side="left", padx=(shared.px(10) if index else 0, 0))
        self.bind("<Escape>", lambda _event: self.end(self.escape))
        self.protocol("WM_DELETE_WINDOW", lambda: self.end(self.escape))

    def end(self, result):
        self.result = self.value.get() if result is True and self.field is not None else result
        self.destroy()

    def run(self):
        """Show it and wait. Returns the result of the button."""
        root, shared = self.root, look(self.root)
        if shared.popup is not None:
            shared.popup.close()
        dark_title(self)
        self.update_idletasks()
        wide, high = self.winfo_reqwidth(), self.winfo_reqheight()
        left, top, room_x, room_y = work_area(self)
        if root.winfo_viewable():
            self.transient(root)
            x = root.winfo_rootx() + (root.winfo_width() - wide) // 2
            y = root.winfo_rooty() + (root.winfo_height() - high) // 3
        else:
            x, y = left + (room_x - wide) // 2, top + (room_y - high) // 3
        self.geometry(f"+{max(left, min(x, left + room_x - wide))}+{max(top, min(y, top + room_y - high - shared.px(40)))}")
        before = shared.dialogs[-1] if shared.dialogs else None
        shared.dialogs.append(self)
        try:
            self.deiconify()
            self.lift()
            self.wait_visibility()
            self.grab_set()
            (self.field.entry if self.field else self.buttons[-1]).focus_set()
            if not root.winfo_viewable():
                self.focus_force()
        except tk.TclError:                       # closed while it was opening: the result counts
            pass
        try:
            root.wait_window(self)
        except tk.TclError:                       # the whole window was closed
            return self.escape
        finally:
            shared.dialogs.remove(self)
        if before is not None and before.winfo_exists():
            before.grab_set()
        return self.result
