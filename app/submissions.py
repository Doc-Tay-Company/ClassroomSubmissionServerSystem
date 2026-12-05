from __future__ import annotations
import io
import copy
import os
import re
import zipfile
import uuid
import unicodedata
from pathlib import Path, PurePosixPath
from datetime import datetime, timezone
from .config import UPLOAD_DIR, MAX_REQUEST_SIZE, MAX_ZIP_ENTRIES, MAX_UNCOMPRESSED_SIZE
from .storage import read_json, write_json, utc_now, audit, transaction


def zip_submission_eligibility(student_id: str, assignment: dict | None = None, settings: dict | None = None, all_submissions: dict | None = None, now: datetime | None = None) -> dict:
    """Describe current ZIP upload eligibility using the same contract as acceptance."""
    settings = read_json("settings.json") if settings is None else settings
    if assignment is None:
        assignment = read_json("assignments.json").get(student_id)
    if not isinstance(assignment, dict) or not assignment.get("exam_file"):
        return {"eligible": False, "reason": "not_zip", "count": 0, "limit": 0, "remaining_seconds": 0}
    release_id = assignment.get("release_id")
    submissions = read_json("submissions.json") if all_submissions is None else all_submissions
    records = [record for record in submissions.get(student_id, []) if record.get("release_id") == release_id]
    policy = settings.get("submission_policy", "once")
    try:
        limit = 1 if policy == "once" else max(1, int(settings.get("max_submissions", 1)))
    except (TypeError, ValueError):
        limit = 1
    if policy != "configurable":
        limit = 1
    count = len(records)

    def result(eligible: bool, reason: str | None, remaining: int = 0) -> dict:
        return {"eligible": eligible, "reason": reason, "count": count, "limit": limit, "remaining_seconds": remaining}

    if not release_id or not settings.get("exam_released") or settings.get("exam_state") != "started" or settings.get("exam_release_id") != release_id:
        return result(False, "inactive_release")
    if not assignment.get("started_at"):
        return result(False, "not_started")
    try:
        started = datetime.fromisoformat(assignment["started_at"])
        if started.tzinfo is None:
            started = started.replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return result(False, "invalid_start")
    current = now or datetime.now(timezone.utc)
    if started.astimezone(timezone.utc) > current:
        return result(False, "not_started")
    terminal = assignment.get("forced_submit") or assignment.get("finalized_at") or assignment.get("status") in {"expired", "ended"}
    if terminal or assignment.get("status") not in {"in_progress", "submitted"} or not assignment.get("ends_at"):
        return result(False, "terminal")
    try:
        end = datetime.fromisoformat(assignment["ends_at"])
        if end.tzinfo is None:
            end = end.replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return result(False, "invalid_deadline")
    remaining = max(0, int((end.astimezone(timezone.utc) - current).total_seconds()))
    if current >= end.astimezone(timezone.utc):
        return result(False, "deadline")
    if assignment.get("status") == "submitted" and policy != "configurable":
        return result(False, "quota_exhausted", remaining)
    if count >= limit:
        return result(False, "quota_exhausted", remaining)
    return result(True, None, remaining)


def validate_zip(data: bytes) -> tuple[bool, str]:
    if not data:
        return False, "File ZIP rỗng."
    if len(data) > MAX_REQUEST_SIZE:
        return False, "File vượt quá giới hạn 50 MiB."
    if not data.startswith(b"PK\x03\x04") and not data.startswith(b"PK\x05\x06") and not data.startswith(b"PK\x07\x08"):
        return False, "Nội dung không có chữ ký ZIP hợp lệ."
    try:
        with zipfile.ZipFile(io.BytesIO(data), "r") as archive:
            infos = archive.infolist()
            if not infos:
                return False, "ZIP không chứa tệp nào."
            if len(infos) > MAX_ZIP_ENTRIES:
                return False, f"ZIP có quá nhiều mục (tối đa {MAX_ZIP_ENTRIES})."
            total = sum(info.file_size for info in infos)
            if total > MAX_UNCOMPRESSED_SIZE:
                return False, "Tổng dung lượng giải nén vượt giới hạn an toàn."
            bad = archive.testzip()
            if bad:
                return False, f"ZIP bị lỗi CRC tại mục {Path(bad).name}."
            for info in infos:
                p = Path(info.filename)
                if p.is_absolute() or ".." in p.parts or "\\" in info.filename:
                    return False, "ZIP chứa đường dẫn không an toàn."
        return True, "ZIP hợp lệ."
    except (zipfile.BadZipFile, OSError, RuntimeError) as exc:
        return False, f"Không thể đọc ZIP: {exc}"

