"""Candidate desktop application. Run with python client.py."""
import atexit
import ctypes
import queue
import socket
import sys
import threading
import textwrap
import time
import tkinter as tk
import customtkinter as ctk
import config
from tkinter import ttk
from protocol import send_message, receive_message
import ui_theme as ui

EXIT_PASSWORD = config.EXIT_PASSWORD
VIOLATION_LIMIT = config.VIOLATION_LIMIT


def clock(seconds):
    seconds = max(0, int(seconds + 0.999))
    return f"{seconds // 60:02d}:{seconds % 60:02d}"


class KeyBlock:
    """Session keyboard hook. Removed when the kiosk closes. Ctrl+Alt+Del cannot be blocked."""

    def __init__(self, on_block, on_exit):
        self.on_block = on_block
        self.on_exit = on_exit
        self.hook = None
        self.user32 = None
        self.proc = None

    def install(self):
        if self.hook or sys.platform != "win32":
            return
        self.user32 = ctypes.WinDLL("user32", use_last_error=True)

        class Hook(ctypes.Structure):
            _fields_ = [("vkCode", ctypes.c_uint), ("scanCode", ctypes.c_uint),
                        ("flags", ctypes.c_uint), ("time", ctypes.c_uint),
                        ("dwExtraInfo", ctypes.c_void_p)]

        self.proc = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, ctypes.c_int, ctypes.c_ssize_t, ctypes.c_ssize_t)(self._handle)
        self.user32.SetWindowsHookExW.restype = ctypes.c_void_p
        self.user32.CallNextHookEx.restype = ctypes.c_ssize_t
        self._hook_type = Hook
        self.user32.CallNextHookEx.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_ssize_t, ctypes.c_ssize_t]
        self.hook = self.user32.SetWindowsHookExW(13, self.proc, None, 0)

    def _down(self, vk):
        return bool(self.user32.GetAsyncKeyState(vk) & 0x8000)

    def _handle(self, code, wparam, lparam):
        try:
            if code >= 0 and wparam in (0x0100, 0x0104) and self.hook:
                key = ctypes.cast(lparam, ctypes.POINTER(self._hook_type)).contents
                vk = key.vkCode
                alt = bool(key.flags & 0x20) or self._down(0x12)
                if self._down(0x11) and self._down(0x10) and vk == 0x51:
                    self.on_exit()
                    return 1
                blocked = vk in (0x5B, 0x5C) or (alt and vk in (0x09, 0x73)) or (self._down(0x11) and vk in (0x43, 0x56, 0x58))
                if blocked:
                    self.on_block()
                    return 1
            return self.user32.CallNextHookEx(self.hook, code, wparam, lparam)
        except Exception:
            return 0

    def remove(self):
        if self.hook and self.user32:
            self.user32.UnhookWindowsHookEx(self.hook)
        self.hook = None


class NetworkWorker(threading.Thread):
    def __init__(self, host, port, name, roll, events, rejoin=False):
        super().__init__(daemon=True)
        self.host, self.port, self.name, self.roll = host, port, name, roll
        self.events = events
        self.rejoin = rejoin
        self.commands = queue.Queue()
        self.sock = None

    def close(self):
        self.commands.put(None)
        if self.sock:
            try:
                self.sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

    def run(self):
        try:
            with socket.create_connection((self.host, self.port), timeout=8) as sock:
                self.sock = sock
                sock.settimeout(None)
                msg_type = "REJOIN_REQUEST" if self.rejoin else "REGISTER"
                send_message(sock, {"type": msg_type, "name": self.name, "roll": self.roll})
                reply = receive_message(sock)
                if reply["type"] != "QUIZ":
                    if reply.get("rejoin_eligible"):
                        self.events.put(("rejoin_eligible", reply.get("reason", "Session already exists")))
                        return
                    raise ValueError(reply.get("reason", "Unexpected server response"))
                self.events.put(("quiz", reply))
                while True:
                    try:
                        cmd = self.commands.get(timeout=1)
                    except queue.Empty:
                        cmd = {"type": "SYNC"}
                    if cmd is None:
                        return
                    send_message(sock, cmd)
                    reply = receive_message(sock)
                    if reply["type"] != "ACK":
                        raise ValueError(reply.get("reason", "Unexpected server response"))
                    if reply.get("done"):
                        self.events.put(("result", reply))
                        return
                    if cmd["type"] == "SYNC":
                        self.events.put(("sync", reply["remaining"]))
        except (OSError, EOFError, ValueError) as exc:
            self.events.put(("error", str(exc)))
        finally:
            self.sock = None


