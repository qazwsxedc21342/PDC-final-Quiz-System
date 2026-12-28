# CSC-334 Offline Quiz Studio

Desktop teacher and candidate applications for a local LAN examination. CustomTkinter interface. The application preloads no data; a sample bank and sample result (test data) are in `samples/`.


OUTPUT:
<img width="1917" height="991" alt="Screenshot 2026-12-28 110223" src="https://github.com/user-attachments/assets/b6d2b73a-483d-4e68-b645-42e03281791f" />
<img width="1917" height="987" alt="Screenshot 2026-12-28 110246" src="https://github.com/user-attachments/assets/5ceae8bb-9bf6-4e02-be92-bebe79993a3a" />
<img width="1917" height="827" alt="Screenshot 2026-12-28 110257" src="https://github.com/user-attachments/assets/154c5cd7-8083-4891-b52d-23356a258bac" />

Live:
https://pdc-final-quiz-system-49or2jvur-qazwsxedc21342s-projects.vercel.app/
https://pdc-final-quiz-system-web.vercel.app/#teacher

Teacher_key:
honey_live_a12@
## Requirements and setup

Use Python 3.10 or newer with Tkinter. Select Tcl/Tk when installing Python on Windows. From the project folder, install the included dependencies without internet access.

    python -m pip install --no-index --find-links wheels -r requirements.txt

## Prepare a question bank

1. Run `python server.py`.
2. Select **Save blank template** and save the workbook.
3. Open the workbook in Excel or another spreadsheet editor. Add one question per row on the first worksheet. Keep the headers `Question`, `OptionA`, `OptionB`, `OptionC`, `OptionD`, `Answer`.
4. Enter four distinct options and the correct letter A, B, C or D in each row. Save the workbook.
5. Select **Load .xlsx** in the teacher dashboard. The bank is validated before it is accepted. Errors identify the affected rows. A previously loaded valid bank remains selected if a replacement fails.

Formula cells require saved values because the loader reads cached workbook values. Empty rows are ignored.

## Run the examination

1. In the teacher dashboard set the bind address, TCP port and duration. Use `0.0.0.0` for a LAN listener, or `127.0.0.1` for a single-computer session.
2. Select **Start server** after loading a valid bank. The footer shows the listening address. For a LAN, give candidates the teacher computer's actual local IPv4 address and the chosen port.
3. On each candidate computer, run `python client.py`. Enter the candidate's name, roll number, teacher address and port, then select **Connect & Start Quiz**.
4. Candidates can select answers, use Previous and Save & Next, or jump through the Question Navigator. Choices are sent to the server as they change. The server grades the submission or expires the session at its deadline.
5. The teacher can filter and search sessions, select a row to inspect its details, or add one minute to active sessions. The next deadline shows the earliest active deadline.
6. Export records using the Excel or CSV export buttons. Session summaries are stored locally in `data/results.sqlite3` and reappear when the teacher application opens. An interrupted active session is shown as disconnected after restart. Exports include current records, including incomplete sessions.

The applications work without internet once Python and dependencies are installed. Computers must be able to reach the teacher on the chosen LAN address and port. Ask the lab administrator for help if the network connection is unavailable.

## Anti-cheating

After a candidate connects, the student window becomes a full-screen topmost kiosk (`overrideredirect`). Each candidate receives a shuffled question and option order. The server keeps the answer key, rejects a roll number that already has a session, and rejects answers after its own deadline. Losing the window or using Alt+Tab, Alt+F4, the Windows key, or copy/paste is reported as a violation. By default the third violation is graded immediately as Auto-Submit. The client also submits when its countdown reaches zero.

Ctrl+Alt+Del cannot be blocked by a normal program. An invigilator must still watch the lab. To leave kiosk mode, press Ctrl+Shift+Q and enter the password `invigilator`. Closing the student app removes the keyboard hook and does not change Windows settings.

## Files

| File | Purpose |
| --- | --- |
| server.py | Teacher dashboard and session inspector |
| client.py | Candidate registration, quiz navigator and result screen |
| ui_theme.py | Shared visual components |
| protocol.py | Length-prefixed UTF-8 JSON transport |
| quiz_core.py | Bank validation, server, grading and export |
| results_store.py | Local session summary storage |
| wheels/ | Offline Python dependencies |
| architecture_report.pdf | Architecture and operation report |
| tests/ | Automated tests with temporary test fixtures |

## Tests

Run `python -m unittest discover -s tests -v`. The tests use temporary data and local loopback connections to check framing, bank validation, grading, concurrent sessions, exports, timing and time extension. Test fixtures are never loaded by the application.

The archive name uses `RollNo` because no roll number was provided. Rename the archive to your actual roll number for submission.

## Offline install note

`wheels/` holds pure-Python packages, so the install command above works on a PC with no internet. Rehearse it once on a clean PC.

## Live viva changes

| Task | Where |
| --- | --- |
| Violation limit 3 to 2 | `config.py`: `VIOLATION_LIMIT = 2` (restart both apps) |
| Negative marking | `config.py`: `NEGATIVE_MARK = 0.25` (logic in `marks()` in quiz_core.py) |
| Answered count on matrix | Already shown in the Answered column (`render_rows` in server.py) |
| Extend time for all | Already the "+1 min active" button; step is `EXTEND_SECONDS` |

## Web edition on Vercel (optional demo, needs internet)

1. Push this project to GitHub.
2. In Vercel choose Add New Project, import the repository and set **Root Directory** to `web`. Framework preset: Other.
3. Under Storage (Marketplace) add **Upstash Redis** and connect it to the project.
4. Add the environment variable `TEACHER_KEY` with a long secret of your own.
5. Deploy (redeploy if you added variables afterwards). Open the site; `#teacher` is the dashboard, `#student` the quiz.

Upload `samples/question_bank_sample.xlsx` to try it. Local logic test: `cd web && node test.js`.

The web edition cannot block OS shortcuts and is not the offline TCP system in the specification. Its limit and negative marking are at the top of `web/api/quiz.js`.



Second attempts stay blocked for the same question bank while history exists. To run a fresh exam with the same bank, close the teacher app and delete `data/results.sqlite3` (export first). After changing the violation limit, the test that expects 3 violations will need the same change.