_WINDOWS_RESERVED_NAMES = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}


class SubmissionStorageError(OSError):
    """A ZIP payload or its metadata could not be stored reliably."""


def normalized_exam_folder_name(value: object) -> str:
    """Return a deterministic Windows-safe, readable exam directory name."""
    text = unicodedata.normalize("NFC", str(value or ""))
    invalid = '<>:"/\\|?*'
    text = "".join("_" if char in invalid or unicodedata.category(char) == "Cc" else char for char in text)
    text = text.strip().rstrip(" .")[:64].rstrip(" .")
    if not text:
        text = "Ky_thi"
    if text.split(".", 1)[0].upper() in _WINDOWS_RESERVED_NAMES:
        text = f"_{text}"
    return text[:64].rstrip(" .") or "Ky_thi"


def ensure_exam_submission_folder(exam_name: object, root: Path | None = None) -> Path:
    """Create/reuse an exam-name directory and reject paths escaping the root."""
    base = Path(root if root is not None else UPLOAD_DIR)
    try:
        base.mkdir(parents=True, exist_ok=True)
        resolved_base = base.resolve(strict=True)
        folder = base / normalized_exam_folder_name(exam_name)
        folder.mkdir(parents=True, exist_ok=True)
        if folder.is_symlink() or (hasattr(folder, "is_junction") and folder.is_junction()):
            raise SubmissionStorageError("The exam submission folder cannot be a link.")
        resolved_folder = folder.resolve(strict=True)
    except SubmissionStorageError:
        raise
    except OSError as exc:
        raise SubmissionStorageError(f"Could not create or resolve the exam submission folder: {exc}") from exc
    try:
        resolved_folder.relative_to(resolved_base)
    except ValueError as exc:
        raise SubmissionStorageError("The exam submission folder is outside the submission root.") from exc
    if not resolved_folder.is_dir():
        raise SubmissionStorageError("The exam submission path is not a directory.")
    return resolved_folder


def resolve_submission_path(record: dict, root: Path | None = None) -> Path:
    """Resolve a stored metadata path, retaining root-level legacy records."""
    base = Path(root if root is not None else UPLOAD_DIR).resolve()
    filename = record.get("filename")
    invalid_windows = '<>:"/\\|?*'
    if not isinstance(filename, str) or not filename or Path(filename).name != filename or filename in {".", ".."} or "\\" in filename or any(char in invalid_windows or unicodedata.category(char) == "Cc" for char in filename) or filename.rstrip(" .") != filename:
        raise ValueError("Invalid submission filename metadata.")
    storage_path = record.get("storage_path")
    if storage_path is None:
        relative = PurePosixPath(filename)
    else:
        if not isinstance(storage_path, str) or "\\" in storage_path:
            raise ValueError("Invalid submission storage path metadata.")
        relative = PurePosixPath(storage_path)
        if relative.is_absolute() or len(relative.parts) != 2 or any(part in {"", ".", ".."} or part.rstrip(" .") != part or any(char in invalid_windows or unicodedata.category(char) == "Cc" for char in part) or part.split(".", 1)[0].upper() in _WINDOWS_RESERVED_NAMES for part in relative.parts):
            raise ValueError("Invalid submission storage path metadata.")
        if relative.name != filename:
            raise ValueError("Submission storage path does not match its filename.")
    target = (base.joinpath(*relative.parts)).resolve()
    try:
        target.relative_to(base)
    except ValueError as exc:
        raise ValueError("Submission path is outside the submission root.") from exc
    return target


def _record_is_persisted(student_id: str, record: dict) -> bool:
    records = read_json("submissions.json")
    return any(
        item.get("filename") == record.get("filename")
        and item.get("release_id") == record.get("release_id")
        and item.get("sha256") == record.get("sha256")
        for item in records.get(student_id, [])
    )

