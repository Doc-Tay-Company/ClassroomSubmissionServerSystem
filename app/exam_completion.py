"""Official attempt draft checkpoints and idempotent finalization.

Only work received while the server deadline is open is eligible. The deadline
sweep does not accept fresh answers from a late/disconnected client.
"""
from copy import deepcopy
from datetime import datetime, timezone
import uuid
from . import code_exams as ce
from .submissions import zip_submission_eligibility
from .storage import read_json, write_json, transaction, utc_now, audit


def _store():
    return deepcopy(read_json('code_attempts.json', {'attempts': {}}))


def _record(store, sid, exam):
    return store.setdefault('attempts', {}).setdefault(sid, {}).setdefault(exam['id'], {
        'exam_id': exam['id'], 'release_id': exam['release_id'], 'drafts': {},
    })


def _expired(assignment):
    try:
        end = datetime.fromisoformat(assignment['ends_at'])
        if end.tzinfo is None: end = end.replace(tzinfo=timezone.utc)
        return datetime.now(timezone.utc) >= end
    except (KeyError, TypeError, ValueError):
        return False


def _reason(assignment, settings):
    if assignment.get('forced_submit'): return 'forced'
    if assignment.get('status') == 'ended' or settings.get('exam_state') == 'ended': return 'teacher_end'
    if _expired(assignment): return 'deadline'
    return None


def save_code_drafts(sid, exam_id, answers):
    if not isinstance(answers, dict): raise ce.CodeExamError('answers must be an object', 422)
    with transaction():
        _, assignment, exam = ce._active_context(sid)
        if assignment.get('status') != 'in_progress' or exam['id'] != exam_id:
            raise ce.CodeExamError('The draft does not match an active attempt', 409)
        ids = {q['question_id'] for q in exam['questions']}
        for qid, source in answers.items():
            if qid not in ids: raise ce.CodeExamError('Question is not part of this exam', 400)
            try: valid_source = isinstance(source, str) and len(source.encode('utf-8')) <= ce.MAX_SOURCE_BYTES
            except UnicodeEncodeError: valid_source = False
            if not valid_source:
                raise ce.CodeExamError('Draft source must be a string of at most 1 MiB', 422)
        store = _store()
        record = _record(store, sid, exam)
        if record.get('finalized_at'): raise ce.CodeExamError('Attempt already finalized', 409)
        record['drafts'].update({qid: {'source_code': source, 'saved_at': utc_now()} for qid, source in answers.items()})
        write_json('code_attempts.json', store)
    return {'ok': True}


def completion_state(sid):
    assignment = read_json('assignments.json').get(sid, {})
    if assignment.get('exam_file'):
        settings = read_json('settings.json')
        zip_state = zip_submission_eligibility(sid, assignment, settings)
        started = bool(assignment.get('started_at'))
        reason = None
        if assignment.get('forced_submit'):
            reason = 'forced'
        elif assignment.get('finalized_at'):
            reason = assignment.get('finalization_reason') or 'finalized'
        elif assignment.get('status') in {'ended', 'expired'} or settings.get('exam_state') == 'ended':
            reason = 'teacher_end' if settings.get('exam_state') == 'ended' or assignment.get('status') == 'ended' else 'deadline'
        elif zip_state.get('reason') in {'deadline', 'quota_exhausted', 'inactive_release', 'terminal'}:
            reason = zip_state['reason']
        explicit_termination = bool(
            assignment.get('forced_submit') or assignment.get('finalized_at')
            or assignment.get('status') in {'ended', 'expired'}
            or settings.get('exam_state') == 'ended'
        )
        finalized = bool(explicit_termination or (started and reason))
        return {
            'finalized': finalized, 'exam_id': None, 'reason': reason,
            'result_available': False,
            'zip_submission': zip_state,
        }
    exam_id = assignment.get('code_exam_id')
    record = _store().get('attempts', {}).get(sid, {}).get(exam_id, {})
    finalized = bool(record.get('finalized_at') or assignment.get('finalized_at') or (assignment.get('status') == 'submitted' and not exam_id))
    exam = ce.get_code_exam(exam_id) if exam_id else None
    return {'finalized': finalized, 'exam_id': exam_id, 'reason': record.get('reason') or assignment.get('finalization_reason'),
            'result_available': bool(finalized and exam and read_json('exam_result_releases.json').get(exam.get('release_id'), {}).get('released_at'))}


