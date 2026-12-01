# Kiến trúc hiện tại

> Source-checked on 2026-11-29 for the workflows described here. This is an implementation map, not a test, capacity, security, or deployment certification. See [documentation index](README.md) for reading order, current references, and historical reports.

## 1. Thành phần

| Lớp | Trách nhiệm |
|---|---|
| `run_server.py` → `app.main.main()` | Entry point; `Handler` dispatch HTTP routes, auth, templates và responses. |
| `app/config.py`, `app/storage.py` | Paths/host/port; JSON/JSONL, atomic file replacement, process-local lock. |
| `app/security.py` | Session cookie, token hashing, role checks, last_seen, logout. |
| `app/accounts.py`, `app/setup_admin.py`, `app/configure_admin.py` | Account import and administrator setup flows. |
| `app/questions.py`, `static/js/questions.js` | Question schema/lifecycle/revisions; Teacher editor/import/export/validation. |
| `app/practice.py`, `static/js/student-practice.js` | Eligibility, safe Student projection, catalog/progress, visible-only Practice Run. |
| `app/papers.py`, `static/js/code-papers.js` | Independent Paper schema v2, legacy reference resolution, Paper CRUD/preview. |
| `app/general_exams.py`, `static/js/exams.js` | Exam configuration, Common/Random paper selection, release, assignment, lifecycle. |
| `app/exams.py` | File Exam distribution/assignment and legacy/global exam session behavior. |
| `app/code_exams.py` | Release-scoped Code Exam snapshots, Student access, Pretest, Submit, grading/regrade. |
| `app/exam_completion.py` | Server-side code draft checkpoints, manual/automatic attempt finalization, results summary. |
| `app/exam_monitoring.py`, `static/js/exam-telemetry.js`, `static/js/exam-entry.js`, `static/js/practice-lock.js` | Active-attempt telemetry snapshots/events, Student entry/fullscreen gates, Practice lock. |
| `app/code_runner.py`, `app/java_runner.py`, `app/grading.py`, `app/windows_job.py` | STDIO/Reflection execution, result validation/aggregation and Windows process controls. |
| Templates/static JS | Jinja-rendered pages and browser requests/polling/editor state. |

## 2. Persistence boundaries

| File/group | Nội dung |
|---|---|
| `questions.json` | Question Bank content, lifecycle, server-managed validation/revision data. |
| `practice_progress.json` | Student-keyed Practice progress/result/current attempt; editor source drafts live in browser storage. |
| `papers.json` | Independent schema v2 Papers plus retained legacy versioned records. |
| `exams.json` | General Exam configuration and Release snapshots, including `scheduled_start_at`, `scheduled_end_at`, `official_started_at`, frozen `duration_minutes`, roster/start markers and Paper/file allocation. `official_deadline` may remain on historical records but is not used to calculate new Student deadlines. |
| `code_exams.json` | Code Exam records and release-scoped question snapshots. |
| `code_attempts.json` | Server-received code drafts and code-exam finalization state. |
| `assignments.json` | Student release/Paper/file assignment, actual `started_at`, effective `ends_at`, status and terminal markers. `ends_at` can differ from the Release deadline after an authorized time adjustment. |
| `code_submissions.json`, `submissions.json` | Code result/submission records and uploaded file metadata/payload relationship. |
| `sessions.json` | Session entries keyed by token hash, presence fields and current active-attempt telemetry snapshot. |
| `exam_monitoring.json` | Per-Student/per-release event history, counters, and sequence numbers. |

Optional fields differ across legacy and current shapes. Never reinterpret historical content from current Question/Paper state or flatten legacy records.

## 3. Data flows

### Question → Practice

```mermaid
flowchart LR
  TE[Teacher Question Editor] -->|JSON / form| API[Question API]
  API --> QV[questions._validate_question]
  QV --> Q[(questions.json)]
  Q --> EL[Practice eligibility + safe projection]
  EL --> ST[Student Library]
  ST -->|revision, attempt, source| PR[practice.run_practice]
  PR -->|visible_only| RUN[shared Runner]
  RUN --> RES[normalized visible result]
  RES --> PP[(practice_progress.json)]
```

### Paper → Exam Release → Student

```mermaid
flowchart LR
  QB[(Question Bank)] --> P[Independent Paper]
  P --> EC[Exam config]
  EC -->|Publish / build release| R[Release snapshots + Student choices]
  R --> A[(assignments.json)]
  R --> C[(code_exams.json snapshots)]
  T[Teacher Start] --> R
  S[Student Start] --> A
  A --> W[Student Exam access]
  W --> PRE[Pretest]
  W --> SUB[Official Submit]
  SUB --> G[full grading]
  G --> RG[regrade using intended release spec]
```

