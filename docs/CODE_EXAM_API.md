# Code Exam and Exam Paper API

This document describes the routes currently dispatched by `app/main.py` and
the Paper/release behavior implemented by `app/papers.py`,
`app/general_exams.py`, and `app/code_exams.py`. Responses are JSON. Admin
routes require an admin session; student routes require a student session.

## Paper management (admin)

| Method | Route | Result |
|---|---|---|
| `GET` | `/api/admin/papers` | `{"papers":[...]}` summaries, including metadata, status/revision, source status and warnings. |
| `POST` | `/api/admin/papers` | Legacy schema-v1 Paper creation route. Existing clients/data remain supported. |
| `POST` | `/api/admin/papers/independent` | Create a schema-v2 independent Paper draft; accepts `title`, optional `metadata`, ordered `question_ids` (including an empty list for an incomplete draft), and optional `question_limit` / `question_filters`. Returns `201` and `{"ok":true,"paper":...}`. |
| `GET` | `/api/admin/papers/{paper_id}` | Current Paper data, legacy version data when applicable, and teacher-side source warnings. |
| `PUT` | `/api/admin/papers/{paper_id}` | Update current Paper fields `title`, `metadata`, ordered `question_ids`, optional `question_limit` / `question_filters`, and required `expected_revision`; returns the updated Paper. `/update` POST is also accepted. |
| `GET` | `/api/admin/papers/{paper_id}/preview[?version_id=...][&draft=1]` | `{"preview":...}` for the saved draft (`draft=1`), the default current/published target, or the requested stored version. |
| `POST` | `/api/admin/papers/{paper_id}/publish` | Validate and publish the current Paper record; body requires `expected_revision`. Immutable question snapshots are captured for an Exam release, not as nested Paper versions. |
| `POST` | `/api/admin/papers/{paper_id}/archive` / `restore` | Archive or restore Paper; body requires `expected_revision`. |
| `POST` | `/api/admin/papers/{paper_id}/delete` | Delete only when no exam/release/assignment/code-exam record references the Paper; body requires `expected_revision`. |

New question IDs must exist, be `published`, and be eligible for a supported
Code Exam. Existing snapshot questions can remain in a later edit if their
source is inactive or gone; this preserves the saved content and the admin
response includes `source_status` and `warnings`. New schema-v2 Paper records
store current ordered content and source metadata; immutable release snapshots
are stored with release-scoped Code Exam records. Legacy schema-v1 Paper
versions retain their ordered snapshots and explicit IDs. Student payloads do
not use the admin Paper detail/preview serializer.

The eligible new-question pool is based on published Questions with supported
language/grading pairs: `java/reflection`, `java/stdio`, and `python/stdio`.
The Question list is currently unpaginated and the builder filters its single
loaded result by keyword (title, ID, tags), category, language, grading mode,
difficulty and tags. Dimensions combine with AND; selected tags combine with
OR. Optional category/difficulty/tags are matched only when present in the
Question record. Filter changes retain selected IDs, including selections
outside the active filter.

`question_limit`, when set, is an integer >= 1. It may exceed the selected
count while the draft is incomplete, but publication requires a nonempty
selection whose count exactly equals the limit. The server validates unique
IDs, new-question eligibility, filter membership and quantity; it does not
trust the client maximum. Existing unchanged IDs are compatible with source
status/filter changes and are not silently removed.

Random and Select All are client actions over the full loaded eligible pool.
Random explicitly samples exactly N without replacement and Select All means
all current filtered results. Both replace the selected list after
confirmation. The group checkbox adds/removes matching IDs while retaining
nonmatching selections. The ordered explicit IDs are saved in the draft, so
reload, preview and publish do not randomize again.