class StudentApp:
    def __init__(self, root):
        self.root = root
        root.title("CSC-334 Student Quiz")
        root.geometry(f"{min(1100, root.winfo_screenwidth()-30)}x{min(740, root.winfo_screenheight()-75)}")
        ui.configure(root)
        self.events = queue.Queue()
        self.worker = None
        self.deadline = None
        self.submitting = False
        self.questions = []
        self.answers = {}
        self.index = 0
        self.kiosk = False
        self.violations = 0
        self.last_violation = 0
        self.armed = False
        self.keys = KeyBlock(lambda: root.after(0, lambda: self.report_violation("Blocked shortcut")),
                             lambda: root.after(0, self.ask_exit))
        atexit.register(self.keys.remove)
        root.bind_all("<Control-Shift-q>", lambda e: self.ask_exit())
        root.bind_all("<Control-Shift-Q>", lambda e: self.ask_exit())
        self.name = tk.StringVar()
        self.roll = tk.StringVar()
        self.host = tk.StringVar(value="127.0.0.1")
        self.port = tk.StringVar(value="5050")
        _, self.actions = ui.header(root, "CSC-334 Student Quiz", "Candidate workspace  /  Offline LAN")
        self.body = ui.frame(root)
        self.body.pack(fill="both", expand=True, padx=20, pady=20)
        self.registration()
        root.protocol("WM_DELETE_WINDOW", self.close)
        root.after(100, self.poll)

    def clear(self):
        for child in self.body.winfo_children():
            child.destroy()
        for child in self.actions.winfo_children():
            child.destroy()

    def centered(self, width=550):
        self.body.columnconfigure(0, weight=1)
        self.body.rowconfigure(0, weight=1)
        panel = ui.panel(self.body, padx=24, pady=22, width=width)
        panel.grid(row=0, column=0)
        return panel

    def enter_kiosk(self):
        self.kiosk = True
        self.root.attributes("-fullscreen", True)
        self.root.attributes("-topmost", True)
        self.root.overrideredirect(True)
        self.root.lift()
        self.root.focus_force()
        for sequence in ("<Control-c>", "<Control-v>", "<Control-x>", "<Control-C>", "<Control-V>", "<Control-X>",
                         "<Alt-F4>", "<Alt-Tab>", "<<Copy>>", "<<Paste>>", "<<Cut>>"):
            self.root.bind_all(sequence, lambda e: "break")
        self.keys.install()

    def leave_kiosk(self):
        self.kiosk = False
        self.keys.remove()
        for sequence in ("<Control-c>", "<Control-v>", "<Control-x>", "<Control-C>", "<Control-V>", "<Control-X>",
                         "<Alt-F4>", "<Alt-Tab>", "<<Copy>>", "<<Paste>>", "<<Cut>>"):
            self.root.unbind_all(sequence)
        try:
            self.root.overrideredirect(False)
            self.root.attributes("-fullscreen", False)
            self.root.attributes("-topmost", False)
        except tk.TclError:
            pass

    def registration(self):
        self.leave_kiosk()
        self.clear()
        self.deadline = None
        self.submitting = False
        self.violations = 0
        self.armed = False
        ui.chip(self.actions, "NOT CONNECTED", ui.SURFACE, ui.MUTED).pack()
        panel = self.centered()
        ui.label(panel, "Candidate Registration", 20, bold=True, title=True).pack(anchor="w")
        ui.label(panel, "Enter your details and the teacher's LAN address.", 11, ui.MUTED,
                 wraplength=510, justify="left").pack(anchor="w", pady=(5, 12))
        ui.rule(panel).pack(fill="x", pady=(0, 14))
        form = ui.frame(panel, ui.PANEL)
        form.pack(fill="x")
        form.columnconfigure(0, weight=2)
        form.columnconfigure(1, weight=1)
        for row, (caption, var, width, mono) in enumerate([
            ("Full name", self.name, 26, False), ("Roll no", self.roll, 17, True),
            ("Teacher server LAN IP", self.host, 26, True), ("TCP port", self.port, 17, True)
        ]):
            box = ui.field(form, caption, var, width, mono)
            box.grid(row=row//2, column=row%2, sticky="ew", padx=(0, 10) if row%2 == 0 else (0, 0), pady=(0, 12))
        info = ui.frame(panel, ui.SURFACE, padx=12, pady=10, highlightbackground=ui.BORDER, highlightthickness=1)
        info.pack(fill="x", pady=(2, 12))
        ui.label(info, "Connection details", 10, ui.ACCENT, bold=True).pack(anchor="w")
        ui.label(info, f"Connecting locks this terminal full screen. Alt+Tab, Alt+F4, the Windows key, and copy or paste are blocked. Violation number {VIOLATION_LIMIT} auto-submits. Duplicate roll numbers are rejected.",
                 10, ui.MUTED, wraplength=480, justify="left").pack(anchor="w", pady=(3, 0))
        ui.rule(panel).pack(fill="x", pady=(0, 10))
        bottom = ui.frame(panel, ui.PANEL)
        bottom.pack(fill="x")
        self.rejoin_button = ui.button(bottom, "Request Rejoin", lambda: self.join(rejoin=True), "secondary")
        self.rejoin_button.pack(side="left")
        self.join_button = ui.button(bottom, "Connect & Start Quiz", lambda: self.join(rejoin=False))
        self.join_button.pack(side="right")
        self.notice = ui.label(panel, "", 10, ui.ORANGE, wraplength=500, justify="left")
        self.notice.pack(anchor="w", pady=(6, 0))

    def join(self, rejoin=False):
        if not self.name.get().strip() or not self.roll.get().strip() or not self.host.get().strip():
            self.notice.configure(text="Enter your name, roll no and teacher server address.")
            return
        try:
            port = int(self.port.get())
            if not 1 <= port <= 65535:
                raise ValueError()
        except ValueError:
            self.notice.configure(text="Enter a valid TCP port.")
            return
        host = self.host.get().strip()
        if host == "0.0.0.0":
            host = "127.0.0.1"
        self.join_button.configure(state="disabled")
        self.rejoin_button.configure(state="disabled")
        msg = "Waiting for teacher to accept your rejoin request…" if rejoin else "Connecting to the teacher server…"
        self.notice.configure(text=msg, fg=ui.ACCENT)
        self.worker = NetworkWorker(host, port, self.name.get().strip(), self.roll.get().strip(), self.events, rejoin=rejoin)
        self.worker.start()

    def start_quiz(self, reply):
        self.questions = reply["questions"]
        self.answers = dict(reply.get("answers") or {})
        self.index = 0
        self.deadline = time.monotonic() + reply["duration"]
        self.submitting = False
        self.violations = 0
        self.armed = False
        self.clear()
        self.enter_kiosk()
        ui.label(self.actions, f"Kiosk Locked  ·  {self.name.get()}", 10, ui.ACCENT, bold=True).pack(side="left", padx=(0, 8))
        self.violation_chip = ui.chip(self.actions, f"Violations 0/{VIOLATION_LIMIT}", ui.ACCENT_LIGHT, ui.ACCENT_INK)
        self.violation_chip.pack(side="left", padx=(0, 8))
        self.timer = ui.chip(self.actions, clock(reply["duration"]), ui.SURFACE, ui.ACCENT, mono=True)
        self.timer.pack(side="left", padx=(0, 8))
        ui.button(self.actions, "Submit Quiz", self.confirm_submit).pack(side="left")
        self.body.columnconfigure(0, weight=1)
        self.body.columnconfigure(1, weight=0)
        self.body.rowconfigure(0, weight=1)
        main = ui.panel(self.body, padx=18, pady=16)
        main.grid(row=0, column=0, sticky="nsew", padx=(0, 14))
        main.columnconfigure(0, weight=1)
        main.rowconfigure(1, weight=1)
        self.question_meta = ui.label(main, "", 10, ui.ACCENT, mono=True, bold=True)
        self.question_meta.grid(row=0, column=0, sticky="w", pady=(0, 10))
        scroll_area = ui.frame(main, ui.PANEL)
        scroll_area.grid(row=1, column=0, sticky="nsew")
        scroll_area.columnconfigure(0, weight=1)
        scroll_area.rowconfigure(0, weight=1)
        self.canvas = tk.Canvas(scroll_area, bg=ui.PANEL, highlightthickness=0)
        self.canvas.grid(row=0, column=0, sticky="nsew")
        bar = ttk.Scrollbar(scroll_area, orient="vertical", style="Quiz.Vertical.TScrollbar", command=self.canvas.yview)
        bar.grid(row=0, column=1, sticky="ns")
        self.canvas.configure(yscrollcommand=bar.set)
        self.question_area = ui.frame(self.canvas, ui.PANEL)
        window = self.canvas.create_window((0, 0), window=self.question_area, anchor="nw")
        self.question_area.bind("<Configure>", lambda e: self.canvas.configure(scrollregion=self.canvas.bbox("all")))
        self.canvas.bind("<Configure>", lambda e: self.canvas.itemconfigure(window, width=e.width))
        ui.rule(main).grid(row=2, column=0, sticky="ew", pady=(10, 8))
        self.nav = ui.frame(main, ui.PANEL)
        self.nav.grid(row=3, column=0, sticky="ew")
        self.navigator = ui.panel(self.body, padx=12, pady=12)
        self.navigator.grid(row=0, column=1, sticky="ns")
        ui.label(self.navigator, "Question Navigator", 14, bold=True, title=True).pack(anchor="w")
        self.answered_label = ui.label(self.navigator, "", 10, ui.MUTED, mono=True)
        self.answered_label.pack(anchor="w", pady=(4, 8))
        nav_area = ui.frame(self.navigator, ui.PANEL)
        nav_area.pack(fill="both", expand=True)
        self.nav_canvas = tk.Canvas(nav_area, bg=ui.PANEL, width=190, highlightthickness=0)
        self.nav_canvas.pack(side="left", fill="both", expand=True)
        nav_scroll = ttk.Scrollbar(nav_area, orient="vertical", style="Quiz.Vertical.TScrollbar",
                                   command=self.nav_canvas.yview)
        nav_scroll.pack(side="right", fill="y")
        self.nav_canvas.configure(yscrollcommand=nav_scroll.set)
        self.nav_grid = ui.frame(self.nav_canvas, ui.PANEL)
        nav_window = self.nav_canvas.create_window((0, 0), window=self.nav_grid, anchor="nw")
        self.nav_grid.bind("<Configure>", lambda e: self.nav_canvas.configure(scrollregion=self.nav_canvas.bbox("all")))
        self.nav_canvas.bind("<Configure>", lambda e: self.nav_canvas.itemconfigure(nav_window, width=e.width))
        self.nav_buttons = []
        ui.rule(self.navigator).pack(fill="x", pady=10)
        ui.label(self.navigator, "Light blue: answered\nBlue: current\nGray: unanswered", 9, ui.MUTED,
                 justify="left").pack(anchor="w")
        self.draw_question()

    def draw_question(self):
        for child in self.question_area.winfo_children():
            child.destroy()
        for child in self.nav.winfo_children():
            child.destroy()
        self.canvas.yview_moveto(0)
        q = self.questions[self.index]
        self.question_meta.configure(text=f"Question {self.index+1:02d} of {len(self.questions)}   /   1 mark")
        ui.rule(self.question_area).pack(fill="x", pady=(0, 12))
        self.question_lbl = ui.label(self.question_area, q["question"], 15, bold=True, title=True,
                                     wraplength=max(320, self.canvas.winfo_width() - 32), justify="left", anchor="w")
        self.question_lbl.pack(fill="x", pady=(0, 14))
        self.canvas.bind("<Configure>", lambda e: (
            self.canvas.itemconfigure(self.canvas.find_withtag("all")[0], width=e.width) if self.canvas.find_withtag("all") else None,
            self.question_lbl.configure(wraplength=max(280, e.width - 28)) if self.question_lbl.winfo_exists() else None,
        ), add="+")
        self.option_buttons = []
        wrap_chars = max(40, (self.canvas.winfo_width() - 80) // 9) if self.canvas.winfo_width() > 200 else 72
        for i, option in enumerate(q["options"]):
            b = ui.button(self.question_area, textwrap.fill(f"{chr(65+i)}    {option}", wrap_chars),
                          lambda n=i: self.select(n), "quiet", anchor="w", height=46, border_spacing=10)
            b.pack(fill="x", pady=(0, 8))
            self.option_buttons.append(b)
        if self.index:
            ui.button(self.nav, "← Previous", lambda: self.jump(self.index-1), "secondary").pack(side="left")
        if self.index < len(self.questions)-1:
            ui.button(self.nav, "Save & Next →", lambda: self.jump(self.index+1)).pack(side="right")
        else:
            ui.button(self.nav, "Submit Quiz", self.confirm_submit).pack(side="right")
        self.update_choices()
        self.update_navigator()

    def update_choices(self):
        qid = self.questions[self.index]["id"]
        for i, b in enumerate(self.option_buttons):
            selected = self.answers.get(qid) == i
            b.configure(bg=ui.ACCENT_LIGHT if selected else ui.SURFACE,
                        fg=ui.ACCENT if selected else ui.TEXT,
                        border_width=2 if selected else 0, border_color=ui.ACCENT)

    def update_navigator(self):
        self.answered_label.configure(text=f"{len(self.answers)} / {len(self.questions)} answered")
        for i, q in enumerate(self.questions):
            bg = ui.ACCENT if i == self.index else ui.ACCENT_LIGHT if q["id"] in self.answers else ui.SURFACE
            if i == len(self.nav_buttons):
                b = ui.button(self.nav_grid, f"{i+1:02d}", lambda n=i: self.jump(n), "quiet", width=34)
                b.grid(row=i//5, column=i%5, sticky="ew", padx=2, pady=2)
                self.nav_buttons.append(b)
            self.nav_buttons[i].configure(bg=bg, fg="white" if i == self.index else ui.TEXT)

    def select(self, choice):
        if self.submitting:
            return
        qid = self.questions[self.index]["id"]
        if self.answers.get(qid) != choice:
            self.answers[qid] = choice
            self.worker.commands.put({"type": "ANSWER", "id": qid, "choice": choice})
        self.update_choices()
        self.update_navigator()

    def jump(self, index):
        if not self.submitting and 0 <= index < len(self.questions):
            self.index = index
            self.draw_question()

    def report_violation(self, kind):
        if not self.kiosk or self.submitting or not self.worker:
            return
        now = time.monotonic()
        if now - self.last_violation < 1.2:
            return
        self.last_violation = now
        self.violations += 1
        self.worker.commands.put({"type": "VIOLATION", "kind": kind})
        if hasattr(self, "violation_chip"):
            hot = self.violations > 0
            self.violation_chip.configure(
                text=f"Violation {self.violations}/{VIOLATION_LIMIT}: {kind}" if hot else f"Violations 0/{VIOLATION_LIMIT}",
                bg=ui.ORANGE_LIGHT if hot else ui.ACCENT_LIGHT,
                fg=ui.ORANGE if hot else ui.ACCENT_INK)
        if self.violations < VIOLATION_LIMIT:
            self.question_meta.configure(text=f"Warning: {kind}. {VIOLATION_LIMIT - self.violations} more will end your quiz.", fg=ui.RED)
            self.root.after(4000, lambda: self.question_meta.winfo_exists() and self.question_meta.configure(
                text=f"Question {self.index+1:02d} of {len(self.questions)}   /   1 mark", fg=ui.ACCENT))
        if self.violations >= VIOLATION_LIMIT:
            self.submit()

    def confirm_submit(self):
        if self.submitting:
            return
        if not self.armed:
            self.armed = True
            self.question_meta.configure(text=f"Confirm submit  ·  {len(self.answers)}/{len(self.questions)} answered")
            self.root.after(4000, self.disarm)
            return
        self.submit()

    def disarm(self):
        if not self.submitting:
            self.armed = False
            if self.questions:
                self.question_meta.configure(text=f"Question {self.index+1:02d} of {len(self.questions)}   /   1 mark")

    def ask_exit(self):
        if getattr(self, "exit_open", False):
            return
        self.exit_open = True
        box = ui.panel(self.root, padx=16, pady=14)
        box.place(relx=0.5, rely=0.5, anchor="center")
        ui.label(box, "Invigilator Exit", 14, bold=True, title=True).pack(anchor="w")
        ui.label(box, "Enter the documented exit password to leave kiosk mode.", 10, ui.MUTED).pack(anchor="w", pady=(4, 8))
        value = tk.StringVar()
        ui.entry(box, value, 24).pack(fill="x", ipady=4)
        row = ui.frame(box, ui.PANEL)
        row.pack(fill="x", pady=(10, 0))

        def cancel():
            box.destroy()
            self.exit_open = False

        def accept():
            if value.get() == EXIT_PASSWORD:
                cancel()
                self.close()
            else:
                notice.configure(text="Incorrect password.")

        ui.button(row, "Cancel", cancel, "secondary").pack(side="left")
        ui.button(row, "Unlock", accept).pack(side="right")
        notice = ui.label(box, "", 10, ui.ORANGE)
        notice.pack(anchor="w", pady=(8, 0))

    def submit(self):
        if self.submitting or not self.worker:
            return
        self.submitting = True
        self.deadline = None
        self.worker.commands.put({"type": "SUBMIT"})
        self.clear()
        ui.label(self.body, "Submitting your answers…", 16, ui.ACCENT, bold=True).pack(pady=35)

    def result(self, reply):
        self.deadline = None
        self.submitting = True
        self.worker = None
        self.clear()
        ui.chip(self.actions, "SESSION CLOSED", ui.SURFACE, ui.MUTED).pack()
        self.body.columnconfigure(0, weight=1)
        self.body.columnconfigure(1, weight=0)
        self.body.rowconfigure(0, weight=1)

        shell = ui.frame(self.body)
        shell.grid(row=0, column=0, sticky="nsew")
        shell.columnconfigure(0, weight=1)
        shell.rowconfigure(0, weight=1)

        canvas = tk.Canvas(shell, bg=ui.BG, highlightthickness=0)
        canvas.grid(row=0, column=0, sticky="nsew")
        bar = ttk.Scrollbar(shell, orient="vertical", style="Quiz.Vertical.TScrollbar", command=canvas.yview)
        bar.grid(row=0, column=1, sticky="ns")
        canvas.configure(yscrollcommand=bar.set)

        container = ui.frame(canvas)
        win_id = canvas.create_window((0, 0), window=container, anchor="nw")
        container.bind("<Configure>", lambda e: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.bind("<Configure>", lambda e: canvas.itemconfigure(win_id, width=e.width))
        canvas.bind_all("<MouseWheel>", lambda e: canvas.yview_scroll(int(-e.delta / 120), "units") if canvas.winfo_exists() else None)

        inner = ui.frame(container)
        inner.pack(fill="x", padx=max(12, 24), pady=(0, 20))

        panel = ui.panel(inner, padx=22, pady=18)
        panel.pack(fill="x", pady=(0, 14))
        top_row = ui.frame(panel, ui.PANEL)
        top_row.pack(fill="x")
        ui.label(top_row, "Quiz Submitted", 20, bold=True, title=True).pack(side="left")
        ui.chip(top_row, "Confirmed", ui.ACCENT_LIGHT).pack(side="right")
        ui.label(panel, "Your answers have been recorded and graded by the teacher server.", 11, ui.MUTED,
                 wraplength=680, justify="left").pack(anchor="w", pady=(4, 12))
        ui.rule(panel).pack(fill="x", pady=(0, 12))
        details = ui.frame(panel, ui.SURFACE, padx=12, pady=9, highlightbackground=ui.BORDER, highlightthickness=1)
        details.pack(fill="x")
        rows = [("Candidate", self.name.get()), ("Roll no", self.roll.get()),
                ("Questions answered", f"{reply['answered']} / {reply['total']}"),
                ("Score", f"{reply['correct']} / {reply['total']}"), ("Submission mode", reply["status"])]
        for caption, value in rows:
            row = ui.frame(details, ui.SURFACE)
            row.pack(fill="x", pady=3)
            ui.label(row, caption, 10, ui.MUTED).pack(side="left")
            ui.label(row, value, 10, ui.TEXT, mono=True, bold=True).pack(side="right")
        ui.rule(panel).pack(fill="x", pady=12)
        ui.button(panel, "Reset for Next Candidate", self.next_candidate).pack(anchor="e")

        review = reply.get("review") or []
        if review:
            hdr = ui.frame(inner)
            hdr.pack(fill="x", pady=(4, 8))
            ui.label(hdr, f"Answer Review ({len(review)} questions)", 15, bold=True, title=True).pack(side="left")

            q_labels = []
            for idx, item in enumerate(review, 1):
                sel = item.get("selected")
                corr = item.get("correct")
                is_right = sel == corr
                is_skipped = sel is None

                card = ui.panel(inner, padx=18, pady=14)
                card.pack(fill="x", pady=(0, 10))
                q_top = ui.frame(card, ui.PANEL)
                q_top.pack(fill="x", pady=(0, 6))
                ui.label(q_top, f"Question {idx:02d}", 10, ui.ACCENT, mono=True, bold=True).pack(side="left")
                if is_right:
                    ui.chip(q_top, "Correct", "#E6F6EC", "#15803D").pack(side="right")
                elif is_skipped:
                    ui.chip(q_top, "Not Answered", ui.SURFACE, ui.MUTED).pack(side="right")
                else:
                    ui.chip(q_top, "Wrong", "#FEF2F2", "#B91C1C").pack(side="right")

                ql = ui.label(card, item["question"], 12, bold=True, wraplength=680, justify="left", anchor="w")
                ql.pack(fill="x", pady=(0, 10))
                q_labels.append(ql)

                for opt_idx, opt_text in enumerate(item["options"]):
                    is_corr_opt = opt_idx == corr
                    is_sel_opt = opt_idx == sel
                    if is_corr_opt:
                        bg, fg, border = "#E6F6EC", "#15803D", "#16A34A"
                    elif is_sel_opt:
                        bg, fg, border = "#FEF2F2", "#B91C1C", "#DC2626"
                    else:
                        bg, fg, border = ui.SURFACE, ui.TEXT, ui.BORDER

                    opt_box = ui.frame(card, bg, padx=12, pady=8, highlightbackground=border,
                                       highlightthickness=2 if (is_corr_opt or is_sel_opt) else 1)
                    opt_box.pack(fill="x", pady=(0, 6))
                    ol = ui.label(opt_box, f"{chr(65 + opt_idx)}.  {opt_text}", 10, fg,
                                  bold=(is_corr_opt or is_sel_opt), wraplength=540, justify="left", anchor="w")
                    ol.pack(side="left", fill="x", expand=True)
                    q_labels.append(ol)
                    if is_sel_opt and is_corr_opt:
                        ui.label(opt_box, "Your choice ✓", 9, "#15803D", bold=True).pack(side="right", padx=(8, 0))
                    elif is_sel_opt:
                        ui.label(opt_box, "Your choice ✗", 9, "#B91C1C", bold=True).pack(side="right", padx=(8, 0))
                    elif is_corr_opt:
                        ui.label(opt_box, "Correct answer ✓", 9, "#15803D", bold=True).pack(side="right", padx=(8, 0))

            canvas.bind("<Configure>", lambda e: (
                canvas.itemconfigure(win_id, width=e.width),
                [lbl.configure(wraplength=max(260, e.width - 120)) for lbl in q_labels if lbl.winfo_exists()],
            ), add="+")

    def next_candidate(self):
        self.name.set("")
        self.roll.set("")
        self.questions = []
        self.answers = {}
        self.body.columnconfigure(1, weight=0)
        self.registration()

    def poll(self):
        try:
            while True:
                kind, data = self.events.get_nowait()
                if kind == "quiz":
                    self.start_quiz(data)
                elif kind == "sync" and self.deadline is not None:
                    self.deadline = time.monotonic() + data
                elif kind == "result":
                    self.result(data)
                elif kind == "rejoin_eligible":
                    self.worker = None
                    self.body.columnconfigure(1, weight=0)
                    self.registration()
                    self.notice.configure(
                        text=f"{data}. Click 'Request Rejoin' to ask the teacher to let you continue.",
                        fg=ui.ORANGE,
                    )
                elif kind == "error":
                    self.worker = None
                    self.body.columnconfigure(1, weight=0)
                    self.registration()
                    self.notice.configure(text=f"Connection ended: {data}")
        except queue.Empty:
            pass
        if self.deadline is not None:
            remaining = max(0, self.deadline - time.monotonic())
            self.timer.configure(text=clock(remaining),
                                 bg=ui.ORANGE_LIGHT if remaining < 60 else ui.SURFACE,
                                 fg=ui.ORANGE if remaining < 60 else ui.ACCENT)
            if remaining <= 0:
                self.submit()
        if self.kiosk:
            self.check_focus()
        self.root.after(100, self.poll)

    def check_focus(self):
        if self.submitting:
            return
        if sys.platform != "win32":
            try:
                lost = self.root.focus_displayof() is None
            except (KeyError, tk.TclError):
                lost = False
            if lost:
                self.report_violation("Focus lost")
            return
        user32 = ctypes.windll.user32
        ours = user32.GetAncestor(self.root.winfo_id(), 2)
        front = user32.GetForegroundWindow()
        if front and ours and front != ours:
            self.report_violation("Focus lost")

    def close(self):
        self.leave_kiosk()
        if self.worker:
            self.worker.close()
        self.root.destroy()


if __name__ == "__main__":
    root = ctk.CTk()
    StudentApp(root)
    root.mainloop()
