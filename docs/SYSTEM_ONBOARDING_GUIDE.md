# Hướng dẫn nhập môn Classroom Submission Server

Tài liệu này giúp thành viên mới hiểu luồng tổng thể và tìm đúng mã nguồn. Khi thay đổi hành vi, hãy kiểm tra source hiện tại và tài liệu chuyên biệt được liên kết. Đường dẫn source dưới đây tính từ thư mục gốc.

## A. Tổng quan dự án

ClassroomSubmissionServerSystem là ứng dụng web nội bộ để Giáo viên quản lý câu hỏi, Practice, Paper và kỳ thi; phân phối đề; nhận ZIP hoặc chấm bài Code; theo dõi phiên thi và xem kết quả. Một máy chủ trong mạng lớp học (LAN) phục vụ trình duyệt Teacher và Student. Mặc định server bind `0.0.0.0:8080` (`app/config.py`).

| Vai trò | Công việc chính |
|---|---|
| Teacher / Admin | Quản lý tài khoản, Question Bank, Practice eligibility, Paper, General Exam, phân phối/Start/End, Monitoring, submissions và kết quả. |
| Student | Đăng nhập, vào Exam được phân công, tải ZIP hoặc làm Code Exam; dùng Practice khi không bị khóa bởi attempt Official Exam đang hoạt động. |

Các tính năng: **General Exam** là cấu hình kỳ thi; **Paper Management** tạo bộ câu hỏi có revision; **ZIP Exam** phát file đề và nhận ZIP theo quota; **Code Exam** phát snapshot, cho sửa/chạy/nộp code và chấm; **Question Bank** là nguồn câu hỏi; **Practice** là luyện tập riêng; **Monitoring** tổng hợp presence, attempt và event history; **Account Management** quản lý Student accounts và session.

Ứng dụng dùng Python standard library cho HTTP server, Jinja2 để render HTML, JavaScript/CSS trong browser, JSON/JSONL cho phần lớn persistence và Java/Python toolchain cho code execution. `package.json` cung cấp Tailwind CSS build scripts; Node/npm không cần để chạy server nếu dùng CSS đã có sẵn (xem `README.md`).

```mermaid
flowchart LR
  T[Teacher browser] -->|HTML + HTTP API| H[app/main.py<br/>ThreadingHTTPServer]
  S[Student browser] -->|HTML + HTTP Polling/API| H
  H --> A[Business modules<br/>Exams, Papers, Practice]
  H --> C[Code Exam, Completion, Grading]
  H --> M[Security and Monitoring]
  A --> J[(data/*.json)]
  C --> J
  M --> J
  H --> F[(submissions/<br/>ZIP payloads)]
  H --> R[Java/Python runners]
  R --> C
  H --> V[templates/ + static/]
```

## B. Source code map

### Startup, configuration, persistence

| Path | Responsibility / relation | When to inspect |
|---|---|---|
| `setup_windows.bat`, `start_windows.bat` | Windows environment setup and launcher; follow README order. | Setup/startup issue. |
| `run_server.py` | Python entry point. | How server is launched. |
| `app/main.py` | HTTP routes, auth checks, template rendering and service orchestration. `main()` initializes storage and starts the deadline sweep. | Trace a page or API. |
| `app/config.py` | Root paths (`DATA_DIR`, `LOG_DIR`, `EXAM_DIR`, `UPLOAD_DIR`), bind host/port and upload limits. | Paths, networking, request limits. |
| `app/storage.py` | JSON defaults, initialization, read/write helpers, process lock and audit JSONL. | Persistence/concurrency changes. |

### Backend responsibilities