## 4. Detailed execution paths

### 4.1 Question create/import/validate/persist
1. `static/js/questions.js::importSpec()` parses JSON client-side, removes fields in `SERVER_OWNED`, then loads editable draft state. `exportSpec()` exports editor payload; this does not mean every server field is import-owned.
2. `POST /api/admin/questions` and update routes in `app/main.py` call `app/questions.py::_validate_question()`. Backend validates allowed language/grading modes, types, execution config, nested checks/tests and sizes.
3. `create_question()` initializes server-owned lifecycle/revision metadata and writes to `questions.json`; update/publish paths enforce current state/revision. Candidate validation/publish uses code-exam sample validation routes.

### 4.2 Practice Question → Run → progress
- Student routes: GET `/api/student/practice/questions`, question detail, progress and run-status; POST `/api/student/practice/run`; update/delete progress routes in `app/main.py`.
- `is_practice_eligible()` requires published, enabled and valid `practice_revision`; `practice_public_projection()` allowlists Student-visible fields.
- `run_practice()` validates current revision/attempt, protects mutation under storage transaction, guards duplicate active Run, calls `execute_question(..., visible_only=True, workspace_parent=...)` and persists progress/result.
- `student-practice.js` stores source drafts locally; server progress and result are separate from source autosave.

### 4.3 Paper → Release snapshot
- Paper APIs are under `/api/admin/papers`; service in `app/papers.py`. Schema v2 uses independent Paper ID/revision/status. Legacy `paper_id` + explicit `paper_version_id` remain supported.
- `resolve_paper_reference()` resolves new `{paper_id}` vs explicit legacy pair; it never guesses a version ID.
- `static/js/exams.js` sends Code distribution mode and Paper refs. Draft/distributed-before-activity editor supports Common/Random selection; Common requires one Paper, Random selects from an eligible pool.
- `general_exams._build_release()` creates persisted release selection/snapshot data; `_apply_release()` applies pre-start assignment map at Teacher Start. Pre-start updates synchronize relevant assignment state. `expected_revision` protects stale writes; Student activity blocks edits that could rewrite history.
- Release-scoped code exams retain question snapshots. Paper changes affect later release only; Paper-release regrade rejects `use_latest_spec`.

### 4.4 Scheduled Release timing and Student Start → Pretest → Submit → Grading
1. Schedule input/display uses `Asia/Ho_Chi_Minh`; `general_exams._parse_schedule_time()` normalizes persisted values to UTC. Initial windows must be at least 60 minutes; no maximum window is enforced.
2. Publish creates the Release and freezes its duration/allocation. Before distribution, the General Exam owns schedule fields; after distribution, the Release copy is authoritative. Schedule-only edits use `/api/admin/exam-records/{id}/schedule` or the controlled General Exam update path and do not rebuild roster/Paper/Code snapshots.
3. Teacher Start (`general_exams.start_exam()`) is accepted only when `scheduled_start_at <= server_now < scheduled_end_at`. It records `official_started_at`; it does not establish a shared Student deadline.
4. Student shell `student.js` POSTs `/api/student/start`; `app/main.py` reads Release timing and calls `exams.start_exam()`. First Start persists actual `assignment.started_at` and `assignment.ends_at = min(started_at + release.duration_minutes, release.scheduled_end_at)`. Start at/after Scheduled End is rejected. Repeated Start does not reset timestamps.
5. A valid individual adjustment changes only that Student's `assignment.ends_at`, capped at Scheduled End. Extending Scheduled End never extends existing assignments automatically. Countdown, protected operations and Completion use `ends_at`.
6. `student-code.js` loads `GET /api/student/code-exam`; `_active_context()` rechecks Release, Assignment, deadline and state. Pretest follows `allow_pretest`; official submission uses the Release snapshot and persists `code_submissions.json`. ZIP uses `/api/student/exam` and `/api/student/submit` with its quota lifecycle.
7. At Scheduled End, server reconciliation ends a Release even if Teacher never started it. `ended_at` records the effective cutoff and `ended_processed_at` the processing time. The existing Completion Engine finalizes eligible started attempts; never-started Students get no synthetic attempt/submission. Startup performs reconciliation before serving HTTP; the existing background sweep continues it periodically. Teacher End remains an earlier terminal transition.

For schedule, Release timing and participation fields, `general_exams.py::start_exam()`, `release_timing()`, `record_student_start()`, and `reconcile_scheduled_ends()` are authoritative. Legacy Releases without schedule fields retain compatibility behavior where supported; new Releases cannot be published without valid schedule fields. Individual adjustments and schedule extensions preserve the effective-deadline contract.