def _summary(sid, exam, record):
    records = read_json('code_submissions.json').get(sid, [])
    by_id = {item.get('id'): item for item in records}
    selected = record.get('official_submission_ids', {})
    unanswered = set(record.get('unanswered_question_ids', []))
    official = {q['question_id']: by_id.get(selected.get(q['question_id'])) for q in exam['questions']}
    all_submitted = all(bool(official.get(q['question_id'])) for q in exam['questions'])
    results_ready = all((official.get(q['question_id']) or {}).get('status') == 'graded' or q['question_id'] in unanswered for q in exam['questions'])
    reveal = bool(read_json('exam_result_releases.json').get(exam.get('release_id'), {}).get('released_at'))
    progress = []
    for q in exam['questions']:
        item = official.get(q['question_id'])
        entry = {'question_id': q['question_id'], 'submitted': bool(item), 'status': item.get('status') if item else ('unanswered' if q['question_id'] in unanswered else 'unresolved')}
        if reveal and item and item.get('status') == 'graded': entry.update(score=item.get('score'), total_points=item.get('total_points'))
        progress.append(entry)
    result = {'ok': True, 'finalized': True, 'all_questions_submitted': all_submitted,
              'grading_pending': not results_ready,
              'submissions': [], 'skipped_question_ids': [q['question_id'] for q in exam['questions'] if not selected.get(q['question_id'])], 'progress': progress,
              'exam_total_points': sum(float(q['total_points']) for q in exam['questions']),
              'finalized_at': record.get('finalized_at'), 'reason': record.get('reason')}
    if reveal and results_ready:
        # Same aggregation/missing-answer policy as code_exams._refresh_exam_score.
        total = ce.grade_exam([{'question_id': q['question_id'], 'score': official.get(q['question_id']).get('score', 0) if official.get(q['question_id']) else 0,
                               'total_points': q['total_points']} for q in exam['questions']])
        result['exam_score'] = total.score
    return result