| Area | Modules | How they connect |
|---|---|---|
| Identity | `app/security.py`, `app/accounts.py`, `app/setup_admin.py`, `app/configure_admin.py` | Password/session helpers and account import parsing; routes in `main.py` enforce role. |
| Questions/Papers | `app/questions.py`, `app/papers.py` | Validate and persist Question and Paper records. General Exam uses Paper references to build Releases. |
| Exam lifecycle | `app/general_exams.py`, `app/exams.py` | General Exam, Release, assignment, Teacher/Student Start, timing and legacy internal helpers. |
| ZIP | `app/submissions.py` | Eligibility, quota, archive validation, payload persistence and submission metadata. |
| Code/grading | `app/code_exams.py`, `app/exam_completion.py`, `app/grading.py`, `app/code_runner.py`, `app/java_runner.py`, `app/windows_job.py` | Snapshots, Pretest/submit, server drafts, finalization, scoring and runner process lifecycle. |
| Practice | `app/practice.py` | Eligibility, safe catalog projection, Practice Lock, visible checks and progress. |
| Monitoring | `app/exam_monitoring.py`, `app/main.py::monitoring_snapshot()` | Event history/counters per Student + Release; monitoring snapshot joins current assignment and presence. |
| HTTP | `app/http.py` | Shared request/response helpers used by the main handler. |

### Browser interface

| Path | Responsibility / dependencies |
|---|---|
| `templates/base.html`, `login.html` | Shared page shell and login. |
| `templates/admin.html` | Teacher sections (Exam Management, Monitoring, accounts, submissions, results) and script bindings. |
| `templates/student.html`, `student-exam-cards.html`, `student-results.html` | Student home/Exam, exam cards and result review. |
| `templates/practice.html` | Practice DOM and element IDs consumed by Practice scripts. |
| `static/js/app.js` | Shared browser request/UI helpers. |
| `static/js/admin.js`, `exams.js`, `code-papers.js`, `code-results.js`, `questions.js` | Teacher Monitoring/accounts, General Exam, Paper, results and Question Bank. |
| `static/js/student.js`, `exam-entry.js`, `exam-telemetry.js` | Student shell, heartbeat/status, entry checks and telemetry. |
| `static/js/student-code.js`, `student-display.js`, `student-results.js` | Code workspace, shared exam display and result review. |
| `static/js/student-practice.js`, `practice-lock.js` | Practice catalog/editor/Run/Saved Work and access lock. |
| `static/css/` | Shared and feature-specific stylesheets; use the page-specific stylesheet where possible. |

### Data and tests

- `data/` contains runtime JSON stores. `app/storage.py::DEFAULTS` initializes missing stores. Runtime data is not a test fixture and should not be edited casually.
- Important files: `students.json`, `admins.json`, `sessions.json`, `settings.json`, `questions.json`, `papers.json`, `exams.json`, `code_exams.json`, `assignments.json`, `submissions.json`, `code_submissions.json`, `code_attempts.json`, `practice_progress.json`, `exam_monitoring.json`. Audit records append to `logs/audit.jsonl`.
- `submissions/` stores accepted ZIP payloads; `submissions.json` stores submission metadata/history. With `overwrite_previous`, an old payload can be removed while its metadata remains.
- `de-thi/` contains distributed exam prompt files (such as PDF); these are distinct from Student ZIP payloads.
- `tests/` contains Python unittest tests, standalone Node JavaScript regression scripts and fixtures. Fixtures are not runtime data.
- `assets/`, `tailwind.config.js`, `package.json` support CSS building; prebuilt CSS resides in `static/css/`.

