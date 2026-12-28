"""CustomTkinter components for the CSC-334 quiz workspace."""
import tkinter as tk
from tkinter import ttk, font as tkfont
import customtkinter as ctk

ctk.set_appearance_mode("light")

BG = "#F4F6FB"
PANEL = "#FFFFFF"
SURFACE = "#EEF1F8"
TEXT = "#141A2B"
MUTED = "#5A6478"
ACCENT = "#3140C9"
ACCENT_DARK = "#26319E"
ACCENT_LIGHT = "#E3E7FF"
ACCENT_INK = "#1B236E"
ORANGE = "#B45309"
ORANGE_LIGHT = "#FEF3E2"
RED = "#C0262D"
BORDER = "#D9DEEA"
FONT = "Segoe UI"
TITLE = "Segoe UI"
MONO = "Consolas"


def configure(root):
    global FONT, TITLE, MONO
    families = set(tkfont.families(root))
    FONT = "Geist" if "Geist" in families else "Segoe UI"
    TITLE = "Outfit" if "Outfit" in families else "Segoe UI"
    MONO = "Geist Mono" if "Geist Mono" in families else "Consolas"
    root.configure(bg=BG)
    root.minsize(980, 640)
    style = ttk.Style(root)
    style.theme_use("clam")
    style.configure("Quiz.Treeview", background=PANEL, fieldbackground=PANEL,
                    foreground=TEXT, rowheight=34, font=(FONT, 10), borderwidth=0)
    style.configure("Quiz.Treeview.Heading", background=SURFACE, foreground=MUTED,
                    font=(FONT, 10, "bold"), padding=(8, 9), relief="flat", borderwidth=0)
    style.map("Quiz.Treeview", background=[("selected", "#E3E7FF")], foreground=[("selected", ACCENT)])
    style.map("Quiz.Treeview.Heading", background=[("active", "#E3E7FF")])
    style.configure("Quiz.Vertical.TScrollbar", background="#C9D0E2", troughcolor=BG,
                    borderwidth=0, arrowcolor=MUTED)
    style.configure("Quiz.Horizontal.TProgressbar", background=ACCENT_DARK,
                    troughcolor=SURFACE, borderwidth=0, thickness=6)


class _Translate:
    """Lets CustomTkinter widgets accept the familiar bg / fg option names."""
    NAMES = {"bg": "fg_color", "fg": "text_color", "highlightbackground": "border_color"}

    def configure(self, require_redraw=False, **kw):
        kw = {self.NAMES.get(k, k): v for k, v in kw.items() if k not in ("padx", "pady")}
        super().configure(require_redraw=require_redraw, **kw)


class Button(_Translate, ctk.CTkButton):
    pass


class Chip(_Translate, ctk.CTkLabel):
    pass


class Card(tk.Frame):
    """Rounded card. Children go inside; geometry calls move the rounded shell."""
    def __init__(self, parent, padx=0, pady=0, width=None):
        self.shell = ctk.CTkFrame(parent, corner_radius=16, fg_color=PANEL, border_width=1, border_color=BORDER)
        super().__init__(self.shell, bg=PANEL, padx=padx, pady=pady)
        tk.Frame.pack_configure(self, fill="both", expand=True, padx=5, pady=5)

    def pack(self, **kw):
        self.shell.pack(**kw)

    def grid(self, **kw):
        self.shell.grid(**kw)

    def place(self, **kw):
        self.shell.place(**kw)
        self.shell.lift()

    def destroy(self):
        shell, self.shell = self.shell, None
        super().destroy()
        if shell:
            shell.destroy()


def frame(parent, bg=BG, **kw):
    return tk.Frame(parent, bg=bg, **kw)


def panel(parent, **kw):
    return Card(parent, **kw)


def label(parent, text="", size=10, color=TEXT, bg=None, bold=False, mono=False, title=False, **kw):
    face = MONO if mono else TITLE if title else FONT
    return tk.Label(parent, text=text, bg=bg or parent.cget("bg"), fg=color,
                    font=(face, size, "bold" if bold else "normal"), **kw)


def rule(parent):
    return tk.Frame(parent, bg=BORDER, height=1)


def chip(parent, text, bg=ACCENT_LIGHT, fg=ACCENT_INK, mono=False):
    return Chip(parent, text=text, fg_color=bg, text_color=fg, corner_radius=10, padx=8,
                font=ctk.CTkFont(MONO if mono else FONT, 12, "bold"))


def button(parent, text, command, kind="primary", **kw):
    bg, fg, hover = {"primary": (ACCENT, "#FFFFFF", ACCENT_DARK), "secondary": (PANEL, ACCENT, ACCENT_LIGHT),
                     "danger": (RED, "#FFFFFF", "#991B1F"), "quiet": (SURFACE, TEXT, "#DDE3F2")}[kind]
    kw.setdefault("width", 0)
    kw.setdefault("height", 34)
    return Button(parent, text=text, command=command, fg_color=bg, text_color=fg, hover_color=hover,
                  corner_radius=9, border_width=1 if kind == "secondary" else 0, border_color=BORDER,
                  font=ctk.CTkFont(FONT, 12, "bold"), **kw)


class Entry(_Translate, ctk.CTkEntry):
    pass


def entry(parent, variable, width=20, mono=False):
    return Entry(parent, textvariable=variable, width=width * 8, height=34, corner_radius=9,
                 fg_color=SURFACE, text_color=TEXT, border_width=1, border_color=BORDER,
                 font=ctk.CTkFont(MONO if mono else FONT, 13))


def icon(parent):
    return Chip(parent, text="Q", width=38, height=38, corner_radius=12, fg_color=ACCENT,
                text_color="#FFFFFF", font=ctk.CTkFont(FONT, 18, "bold"))


def header(root, title, subtitle):
    bar = frame(root, PANEL, padx=20, pady=10)
    bar.pack(fill="x")
    icon(bar).pack(side="left", padx=(0, 10))
    identity = frame(bar, PANEL)
    identity.pack(side="left")
    label(identity, title, 15, TEXT, bold=True, title=True).pack(anchor="w")
    label(identity, subtitle, 9, MUTED, mono=True).pack(anchor="w")
    actions = frame(bar, PANEL)
    actions.pack(side="right")
    rule(root).pack(fill="x")
    return bar, actions


def field(parent, caption, variable, width=20, mono=False):
    box = frame(parent, parent.cget("bg"))
    label(box, caption, 9, MUTED, bold=True).pack(anchor="w", pady=(0, 4))
    entry(box, variable, width, mono).pack(fill="x", ipady=0)
    return box
