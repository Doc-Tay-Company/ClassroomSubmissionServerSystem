# Classroom Submission Server

> **A lightweight, self-hosted classroom exam system** for Teacher-managed ZIP/file exams, Code Exams, Practice and monitoring on a local network.

Classroom Submission Server (CSS) provides Teacher and Student web workflows for exam delivery, ZIP uploads, Paper-based Code Exams, Practice and results. Teacher Monitoring refreshes through HTTP polling; it is not server-pushed real time. Code Exam attempts use fullscreen and behavioral telemetry. ZIP exams support external-app work and retain heartbeat/deadline features without behavioral violation monitoring.

The current deployment model is a single server process on a trusted classroom LAN. Public internet deployment is an unfinished roadmap item.

---

## Table of Contents

1. [Overview](#1-overview)
2. [Roadmap](#2-roadmap)
3. [Architecture](#3-architecture)
4. [Features](#4-features)
5. [Directory Structure](#5-directory-structure)
6. [Requirements](#6-requirements)
7. [Setup on Windows](#7-setup-on-windows)
8. [Setup on macOS / Linux](#8-setup-on-macos--linux)
9. [Running the Server](#9-running-the-server)
10. [First-Time Configuration](#10-first-time-configuration)
11. [Exam Workflow](#11-exam-workflow)
12. [Network & TLS](#12-network--tls)
13. [Offline Operation](#13-offline-operation)
14. [Backup & Recovery](#14-backup--recovery)
15. [Running Tests](#15-running-tests)
16. [Troubleshooting](#16-troubleshooting)
17. [Security Notes](#17-security-notes)

---

## 1. Overview

CSS is a **focused exam-delivery LMS** built for instructors who need tight control over a live exam session. Unlike general LMS platforms, it is purpose-built around the exam lifecycle:

| What a typical LMS does | What CSS adds on top |
|---|---|
| Distribute course materials | Distribute unique exam files per student (random / parity / custom rules) |
| Accept assignment uploads | Validate ZIP archives (signature, CRC, path traversal) before saving |
| Show student progress | Monitoring view: online status, time remaining and submission state — refreshed automatically by HTTP polling |
| Basic role separation | Teacher controls include per-student time adjustment, Force Submit, notifications and account status |
| Passive audit trail | **Active telemetry**: detects tab-switching, unfocused windows, and multiple open tabs |

Everything runs as a **single Python process**. HTTP business APIs use Python's standard library; Jinja2 renders templates and the pinned `websockets` package serves invalidation-only realtime connections. HTTP remains authoritative and polling continues when WebSocket is connected or unavailable. No FastAPI, Pydantic, Uvicorn, Starlette, MySQL, or PostgreSQL is used.

> **Why no FastAPI / Pydantic?**
> Some institutional Windows environments enforce Device Guard / Application Control policies that block native extension DLLs such as `_pydantic_core`. This server was rewritten to avoid those dependencies entirely.

---

## 2. Roadmap

The project currently targets **LAN / classroom deployment**. The next milestone is a **production-ready public web server** so any student with an internet connection can participate without needing to be on the same network.

### ✅ Current (v0.x — LAN)
- Full exam workflow on a local network
- Admin dashboard with HTTP reconciliation and WebSocket invalidations for monitoring and exam changes
- TLS support via environment variables
- Offline-capable (no CDN, no internet required at runtime)

### 🚧 In Progress / Planned (v1.x — Public Web Server)

| Feature | Status | Notes |
|---|---|---|
| Deploy behind Nginx + HTTPS (Let's Encrypt) | Planned | Nginx as reverse proxy; Certbot for TLS |
| Run as a systemd service on Linux VPS | Planned | Auto-restart, logging via journald |
| CSRF protection on all POST endpoints | Planned | Required for public internet exposure |
| Per-IP rate limiting on upload endpoints | Planned | Prevent abuse of the 50 MiB upload endpoint |
| SQLite storage backend | Planned | Replace JSON files for safe concurrent access |
| Persistent volume for `data/`, `submissions/`, `de-thi/` | Planned | Required for cloud / containerised deployments |
| Docker / container image | Planned | One-command deployment |
| Multi-session / multi-course support | Planned | Run several exam sessions in parallel |

> Contributions toward any roadmap item are welcome. See [Security Notes](#17-security-notes) for the current limitations that must be addressed before exposing the server to the public internet.

---

## 3. Architecture

| Component | Choice | Rationale |
|---|---|---|
| HTTP server | `http.server.ThreadingHTTPServer` (stdlib) | No third-party runtime dependency for the server itself |
| Form / multipart parsing | `urllib` + `email` (stdlib) | Eliminates `python-multipart` |
| HTML / realtime | Jinja2 and `websockets==15.0.1` | Jinja renders templates; synchronous WebSocket listener pushes invalidations only |
| CSS | Tailwind CSS pre-built → local `app.css` | No CDN calls at runtime |
| Icons | Font Awesome 4.7.0 (local files) | No external font loading at runtime |
| Teacher Monitoring refresh | HTTP polling every 5 seconds + WebSocket invalidations | `/api/admin/monitor` and Event History API remain authoritative |
| Data storage | JSON / JSONL files | Simple, human-readable, easy to back up *(SQLite planned — see Roadmap)* |
| Passwords | `hashlib.scrypt` + per-user salt | Passwords are never stored in plain text |
| Sessions | Random token in `HttpOnly` cookie; only SHA-256 hash stored server-side | Leaking the session file does not expose a usable bearer token |
| Submissions | ZIP files saved to `submissions/` | Compatible with existing submission workflows |

---

## 4. Features

### Student experience
- Login with student ID; date of birth is the initial password (not stored after creation).
- Cannot see the exam file or its name before clicking **Start**.
- Optionally enter an exam password before starting (if configured by admin).
- Countdown is displayed from server state. Teacher Start is allowed only in the configured schedule and opens participation; each Student's clock begins at their successful Student Start. `assignment.ends_at` is `min(Student Start + frozen Release duration, Scheduled End)` and is the effective deadline. Changing the local machine clock does not authorize more time.
- Submit a `.zip` file; the server validates the archive before saving.
- Receives targeted or broadcast notices through authenticated WebSocket invalidations, then refreshes authoritative Student status over HTTP; periodic polling continues as reconciliation.

### Admin Monitoring & control

The admin dashboard uses WebSocket invalidations for prompt refresh and keeps HTTP polling for authoritative reconciliation during an active release:

| Control | Description |
|---|---|
| **Live student list** | Online/offline status, last-seen timestamp, current IP, User-Agent |
| **Exam progress** | Assigned exam file, start time, time remaining (per student) |
| **Submission status** | Number of attempts, latest submission time and file hash |
| **Code Exam monitoring** | Records supported focus/visibility/fullscreen events and approximate same-origin page signals for active Code Exam attempts; ZIP exams disable behavioral monitoring. |
| **Per-student time adjustment** | Add or subtract minutes from an individual student's deadline without affecting others |
| **Force-submit** | Mark a student's exam as submitted when they cannot submit themselves |
| **Broadcast notifications** | Send a message to all students or specific students; student status refresh retrieves the message, with WebSocket invalidation prompting an early refresh |
| **Account lock / unlock** | Lock a student account mid-exam if needed |
| **Password reset** | Reset any student's password instantly |
| **End exam** | Close the current session; students can no longer start or submit |

### Account management
- Bulk import from `.txt` file or pasted text (`StudentID | DateOfBirth | FullName`).
- Duplicate detection and per-line error reporting during import.
- Create additional admin accounts.
- Full audit log: every action is recorded in `logs/audit.jsonl`.

### ZIP exam file distribution modes
- **`random`** — shuffles the exam pool; tries to give adjacent IP addresses different exams.
- **`parity`** — assigns exam A or B based on whether the last digit of the student ID is odd or even.
- **`custom`** — maps each last digit (0–9) to a specific exam file.
- The supported General Exam workflow creates a Release on publish and starts it separately. Editing/release updates are guarded by Student activity; running or ended releases are not editable drafts. ZIP/file distribution remains distinct from Common/Random Paper distribution.

### Automatic code grading and Exam Papers
- The admin interface includes Question Bank, **Quản lý đề thi** for reusable Papers, Code Exam configuration, and code results.
- Current Question/Paper/Exam terminology, Paper quantity/filter/random/Select All behavior, save-preview-publish lifecycle, verified API shapes, compatibility, and snapshot limits are documented in [`docs/EXAM_PAPER_GUIDE.md`](docs/EXAM_PAPER_GUIDE.md). See the [documentation index](docs/README.md) for current references and historical reports.
- A schema-v2 Paper has a stable ID and editable current revision. Published Save Changes preserves its published status; General Exam Releases keep their own frozen Code Exam snapshots, and Teacher views warn when a referenced Paper is unavailable.
- Code Exam sessions select a Paper version using **COMMON** (one version for every eligible student) or **RANDOM** (server chooses one version per student from the configured pool). The release and student assignment retain the selected Paper/version references; students cannot choose from or see the alternative pool.
- The student interface loads the assigned questions in order and retains the existing editor, pretest, submit, timer, and result behavior. Student responses omit hidden tests and expected values.
- Existing question-based Code Exam records remain readable through the legacy path. ZIP distribution remains a separate workflow and its randomization does not randomize Code Exam Papers.
- Code grading runs only on Windows under Job Objects. The checked-in interface and APIs are wired for these workflows, but this repository review did not perform browser, LAN, or offline end-to-end verification.

### Submission validation
- Only `.zip` files accepted; magic bytes verified.
- Max upload: **50 MiB**. Max ZIP entries: **3,000**. Max uncompressed size: **250 MiB**.
- Path traversal and unsafe archive entries are rejected. Archive is **never extracted to disk**.

---

## 5. Directory Structure

```text
ClassroomSubmissionServer/
├── app/
│   ├── config.py            # Directories, limits, and policy constants
│   ├── accounts.py          # Account list parsing and validation
│   ├── storage.py           # Atomic JSON writes and JSONL audit log
│   ├── security.py          # Password hashing, sessions, lockout, origin check
│   ├── exams.py             # Exam scanning, distribution logic, server clock
│   ├── submissions.py       # ZIP validation and file saving
│   ├── main.py              # ThreadingHTTPServer, routing, and HTML rendering
│   ├── configure_admin.py   # Interactive admin setup helper
│   └── setup_admin.py       # First-run admin bootstrap CLI
├── templates/               # Jinja2 HTML templates (login, admin dashboard, student)
├── static/
│   ├── css/                 # Pre-built CSS (Tailwind output)
│   ├── js/                  # Client-side JavaScript
│   └── vendor/fontawesome/  # Font Awesome 4.7.0 (local copy + license)
├── data/                    # Local runtime JSON data (ignored by Git; auto-created)
├── logs/                    # audit.jsonl (auto-created)
├── de-thi/                  # Place exam files here (PDF, TXT, PNG, JPG, JPEG, GIF, WEBP)
├── submissions/             # Student ZIP submissions (auto-created)
├── tests/
│   └── test_core.py         # Unit tests
├── requirements.txt         # Jinja2 + pinned websockets runtime
├── setup_windows.bat        # One-click Windows setup
├── start_windows.bat        # One-click Windows start
├── start_unix.sh            # macOS/Linux start script
├── run_server.py            # Server entry point
└── submission_server.py     # Legacy launcher alias
```

---

## 6. Requirements

- **Python 3.10 or later** (3.12 / 3.13 recommended).
- **Jinja2 ≥ 3.1, < 4** — template rendering.
- **websockets==15.0.1** — same-process WebSocket invalidation listener.
- No database server or Node.js is required. Internet access is not needed at runtime after the Python dependencies are installed.
- Place the project folder in a location where the running user has **write access** (e.g. `C:\ClassroomSubmissionServer\` on Windows). Avoid `Program Files` or cloud-synced folders during exams.
- **Automatic code grading (backend API, not yet integrated into the web UI): Windows with Windows Job Objects and JDK 17+ (`java` and `javac` from the same JDK).** On Windows, startup validates the JDK and stops with a clear error if it is missing or unusable. The existing ZIP submission workflow remains separate and can still run on macOS/Linux; code grading is unavailable there.

---

## 7. Setup on Windows

### Option A — Automated (recommended)

1. Extract `ClassroomServer.zip` or clone the repository.
2. Open the `ClassroomSubmissionServer` folder.
3. Double-click **`setup_windows.bat`**.
   - Creates a `.venv` virtual environment inside the project.
   - Installs the pinned project dependencies into the venv (not the system Python).
4. When setup completes, double-click **`start_windows.bat`** to launch (see §9).

### Option B — Manual

Open **Command Prompt** in the project folder:

```bat
py -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
```

On Windows, `requirements.txt` includes `tzdata` so Python can resolve the IANA `Asia/Ho_Chi_Minh` timezone used by the schedule editor. Schedule validation and deadlines still use server time; the browser timezone does not control exam eligibility.

If `py` is not available, try `python -m venv .venv` on the first line. Always use `.venv\Scripts\python.exe -m pip`, not `pip.exe` directly.

### Offline install

If the machine has no internet access, obtain wheels for the packages in `requirements.txt` and their dependencies from IT, then install with:

```bat
.venv\Scripts\python.exe -m pip install --no-index --find-links <wheel_folder> -r requirements.txt
```

---

## 8. Setup on macOS / Linux

```bash
python3 -m venv .venv
./.venv/bin/python -m pip install --upgrade pip
./.venv/bin/python -m pip install -r requirements.txt
```

Do **not** use `sudo pip install`. Keep dependencies inside the `.venv`.

---

## 9. Running the Server

### Windows

Double-click **`start_windows.bat`**. The script will:
1. Prompt for admin credentials (or skip if already configured).
2. Start the server.
3. Wait for the health endpoint to respond.
4. Open the browser at `http://127.0.0.1:8080/login`.

Manual start:
```bat
.venv\Scripts\python.exe run_server.py
```

### macOS / Linux

```bash
chmod +x start_unix.sh
./start_unix.sh
```

Or manually:
```bash
./.venv/bin/python run_server.py
```

The terminal prints both the **local URL** (`http://127.0.0.1:8080`) and one or more **LAN URLs** (e.g. `http://192.168.1.10:8080`). Share the LAN URL with students.

The terminal prints the local and LAN HTTP URLs. The same process also listens for WebSocket invalidations on TCP port `8765` by default. The browser uses that connection only for state-change notices, then refetches authorized HTTP snapshots. If the WebSocket listener cannot start, the server logs a warning; HTTP workflows and polling continue.

### Changing the port

If port `8080` is already in use:

**Windows (PowerShell):**
```powershell
$env:CSS_PORT = "8081"
.\.venv\Scripts\python.exe run_server.py
```

**macOS / Linux:**
```bash
export CSS_PORT=8081
./.venv/bin/python run_server.py
```

Configure the realtime listener with `CSS_WS_HOST` (defaults to `CSS_HOST`), `CSS_WS_PORT` (defaults to `8765`), and `CSS_WS_MAX_CONNECTIONS` (defaults to `256`). `CSS_WS_ALLOWED_ORIGINS` is a comma-separated allowlist of exact page origins including the HTTP port, for example `http://192.168.1.10:8080,http://localhost:8080`. If omitted, the server derives exact local host/IP origins. The Content Security Policy permits only those hosts on the configured WebSocket port.

To find the process using port 8080 on Windows (see §9 for the port option):
```bat
netstat -ano | findstr :8080
```
Identify the PID in the last column using Task Manager before killing it.

---

## 10. First-Time Configuration

### Create the first admin account

**Windows:**
```bat
.venv\Scripts\python.exe -m app.setup_admin
```

**macOS / Linux:**
```bash
./.venv/bin/python -m app.setup_admin
```

Enter a username and a password of at least 10 characters. Passwords are stored as a `scrypt` hash — they cannot be recovered, only reset.

### Student account template

Download the import template from the admin dashboard or find the sample at `student_accounts_template.txt`.

Each line follows the format:
```
StudentID | DateOfBirth | FullName
```

Lines starting with `#` and blank lines are ignored. Leading/trailing whitespace is trimmed automatically. The date of birth is used as the student's initial password and is **not stored** after account creation.

---

## 11. Exam Workflow

```
Teacher configures a General Exam (ZIP/file distribution or Code Exam/Paper)
       ↓
Publish creates a Release and its frozen allocation/snapshots
       ↓
Teacher Start opens participation within the configured schedule
       ↓
Each Student Start sets that assignment's own ends_at, capped by Scheduled End
       ↓
Student works in the assigned ZIP or Code Exam workflow
       ↓
ZIP upload is persisted immediately; Code Exam uses server checkpoints/submission and grading
       ↓
Teacher monitors the Release, downloads retained ZIP payloads, or views Code Exam results
```

**Key rules:**
- The General Exam owns schedule values before distribution; the active Release owns them afterward. Times are entered/displayed in `Asia/Ho_Chi_Minh` and stored in UTC. Teacher Start sets `official_started_at` and uses the Release's frozen duration; it does not set a shared Student deadline.
- First Student Start sets `assignment.started_at` and `assignment.ends_at = min(started_at + duration_minutes, scheduled_end_at)`. Repeated Start does not reset either timestamp. An explicit valid individual adjustment may change only that Student's effective `ends_at`, capped by Scheduled End. Extending the schedule does not alter existing assignments.
- Teacher Start requires `scheduled_start_at <= server_now < scheduled_end_at`. Before Start, valid schedule edits retain a minimum one-hour window and cannot reduce an established Scheduled End. While active, Scheduled Start is immutable and Scheduled End can only be extended before its previous cutoff. Ended exams cannot be reopened by schedule edits.
- Server startup reconciles overdue Releases before accepting HTTP requests; the existing background sweep also checks Scheduled End and finalizes started attempts via Completion. Never-started Students receive no fabricated attempt/submission. `ended_at` records the effective Scheduled End; `ended_processed_at` records when the server processed it.
- Server time and server-side eligibility checks govern deadlines. Browser countdowns are displays and periodically resynchronize.
- Student access to protected attempt operations requires successful Student Start and an unexpired effective assignment deadline. A Student who has not started by Scheduled End cannot start later.
- ZIP `once` allows one accepted upload; `configurable` allows up to `max_submissions` per Student + Release while eligible. `overwrite_previous` can delete older payload files while preserving metadata history. Force Submit/Teacher End terminate further ZIP submissions.
- The Code Exam Completion sweep handles started attempts and grading; it does not fabricate attempts/submissions for Students who never started. ZIP uploads use their own quota and storage path, not the Code grader.

### Supported exam file types
`.pdf`, `.txt`, `.png`, `.jpg`, `.jpeg`, `.gif`, `.webp`

### Submission validation
- File must be a valid `.zip` (magic bytes verified).
- Maximum upload size: **50 MiB**.
- Maximum number of ZIP entries: **3,000**.
- Maximum total uncompressed size: **250 MiB**.
- Path traversal and unsafe archive entries are rejected.
- The archive is **never extracted to disk**.

---

## 12. Network & TLS

Open both the HTTP listener port (`CSS_PORT`, default `8080`) and WebSocket listener port (`CSS_WS_PORT`, default `8765`) on the instructor's trusted classroom LAN. The WebSocket listener reuses `CSS_TLS_CERT` and `CSS_TLS_KEY` and serves WSS when HTTPS is enabled. Configure `CSS_WS_ALLOWED_ORIGINS` using the exact HTTPS page origins students use.

Before an exam, verify these LAN cases with test accounts: distribute a Release and confirm only assigned Student pages refresh; Teacher Start/End and an individual deadline adjustment update the affected browser after its HTTP refetch; an accepted ZIP/Code submission refreshes Monitoring; disconnect and reconnect a Student browser and confirm state recovers; block only the WebSocket port and confirm HTTP exam operations and periodic polling continue; open multiple tabs for one Student and confirm each tab receives updates. These are manual acceptance checks; they are not automated test results.

- Allow **TCP port 8080** (or your chosen HTTP port) and **TCP port 8765** (or `CSS_WS_PORT`) through the firewall on the instructor's machine — only on the Private/trusted LAN, not on the internet.
- By default the server uses **HTTP** (unencrypted). Suitable for a closed, trusted classroom LAN.

### Enabling HTTPS (optional)

Obtain a certificate and private key trusted by student machines.

**Windows (PowerShell):**
```powershell
$env:CSS_TLS_CERT = "C:\certs\server.crt"
$env:CSS_TLS_KEY  = "C:\certs\server.key"
.\.venv\Scripts\python.exe run_server.py
```

**macOS / Linux:**
```bash
export CSS_TLS_CERT="$HOME/certs/server.crt"
export CSS_TLS_KEY="$HOME/certs/server.key"
./.venv/bin/python run_server.py
```

When TLS is active, session cookies gain the `Secure` flag. Self-signed certificates will trigger browser warnings unless installed as trusted on each student machine.

---

## 13. Offline Operation

The server is **fully offline after the one-time Jinja2 installation**:

- CSS and Font Awesome are bundled locally — no CDN calls.
- The dashboard polls a local API endpoint.
- No Node.js or npm is needed to run the server. `package.json` and `tailwind.config.js` are only present for rebuilding CSS assets from source (development use only).

---

## 14. Backup & Recovery

| Path | Contents |
|---|---|
| `data/*.json` | Local-only accounts, sessions, settings, assignments, questions, and submission data; ignored by Git and initialized automatically |
| `logs/audit.jsonl` | Append-only event log |
| `de-thi/` | Exam source files |
| `submissions/` | Student ZIP payloads |

**Always stop the server before backing up.** Copy all four directories above to a safe location.

- Do **not** edit JSON files manually while the server is running.
- Runtime files in `data/` are intentionally ignored by Git to keep account, session, exam, and submission data out of future commits. A clean checkout keeps the folder via `.gitkeep`; the server creates missing JSON files with empty/default values at startup. Existing local JSON files are not deleted when the ignore rule is added.
- Run only **one** server instance against the same data directory. The JSON-file locking model is single-process only *(SQLite migration planned — see [Roadmap](#2-roadmap))*.

---

## 15. Running Tests

From the project root:

**Windows:**
```bat
.venv\Scripts\python.exe -m compileall app run_server.py tests
.venv\Scripts\python.exe -m unittest discover -s tests -v
node tests/test_practice_lock.js
```

**macOS / Linux:**
```bash
./.venv/bin/python -m compileall app run_server.py tests
./.venv/bin/python -m unittest discover -s tests -v
node tests/test_practice_lock.js
```

JavaScript regression files are standalone Node scripts; `package.json` defines CSS build scripts but no JavaScript test runner. To execute all JavaScript regression scripts from PowerShell:

```powershell
Get-ChildItem tests -Filter '*.js' | ForEach-Object {
  node $_.FullName
  if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
}
```

Node.js is needed for frontend regression tests and optional CSS rebuilding, not to run the application. For the authoritative reading order and technical references, see [`docs/README.md`](docs/README.md).

After starting the server, visit `/health`. A healthy server responds with:
```json
{"status": "ok"}
```

**Recommended pre-exam checklist:**
1. Compile and run the unit tests (above).
2. Start the server and verify `/health`.
3. Log in as admin and use test accounts/data; do not use real student records for a trial.
4. For a Code Exam, publish test questions, create/reorder/preview and publish a Paper, then configure COMMON with one Paper or RANDOM with a Paper pool.
5. Start the release and verify the student receives the assigned ordered questions. For RANDOM, repeat retrieval/relogin and confirm the same Paper remains assigned and the alternative pool is not visible.
6. Verify visible-only pretest, single-question and whole-exam submission, deadline/result behavior, and admin regrade. Test source unpublish/archive/delete and confirm historical Paper preview still works with a warning.
7. For a ZIP exam, place a sample file in `de-thi/`, configure the ZIP distribution mode, then submit a sample ZIP and verify its metadata/download in the admin dashboard.

These are manual verification steps, not results from an automated browser/LAN test. Paper distribution's browser, LAN and offline behavior must be verified separately before operational use.

---

## 16. Troubleshooting

### Windows: `Application Control policy has blocked this file`

This server no longer depends on FastAPI, Pydantic, or `_pydantic_core`. If the error still appears:

1. Stop the server and delete the old `.venv`:
   ```bat
   rmdir /s /q .venv
   ```
2. Re-run `setup_windows.bat` to create a fresh environment.
3. If Device Guard / App Control still blocks Python itself or Jinja2, do **not** disable the policy, rename DLLs, or run as Administrator to bypass it. Contact IT and request that your Python environment and required packages be approved.
4. If the package index is also blocked, ask IT to provide approved wheels.

### Port already in use

Find the conflicting process (see §9), stop it, or change the port via `CSS_PORT`.

### Server started but students cannot connect

- Make sure the firewall on the instructor's machine allows inbound TCP on port 8080 for the Private network.
- Share the correct **LAN IP** printed in the terminal — not `127.0.0.1`.
- If the machine has multiple network interfaces (Wi-Fi, VPN, Docker bridge), pick the IP on the same subnet as the student machines.

### Browser shows stale content after a code update

Stop all running server instances, then restart with the correct start script. Clearing the browser cache is a secondary step; the priority is ensuring the new server process is actually running.

### `file://` URLs do not work

Always access the server via its `http://` URL. Do not open template files directly in the browser.

---

## 17. Security Notes

- **Passwords**: Stored as `scrypt` hashes with per-user salts. Admins cannot read passwords — only reset them.
- **Sessions**: A random token is placed in an `HttpOnly`, `SameSite=Strict` cookie. Only the SHA-256 hash is stored on disk, so leaking the session file does not directly yield a usable token. Sessions expire after **12 hours**.
- **Login lockout**: Three consecutive failed attempts for the same account triggers a **15-minute lockout**.
- **Single active student session**: A student logging in from a second device revokes the previous session.
- **Origin header**: Not checked on POST endpoints (for Windows/WebView compatibility). Session validation and role checks are still enforced.
- **HTTP vs. HTTPS**: HTTP is unencrypted. Use TLS if you need to protect credentials and submissions on an untrusted LAN segment.
- **Monitoring scope**: The server records IP addresses, User-Agents, login events, exam start times, and submission metadata. It does **not** monitor the student's desktop, other applications, keystrokes, or screen.
- **Upload limit**: 50 MiB per request; ZIP archives are inspected but never extracted to disk.
- **Data files**: `data/` contains hashed passwords and personal data (names, IPs). Restrict OS-level file system permissions accordingly.
- **Single process**: Do not run multiple server instances against the same data directory. JSON atomic replacement avoids partial writes within one process but does not protect against concurrent processes.
- **Public internet (current limitation)**: The server is currently hardened for a trusted LAN. Before deploying to the public internet, CSRF protection must be added to all POST endpoints and per-IP rate limiting must be applied to upload endpoints. See the [Roadmap](#2-roadmap) for the planned work items.