New schema-v2 Papers have one current mutable record/draft with a revision
precondition; they do not create nested `versions` or a `current_version_id`.
Save may persist an incomplete draft. Preview is read-only; `?draft=1`
explicitly selects the saved draft, and Preview is not required before Publish.
Publish validates the current Paper and its release snapshot preserves history;
later Paper edits do not rewrite released code-exam snapshots. Legacy schema-v1
Paper/version records remain readable by explicit IDs. Existing records without
`question_limit` / `question_filters` remain readable and require no migration.

## Exam configuration and release (admin)

### Results for main exam records

The Results page lists visible code assessments from `exams.json`, not the
legacy standalone code-exam list. Reading results does not reconcile/import
legacy exams or migrate submission files.

| Method | Route | Result |
|---|---|---|
| `GET` | `/api/admin/exam-results` | `{"exams":[{"id":...,"title":...,"status":...}]}` using main exam IDs and lifecycle states; deleted and file-only exams are excluded. |
| `GET` | `/api/admin/exam-results/{exam_id}` | Release-scoped `questions`, `submissions`, `matrix`, and `warnings`; optional `student_id` and `question_id` filters. |
| `POST` | `/api/admin/exam-results/{exam_id}/regrade` | Accepts `submission_id` and optional boolean `use_latest_spec`; validates membership in the selected main exam's release before invoking the existing grader. |
| `POST` | `/api/admin/exam-results/{exam_id}/regrade-student` | Accepts `student_id`, optional `question_id`, and optional boolean `use_latest_spec`; regrades the latest completed submissions and returns `regraded`, `failed`, and `skipped`. |

All routes require an admin session. Regrading also requires the main exam to
have ended and the original runtime grading context to remain available.
Submission membership is determined by the main exam's `release.release_id`,
not by equating the main exam ID with a submission's internal `exam_id`.
Frozen runtime snapshots supply question order and per-student denominators;
they do not populate the exam dropdown. Randomly assigned Papers are combined
without counting another student's questions in a student's total.
If a frozen snapshot is missing, stored source, scores, and check results remain
readable with explicit warnings and unverified totals shown as unavailable.
Current mutable Papers are never substituted for the released grading snapshot.
The legacy `/api/admin/code-results` endpoints remain unchanged for existing clients.

### Configuration

Exam sessions use `/api/admin/exam-records`, not the legacy standalone
question-based Code Exam endpoint:

- `GET /api/admin/exam-records` lists exams; `GET /api/admin/exam-records/{id}`
  retrieves one.
- `POST /api/admin/exam-records` creates a draft. A Code item selects Paper
  versions with this relevant shape (the surrounding exam `title`, `config`,
  and `items` are also validated by the server):

```json
{
  "items": [{
    "item_id": "code-item-id",
    "type": "code",
    "distribution": {
      "mode": "random",
      "paper_versions": [
        {"paper_id": "paper-a", "paper_version_id": "paper-a:v1"},
        {"paper_id": "paper-b", "paper_version_id": "paper-b:v2"}
      ]
    },
    "show_final_score_immediately": false,
    "allow_pretest": true,
    "max_pretest_runs": 20,
    "pretest_cooldown_seconds": 2
  }]
}
```

`mode` is `common` or `random`. COMMON requires exactly one version. RANDOM
requires a non-empty pool; duplicate references are rejected. The backend
checks each Paper/version and its published lifecycle. There is no minimum
pool size of two in the current validator.

- `POST /api/admin/exam-records/{id}/update` updates an editable exam.
- `GET /api/admin/exam-records/{id}/preview` returns a student-safe preview.
  Paper mode returns `distribution_mode` and `paper_versions`, with public
  question content and no hidden checks.
- `POST /api/admin/exam-records/{id}/publish` creates the release;
  `/start`, `/end`, `/revoke`, `/copy`, and `/delete` use the existing lifecycle
  actions.

