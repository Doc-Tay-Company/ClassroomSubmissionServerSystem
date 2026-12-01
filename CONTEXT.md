# Project Context

## Paper Management

- Paper Management lives in static/js/code-papers.js; lifecycle, validation, and persistence live in app/papers.py, with routes in app/main.py.
- Schema-v2 Papers use a stable ID and optimistic revision checks (expected_revision). Draft edits are debounced to the server and kept in a local recovery cache after failures. Published schema-v2 Papers require explicit Save Changes; updates retain the ID and published status and validate the complete question selection.
- Revoke applies only to Published schema-v2 Papers and changes published to draft. Legacy versioned Papers keep their existing behavior and cannot use the revoke action.
- Published table rows open Preview; Draft rows open Edit. Archive APIs and historical data remain supported, but Paper Management does not expose Archive buttons.
- General Exam references are retained after revocation. The existing unavailable-Paper warning applies; creating a new Release still requires Published Papers.
- Exam Releases use frozen Code Exam snapshots. Editing or revoking a source Paper does not rewrite existing Release snapshots or student attempts. A distributed, not-yet-started Exam retains its snapshot until the normal supported Exam update/release flow rebuilds it.
- Relevant tests: tests/test_papers.py, tests/test_paper_distribution.py, tests/test_paper_builder_filters.js. See docs/EXAM_PAPER_GUIDE.md for API and lifecycle details.

## Operational constraints

- Runtime JSON files are under data/; do not treat them as source or overwrite them casually.
- Do not stage or commit runtime data as part of source changes.

## Student account creation

- Bulk account import captures the form reference before awaiting /api/admin/accounts/import, so form reset remains valid after the request resolves. A successful import reports created and duplicate counts and refreshes the account list; a refresh failure is reported separately from account creation. Failed create requests retain the form and are not retried automatically. See static/js/admin.js and tests/test_admin_account_import.js.

## Official Exam timing and submissions

- Scheduled Exam window uses `scheduled_start_at` / `scheduled_end_at`; schedule inputs and displays use `Asia/Ho_Chi_Minh`, while stored timestamps are UTC. Before Release distribution the General Exam owns the schedule; afterward the Release is authoritative. A Release freezes `duration_minutes` and Teacher Start records `official_started_at` only; there is no shared Student deadline.
- First successful Student Start records `assignment.started_at` and sets `assignment.ends_at = min(started_at + release.duration_minutes, release.scheduled_end_at)`. This effective assignment deadline is authoritative for countdowns and operations. Schedule extensions do not change existing Student deadlines. Explicit eligible time adjustments may change only that Student's `ends_at` and are capped at Scheduled End. See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) and [docs/EXAM_DISTRIBUTION_CODE_GUIDE.md](docs/EXAM_DISTRIBUTION_CODE_GUIDE.md).
- Teacher Start is permitted only inside the scheduled window. After Start, Scheduled Start is fixed and Scheduled End can only be extended, before its prior cutoff; ended Releases cannot reopen. At Scheduled End, server reconciliation ends the Release and the existing Completion Engine finalizes eligible started Code attempts. Never-started Students receive no synthetic attempts or submissions. Startup reconciles overdue Releases before serving requests; the periodic server sweep continues independently of WebSocket.
- ZIP and Code Exam submissions have separate lifecycles. POST /api/student/submit validates and immediately persists accepted ZIPs. Configurable quota is per Student + Release; a prior ZIP upload does not end the attempt while quota/time remain. overwrite_previous may remove an earlier payload but retain metadata. See [docs/CODE_EXAM_API.md](docs/CODE_EXAM_API.md#zip-boundary-and-storage-notes).
- Code Exam completion uses server-accepted drafts and the existing finalization/grading pipeline; never-started Students do not receive synthetic attempts or submissions. Teacher End/Force Submit terminate the applicable attempt or Release.
- HTTP remains authoritative for all business operations and snapshots. The same process also hosts a dedicated `websockets==15.0.1` listener on `CSS_WS_HOST`/`CSS_WS_PORT` (default `8765`) for authenticated invalidations only. Teacher Monitoring and the assigned Student refetch HTTP status after events; periodic adaptive polling continues while connected and disconnected. Student HTTP `last_seen` and the 45-second presence rule remain independent of socket connection state. See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md#46-http-polling-websocket-invalidation-local-timers-and-server-work).
- WebSocket auth validates the session cookie, current account status, role, and exact page Origin; CSP `connect-src` is derived from the allowlist. TLS uses the existing certificate settings. If the listener fails, HTTP continues. This is single-process only; event messages are transient and reconnect/polling reconcile state.
- `student.js` heartbeat remains every 10 seconds; the shared `/api/student/status` resource is single-flight across Student shell/Code Exam and synchronizes active exam countdowns on a 5-second adaptive interval. Local countdown ticks, Code draft checkpoints, Practice Run polling, and the server completion sweep remain separate.
- JSON synchronization is process-local and per-file atomic, not cross-file crash-atomic.
- Start new work with [docs/README.md](docs/README.md) for the recommended reading order. This file is a quick pointer, not a substitute for specialist references or current source verification.