Storage uses a process-local `RLock` and atomic replacement per file. It does not provide cross-process locking or crash-atomic multi-file transactions. Practice active-run reservations are process-local. See [Architecture](ARCHITECTURE.md#2-persistence-boundaries).

### Task → files → tests

| Task | Start with | Related tests |
|---|---|---|
| Paper/Release/Snapshot | `app/papers.py`, `app/general_exams.py`, `app/code_exams.py`, `static/js/code-papers.js`, `static/js/exams.js` | `tests/test_papers.py`, `test_paper_distribution.py`, `test_paper_builder_filters.js` |
| Student Start/deadline/Completion | `app/main.py`, `app/exams.py`, `app/general_exams.py`, `app/exam_completion.py`, `static/js/student.js`, `student-code.js` | `test_exam_completion.py`, `test_exam_start_monitoring.py`, `test_student_exam_ui.js` |
| ZIP upload/quota/download | `app/main.py`, `app/submissions.py`, `static/js/student.js`, `templates/student.html` | `test_student_zip_submission.js`, `test_core.py` |
| Code grading/regrade | `app/code_exams.py`, `app/grading.py`, runner modules, result UI | `test_code_api.py`, `test_grading.py`, `test_java_runner.py`, `test_reflection_judge.py` |
| Monitoring/telemetry | `app/main.py::monitoring_snapshot()`, `app/exam_monitoring.py`, `static/js/admin.js`, `student.js`, `exam-telemetry.js` | `test_exam_monitoring.py`, `test_exam_telemetry.js`, `test_monitor_history_modal.js` |
| Practice/Practice Lock | `app/practice.py`, `app/main.py::_practice_student()`, `static/js/student-practice.js`, `practice-lock.js` | `test_practice.py`, `test_practice_lock.py`, `test_practice_cards.js`, `test_practice_workspace.js` |
| Accounts/session | `app/accounts.py`, `app/security.py`, `app/main.py`, `static/js/admin.js` | `test_admin_account_import.js`, `test_core.py` |

Use `rg --files tests` for the current inventory; test files existing in the checkout do not mean they have passed.

## C. Core business concepts

### Question, Paper and revision

A **Question** is an item in the Question Bank with code/specification, status, revision and eligibility data. A **Paper** is an ordered set of Questions for a Code Exam. A schema-v2 Paper has a stable ID, current revision and status; update requests carry `expected_revision` so a stale browser cannot silently overwrite a newer save. Legacy Papers retain their older versioned representation and are read by explicit reference.

### General Exam, Release, Snapshot, Assignment and Attempt

- **General Exam** is the Teacher-managed exam configuration: title, participants, content type, timing and lifecycle.
- **Release** is one published distribution of that Exam, identified by `release_id`, with roster and per-Student allocation.
- **Snapshot** is frozen question/content data used by the released exam. It prevents later Question/Paper edits from changing an already distributed Code Exam.
- **Assignment** connects one Student to a Release and their specific Paper/Code snapshot or ZIP exam file.
- **Attempt** means a Student actually started and is working on that Assignment. It is not the same as the Assignment or a submission.
- **Submission** is content accepted by the server. ZIP can have multiple submission records under its quota; Code submission and grading records have a separate pipeline.

Example: General Exam “Midterm” creates Release R1. Student A receives Paper snapshot X and Student B receives Y, but both belong to R1 and share its official deadline.

### Scheduled window versus Student deadline

The Teacher configures `scheduled_start_at` and `scheduled_end_at` in Vietnam local time; the server stores UTC. The initial window must be at least 60 minutes. Publishing freezes the configured duration and allocation in a Release. Before distribution the General Exam owns the schedule; afterward the Release is authoritative.

Teacher Start is allowed only inside the scheduled window and records `official_started_at`. It opens participation but does not begin Students' clocks. At each Student's first successful Start, the server records `assignment.started_at` and calculates `assignment.ends_at = min(started_at + duration_minutes, scheduled_end_at)`. Late Students therefore receive their own duration unless the hard Scheduled End caps it. A repeated Start does not reset either timestamp.

`assignment.ends_at` is the only effective Student deadline used for countdown and attempt authorization. A valid individual adjustment changes that field only and cannot exceed Scheduled End. Extending Scheduled End does not extend existing Student deadlines. At Scheduled End, server reconciliation ends the Release and the existing Completion Engine handles started attempts; never-started Students do not receive artificial attempts. Startup reconciles overdue Releases before HTTP service begins, and the background sweep continues during operation.

### ZIP quota, accepted submission and completion

Choosing a local file is not an accepted submission. It becomes official only after `POST /api/student/submit` succeeds and the server writes the payload and metadata. Policy `once` allows one accepted file; `configurable` allows the configured number per Student + Release. A successful upload does not necessarily complete the attempt if quota/time remain. `overwrite_previous` may delete an earlier payload but keep its history record. Teacher End, Force Submit, expiry, finalization or quota exhaustion prevent another upload.

### Code Exam, Practice and monitoring

Code Exam uses Release snapshots and a separate draft/run/submit/grading path. Practice uses the current Question Bank, requires published + `practice_enabled` + valid practice revision, and runs visible checks only. Practice does not create an Official Exam Assignment. Practice Lock is per Student and follows current official-attempt/ZIP-eligibility rules.

Heartbeat/status updates presence and retrieves state. Code Exam behavioral telemetry is attempt-scoped. ZIP exams retain heartbeat, polling and deadlines but do not create fullscreen/focus/visibility violations. Monitoring signals are technical observations, not independent proof of misconduct.

## D. End-to-end workflows

### Flow 1 — Teacher distributes an Exam

1. Teacher opens Exam Management. `static/js/exams.js` loads/saves records through `/api/admin/exam-records`.
2. Teacher selects a published Paper and chooses Common or Random distribution. Common assigns the same Paper; Random chooses an eligible Paper for each Student while building the Release.
3. **Phát đề/Publish** calls `POST /api/admin/exam-records/{exam_id}/publish`. `app/main.py` invokes `general_exams.publish_exam()`, which constructs the Release and frozen allocations/snapshots.
4. The Release stores `release_id`, roster and allocations. Assignments link each Student to their specific Code snapshot/Paper or ZIP prompt file.
5. Later edits to Questions/Paper do not rewrite existing Release snapshots. An unavailable/revoked Paper can be warned about in the Exam configuration; creating a new Release requires a usable published Paper.
6. Publish is separate from Teacher Start; a published Student assignment is not yet a started attempt.

Relevant code: `static/js/exams.js`; `app/main.py` General Exam route; `app/general_exams.py::_build_release()`, `publish_exam()`, `_apply_release()`; `app/papers.py::resolve_paper_reference()`; `app/code_exams.py::create_paper_code_exam()`. See [Exam/Paper guide](EXAM_PAPER_GUIDE.md).

### Flow 2 — Teacher Start and Student Start

```mermaid
sequenceDiagram
  participant T as Teacher UI
  participant H as app/main.py
  participant G as general_exams.py
  participant D as JSON stores
  participant S as Student UI
  T->>H: POST /api/admin/exam-records/{id}/start
  H->>G: start_exam(exam_id,...)
  G->>D: Release official start + frozen duration; no shared Student deadline
  S->>H: POST /api/student/start
  H->>G: read timing; record Student start
  H->>D: assignment.started_at and assignment.ends_at
  S->>H: GET /api/student/status (poll)
  H-->>S: current state, effective deadline, remaining time
```

The Release schedule is the cutoff. Teacher Start records the official start inside that window. Student Start is a separate eligibility/attempt operation. `app/main.py` routes it through `general_exams.release_timing()`, `record_student_start()`, and `exams.start_exam()`. A valid individual time adjustment changes only that Student's effective `assignment.ends_at`, capped by Scheduled End; it does not change other Students' deadlines. Repeat Start/refresh restores the stored state, not a new allowance.

### Flow 3 — Student ZIP submission

1. The ZIP form in `templates/student.html` is handled by `static/js/student.js`, which sends multipart FormData to `POST /api/student/submit`.
2. The route checks Student authentication, extension and request size, then calls `submissions.accept_submission()`.
3. `zip_submission_eligibility()` and upload validation check assignment/release, started state, deadline, terminal status, quota and archive limits.
4. On acceptance, the physical ZIP is immediately written under `submissions/`; metadata is written to `data/submissions.json`. The response returns the submission and updated quota state.
5. If configurable quota remains and the attempt is otherwise eligible, the Student stays in the ZIP workspace and can submit again. `overwrite_previous` may remove prior payload bytes but retains historical metadata. Force Submit/Teacher End prevent future uploads; the server does not upload a file merely selected locally.
6. Teacher lists records via `GET /api/admin/submissions` and downloads through `/admin/submissions/{student_id}/{filename}`. ZIP submissions are not Code grader records.

### Flow 4 — Student Code Exam

1. The Student exam card and entry checks use `templates/student.html`, `static/js/exam-entry.js`, and `static/js/student.js`.
2. `GET /api/student/code-exam` calls `code_exams.get_student_code_exam()` to return assigned frozen questions.
3. `static/js/student-code.js` edits code and checkpoints drafts through `POST /api/student/code/draft`; server drafts are in `code_attempts.json`.
4. Pretest/Run uses `POST /api/student/code/run`; official single-question submission uses `/api/student/code/submit`; whole-Exam submission uses `/api/student/code/submit-exam`. `app/code_exams.py` calls runner/grading logic against the assigned snapshot.
5. Manual or deadline completion goes through `app/exam_completion.py`. Only started attempts are finalized; grading is synchronous in the relevant path, so a pending display alone does not imply background grading.
6. Student and Teacher result routes serialize persisted submissions. Student detail is gated by result visibility; Teacher regrade should use the frozen snapshot.

For payloads and permissions, see [Code Exam API](CODE_EXAM_API.md).

### Flow 5 — Teacher Monitoring

`static/js/student.js::heartbeat()` requests `GET /api/student/status` immediately, about every 10 seconds, and on focus/visibility triggers. Status also refreshes session presence and returns assignment, Release, remaining time, completion and ZIP eligibility. Countdown UI separately syncs at about 5 seconds and ticks locally each second.

Active Code attempts may send snapshots/events through `POST /api/student/telemetry` and `/api/student/telemetry/event`. The backend derives assignment/type and stores event history in `exam_monitoring.json`. ZIP does not create behavioral events, but still uses status/heartbeat. Teacher `admin.js::loadMonitor()` polls `GET /api/admin/monitor` every 5 seconds; event pages come from `/api/admin/monitor/events` when sequence advances. Refresh and reconnect re-fetch server state.

```mermaid
sequenceDiagram
  participant B as Student browser
  participant H as HTTP server
  participant P as JSON stores
  participant T as Teacher Monitoring
  B->>H: GET /api/student/status
  H->>P: read session, Release, Assignment, completion
  B->>H: POST telemetry event (active Code only)
  H->>P: append monitoring state
  T->>H: GET /api/admin/monitor (5 s)
  H->>P: combine presence, attempt and event summary
  H-->>T: monitoring snapshot
  T->>H: GET /api/admin/monitor/events?after_seq=...
```

The server deadline sweep is separate background work: `app/main.py::main()` wakes approximately every 2 seconds and calls `exam_completion.finalize_due_attempts()` sequentially. Synchronous grading can delay later attempts; this interval is not a strict finalization guarantee. See [polling table](ARCHITECTURE.md#46-http-polling-local-timers-and-server-work).

### Flow 6 — Student Practice

1. `GET /practice` requires a Student session and renders `templates/practice.html`.
2. `static/js/practice-lock.js` verifies access for UI; `app/main.py::_practice_student()` and `practice.require_practice_access()` enforce it server-side too.
3. `GET /api/student/practice/questions` returns eligible public question projections; `/api/student/practice/progress` returns that Student's progress.
4. `static/js/student-practice.js` loads and saves Practice editor work through question update/progress APIs. Practice code drafts are browser-side/localStorage, distinct from server-side Code Exam checkpoints.
5. Run calls `POST /api/student/practice/run`; `practice.run_practice()` validates access/revision and executes visible checks. Results are recorded in `practice_progress.json`.
6. Catalog/progress polling refreshes UI. Run reservation is process-local; persisted progress/result data is separate.

### Flow 7 — Paper Management

Teacher works in `static/js/code-papers.js` and Paper routes under `/api/admin/papers`. Draft schema-v2 Papers autosave with debounce and `expected_revision`; published v2 Papers require explicit save, retaining ID/status and advancing revision after validation. Revoke changes eligible published v2 Paper to draft. Legacy Paper behavior remains versioned and does not use the new revoke action.

General Exam retains its Paper references; Release contains frozen snapshots. Updating/revoking the source Paper does not rewrite existing snapshots. Unavailable Paper references can be warned about, and a new Release requires a usable published Paper. Paper Management hides Archive UI, though archive storage/API history exists.

### Flow 8 — Account management

Login is the HTML `POST /login` route in `app/main.py`. It verifies account credentials, applies lockout and creates a session via `app/security.py`; the cookie maps to a hashed key in `sessions.json`. `get_session()` and route role checks protect pages/APIs.

Teacher account UI loads `GET /api/admin/accounts`. Bulk account creation/import calls `POST /api/admin/accounts/import`; `app/accounts.py::parse_accounts()` validates lines, duplicate IDs are returned as duplicates, and successful records are written to `students.json`. Actions include activate/deactivate, password reset and unlock login. Deactivation/password reset revoke affected Student sessions. The current route set uses import rather than a single-account create endpoint.

## E. Data and state reference

| Store | Purpose and common references |
|---|---|
| `settings.json` | Global configuration/legacy compatibility, participants and current release pointer/state. |
| `exams.json` | General Exam and its Release metadata: release ID, roster/allocation, timing and participation markers. |
| `assignments.json` | Current Assignment by Student: `release_id`, allocated snapshot/Paper or `exam_file`, `started_at`, effective `ends_at`, status and terminal markers. |
| `papers.json`, `questions.json`, `code_exams.json` | Authoring and frozen Code content records. |
| `submissions.json` + `submissions/` | ZIP metadata/history plus actual accepted payload files. |
| `code_attempts.json`, `code_submissions.json`, `code_runs.json` | Code checkpoints/attempts, official submission/grading records and run history. |
| `practice_progress.json` | Student Practice result/progress. |
| `exam_monitoring.json` | Event counters/history scoped to Student and Release. |
| `students.json`, `admins.json`, `sessions.json`, `login_attempts.json` | Accounts, sessions and login throttling. |
| `logs/audit.jsonl` | Append-only audit events. |

IDs have separate meanings: Exam ID identifies configuration; Release ID identifies one distribution and shared timing; Assignment links a Student to that Release; snapshot ID identifies frozen content; submission ID identifies an accepted record; attempt state/timestamps identify actual participation. Follow these references rather than inferring identity from filenames.

Server persistence is authoritative for deadlines and authorization. Browser countdowns, local drafts, recovery cache and tab hints are presentation/recovery aids. Writes are per-file atomic, not cross-file transactional. See [Known Issues](KNOWN_ISSUES.md).

## F. HTTP communication and realtime baseline

HTTP remains the command, content, and authoritative-snapshot channel. A dedicated same-process WebSocket listener sends small authenticated invalidations; recipients refetch through existing HTTP APIs. Adaptive polling keeps periodic reconciliation active while the socket is healthy and after it disconnects. Keep these mechanisms distinct:

1. **HTTP Polling:** browser sends requests periodically for current server state.
2. **WebSocket invalidation:** tells a role-authorized Teacher or the assigned Student that state may have changed; it contains no exam content and is not authoritative.
3. **Local UI timer:** JavaScript animates a countdown between polls; it does not authorize work or change the server deadline.
4. **Server background sweep:** Python checks due attempts independently of browser requests.

| Consumer | Endpoint/trigger | Interval | Authority and recovery |
|---|---|---:|---|
| `student.js::heartbeat()` | Shared `GET /api/student/status`; immediate, focus/visibility | ~10 s heartbeat + events | Updates HTTP session `last_seen`; socket state does not change Online/Offline. |
| Student status/countdown | Same single-flight status resource, including Code Exam and Practice Lock | ~5 s for official attempt; ~10 s on shell/Practice; local countdown tick remains 1 s | Server assignment, effective `assignment.ends_at`, completion and Practice Lock; event, focus, reconnect or page reload forces HTTP reconciliation. Successful event sync resets that resource's next periodic poll. |
| Code draft checkpoint | `POST /api/student/code/draft` | ~5 s and editor debounce | Server-accepted draft in `code_attempts.json`. |
| `admin.js::loadMonitor()` | `GET /api/admin/monitor`; `GET /api/admin/monitor/events` when sequence advances; `monitoring_changed` invalidations | ~5 s periodic reconciliation, reset after successful invalidation sync | Current assignments, 45-second `last_seen` presence, quota and event summary. Event API remains sequence/cursor-triggered. |
| Practice catalog | questions + progress endpoints | ~15 s while visible | Server catalog/progress; page refresh fetches again. |
| Practice run status | `GET /api/student/practice/questions/{id}/run-status` | ~1 s during active run; slower retry after errors | Process-local run reservation; persisted progress is separate. |
| Completion sweep | `main()` → `finalize_due_attempts()` | wakes ~2 s; sequential processing | Server deadline; actual completion can be later, especially during sync grading. |

The default WebSocket port is `8765`; `CSS_WS_HOST`, `CSS_WS_PORT`, `CSS_WS_ALLOWED_ORIGINS`, and `CSS_WS_MAX_CONNECTIONS` configure the listener. It reuses HTTPS TLS configuration and the page Origin allowlist also determines the exact WebSocket `connect-src` CSP hosts. Firewall must allow both HTTP and WebSocket ports on the trusted LAN. Missing listener availability is logged and does not stop HTTP. Disconnection means unsent editor changes/events/uploads have not reached the server; reconnect forces HTTP reconciliation. The implementation details are in [Architecture](ARCHITECTURE.md) and deployment settings in [README](../README.md#12-network--tls).

## G. Developer navigation and safe modification

To trace a feature:

1. Search the template for the form/button/DOM ID (`Ctrl+Shift+F` in VS Code or `rg`).
2. Find its event handler and `fetch()`/`cssRequest()` in `static/js/`.
3. Find the HTTP method/path in `app/main.py`; read authentication, validation and error response.
4. Follow the service call into its owning module.
5. Find `read_json`/`write_json` calls and fields changed. Decide whether that data is authoritative or only UI/cache.
6. Search callers of shared helpers and the focused tests before editing.
7. Run relevant regression tests, then expand to nearby contracts if shared logic changed.

Example: ZIP upload trace is template form → `student.js` → `POST /api/student/submit` in `main.py` → `submissions.accept_submission()` → payload under `submissions/` and metadata in `submissions.json` → response updates workspace/quota UI.

Python tests use `unittest`: `python -m unittest discover -s tests -v` (use the project virtual environment as described by README). JavaScript regression files are standalone Node scripts, e.g. `node tests/test_practice_lock.js`; npm does not define a JS test runner. README documents the PowerShell loop to run all JS tests. Runner tests also need the configured JDK/Python toolchains. `package.json` does not define `npm test`.

Before changing files, inspect `git status` and applicable `AGENTS.md`; preserve unrelated work. Agree on interfaces when parallel tasks touch the same route, frontend binding or JSON contract. The key shared modules with broad impact are `app/main.py`, `app/storage.py`, `app/general_exams.py`, `app/exam_completion.py`, `app/submissions.py`, `static/js/student.js` and `static/js/admin.js`. This is a dependency guide, not an ownership assignment.

## H. Further reading

### Recommended order

1. [README](../README.md) — setup, startup, initial configuration and test commands.
2. [Root CONTEXT](../CONTEXT.md) — short handoff and high-risk contracts.
3. [Project Context](PROJECT_CONTEXT.md) — roles, product areas and Practice/Official boundary.
4. [Architecture](ARCHITECTURE.md) — data flow, polling, persistence and runtime constraints.
5. Specialist references: [Exam/Paper Guide](EXAM_PAPER_GUIDE.md), [Exam Distribution Code Guide](EXAM_DISTRIBUTION_CODE_GUIDE.md), [Code Exam API](CODE_EXAM_API.md).
6. [Decisions](DECISIONS.md) and [Known Issues](KNOWN_ISSUES.md) — approved policies versus current limits.
7. [Codebase Architecture](codebase-architecture/codebase-architecture.md) — deeper module/file navigation.

### Current, historical and future references

- **Current implementation:** README, CONTEXT, PROJECT_CONTEXT, ARCHITECTURE, specialist guides and KNOWN_ISSUES. Source at current HEAD remains the final authority.
- **Owner decisions:** DECISIONS.md separates approved requirements from source observations.
- **Historical reports:** telemetry audit, merge audits/contracts/handoffs and `docs/archieve/` describe earlier snapshots; do not treat them as current behavior if source differs.
- **Legacy baseline:** `SPECIFICATION.md` is a historical baseline, not the full current contract.
- **Current realtime implementation:** same-process WebSocket invalidations and adaptive HTTP reconciliation are described in [Architecture](ARCHITECTURE.md#46-http-polling-websocket-invalidation-local-timers-and-server-work). This is an invalidation channel, not a replacement for HTTP APIs.

See [docs/README.md](README.md) for the documentation index and ownership/reading guidance.