def finalize_code_attempt(sid, answers=None, ip='server', *, expected_exam_id=None, automatic=False, defer_grading=False):
    """Reserve eligible answers once, then use the existing grading pipeline."""
    if not automatic and (not isinstance(answers, dict) or not answers):
        raise ce.CodeExamError('answers must be a non-empty object', 422)
    if not ce._RUN_SLOTS.acquire(blocking=False): raise ce.CodeExamError('Code execution capacity is busy; retry shortly', 429)
    try:
        with transaction():
            assignments = read_json('assignments.json')
            assignment = assignments.get(sid, {})
            exam = ce.get_code_exam(assignment.get('code_exam_id'))
            if not exam or not assignment.get('started_at') or exam.get('release_id') != assignment.get('release_id'):
                raise ce.CodeExamError('No matching started code attempt', 403)
            if expected_exam_id is not None and exam['id'] != expected_exam_id:
                raise ce.CodeExamError('Exam identity does not match the assignment', 409)
            store = _store()
            record = _record(store, sid, exam)
            if record.get('finalized_at'): return _summary(sid, exam, record)
            reason = _reason(assignment, read_json('settings.json'))
            if automatic and not reason and not record.get('finalization_intent'): return {'ok': False, 'finalized': False}
            if not reason: ce._active_context(sid)
            ids = {q['question_id'] for q in exam['questions']}
            if answers is not None and (not isinstance(answers, dict) or set(answers) - ids):
                raise ce.CodeExamError('answers contains unknown questions', 400)
            if answers is not None:
                for source in answers.values():
                    if not isinstance(source, str):
                        raise ce.CodeExamError('answers must contain source strings', 422)
                    if source:
                        ce._validate_source(source)
            if not automatic and not reason and ids - set(answers):
                raise ce.CodeExamError('answers must include every question in the exam', 400)
            intent = record.get('finalization_intent')
            # A late request can trigger recovery, but cannot replace eligible saved work.
            eligible = {qid: entry['source_code'] for qid, entry in record['drafts'].items()}
            if not reason and answers is not None: eligible.update(answers)
            existing = [item for item in read_json('code_submissions.json').get(sid, [])
                        if item.get('exam_id') == exam['id'] and item.get('release_id') == exam['release_id']]
            limit = 1 if exam.get('submission_policy') == 'once' else int(exam.get('max_submissions', 1))
            pending = []
            for q in exam['questions']:
                if intent:
                    break
                qid = q['question_id']
                if sum(i.get('question_id') == qid for i in existing) >= limit: continue
                source = eligible.get(qid, '')
                if not source.strip(): continue
                source_hash = ce._validate_source(source)
                pending.append((q, source, source_hash))
            if intent and intent.get('items'):
                planned = {item.get('question_id'): item for item in intent['items']}
                pending = [
                    (q, planned[q['question_id']]['source_code'], planned[q['question_id']]['source_sha256'], planned[q['question_id']]['submission_id'])
                    for q in exam['questions'] if q['question_id'] in planned
                ]
            else:
                pending = [(q, source, digest, uuid.uuid4().hex) for q, source, digest in pending]
                record['finalization_intent'] = {
                    'created_at': utc_now(), 'reason': reason or 'manual',
                    'items': [{'question_id': q['question_id'], 'submission_id': submission_id,
                               'source_code': source, 'source_sha256': digest,
                               'snapshot_version': q.get('snapshot_version', q.get('version', 1))}
                              for q, source, digest, submission_id in pending],
                }
                write_json('code_attempts.json', store)
            reserved = []
            for q, source, digest, submission_id in pending:
                item = ce._reserve_submission(sid, exam, q, source, digest, ip, submission_id=submission_id)
                reserved.append((q, source, item))
            official_ids = {q['question_id']: item['id'] for q, _, item in reserved}
            existing_question_ids = {item.get('question_id') for item in existing}
            record.update(finalized_at=utc_now(), reason=(intent or record.get('finalization_intent') or {}).get('reason', reason or 'manual'),
                          official_submission_ids=official_ids,
                          unanswered_question_ids=[qid for qid in ids if qid not in official_ids and qid not in existing_question_ids])
            record.pop('finalization_intent', None)
            write_json('code_attempts.json', store)
            assignment.update(status='submitted', finalized_at=record['finalized_at'], submitted_at=record['finalized_at'], finalization_reason=record['reason'])
            write_json('assignments.json', assignments)
        if defer_grading:
            selected_ids = {item['id'] for _, _, item in reserved}
            def mark_recovery_required(records):
                for item in records.get(sid, []):
                    if item.get('id') in selected_ids and item.get('status') == 'grading':
                        item.update(status='recovery_required', recovery_required_at=utc_now(),
                                    recovery_reason='server_restart_or_offline_deadline')
            from .storage import update_json
            update_json('code_submissions.json', mark_recovery_required)
            submissions = [{'submission_id': item['id'], 'question_id': q['question_id'], 'status': 'recovery_required'}
                           for q, _, item in reserved]
        else:
            submissions = [ce.execute_reserved_submission(sid, exam, q, item, source, ip)[0] for q, source, item in reserved]
        result = _summary(sid, exam, record)
        result['submissions'] = submissions
        result['skipped_question_ids'] = [q['question_id'] for q in exam['questions'] if not record.get('official_submission_ids', {}).get(q['question_id'])]
        audit('code.submit_exam', sid, ip, {
            'exam_id': exam['id'], 'release_id': exam['release_id'], 'reason': record['reason'],
            'question_ids': [q['question_id'] for q in exam['questions']],
            'submission_ids': [item.get('submission_id') for item in submissions],
            'skipped_question_ids': result['skipped_question_ids'], 'all_questions_submitted': result['all_questions_submitted'],
        })
        return result
    finally:
        ce._RUN_SLOTS.release()