### 4.5 ZIP submission lifecycle
`POST /api/student/submit` calls `submissions.accept_submission()`. It validates the ZIP and active Release/assignment/deadline/quota before immediately writing the accepted payload under `submissions/` and recording metadata in `submissions.json`. `once` allows one accepted submission; `configurable` allows up to `max_submissions` for that Student + Release. A successful upload is not necessarily terminal: while quota and time remain, the Student can upload again and the workspace/Practice Lock remain eligible. `overwrite_previous` may remove the prior payload while retaining its history metadata. Force Submit and Teacher End terminate further uploads; the server never uploads a file merely selected in a browser. ZIP uploads are not Code Exam grading records. See [Code Exam and Exam Paper API](CODE_EXAM_API.md#zip-boundary-and-storage-notes) and [Known Issues](KNOWN_ISSUES.md).

### 4.6 HTTP polling, WebSocket invalidation, local timers, and server work
Business commands, content, uploads, and authoritative snapshots remain HTTP request/response. The dedicated same-process WebSocket listener sends only role/Student-scoped invalidation messages; clients then refetch HTTP state. Per-resource adaptive synchronization is single-flight, coalesces notifications arriving in-flight, discards stale pre-notification responses, and keeps periodic HTTP reconciliation active. Local one-second timers animate displays; they do not authorize attempts. Server state and deadlines remain authoritative.

| Frontend consumer | Endpoint / trigger | Interval | Conditions | Server-authoritative state | Recovery |
|---|---|---:|---|---|---|
| `student.js::heartbeat()` | Shared `GET /api/student/status` resource; immediate, focus and visible-tab events | 10 s presence heartbeat, independent of the resource reconciliation timer | Student shell loaded; status request is single-flight across Student shell and Code Exam | Session, assignment/release, attempt activity, effective `ends_at`, completion, published exams | Repeats on interval/focus; reconnect/visibility triggers authoritative resync. |
| `exam-telemetry.js` via `student.js` | `POST /api/student/telemetry` snapshot; `POST /api/student/telemetry/event` on supported focus/visibility/precheck events | Snapshot follows active heartbeat (~10 s); event requests are event-driven | Only active Code Exam attempt; ZIP is excluded | Backend derives the active assignment/release and ignores ZIP behavioral events | Event IDs are retained for retry on transient failures; inactive-attempt response ends delivery. Server filters by active attempt and Release. |
| Student file-exam countdown (`student.js`) | Shared `GET /api/student/status`; `POST /api/student/finalize` at displayed expiry | 5 s adaptive status reconciliation; UI tick remains local 1 s | File-exam countdown present | Effective assignment deadline and ZIP eligibility | Resyncs after refresh/reconnect; finalizer re-evaluates state but does not grade a ZIP. Upload authorization independently rejects late operations. |
| `student-code.js` | Shared `GET /api/student/status`; UI tick local | 5 s adaptive status reconciliation / 1 s display | Active Code Exam workspace | Release/attempt, read-only and remaining-time state | Initial sync on load and authoritative resync after WebSocket invalidation, reconnect, reload or re-login. Draft checkpoint timer remains separate. |
| `student-code.js::checkpointDrafts()` | `POST /api/student/code/draft`; also editor debounce | 5 s periodic; local debounce then ~1 s checkpoint | Code workspace has editable drafts and deadline remains open | Server-accepted draft and deadline eligibility | Browser-local draft can repopulate the editor; retry is best-effort and unsent changes are not server submissions. |
| `admin.js::loadMonitor()` | `GET /api/admin/monitor`; `GET /api/admin/monitor/events` when the event sequence advances; WebSocket `monitoring_changed` invalidation | 5 s adaptive snapshot reconciliation; history remains cursor-triggered | Teacher Monitoring DOM is present | Release, assignments, attempt state, ZIP quota, remaining time, telemetry summary and event cursor | Notification triggers HTTP refetch; polling continues while connected and after disconnect; Event History continues from its persisted-in-page cursor. |
| `student-practice.js` Practice Lock | `GET /api/student/status`; WebSocket Student invalidations | 10 s status reconciliation plus invalidations | Practice page is open | Server `practice_locked` and active assignment state | Polling continues without WebSocket; failed checks keep access locked until verified. |
| `student-practice.js::pollCatalogChanges()` | `GET /api/student/practice/questions` and `/progress` | 15 s | Practice page visible and polling not stopped; refresh requests can trigger immediately | Catalog token and Student progress | Visibility pause/resume and automatic retry; local code drafts remain browser-side. |
| `student-practice.js::refreshRunStatus()` | `GET /api/student/practice/questions/{question_id}/run-status` | 1 s while Run active; 3 s after request error | A Practice Run is active or status is unknown | Process-local active-run reservation and persisted attempt/result | Repeated status requests; after completion the catalog/progress refreshes. Active run state itself is not durable across server restart. |
| `student-results.js` | Page reload while result response marks grading pending | 5 s | Result review is pending | Persisted grading/submission state | Reloads from authenticated result route; no in-memory-only result contract. |

Separately, `app.main.main()` starts a daemon deadline sweep that wakes about every 2 s and processes due attempts sequentially. That is server background work, not an HTTP poll or a strict completion-time guarantee; synchronous grading can delay later attempts (see [Known Issues](KNOWN_ISSUES.md)). The sweep publishes a completion invalidation only after a newly finalized attempt is observed.

The WebSocket listener uses `websockets==15.0.1` on `CSS_WS_HOST`/`CSS_WS_PORT` (default same bind host and port 8765). It authenticates the session cookie without updating `last_seen`, checks role/account status, validates exact configured page Origins, and sends no exam content. `CSS_WS_ALLOWED_ORIGINS` controls both the listener Origin allowlist and the exact CSP `connect-src` hosts. It is TLS-wrapped when `CSS_TLS_CERT` and `CSS_TLS_KEY` are configured. HTTP stays available if the listener fails; see [README Network & TLS](../README.md#12-network--tls).

### 4.7 Student heartbeat → telemetry → Teacher Monitoring
- `student.js::heartbeat()` runs immediately and every 10s, requesting the shared single-flight `GET /api/student/status` resource; active attempts send telemetry snapshots. Focus/blur/visibility events may submit attempt events through `exam-telemetry.js`. The independent active-exam status reconciliation may run every 5s, so the shared status resource can also serve a heartbeat call without duplicate requests.
- `updateTabs()` tracks recent page IDs in origin-scoped `localStorage["css-exam-tabs"]`; it cannot inventory every browser tab.
- Student telemetry is accepted only for an active attempt and carries a release identity. `POST /api/student/telemetry/event` records supported event types in `exam_monitoring.json`, deduplicated by event ID and sequenced per Student/release.
- `monitoring_snapshot()` combines current session, assignment and submission data with active-attempt event counters/history cursor. `admin.js` polls `GET /api/admin/monitor` every 5s and retrieves event pages when the sequence advances.
- Student entry supports the tab precheck and fullscreen gate; Practice pages enforce a per-Student active-exam lock. Presence/session freshness remains distinct from attempt-scoped monitoring.

Implementation details and remaining limitations are in [Known Issues](KNOWN_ISSUES.md). The [Telemetry Audit](TELEMETRY_ARCHITECTURE_AUDIT.md) is a historical pre-implementation report.

## 5. Authentication and persistence

`security.get_session()` validates cookie by hashing token to lookup key in `sessions.json`, enforces expiration and updates `last_seen`. Login revokes prior Student session for same ID; logout removes current session.

`storage.py` offers atomic replacement per file and a process-local reentrant lock; `transaction()` only protects call sequences that participate. It is not a multi-process lock or multi-file atomic commit. Inspect each workflow's lock boundary before making concurrency claims. Runtime JSON is operational data, not disposable fixtures.

## 6. Shared Runner / Grader

- `code_runner.run_stdio()`: Java/Python STDIO, separate tests, supports `visible_only` and `workspace_parent`.
- `java_runner.run_reflection_judge()`: Reflection request/spec validation, compile and judge protocol.
- `code_exams.execute_question()` chooses execution mode. Practice invokes it visible-only; Official grading uses full configured checks.
- `grading.py` validates and aggregates results, rather than running student processes.
- Windows Job Objects provide process/resource lifecycle controls; do not treat them alone as proof of filesystem/network sandbox isolation.

## 7. Navigation and verification

Key tests: `test_practice.py`, `test_practice_workspace.js`, `test_question_concurrency.py`, `test_papers.py`, `test_paper_distribution.py`, `test_exam_selector.js`, `test_code_api.py`, `test_grading.py`, `test_java_runner.py`, `test_reflection_judge.py`, `test_core.py`. Check `rg --files tests` for current inventory. This documentation task did not run tests.

## 8. Verification scope and future proposals

Attempt-scoped telemetry, persistent event history, tab precheck, fullscreen entry gate, Practice lock and server-side code-exam completion are present in the current source. Their presence does not certify browser acceptance, production readiness, or a particular deployment. Proposals not implemented remain out of scope unless separately authorized; see [Exam Monitoring implementation plan](EXAM_MONITORING_IMPLEMENTATION_PLAN.md) and [Known Issues](KNOWN_ISSUES.md).
