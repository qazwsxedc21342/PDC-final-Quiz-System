"""Quiz data, marking, export, and the LAN server."""
import csv
import random
import socket
import threading
import time
import uuid
from datetime import datetime
from pathlib import Path
import hashlib
import config
from openpyxl import Workbook, load_workbook
from protocol import receive_message, send_message

HEADERS = ("Question", "OptionA", "OptionB", "OptionC", "OptionD", "Answer")
VIOLATION_LIMIT = config.VIOLATION_LIMIT


def create_template(path):
    """Write only the column headers. The teacher supplies all questions."""
    book = Workbook()
    sheet = book.active
    sheet.title = "Questions"
    sheet.append(HEADERS)
    from openpyxl.styles import Font, PatternFill
    for cell in sheet[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="3140C9")
    for col, width in zip("ABCDEF", (55, 25, 25, 25, 25, 12)):
        sheet.column_dimensions[col].width = width
    sheet.freeze_panes = "A2"
    book.save(path)


def load_bank(path):
    book = load_workbook(path, read_only=True, data_only=True)
    try:
        rows = book.worksheets[0].iter_rows(values_only=True)
        header = next(rows, ())
        names = [str(v or "").strip().lower() for v in header]
        if any(h.lower() not in names for h in HEADERS):
            raise ValueError("Required columns are: " + ", ".join(HEADERS))
        if any(names.count(h.lower()) != 1 for h in HEADERS):
            raise ValueError("Column names must be unique")
        indexes = [names.index(h.lower()) for h in HEADERS]
        questions, errors = [], []
        for number, row in enumerate(rows, 2):
            values = [str(row[i] if i < len(row) and row[i] is not None else "").strip() for i in indexes]
            if not any(values):
                continue
            question, *options, answer = values
            answer = answer.upper()
            if not question or not all(options) or answer not in ("A", "B", "C", "D"):
                errors.append(f"Row {number}: fill all fields and use A, B, C or D for Answer")
            elif len(set(options)) != 4:
                errors.append(f"Row {number}: options must be different")
            else:
                questions.append({"question": question, "options": options, "answer": "ABCD".index(answer)})
        if errors:
            raise ValueError("\n".join(errors[:12]) + (f"\nAnd {len(errors)-12} more" if len(errors) > 12 else ""))
        if not questions:
            raise ValueError("The question bank contains no questions")
        return questions
    finally:
        book.close()


def make_paper(bank, rng=None):
    rng = rng or random.SystemRandom()
    order = list(bank)
    rng.shuffle(order)
    public, keys = [], {}
    for i, item in enumerate(order):
        choices = list(enumerate(item["options"]))
        rng.shuffle(choices)
        qid = str(i)
        public.append({"id": qid, "question": item["question"], "options": [v for _, v in choices]})
        keys[qid] = next(j for j, (original, _) in enumerate(choices) if original == item["answer"])
    return public, keys


def grade(keys, answers):
    correct = sum(answers.get(qid) == answer for qid, answer in keys.items())
    return correct, len(keys)


def marks(keys, answers):
    """Score with optional negative marking for wrong (not blank) answers."""
    wrong = sum(qid in answers and answers[qid] != key for qid, key in keys.items())
    return max(0, round(grade(keys, answers)[0] - wrong * config.NEGATIVE_MARK, 2))


def bank_id(bank):
    return hashlib.sha256(repr(sorted(q["question"] for q in bank)).encode()).hexdigest()[:16]


def safe_cell(value):
    """Stop student-typed text from running as a spreadsheet formula."""
    return "'" + value if isinstance(value, str) and value[:1] in "=+-@" else value


