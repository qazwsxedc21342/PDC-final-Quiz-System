"""Teacher dashboard. Run with python server.py."""
import socket
import sqlite3
import time
import tkinter as tk
import customtkinter as ctk
import config
from tkinter import filedialog, messagebox, ttk
from pathlib import Path
from quiz_core import QuizServer, create_template, load_bank, export_results, bank_id
from results_store import ResultsStore
import ui_theme as ui


def clock(seconds):
    seconds = max(0, int(seconds + 0.999))
    return f"{seconds // 60:02d}:{seconds % 60:02d}"


class TeacherApp:
    def __init__(self, root):
        self.root = root
        root.title("CSC-334 Offline Quiz Server")
        root.geometry(f"{min(1280, root.winfo_screenwidth()-30)}x{min(800, root.winfo_screenheight()-75)}")
        ui.configure(root)
        self.server = None
        self.store = None
        self.archive = []
        try:
            self.store = ResultsStore()
            self.archive = self.store.history()
        except (OSError, sqlite3.Error, ValueError) as exc:
            if self.store:
                self.store.close()
                self.store = None
            messagebox.showwarning("Results storage", f"Local storage is unavailable. Export before closing.\n{exc}", parent=root)
        self.bank = []
        self.bank_text = tk.StringVar(value="No question bank loaded")
        self.bank_count = tk.StringVar(value="—")
        self.bank_status = tk.StringVar(value="Not loaded")
        self.host = tk.StringVar(value="0.0.0.0")
        self.port = tk.StringVar(value="5050")
        self.minutes = tk.StringVar(value="15")
        self.search = tk.StringVar()
        self.filter = "All"
        self.deadline_text = tk.StringVar(value="—")
        self.connection_text = tk.StringVar(value="Server offline")
        self.record_map = {}
        self.selected_id = None
        _, actions = ui.header(root, "CSC-334 Offline Quiz Server", "Teacher dashboard  /  Offline LAN")
        deadline = ui.frame(actions, ui.SURFACE, highlightbackground=ui.BORDER, highlightthickness=1, padx=10, pady=4)
        deadline.pack(side="left", padx=(0, 8))
        ui.label(deadline, "Next deadline", 9, ui.MUTED, bold=True).pack(anchor="w")
        ui.label(deadline, "", 16, ui.ACCENT, mono=True, bold=True, textvariable=self.deadline_text).pack(anchor="w")
        self.extend_mins = tk.StringVar(value="5")
        self.extend_btn = ui.button(actions, "+1 min", self.extend, "secondary", state="disabled")
        self.extend_btn.pack(side="left", padx=(0, 6))
        ext_box = ui.frame(actions, ui.SURFACE, highlightbackground=ui.BORDER, highlightthickness=1, padx=6, pady=3)
        ext_box.pack(side="left", padx=(0, 8))
        ui.entry(ext_box, self.extend_mins, 4, mono=True).pack(side="left", padx=(0, 4))
        self.custom_extend_btn = ui.button(ext_box, "+ Add", lambda: self.adjust_time(1), "secondary", state="disabled")
        self.custom_extend_btn.pack(side="left", padx=(0, 3))
        self.custom_sub_btn = ui.button(ext_box, "- Sub", lambda: self.adjust_time(-1), "secondary", state="disabled")
        self.custom_sub_btn.pack(side="left", padx=(0, 3))
        self.custom_set_btn = ui.button(ext_box, "Set min", self.set_quiz_time, "secondary", state="disabled")
        self.custom_set_btn.pack(side="left")
        self.stop_btn = ui.button(actions, "Stop server", self.stop, "danger", state="disabled")
        self.stop_btn.pack(side="left")

        workspace = ui.frame(root)
        workspace.pack(fill="both", expand=True, padx=20, pady=20)
        workspace.columnconfigure(1, weight=1)
        workspace.rowconfigure(0, weight=1)
        rail_shell = ui.frame(workspace)
        rail_shell.grid(row=0, column=0, sticky="ns", padx=(0, 16))
        rail_canvas = tk.Canvas(rail_shell, width=254, bg=ui.BG, highlightthickness=0)
        rail_canvas.pack(side="left", fill="both", expand=True)
        rail_scroll = ttk.Scrollbar(rail_shell, orient="vertical", style="Quiz.Vertical.TScrollbar",
                                    command=rail_canvas.yview)
        rail_scroll.pack(side="right", fill="y")
        rail_canvas.configure(yscrollcommand=rail_scroll.set)
        rail = ui.frame(rail_canvas)
        rail_window = rail_canvas.create_window((0, 0), window=rail, anchor="nw")
        rail.bind("<Configure>", lambda e: rail_canvas.configure(scrollregion=rail_canvas.bbox("all")))
        rail_canvas.bind("<Configure>", lambda e: rail_canvas.itemconfigure(rail_window, width=e.width))
        self.build_rail(rail)
        main = ui.frame(workspace)
        main.grid(row=0, column=1, sticky="nsew")
        self.build_main(main)
        ui.label(root, "", 9, ui.MUTED, mono=True, textvariable=self.connection_text).pack(anchor="w", padx=20, pady=(0, 8))
        self.search.trace_add("write", lambda *_: self.render_rows())
        root.protocol("WM_DELETE_WINDOW", self.close)
        demo_bank = Path(__file__).resolve().parent / "samples" / "question_bank_sample.xlsx"
        if demo_bank.is_file():
            try:
                self._apply_bank(load_bank(str(demo_bank)), demo_bank)
                self.start()
            except Exception:
                pass
        self.refresh()

    def build_rail(self, rail):
        bank = ui.panel(rail, padx=12, pady=12)
        bank.pack(fill="x", pady=(0, 12))
        ui.label(bank, "Question Bank", 13, bold=True, title=True).pack(anchor="w")
        ui.label(bank, "", 10, ui.MUTED, mono=True, textvariable=self.bank_text,
                 wraplength=220, justify="left").pack(anchor="w", pady=(5, 9))
        details = ui.frame(bank, ui.SURFACE, padx=8, pady=7)
        details.pack(fill="x")
        for caption, var in (("Questions", self.bank_count), ("Validation", self.bank_status)):
            row = ui.frame(details, ui.SURFACE)
            row.pack(fill="x", pady=2)
            ui.label(row, caption, 9, ui.MUTED).pack(side="left")
            ui.label(row, "", 9, ui.ACCENT, mono=True, bold=True, textvariable=var).pack(side="right")
        ui.rule(bank).pack(fill="x", pady=10)
        self.load_btn = ui.button(bank, "Load .xlsx", self.choose_bank, "secondary")
        self.load_btn.pack(fill="x")
        ui.button(bank, "Save blank template", self.template, "quiet").pack(fill="x", pady=(5, 0))

        setup = ui.panel(rail, padx=12, pady=12)
        setup.pack(fill="x", pady=(0, 12))
        ui.label(setup, "Server Controls", 13, bold=True, title=True).pack(anchor="w", pady=(0, 8))
        for title, var, width, mono in (("Bind address", self.host, 23, True), ("TCP port", self.port, 23, True),
                                         ("Duration in minutes", self.minutes, 23, True)):
            ui.field(setup, title, var, width, mono).pack(fill="x", pady=(0, 7))
        self.start_btn = ui.button(setup, "Start server", self.start, state="disabled")
        self.start_btn.pack(fill="x", pady=(3, 0))

        exports = ui.panel(rail, padx=12, pady=12)
        exports.pack(fill="x")
        ui.label(exports, "Results Export", 13, bold=True, title=True).pack(anchor="w")
        ui.label(exports, "Export current candidate records.", 9, ui.MUTED,
                 wraplength=210, justify="left").pack(anchor="w", pady=(4, 8))
        self.xlsx_btn = ui.button(exports, "Export Results (.xlsx)", lambda: self.export(".xlsx"), state="disabled")
        self.csv_btn = ui.button(exports, "Export Summary (.csv)", lambda: self.export(".csv"), "secondary", state="disabled")
        self.xlsx_btn.pack(fill="x")
        self.csv_btn.pack(fill="x", pady=(5, 0))

    def build_main(self, main):
        self.main_area = main
        self.rejoin_banner = ui.frame(main, ui.ORANGE_LIGHT, padx=12, pady=8, highlightbackground=ui.ORANGE, highlightthickness=1)
        self._last_rejoin_keys = None
        metrics = ui.frame(main)
        metrics.pack(fill="x", pady=(0, 14))
        self.metrics_bar = metrics
        self.metrics = []
        for title in ("Connected", "Submitted", "Auto-Submit", "Flagged"):
            card = ui.panel(metrics, padx=10, pady=10)
            card.pack(side="left", fill="x", expand=True, padx=(0, 8))
            ui.label(card, title, 9, ui.MUTED, bold=True).pack(anchor="w")
            value = ui.label(card, "0", 20, ui.ACCENT, mono=True, bold=True)
            value.pack(anchor="w", pady=(4, 0))
            self.metrics.append(value)
        area = ui.frame(main)
        area.pack(fill="both", expand=True)
        area.columnconfigure(0, weight=1)
        area.rowconfigure(0, weight=1)
        matrix = ui.panel(area, padx=10, pady=10)
        matrix.grid(row=0, column=0, sticky="nsew", padx=(0, 12))
        ui.label(matrix, "Live Student Connection Matrix", 14, bold=True, title=True).pack(anchor="w", pady=(0, 8))
        tools = ui.frame(matrix, ui.PANEL)
        tools.pack(fill="x", pady=(0, 8))
        filters = ui.frame(tools, ui.PANEL)
        filters.pack(side="left")
        self.filter_buttons = {}
        for name in ("All", "Active", "Submitted", "Timed out", "Auto-Submit"):
            b = ui.button(filters, name, lambda n=name: self.set_filter(n), "quiet")
            b.configure(padx=6, pady=4)
            b.pack(side="left", padx=(0, 3))
            self.filter_buttons[name] = b
        search = ui.frame(matrix, ui.PANEL)
        search.pack(fill="x", pady=(0, 8))
        ui.label(search, "Search roll no or name", 9, ui.MUTED).pack(side="left", padx=(0, 8))
        ui.entry(search, self.search, 15).pack(side="left", fill="x", expand=True, ipady=3)
        table = ui.frame(matrix, ui.PANEL)
        table.pack(fill="both", expand=True)
        table.rowconfigure(0, weight=1)
        table.columnconfigure(0, weight=1)
        cols = ("roll", "name", "ip", "answered", "violations", "status", "score")
        col_specs = [
            ("roll", "Roll No", 105, 90, "w", 14),
            ("name", "Student Name", 150, 120, "w", 24),
            ("ip", "LAN IP", 115, 100, "w", 15),
            ("answered", "Answered", 92, 88, "center", 11),
            ("violations", "Violations", 96, 92, "center", 11),
            ("status", "Status", 115, 100, "w", 14),
            ("score", "Score", 80, 72, "center", 11),
        ]
        self.tree = ttk.Treeview(table, columns=cols, show="headings", style="Quiz.Treeview", selectmode="browse")
        for col, title, width, minw, anchor, _ in col_specs:
            self.tree.heading(col, text=title, anchor=anchor)
            self.tree.column(col, width=width, minwidth=minw, stretch=True, anchor=anchor)

        def _resize_tree(event):
            avail = event.width - 4
            total_min = sum(spec[3] for spec in col_specs)
            if avail > total_min:
                for col, _, _, minw, _, weight in col_specs:
                    self.tree.column(col, width=max(minw, int(avail * weight / 100)))

        self.tree.bind("<Configure>", _resize_tree)
        self.tree.grid(row=0, column=0, sticky="nsew")
        y = ttk.Scrollbar(table, orient="vertical", style="Quiz.Vertical.TScrollbar", command=self.tree.yview)
        x = ttk.Scrollbar(table, orient="horizontal", command=self.tree.xview)
        self.tree.configure(yscrollcommand=y.set, xscrollcommand=x.set)
        y.grid(row=0, column=1, sticky="ns")
        x.grid(row=1, column=0, sticky="ew")
        self.empty = ui.label(table, "No student connections yet", 11, ui.MUTED, bg=ui.PANEL, padx=12, pady=8)
        self.empty.place(relx=0.5, rely=0.35, anchor="center")
        self.tree.tag_configure("active", foreground=ui.ACCENT, background="#E3E7FF")
        self.tree.tag_configure("complete", foreground=ui.TEXT, background=ui.SURFACE)
        self.tree.tag_configure("expired", foreground=ui.ORANGE, background=ui.ORANGE_LIGHT)
        self.tree.tag_configure("flagged", foreground=ui.ORANGE, background=ui.ORANGE_LIGHT)
        self.tree.bind("<<TreeviewSelect>>", self.select_record)
        inspector = ui.panel(area, padx=12, pady=12)
        inspector.grid(row=0, column=1, sticky="ns")
        ui.label(inspector, "Session Inspector", 13, bold=True, title=True).pack(anchor="w")
        ui.rule(inspector).pack(fill="x", pady=9)
        self.inspect_name = tk.StringVar(value="No session selected")
        ui.label(inspector, "", 13, ui.ACCENT, bold=True, title=True, textvariable=self.inspect_name,
                 wraplength=205, justify="left").pack(anchor="w")
        self.inspect_vars = {}
        for title in ("Roll No", "LAN IP", "Status", "Answered", "Score", "Violations", "Time remaining"):
            ui.label(inspector, title, 9, ui.MUTED, bold=True).pack(anchor="w", pady=(9, 1))
            var = tk.StringVar(value="—")
            self.inspect_vars[title] = var
            ui.label(inspector, "", 10, ui.TEXT, mono=True, textvariable=var,
                     wraplength=205, justify="left").pack(anchor="w")
        ui.label(inspector, "Violation Log", 9, ui.MUTED, bold=True).pack(anchor="w", pady=(9, 1))
        self.inspect_log = ui.label(inspector, "No violations", 9, ui.TEXT, wraplength=205, justify="left")
        self.inspect_log.pack(anchor="w")
        self.set_filter("All")

    def _apply_bank(self, bank, path):
        self.bank, self.bank_path = bank, Path(path)
        self.bank_text.set(self.bank_path.name)
        self.bank_count.set(str(len(bank)))
        self.bank_status.set("Validated")
        self.start_btn.configure(state="normal")

    def choose_bank(self):
        path = filedialog.askopenfilename(parent=self.root, filetypes=[("Excel workbook", "*.xlsx")])
        if not path:
            return
        try:
            bank = load_bank(path)
        except Exception as exc:
            if not self.bank:
                self.bank_status.set("Invalid file")
            messagebox.showerror("Question Bank", str(exc), parent=self.root)
            return
        self._apply_bank(bank, path)

    def template(self):
        path = filedialog.asksaveasfilename(parent=self.root, defaultextension=".xlsx",
                                            initialfile="question_bank_template.xlsx",
                                            filetypes=[("Excel workbook", "*.xlsx")])
        if path:
            try:
                create_template(path)
            except OSError as exc:
                messagebox.showerror("Template", str(exc), parent=self.root)

    def start(self):
        if not self.bank or (self.server and self.server.running.is_set()):
            return
        try:
            port, minutes = int(self.port.get()), int(self.minutes.get())
            if not 1 <= port <= 65535 or not 1 <= minutes <= 180:
                raise ValueError("Port must be 1–65535 and duration 1–180 minutes.")
            current = bank_id(self.bank)
            archived = {r["roll"].casefold()[:60]: r for r in self.records() if r.get("bank") == current}
            server = QuizServer(self.bank, minutes * 60, list(archived.keys()), archived=archived)
            server.start(self.host.get().strip(), port)
        except (ValueError, OSError) as exc:
            messagebox.showerror("Start server", str(exc), parent=self.root)
            return
        if self.server:
            self.archive.extend(self.server.snapshot())
        self.server = server
        self.load_btn.configure(state="disabled")
        self.start_btn.configure(state="disabled")
        self.stop_btn.configure(state="normal")
        self.extend_btn.configure(state="normal")
        self.custom_extend_btn.configure(state="normal")
        self.custom_sub_btn.configure(state="normal")
        self.custom_set_btn.configure(state="normal")
        bind_host = self.host.get().strip()
        if bind_host == "0.0.0.0":
            lan_ip = self._detect_lan_ip()
            self.connection_text.set(f"Listening on 0.0.0.0:{port}  (Same PC: 127.0.0.1  |  LAN: {lan_ip})")
        else:
            self.connection_text.set(f"Listening on {bind_host}:{port}")
        self.refresh_now()

    @staticmethod
    def _detect_lan_ip():
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
                s.connect(("10.255.255.255", 1))
                return s.getsockname()[0]
        except OSError:
            return "127.0.0.1"

    def stop(self):
        if self.server:
            self.server.stop()
        self.load_btn.configure(state="normal")
        self.start_btn.configure(state="normal" if self.bank else "disabled")
        self.stop_btn.configure(state="disabled")
        self.extend_btn.configure(state="disabled")
        self.custom_extend_btn.configure(state="disabled")
        self.custom_sub_btn.configure(state="disabled")
        self.custom_set_btn.configure(state="disabled")
        self.connection_text.set("Server offline")
        self.refresh_now()

    def extend(self):
        if self.server and self.server.running.is_set():
            count = self.server.extend_time(config.EXTEND_SECONDS)
            new_min = round(self.server.duration / 60)
            self.minutes.set(str(new_min))
            self.connection_text.set(f"Quiz duration: {new_min} min (+1 min, {count} active)")
            self.refresh_now()

    def adjust_time(self, sign):
        if not (self.server and self.server.running.is_set()):
            return
        try:
            mins = int(self.extend_mins.get().strip())
            if not 1 <= mins <= 180:
                raise ValueError()
        except ValueError:
            messagebox.showerror("Adjust time", "Enter minutes between 1 and 180.", parent=self.root)
            return
        count = self.server.extend_time(sign * mins * 60)
        new_min = round(self.server.duration / 60)
        self.minutes.set(str(new_min))
        verb = "Added" if sign > 0 else "Reduced"
        self.connection_text.set(f"Quiz duration: {new_min} min ({verb} {mins} min, {count} active)")
        self.refresh_now()

    def set_quiz_time(self):
        if not (self.server and self.server.running.is_set()):
            return
        try:
            mins = int(self.extend_mins.get().strip())
            if not 1 <= mins <= 180:
                raise ValueError()
        except ValueError:
            messagebox.showerror("Set quiz time", "Enter minutes between 1 and 180.", parent=self.root)
            return
        count = self.server.set_duration(mins * 60)
        self.minutes.set(str(mins))
        self.connection_text.set(f"Quiz duration set to {mins} min ({count} active)")
        self.refresh_now()

    def records(self):
        return self.archive + (self.server.snapshot() if self.server else [])

    def set_filter(self, name):
        self.filter = name
        for key, b in self.filter_buttons.items():
            b.configure(bg=ui.ACCENT if key == name else ui.SURFACE,
                        fg="white" if key == name else ui.TEXT)
        self.render_rows()

    def render_rows(self):
        if not hasattr(self, "tree"):
            return
        records = self.records()
        query = self.search.get().strip().casefold()
        statuses = {"Active": "In progress", "Submitted": "Submitted", "Timed out": "Timed out", "Auto-Submit": "Auto-Submit"}
        visible = {}
        for i, r in enumerate(records):
            if self.filter != "All" and r["status"] != statuses[self.filter]:
                continue
            if query and query not in (r["name"] + " " + r["roll"]).casefold():
                continue
            visible[str(i)] = r
        self.record_map = visible
        for iid in self.tree.get_children():
            if iid not in visible:
                self.tree.delete(iid)
        for iid, r in visible.items():
            values = (r["roll"], r["name"], r["ip"], f'{r["answered"]}/{r["total"]}',
                      f'{r.get("violations", 0)}/{config.VIOLATION_LIMIT}', r["status"],
                      f'{r["correct"]}/{r["total"]}' if r["correct"] is not None else "—")
            if r.get("violations") or r["status"] == "Auto-Submit":
                tag = "flagged"
            elif r["status"] == "In progress":
                tag = "active"
            elif r["status"] == "Timed out":
                tag = "expired"
            else:
                tag = "complete"
            if self.tree.exists(iid):
                self.tree.item(iid, values=values, tags=(tag,))
            else:
                self.tree.insert("", "end", iid=iid, values=values, tags=(tag,))
        if visible:
            self.empty.place_forget()
        else:
            self.empty.configure(text="No matching sessions" if records else "No student connections yet")
            self.empty.place(relx=0.5, rely=0.35, anchor="center")
        self.update_inspector()

    def select_record(self, event=None):
        selection = self.tree.selection()
        self.selected_id = selection[0] if selection else None
        self.update_inspector()

    def update_inspector(self):
        r = self.record_map.get(self.selected_id)
        self.inspect_name.set(r["name"] if r else "No session selected")
        values = ["—"] * 7
        log = "No violations"
        if r:
            remaining = clock(r["_deadline"] - time.monotonic()) if r["status"] == "In progress" and "_deadline" in r else "—"
            values = [r["roll"], r["ip"], r["status"], f'{r["answered"]}/{r["total"]}',
                      f'{r["correct"]}/{r["total"]}' if r["correct"] is not None else "—",
                      f'{r.get("violations", 0)}/{config.VIOLATION_LIMIT}', remaining]
            events = r.get("_log") or []
            if events:
                log = "\n".join(events[-6:])
        for var, value in zip(self.inspect_vars.values(), values):
            var.set(value)
        self.inspect_log.configure(text=log, fg=ui.ORANGE if log != "No violations" else ui.TEXT)

    def refresh_now(self):
        records = self.records()
        if self.store and self.server:
            try:
                self.store.save(self.server.snapshot())
            except sqlite3.Error as exc:
                self.store.close()
                self.store = None
                messagebox.showwarning("Results storage", f"Export results before closing.\n{exc}", parent=self.root)
        active = [r for r in records if r["status"] == "In progress"]
        counts = (len(active), sum(r["status"] == "Submitted" for r in records),
                  sum(r["status"] == "Auto-Submit" for r in records),
                  sum(r.get("violations", 0) > 0 for r in records))
        for label, count in zip(self.metrics, counts):
            label.configure(text=str(count))
        self.deadline_text.set(clock(min(r["_deadline"] for r in active) - time.monotonic()) if active else "—")
        for button in (self.xlsx_btn, self.csv_btn):
            button.configure(state="normal" if records else "disabled")
        self.update_rejoin_banner()
        self.render_rows()

    def update_rejoin_banner(self):
        pending = self.server.pending_rejoins() if self.server and self.server.running.is_set() else []
        keys = tuple((r["roll_key"], r["session_status"]) for r in pending)
        if keys == self._last_rejoin_keys:
            return
        self._last_rejoin_keys = keys
        for child in self.rejoin_banner.winfo_children():
            child.destroy()
        if not pending:
            self.rejoin_banner.pack_forget()
            return
        self.rejoin_banner.pack(fill="x", pady=(0, 12), before=self.metrics_bar)
        ui.label(self.rejoin_banner, f"Rejoin Requests ({len(pending)})", 10, ui.ORANGE, bold=True).pack(anchor="w", pady=(0, 4))
        for req in pending:
            row = ui.frame(self.rejoin_banner, ui.ORANGE_LIGHT)
            row.pack(fill="x", pady=2)
            ui.label(row, f"{req['name']} ({req['roll']}) · was {req['session_status']} · IP {req['ip']}",
                     10, ui.TEXT, bold=True).pack(side="left")
            ui.button(row, "Reject", lambda rk=req["roll_key"], rl=req["roll"]: self._decide_rejoin(rk, rl, False),
                      "secondary").pack(side="right", padx=(6, 0))
            ui.button(row, "Accept Rejoin", lambda rk=req["roll_key"], rl=req["roll"]: self._decide_rejoin(rk, rl, True)).pack(side="right")

    def _decide_rejoin(self, roll_key, roll, accept):
        if self.server and self.server.resolve_rejoin(roll_key, accept=accept):
            if accept:
                self.archive = [r for r in self.archive if r["roll"].casefold()[:60] != roll_key]
            self.connection_text.set(f"{'Accepted' if accept else 'Rejected'} rejoin request for {roll}")
            self.refresh_now()

    def refresh(self):
        self.refresh_now()
        self.root.after(500, self.refresh)

    def export(self, extension):
        records = self.records()
        if not records:
            return
        path = filedialog.asksaveasfilename(parent=self.root, defaultextension=extension,
                                            initialfile="quiz_results" + extension,
                                            filetypes=[("Excel workbook", "*.xlsx")] if extension == ".xlsx"
                                            else [("CSV file", "*.csv")])
        if path:
            try:
                export_results(path, records)
                self.connection_text.set(f"Exported {Path(path).name}")
            except (OSError, ValueError) as exc:
                messagebox.showerror("Export results", str(exc), parent=self.root)

    def close(self):
        if self.server:
            self.server.stop()
            if self.store:
                try:
                    self.store.save(self.server.snapshot())
                except sqlite3.Error as exc:
                    messagebox.showwarning("Results storage", f"Export results before closing.\n{exc}", parent=self.root)
        if self.store:
            self.store.close()
        self.root.destroy()


if __name__ == "__main__":
    root = ctk.CTk()
    TeacherApp(root)
    root.mainloop()