def finalize_due_attempts(student_id=None, *, defer_code_execution=False):
    """Server-driven recovery also works when no Student browser is connected."""
    settings = read_json('settings.json')
    for sid, assignment in read_json('assignments.json').items():
        if student_id is not None and sid != student_id: continue
        if not assignment.get('started_at') or assignment.get('finalized_at') or not _reason(assignment, settings): continue
        if assignment.get('code_exam_id'):
            try: finalize_code_attempt(sid, automatic=True, defer_grading=defer_code_execution)
            except (ce.CodeExamError, OSError, RuntimeError): continue # Retry on the next bounded sweep.
        else:
            # A file never uploaded cannot be recovered or fabricated by the server.
            with transaction():
                assignments = read_json('assignments.json')
                current = assignments.get(sid, {})
                if current.get('release_id') != assignment.get('release_id') or current.get('finalized_at'): continue
                reason = _reason(current, read_json('settings.json'))
                if not reason: continue
                current.update(finalized_at=utc_now(), finalization_reason=reason)
                if current.get('status') != 'submitted': current['status'] = 'expired'
                write_json('assignments.json', assignments)


def recover_interrupted_attempts():
    """Finalize offline deadlines without replaying untrusted student code."""
    # First recover attempts whose selection intent was durable before a crash.
    store = _store()
    for sid, exams in store.get('attempts', {}).items():
        for exam_id, record in exams.items():
            if not record.get('finalization_intent') or record.get('finalized_at'):
                continue
            assignment = read_json('assignments.json').get(sid, {})
            if assignment.get('code_exam_id') != exam_id:
                continue
            try:
                finalize_code_attempt(sid, automatic=True, defer_grading=True)
            except (ce.CodeExamError, OSError, RuntimeError):
                continue
    # Repair the crash window after the attempt's official mapping was saved
    # but before the corresponding assignment finalization was persisted.
    attempt_store = _store().get('attempts', {})
    for sid, student_attempts in attempt_store.items():
        for exam_id, record in student_attempts.items():
            if not record.get('finalized_at'):
                continue
            with transaction():
                assignments = read_json('assignments.json')
                assignment = assignments.get(sid, {})
                if (assignment.get('code_exam_id') != exam_id
                        or assignment.get('release_id') != record.get('release_id')
                        or not assignment.get('started_at')
                        or assignment.get('finalized_at')):
                    continue
                assignment.update(status='submitted', finalized_at=record['finalized_at'],
                                  submitted_at=record['finalized_at'],
                                  finalization_reason=record.get('reason', 'recovered'))
                write_json('assignments.json', assignments)
            audit('exam.finalization_assignment_reconciled', 'server', 'server',
                  {'student_id': sid, 'exam_id': exam_id, 'release_id': record.get('release_id')})
    # Jobs reserved before a crash are never silently re-executed on restart.
    def require_operator_retry(submissions):
        for records in submissions.values():
            for item in records:
                if item.get('status') == 'grading':
                    item.update(status='recovery_required', recovery_required_at=utc_now(),
                                recovery_reason='server_restart')
    from .storage import update_json
    update_json('code_submissions.json', require_operator_retry)
    # Attempts which expired while the server was down are finalized from their
    # last server-accepted checkpoint, but their code is not run automatically.
    finalize_due_attempts(defer_code_execution=True)


def student_results(sid, exam_id):
    from .manual_grading import ManualGradingError, student_attempt_result
    try:
        return student_attempt_result(sid, exam_id)
    except ManualGradingError as exc:
        raise ce.CodeExamError(exc.detail, exc.status) from exc