def export_results(path, records):
    columns = ["Name", "Roll number", "IP", "Status", "Answered", "Correct", "Total", "Percent", "Violations", "Submitted"]
    rows = []
    for r in records:
        total = r["total"]
        rows.append([safe_cell(r["name"]), safe_cell(r["roll"]), r["ip"], r["status"], r["answered"],
                     r["correct"] if r["correct"] is not None else "",
                     total, round(100 * r["correct"] / total, 2) if total and r["correct"] is not None else "",
                     r.get("violations", 0), r.get("submitted", "")])
    path = Path(path)
    if path.suffix.lower() == ".csv":
        with path.open("w", newline="", encoding="utf-8-sig") as stream:
            writer = csv.writer(stream)
            writer.writerow(columns)
            writer.writerows(rows)
    elif path.suffix.lower() == ".xlsx":
        book = Workbook()
        sheet = book.active
        sheet.title = "Results"
        sheet.append(columns)
        for row in rows:
            sheet.append(row)
        from openpyxl.styles import Font, PatternFill
        for cell in sheet[1]:
            cell.font = Font(bold=True, color="FFFFFF")
            cell.fill = PatternFill("solid", fgColor="3140C9")
        sheet.freeze_panes = "A2"
        sheet.auto_filter.ref = sheet.dimensions
        for col in sheet.columns:
            sheet.column_dimensions[col[0].column_letter].width = min(36, max(14, max(len(str(c.value or "")) for c in col) + 2))
        book.save(path)
    else:
        raise ValueError("Choose a .csv or .xlsx file")