def _safe_filename_part(value: object, fallback: str, limit: int) -> str:
    text = unicodedata.normalize("NFKD", str(value or ""))
    text = text.encode("ascii", "ignore").decode("ascii")
    text = re.sub(r"[^A-Za-z0-9_-]+", "_", text).strip(" _.-")
    text = text[:limit].rstrip(" .")
    if not text or text.upper() in _WINDOWS_RESERVED_NAMES:
        return fallback
    return text

def _exam_title_for_release(release_id: str) -> str:
    for exam in read_json("exams.json").values():
        release = exam.get("release") if isinstance(exam, dict) else None
        if isinstance(release, dict) and release.get("release_id") == release_id:
            return str(exam.get("title") or "Khong_xac_dinh")
    return "Khong_xac_dinh"

def _submission_filename(student_id: str, student_name: str, exam_name: str, attempt: int, extension: str) -> str:
    parts = (
        _safe_filename_part(student_id, "student", 24),
        _safe_filename_part(student_name, "Student", 24),
        _safe_filename_part(exam_name, "Exam", 40),
        f"L{attempt:02d}",
        uuid.uuid4().hex[:6],
    )
    return "_".join(parts)[:176].rstrip(" ._") + extension

def _accept_submission_locked(student_id: str, original_name: str, data: bytes, ip: str) -> dict:
    settings = read_json("settings.json")
    assignments = read_json("assignments.json")
    assignment = assignments.get(student_id)
    if not settings.get("exam_released") or not assignment or assignment.get("release_id") != settings.get("exam_release_id"):
        raise ValueError("Lượt thi đã kết thúc hoặc bạn chưa được giao đề.")
    if not assignment.get("exam_file"):
        raise ValueError("Kỳ thi này không nhận bài nộp file.")
    extension = Path(original_name).suffix.lower()
    accepted = {
        str(item).lower() if str(item).startswith(".") else f".{str(item).lower()}"
        for item in settings.get("accepted_submission_extensions", [".zip"])
    }
    if extension not in accepted:
        raise ValueError(f"Loại file không được chấp nhận. Cho phép: {', '.join(sorted(accepted))}.")
    if extension == ".zip":
        ok, message = validate_zip(data)
        if not ok:
            raise ValueError(message)
    started_at = assignment.get("started_at")
    if not started_at:
        raise ValueError("Student has not started this exam attempt.")
    try:
        started = datetime.fromisoformat(started_at)
    except (TypeError, ValueError) as exc:
        raise ValueError("The exam attempt start time is invalid.") from exc
    if started.tzinfo is None:
        started = started.replace(tzinfo=timezone.utc)
    if started.astimezone(timezone.utc) > datetime.now(timezone.utc):
        raise ValueError("The exam attempt has not started yet.")
    # A configurable policy permits repeat uploads only while this release and
    # attempt are still active. It never overrides terminal lifecycle markers.
    terminal = (
        assignment.get("forced_submit")
        or assignment.get("finalized_at")
        or assignment.get("status") in {"expired", "ended"}
        or settings.get("exam_state") != "started"
        or assignment.get("release_id") != settings.get("exam_release_id")
        or not settings.get("exam_released")
    )
    if terminal or assignment.get("status") not in {"in_progress", "submitted"} or not assignment.get("ends_at"):
        raise ValueError("This exam attempt is no longer eligible for file submission.")
    if assignment.get("status") == "submitted" and settings.get("submission_policy") != "configurable":
        raise ValueError("This exam status does not allow another submission.")
    if assignment.get("ends_at"):
        end = datetime.fromisoformat(assignment["ends_at"])
        if end.tzinfo is None:
            end = end.replace(tzinfo=timezone.utc)
        if datetime.now(timezone.utc) >= end.astimezone(timezone.utc):
            assignment["status"] = "expired"
            assignments[student_id] = assignment
            write_json("assignments.json", assignments)
            audit("submission.rejected_expired", student_id, ip, {})
            raise ValueError("The exam deadline has passed; late file submissions are rejected.")
    records = read_json("submissions.json")
    all_records = records.get(student_id, [])
    existing = [item for item in all_records if item.get("release_id") == assignment.get("release_id")]
    eligibility = zip_submission_eligibility(student_id, assignment, settings, records)
    max_submissions = eligibility["limit"]
    if settings.get("submission_policy") == "once" and existing:
        raise ValueError("Bạn đã nộp bài; kỳ thi chỉ cho phép nộp một lần.")
    if settings.get("submission_policy") == "configurable" and eligibility["count"] >= max_submissions:
        raise ValueError("Bạn đã sử dụng hết số lần nộp được phép.")
    attempt_number = len(existing) + 1
    student = read_json("students.json").get(student_id, {})
    exam_name = _exam_title_for_release(assignment.get("release_id"))
    try:
        exam_folder = ensure_exam_submission_folder(exam_name)
    except OSError as exc:
        raise SubmissionStorageError(f"Could not prepare the exam submission folder: {exc}") from exc
    for _ in range(5):
        saved_name = _submission_filename(
            student_id, student.get("full_name", "Student"), exam_name,
            attempt_number, extension,
        )
        destination = exam_folder / saved_name
        created = False
        try:
            f = destination.open("xb")
            created = True
            with f:
                f.write(data)
                f.flush()
                os.fsync(f.fileno())
            break
        except FileExistsError:
            continue
        except OSError as exc:
            if created:
                try:
                    destination.unlink(missing_ok=True)
                except OSError:
                    pass
            raise SubmissionStorageError(f"Could not write the ZIP submission: {exc}") from exc
    else:
        raise ValueError("Could not allocate a unique submission filename.")
    record = {"filename": saved_name, "storage_path": f"{exam_folder.name}/{saved_name}", "original_filename": Path(original_name).name[:150], "size_bytes": len(data), "submitted_at": utc_now(), "ip": ip, "sha256": __import__("hashlib").sha256(data).hexdigest(), "status": "received", "release_id": assignment.get("release_id")}
    original_records = copy.deepcopy(records)
    if settings.get("overwrite_previous") and existing:
        # Keep the last successful payload until the replacement metadata commits.
        for previous in existing:
            previous["payload_retained"] = False
    record["payload_retained"] = True
    all_records.append(record)
    records[student_id] = all_records
    try:
        write_json("submissions.json", records)
    except Exception as exc:
        try:
            metadata_committed = _record_is_persisted(student_id, record)
            if not metadata_committed:
                destination.unlink(missing_ok=True)
        except Exception:
            # An uncertain persistence result must retain a possibly referenced payload.
            metadata_committed = None
        if metadata_committed is not True:
            raise SubmissionStorageError(f"Could not save ZIP submission metadata: {exc}") from exc
    original_assignments = copy.deepcopy(assignments)
    assignment["status"] = "submitted"
    assignments[student_id] = assignment
    try:
        write_json("assignments.json", assignments)
    except Exception as exc:
        try:
            assignment_committed = read_json("assignments.json") == assignments
        except Exception:
            assignment_committed = None
        if assignment_committed is True:
            # Atomic replacement may have completed before the write raised.
            pass
        else:
            assignments_restored = False
            submissions_restored = False
            try:
                write_json("assignments.json", original_assignments)
                assignments_restored = True
            except Exception:
                pass
            try:
                write_json("submissions.json", original_records)
                submissions_restored = True
            except Exception:
                pass
            if assignments_restored and submissions_restored:
                try:
                    if not _record_is_persisted(student_id, record):
                        destination.unlink(missing_ok=True)
                except Exception:
                    # Do not delete a payload if the rollback outcome is uncertain.
                    pass
            raise SubmissionStorageError(f"Could not save the accepted submission state: {exc}") from exc
    if settings.get("overwrite_previous") and existing:
        try:
            old_file = resolve_submission_path(existing[-1])
            if old_file != destination and old_file.is_file():
                old_file.unlink()
        except (OSError, ValueError):
            # Metadata remains accurate; an undeleted old payload is only an orphan.
            pass
    try:
        audit("submission.accepted", student_id, ip, {"filename": saved_name, "size_bytes": len(data), "sha256": record["sha256"], "attempt": len(existing) + 1, "release_id": assignment.get("release_id")})
    except OSError as exc:
        # The payload and authoritative JSON records are already committed.
        print(f"WARNING: ZIP submission was saved but its audit record could not be written: {exc}")
    return record


def accept_submission(student_id: str, original_name: str, data: bytes, ip: str) -> dict:
    # Serialize eligibility validation and persistence with Force Submit, Teacher
    # End, and completion mutations, which use the same process-wide lock.
    with transaction():
        return _accept_submission_locked(student_id, original_name, data, ip)
