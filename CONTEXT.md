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

- Supported General Exam Teacher Start freezes official_started_at, official_deadline, and duration_minutes in the Release. Student Start records the actual assignment.started_at and initializes assignment.ends_at from the shared deadline; a late Student gets only remaining time. Authorized adjustments change only that Student's effective assignment deadline. See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) and [docs/EXAM_DISTRIBUTION_CODE_GUIDE.md](docs/EXAM_DISTRIBUTION_CODE_GUIDE.md).
- ZIP and Code Exam submissions have separate lifecycles. POST /api/student/submit validates and immediately persists accepted ZIPs. Configurable quota is per Student + Release; a prior ZIP upload does not end the attempt while quota/time remain. overwrite_previous may remove an earlier payload but retain metadata. See [docs/CODE_EXAM_API.md](docs/CODE_EXAM_API.md#zip-boundary-and-storage-notes).
- Code Exam completion uses server-accepted drafts and the existing finalization/grading pipeline; never-started Students do not receive synthetic attempts or submissions. Teacher End/Force Submit terminate the applicable attempt or Release.
- Student and Teacher refresh by HTTP polling; intervals, event triggers, and the server-side deadline sweep are listed in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md#46-http-polling-local-timers-and-server-work). JSON synchronization is process-local and per-file atomic, not cross-file crash-atomic.
- Start new work with [docs/README.md](docs/README.md) for the recommended reading order. This file is a quick pointer, not a substitute for specialist references or current source verification.