class QuizServer:
    """One worker per connection. Shared records are guarded by a reentrant lock."""
    def __init__(self, bank, duration, used_rolls=(), archived=None):
        self.bank = list(bank)
        self.duration = duration
        self.used_rolls = {r.casefold()[:60] for r in used_rolls}
        self.archived = {k.casefold()[:60]: dict(v) for k, v in (archived or {}).items()}
        self.bank_id = bank_id(self.bank)
        self.lock = threading.RLock()
        self.records = {}
        self.running = threading.Event()
        self.listener = None
        self.connections = set()
        self.rejoin_requests = {}
        self.next_id = 0

    def start(self, host, port):
        if self.running.is_set():
            raise RuntimeError("Server is already running")
        listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            listener.bind((host, port))
            listener.listen(64)
            listener.settimeout(0.5)
        except Exception:
            listener.close()
            raise
        self.listener = listener
        self.running.set()
        threading.Thread(target=self._accept, args=(listener,), daemon=True).start()
        threading.Thread(target=self._clock, daemon=True).start()
        return listener.getsockname()[1]

    def stop(self):
        self.running.clear()
        if self.listener:
            self.listener.close()
        with self.lock:
            for r in self.records.values():
                if r["status"] == "In progress":
                    r["status"] = "Disconnected"
            for req in list(self.rejoin_requests.values()):
                req["decision"] = False
                req["event"].set()
            for conn in list(self.connections):
                try:
                    conn.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
                conn.close()

    def snapshot(self):
        with self.lock:
            return [dict(r) for r in self.records.values()]

    def extend_time(self, seconds):
        """Adjust quiz duration and remaining time for currently running sessions."""
        if seconds == 0:
            raise ValueError("Adjustment must be non-zero")
        count = 0
        with self.lock:
            self.duration = max(60, self.duration + seconds)
            now = time.monotonic()
            for r in self.records.values():
                if r["status"] == "In progress":
                    r["_deadline"] += seconds
                    if now >= r["_deadline"]:
                        self._finish(r, "Timed out")
                    else:
                        count += 1
        return count

    def set_duration(self, seconds):
        """Set quiz duration in seconds for new sessions and adjust active sessions by the delta."""
        if seconds < 60:
            raise ValueError("Duration must be at least 1 minute")
        count = 0
        with self.lock:
            delta = seconds - self.duration
            self.duration = seconds
            now = time.monotonic()
            for r in self.records.values():
                if r["status"] == "In progress":
                    r["_deadline"] += delta
                    if now >= r["_deadline"]:
                        self._finish(r, "Timed out")
                    else:
                        count += 1
        return count

    def pending_rejoins(self):
        with self.lock:
            return [
                {
                    "roll_key": rk,
                    "roll": req["roll"],
                    "name": req["name"],
                    "ip": req["ip"],
                    "session_status": req["session_status"],
                }
                for rk, req in self.rejoin_requests.items()
                if req["decision"] is None
            ]

    def resolve_rejoin(self, roll_key, accept=True, extra_seconds=0):
        with self.lock:
            req = self.rejoin_requests.get(roll_key.strip().casefold()[:60])
            if not req or req["decision"] is not None:
                return False
            req["decision"] = bool(accept)
            req["extra_seconds"] = max(0, int(extra_seconds))
            req["event"].set()
            return True

    def _accept(self, listener):
        while self.running.is_set():
            try:
                conn, addr = listener.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            with self.lock:
                self.connections.add(conn)
            threading.Thread(target=self._handle, args=(conn, addr[0]), daemon=True).start()

    def _finish(self, r, status):
        if r["status"] != "In progress":
            return
        r["correct"] = marks(r["_keys"], r["_answers"])
        r["status"] = status
        r["submitted"] = datetime.now().isoformat(timespec="seconds")

    def _clock(self):
        while self.running.is_set():
            with self.lock:
                now = time.monotonic()
                for r in self.records.values():
                    if r["status"] == "In progress" and now >= r["_deadline"]:
                        self._finish(r, "Timed out")
            time.sleep(0.2)

    def _handle(self, conn, ip):
        sid = None
        try:
            first = receive_message(conn)
            msg_type = first.get("type")
            if msg_type not in ("REGISTER", "REJOIN_REQUEST"):
                raise ValueError("Registration required")
            name, roll = first.get("name"), first.get("roll")
            if not isinstance(name, str) or not isinstance(roll, str) or not name.strip() or not roll.strip():
                raise ValueError("Enter a name and roll number")
            roll_key = roll.strip().casefold()[:60]

            if msg_type == "REJOIN_REQUEST":
                with self.lock:
                    match = next(
                        ((k, item) for k, item in self.records.items() if item["roll"].casefold() == roll_key),
                        None,
                    )
                    arch = self.archived.get(roll_key) if match is None else None
                    if match is None and roll_key not in self.used_rolls:
                        raise ValueError("No previous session found for this roll number")
                    if match is not None:
                        sid, r = match
                        if r["status"] == "In progress":
                            raise ValueError("This roll number already has an active session")
                        prev_status = r["status"]
                        display_roll = r["roll"]
                    else:
                        if arch and arch.get("status") == "Submitted":
                            raise ValueError("This roll number has already submitted the quiz")
                        sid = None
                        prev_status = arch.get("status", "Disconnected") if arch else "Disconnected"
                        display_roll = arch.get("roll", roll.strip()[:60]) if arch else roll.strip()[:60]
                    req = {
                        "roll": display_roll,
                        "name": name.strip()[:100],
                        "ip": ip,
                        "session_status": prev_status,
                        "decision": None,
                        "extra_seconds": 0,
                        "event": threading.Event(),
                    }
                    self.rejoin_requests[roll_key] = req
                while self.running.is_set() and not req["event"].wait(0.4):
                    pass
                with self.lock:
                    self.rejoin_requests.pop(roll_key, None)
                    if not req["decision"] or not self.running.is_set():
                        raise ValueError("Teacher declined the rejoin request")
                    if sid is not None:
                        r = self.records[sid]
                        if r["status"] == "Auto-Submit":
                            r["violations"] = 0
                        remaining = max(0, r["_deadline"] - time.monotonic())
                        if remaining <= 0 or req["extra_seconds"] > 0:
                            remaining = max(remaining, 60) + req["extra_seconds"]
                            r["_deadline"] = time.monotonic() + remaining
                        r["status"] = "In progress"
                        r["ip"] = ip
                        r["correct"] = None
                        r["submitted"] = ""
                        r["_log"].append(f"{datetime.now().strftime('%H:%M:%S')} · Rejoined (accepted)")
                        public = r["_public"]
                        saved_answers = dict(r["_answers"])
                    else:
                        self.used_rolls.discard(roll_key)
                        self.archived.pop(roll_key, None)
                        public, keys = make_paper(self.bank)
                        self.next_id += 1
                        sid = self.next_id
                        remaining = self.duration + req["extra_seconds"]
                        self.records[sid] = dict(
                            name=name.strip()[:100], roll=display_roll, ip=ip,
                            status="In progress", answered=0, correct=None, total=len(keys), submitted="",
                            violations=0, bank=self.bank_id,
                            _log=[f"{datetime.now().strftime('%H:%M:%S')} · Rejoined after restart (accepted)"],
                            _id=uuid.uuid4().hex, _keys=keys, _answers={}, _public=public,
                            _deadline=time.monotonic() + remaining,
                        )
                        saved_answers = {}
                send_message(conn, {
                    "type": "QUIZ",
                    "questions": public,
                    "duration": remaining,
                    "answers": saved_answers,
                    "rejoined": True,
                })
            else:
                public, keys = make_paper(self.bank)
                with self.lock:
                    existing = next((item for item in self.records.values() if item["roll"].casefold() == roll_key), None)
                    if roll_key in self.used_rolls or existing is not None:
                        if existing is not None:
                            eligible = existing["status"] != "In progress"
                        else:
                            arch = self.archived.get(roll_key)
                            eligible = (arch is None) or (arch.get("status") != "Submitted")
                        send_message(conn, {
                            "type": "ERROR",
                            "reason": "This roll number already has a session",
                            "rejoin_eligible": eligible,
                        })
                        return
                    self.next_id += 1
                    sid = self.next_id
                    self.records[sid] = dict(name=name.strip()[:100], roll=roll.strip()[:60], ip=ip,
                        status="In progress", answered=0, correct=None, total=len(keys), submitted="",
                        violations=0, bank=self.bank_id, _log=[], _id=uuid.uuid4().hex, _keys=keys, _answers={},
                        _public=public, _deadline=time.monotonic() + self.duration)
                send_message(conn, {"type": "QUIZ", "questions": public, "duration": self.duration})
            while self.running.is_set():
                msg = receive_message(conn)
                with self.lock:
                    r = self.records[sid]
                    if time.monotonic() >= r["_deadline"]:
                        self._finish(r, "Timed out")
                    if msg["type"] == "ANSWER" and r["status"] == "In progress":
                        qid, choice = msg.get("id"), msg.get("choice")
                        if not isinstance(qid, str) or qid not in r["_keys"] or type(choice) is not int or choice not in range(4):
                            raise ValueError("Invalid answer")
                        r["_answers"][qid] = choice
                        r["answered"] = len(r["_answers"])
                    elif msg["type"] == "SUBMIT":
                        self._finish(r, "Submitted")
                    elif msg["type"] == "VIOLATION" and r["status"] == "In progress":
                        kind = str(msg.get("kind") or "Focus lost")[:80]
                        r["violations"] += 1
                        r["_log"].append(f"{datetime.now().strftime('%H:%M:%S')} · {kind} #{r['violations']}")
                        if r["violations"] >= VIOLATION_LIMIT:
                            self._finish(r, "Auto-Submit")
                    elif msg["type"] not in ("ANSWER", "SYNC", "VIOLATION"):
                        raise ValueError("Unknown message type")
                    done = r["status"] != "In progress"
                    reply = {"type": "ACK", "done": done, "status": r["status"],
                             "remaining": max(0, r["_deadline"] - time.monotonic()) if not done else 0}
                    if done:
                        reply.update(
                            correct=r["correct"],
                            total=r["total"],
                            answered=r["answered"],
                            review=[
                                {
                                    "id": q["id"],
                                    "question": q["question"],
                                    "options": q["options"],
                                    "selected": r["_answers"].get(q["id"]),
                                    "correct": r["_keys"][q["id"]],
                                }
                                for q in public
                            ],
                        )
                send_message(conn, reply)
                if done:
                    break
        except (EOFError, OSError):
            pass
        except (ValueError, UnicodeError) as exc:
            try:
                send_message(conn, {"type": "ERROR", "reason": str(exc)})
            except OSError:
                pass
        finally:
            conn.close()
            with self.lock:
                self.connections.discard(conn)
                if sid is not None and self.records[sid]["status"] == "In progress":
                    self.records[sid]["status"] = "Disconnected"