At publish, the backend creates release-scoped Code Exam records referencing
`paper_ref`, selects a Paper once for each eligible student in RANDOM mode,
and persists the mapping. COMMON maps all students to the same reference.
The release summary may contain `distribution_mode`, `paper_pool`, and
`paper_distribution_summary`; detailed `paper_assignments` remain server-side.
Starting the release writes each student's `paper_id`, `paper_version_id`, and
`code_exam_id` into `assignments.json`. Retrieval and retries use that stored
choice; refresh/relogin do not rerandomize it. Question order inside a Paper
is unchanged.

## Removed standalone Code Exam APIs

The obsolete `Đề thi code` tab and all `/api/admin/code-exams` routes
(collection GET/POST and detail GET/PUT) have been removed and return 404.
Manage exams through `/api/admin/exam-records` and view results through
`/api/admin/exam-results`. Internal Code Exam snapshots, historical assignments,
and student submission/execution routes are retained; no stored exam data is deleted.

## Student APIs

- `GET /api/student/code-exam` resolves the authenticated student's started
  assignment and exact Code Exam/Paper reference. It returns questions in
  stable order, progress, deadline/read-only state and public test/check data;
  it does not return the alternative RANDOM pool or hidden tests/expected
  values.
- `POST /api/student/code/run` accepts `question_id` and `source_code` for a
  visible-only pretest.
- `POST /api/student/code/submit` accepts `question_id` and `source_code` for
  one question; `POST /api/student/code/submit-exam` accepts an `answers` map
  for whole-exam submission.
- `GET /api/student/code/submission?question_id={id}` returns the latest
  submission subject to score-visibility rules.

The existing student UI draft key remains question/exam/student scoped as
`css-code-draft-v1:<student>:<exam>:<question>`.

Paper submissions persist their Paper reference (including `paper_version_id`
only for legacy Paper records), question ID, and snapshot information alongside
the submission. Default regrading uses the Code Exam's release-scoped question
snapshot. `use_latest_spec=true` is rejected for Paper releases; it cannot
replace the assigned Paper snapshot with a current Question Bank record.

Code Exam drafts received by the server are stored in `code_attempts.json`.
Student status exposes completion state; `POST /api/student/finalize` triggers
the bounded due-attempt finalizer, while the server also runs a periodic
deadline sweep. Automatic code submission can use only source accepted by the
server before the deadline. The ZIP/file upload path remains separate.

## ZIP boundary and storage notes

ZIP release distribution remains the separate `distribution_mode` /
`distribution_config` workflow. Its random mode chooses exam files, not Paper
versions. The Paper APIs do not replace the separate ZIP upload route and validation flow described below.

For the current General Exam lifecycle, `POST /api/student/submit` validates
the authenticated Student's started assignment, active `release_id`, effective
`ends_at`, terminal markers, and ZIP quota before accepting the upload.
`submissions.accept_submission()` writes the accepted payload to the
`submissions/` directory during the request and then stores metadata in
`submissions.json`; it is not deferred to Force Submit or Completion. The
`once` policy permits one upload. `configurable` permits `max_submissions`
uploads per Student + Release while the attempt remains eligible, including
after an earlier upload. `overwrite_previous` can unlink the prior payload
while retaining its metadata record. A quota-exhausted, expired, forced,
finalized, or ended attempt cannot upload again. ZIP files are not graded by
the Code Exam grading pipeline. Teacher lists metadata with
`GET /api/admin/submissions` and downloads a retained payload with
`GET /admin/submissions/{id}/{filename}`. A browser-selected but unuploaded
file is not part of server submission state.

The assignment's `status="submitted"` alone does not mean a configurable ZIP
attempt is terminal: use `zip_submission_eligibility()` for remaining quota
and effective-deadline checks. Code Exam completion has its separate
`code_attempts.json` finalization contract. The two submission stores and
completion paths must not be conflated.

Paper records (including legacy versions), exam releases, assignments and
submissions are stored in separate JSON files. Storage uses process-local locking and per-file atomic
replacement; there is no transaction spanning all files or multi-process
coordination. Run a single server process against a data directory.
