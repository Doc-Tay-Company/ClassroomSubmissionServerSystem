"""Classroom Submission Server built on Python's standard-library HTTP server.
Jinja2 is used only to render the existing HTML templates; no FastAPI, Pydantic,
Uvicorn, Starlette, or multipart package is required.
"""
from __future__ import annotations
import hashlib
import html
import json
import mimetypes
import os
import secrets
import socket
import ssl
import sys
import threading
import time
import traceback
import urllib.parse
import zipfile
from datetime import datetime, timezone, timedelta
from email.parser import BytesParser
from email.policy import default
from http import HTTPStatus
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

from jinja2 import Environment, FileSystemLoader, select_autoescape
from .config import BASE_DIR, DATA_DIR, LOG_DIR, EXAM_DIR, UPLOAD_DIR, STATIC_DIR, TEMPLATE_DIR, HOST, PORT, WS_HOST, WS_PORT, SESSION_COOKIE, MAX_REQUEST_SIZE, REQUIRED_JAVA_MAJOR, MINIMUM_PYTHON, RECOMMENDED_PYTHON
from .environment import java_major

# Override OS-provided (e.g. Windows registry) types so scripts/styles pass nosniff checks.
mimetypes.add_type("text/javascript", ".js")
mimetypes.add_type("text/css", ".css")
from .accounts import parse_accounts
from .http import inline_filename_header
from .realtime import RealtimeService, csp_websocket_sources
from .presence import latest_student_sessions, session_is_online
from .storage import initialize, read_json, write_json, audit, utc_now, transaction
from .security import hash_password, verify_password, new_session, get_session, require_user, client_ip, login_allowed, login_state_from, record_login_failure, clear_login_failures, logout_session, SecurityError
from .exams import list_exam_files, distribute_exams, start_exam, start_exam_session, end_exam_session, remaining_seconds, is_active_exam_attempt
from . import exam_monitoring
from . import exam_completion
from . import general_exams
from .general_exams import ExamError
from .submissions import accept_submission, zip_submission_eligibility, resolve_submission_path, SubmissionStorageError
from .questions import (
    QuestionError,
    archive_question,
    create_question,
    delete_question,
    duplicate_question,
    get_question,
    list_questions,
    restore_question,
    revoke_question,
    update_question,
)
from .papers import (
    PaperError,
    archive_paper,
    create_paper,
    create_independent_paper,
    create_draft_copy,
    delete_paper,
    get_paper,
    list_papers,
    preview_paper,
    publish_paper,
    restore_paper,
    revoke_paper,
    update_paper,
)
from .code_exams import (
    CodeExamError,
    get_student_code_exam,
    get_student_submission,
    get_admin_code_results,
    publish_question,
        publish_question_candidate,
        update_published_question,
        validate_question_candidate,
        validate_question_sample,
    regrade_submission,
    regrade_student_exam,
    run_pretest,
    submit_code,
    submit_code_exam,
    release_student_exam_scores,
)
from .java_runner import JDKConfigurationError, JDKNotFoundError, verify_jdk_configuration
from .practice import (
    require_practice_access,
    PracticeError,
    compute_catalog_token,
    get_practice_catalog,
    is_practice_eligible,
    practice_public_projection,
    get_progress_with_availability,
    delete_student_question_progress,
    update_question_progress,
    get_active_run,
    run_practice,
)

TEMPLATES = Environment(loader=FileSystemLoader(str(TEMPLATE_DIR)), autoescape=select_autoescape(["html", "xml"]))
_realtime_service: RealtimeService | None = None


def _notify_monitoring() -> None:
    try:
        if _realtime_service:
            _realtime_service.publish_monitoring()
    except Exception:
        traceback.print_exc()


def _notify_presence() -> None:
    """Best-effort Teacher invalidation after persisted presence changes."""
    try:
        if _realtime_service:
            _realtime_service.publish_presence()
    except Exception:
        traceback.print_exc()


def _notify_student(student_id: str, event_type: str = "student_exam_changed") -> None:
    try:
        if _realtime_service:
            _realtime_service.publish(event_type, student_id=student_id)
    except Exception:
        traceback.print_exc()


def _notify_release(exam: dict, event_type: str = "student_exam_changed") -> None:
    release = exam.get("release") or {}
    students = set((release.get("assignments") or {}).keys()) | set((release.get("paper_assignments") or {}).keys())
    try:
        if _realtime_service:
            _realtime_service.publish_students(event_type, students)
    except Exception:
        traceback.print_exc()


def _notify_release_id(release_id: str, event_type: str = "student_exam_changed") -> None:
    try:
        assignments = read_json("assignments.json")
        students = [sid for sid, item in assignments.items() if item.get("release_id") == release_id]
        if _realtime_service:
            _realtime_service.publish_students(event_type, students)
    except Exception:
        traceback.print_exc()


def _notify_scheduled_ends(events) -> None:
    for event in events or ():
        try:
            if _realtime_service:
                _realtime_service.publish_students("student_completion_changed", event.get("student_ids", ()))
                _realtime_service.publish_monitoring()
        except Exception:
            traceback.print_exc()

class RequestData:
    def __init__(self, handler, form=None, files=None, json_body=None):
        self.headers = handler.headers
        self.cookies = handler.cookies
        self.client = SimpleNamespace(host=handler.client_address[0])
        self.form = form or {}
        self.files = files or {}
        self.json_body = json_body
        self.path = urllib.parse.urlsplit(handler.path).path
        self.query = urllib.parse.parse_qs(urllib.parse.urlsplit(handler.path).query)
        self.method = handler.command
        self.scheme = "https" if os.getenv("CSS_TLS_CERT") and os.getenv("CSS_TLS_KEY") else "http"

class ClientError(Exception):
    def __init__(self, status: int, detail: str):
        super().__init__(detail); self.status=status; self.detail=detail


def current_exam_for(student_id: str):
    return read_json("assignments.json").get(student_id)


def _monitor_attempt_state(student_id: str, assignment: dict, settings: dict, now: datetime, release: dict | None, submissions: dict) -> tuple[str, int | None, bool, dict | None]:
    """Derive Monitor display state without changing the stored effective deadline."""
    release_id = assignment.get("release_id")
    started = bool(assignment.get("started_at"))
    release_status = (release or {}).get("status")
    if not started:
        if release_status == "distributed":
            return "not_started", None, False, None
        if release_status == "started":
            deadline = (release or {}).get("scheduled_end_at") or (release or {}).get("official_deadline")
            try:
                official_end = datetime.fromisoformat(deadline)
                if official_end.tzinfo is None:
                    official_end = official_end.replace(tzinfo=timezone.utc)
                if now < official_end.astimezone(timezone.utc):
                    return "not_started", None, False, None
            except (TypeError, ValueError):
                pass
            return "no_show", None, False, None
        return ("no_show" if release_status == "ended" else "unassigned"), None, False, None

    is_zip = bool(assignment.get("exam_file"))
    zip_state = zip_submission_eligibility(student_id, assignment, settings, submissions, now) if is_zip else None
    is_terminal = bool(
        assignment.get("forced_submit") or assignment.get("finalized_at")
        or assignment.get("status") == "ended" or settings.get("exam_state") == "ended"
        or release_status == "ended"
    )
    if not is_zip and assignment.get("code_exam_id") and not is_terminal:
        completion = exam_completion.completion_state(student_id)
        is_terminal = is_terminal or bool(completion.get("finalized"))
    if is_terminal:
        return "completed", 0, bool(zip_state and zip_state.get("eligible")), zip_state

    if is_zip:
        if zip_state and zip_state.get("eligible"):
            return "active", zip_state["remaining_seconds"], True, zip_state
        if zip_state and zip_state.get("reason") == "deadline":
            return "awaiting_completion", 0, False, zip_state
        if zip_state and zip_state.get("reason") == "quota_exhausted":
            return "completed", 0, False, zip_state
        return "completed", 0, False, zip_state

    remaining = remaining_seconds(assignment)
    if remaining <= 0:
        return "awaiting_completion", 0, False, None
    active = is_active_exam_attempt(student_id, settings, assignment, now)
    return ("active", remaining, False, None) if active else ("completed", 0, False, None)


def monitoring_snapshot() -> dict:
    students, sessions = read_json("students.json"), read_json("sessions.json")
    assignments, submissions = read_json("assignments.json"), read_json("submissions.json")
    settings = read_json("settings.json")
    exams = read_json("exams.json")
    releases = {
        (exam.get("release") or {}).get("release_id"): {**(exam.get("release") or {}), "status": exam.get("status")}
        for exam in exams.values() if (exam.get("release") or {}).get("release_id")
    }
    monitoring_data = read_json("exam_monitoring.json")
    code_submissions = read_json("code_submissions.json")
    attempts = read_json("login_attempts.json")
    latest = latest_student_sessions(sessions); now = datetime.now(timezone.utc)
    result=[]
    for sid, student in students.items():
        sess=latest.get(sid); assignment=assignments.get(sid, {}); online=False
        online = session_is_online(sess, now)
        records=submissions.get(sid, [])
        is_zip = bool(assignment.get("exam_file"))
        if is_zip:
            records = [item for item in records if item.get("release_id") == assignment.get("release_id")]
        code_records = [
            item
            for item in code_submissions.get(sid, [])
            if item.get("release_id") == assignment.get("release_id")
        ]
        attempt_state, monitor_remaining, zip_practice_locked, zip_state = _monitor_attempt_state(
            sid, assignment, settings, now, releases.get(assignment.get("release_id")), submissions
        )
        active_attempt = is_active_exam_attempt(sid, settings, assignment) or zip_practice_locked
        monitoring_identity = {"student_id": sid, "release_id": assignment.get("release_id")} if assignment.get("release_id") else None
        event_summary = exam_monitoring.attempt_summary(sid, assignment.get("release_id"), monitoring_data)
        telemetry=sess.get("telemetry",{}) if sess else {}
        login=login_state_from(attempts.get(sid.casefold()))
        if is_zip or not active_attempt or telemetry.get("release_id") != assignment.get("release_id"):
            telemetry = {}
        alerts=[]
        event_counters = event_summary["event_counters"]
        if not is_zip:
            if telemetry.get("visibility") == "hidden": alerts.append("tab_hidden")
            if telemetry.get("focused") is False: alerts.append("window_unfocused")
            if int(telemetry.get("tab_count",1) or 1)>1: alerts.append("multiple_tabs")
            if event_counters.get("window_blur", 0): alerts.append("recorded_window_blur")
            if event_counters.get("document_hidden", 0): alerts.append("recorded_document_hidden")
        latest_code = code_records[-1] if code_records else None
        code_summary = (
            {
                key: latest_code.get(key)
                for key in (
                    "exam_id",
                    "question_id",
                    "status",
                    "submitted_at",
                    "graded_at",
                    "verdict",
                    "score",
                    "total_points",
                    "exam_score",
                    "exam_total_points",
                )
                if key in latest_code
            }
            if latest_code
            else None
        )
        result.append({"student_id":sid,"full_name":student.get("full_name",""),"active":student.get("active",True),"logged_in":online,"ip":sess.get("ip") if sess else student.get("last_ip"),"user_agent":sess.get("user_agent","") if sess else "","last_seen":sess.get("last_seen") if sess else student.get("last_seen"),"exam_file":assignment.get("exam_file"),"exam_status":assignment.get("status","not_assigned"),"attempt_state":attempt_state,"started_at":assignment.get("started_at"),"ends_at":assignment.get("ends_at"),"remaining_seconds":monitor_remaining,"active_exam_attempt":active_attempt,"practice_locked":(is_active_exam_attempt(sid, settings, assignment) or zip_practice_locked),"zip_submission_count":zip_state.get("count") if zip_state else None,"zip_submission_limit":zip_state.get("limit") if zip_state else None,"monitoring_attempt":monitoring_identity,"event_counters":event_counters,"latest_event_seq":event_summary["latest_event_seq"],"submission_count":len(records),"latest_submission":records[-1] if records else None,"code_submission_count":len(code_records),"latest_code_submission":code_summary,"telemetry":telemetry,"login_attempts_remaining":login["remaining_attempts"],"login_locked":login["locked"],"login_locked_until":login["locked_until"],"login_locked_at":login["locked_at"],"alerts":alerts})
    abnormal_count=sum(1 for row in result if row["alerts"])
    return {"occurred_at":utc_now(),"students":result,"online_count":sum(1 for row in result if row["logged_in"]),"abnormal_count":abnormal_count,"login_locked_count":sum(1 for row in result if row["login_locked"])}

class Handler(BaseHTTPRequestHandler):
    server_version = "ClassroomSubmissionServer/2.0"
    protocol_version = "HTTP/1.1"

    @property
    def cookies(self):
        jar=SimpleCookie()
        try: jar.load(self.headers.get("Cookie", ""))
        except Exception: pass
        return {k:v.value for k,v in jar.items()}

    def log_message(self, fmt, *args):
        print("[%s] %s - %s" % (self.log_date_time_string(), self.client_address[0], fmt % args))

    def _send(self, status=200, body=b"", content_type="text/html; charset=utf-8", headers=None, cookie=None, clear_cookie=False):
        if isinstance(body, str): body=body.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
        tls_enabled = bool(os.getenv("CSS_TLS_CERT") and os.getenv("CSS_TLS_KEY"))
        ws_sources = csp_websocket_sources(tls_enabled)
        self.send_header("Content-Security-Policy", f"default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; font-src 'self'; connect-src 'self' {ws_sources}; object-src 'none'; base-uri 'self'; frame-ancestors 'none'")
        self.send_header("Cache-Control", "no-store")
        for k,v in (headers or {}).items(): self.send_header(k,v)
        if cookie:
            secure = bool(os.getenv("CSS_TLS_CERT") and os.getenv("CSS_TLS_KEY"))
            self.send_header("Set-Cookie", f"{SESSION_COOKIE}={cookie}; Path=/; HttpOnly; SameSite=Strict; Max-Age=43200" + ("; Secure" if secure else ""))
        if clear_cookie: self.send_header("Set-Cookie", f"{SESSION_COOKIE}=; Path=/; HttpOnly; SameSite=Strict; Max-Age=0")
        self.end_headers()
        if self.command != "HEAD":
            try: self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError): pass

    def _json(self, data, status=200, headers=None):
        self._send(status, json.dumps(data,ensure_ascii=False).encode(), "application/json; charset=utf-8", headers)

    def _redirect(self, location, status=303, cookie=None, clear_cookie=False):
        self._send(status, b"", "text/plain; charset=utf-8", {"Location":location}, cookie=cookie, clear_cookie=clear_cookie)

    def _html(self, text, status=200): self._send(status, text, "text/html; charset=utf-8")

    def _render(self, name, **context): return TEMPLATES.get_template(name).render(**context)

    def _parse_body(self):
        length=int(self.headers.get("Content-Length", "0") or 0)
        if length > MAX_REQUEST_SIZE: raise ClientError(413, "Request vượt giới hạn 50 MiB.")
        body=self.rfile.read(length) if length else b""
        ctype=self.headers.get("Content-Type", "")
        form={}; files={}; json_body=None
        if ctype.startswith("application/x-www-form-urlencoded"):
            parsed=urllib.parse.parse_qs(body.decode("utf-8", "replace"), keep_blank_values=True)
            form={k:v[-1] for k,v in parsed.items()}
        elif ctype.startswith("multipart/form-data"):
            msg=BytesParser(policy=default).parsebytes((f"Content-Type: {ctype}\r\nMIME-Version: 1.0\r\n\r\n".encode()+body))
            if msg.is_multipart():
                for part in msg.iter_parts():
                    name=part.get_param("name", header="content-disposition")
                    if not name: continue
                    payload=part.get_payload(decode=True) or b""
                    filename=part.get_filename()
                    if filename is not None: files[name]={"filename":filename,"data":payload,"content_type":part.get_content_type()}
                    else: form[name]=payload.decode(part.get_content_charset() or "utf-8", "replace")
        if ctype.lower().startswith("application/json"):
            try:
                json_body=json.loads(body.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise ClientError(400,"Body JSON không hợp lệ hoặc không phải UTF-8.") from exc
            if not isinstance(json_body, dict):
                raise ClientError(400,"Body JSON phải là một object.")
        return body, RequestData(self,form,files,json_body)

    def _request(self, form=None, files=None): return RequestData(self,form,files)

    @staticmethod
    def _json_body(req):
        if req.json_body is None:
            raise ClientError(415,"Endpoint này yêu cầu Content-Type application/json.")
        return req.json_body

    def _auth(self, req, role=None):
        try: return require_user(req, role)
        except SecurityError as e: raise ClientError(e.status,e.detail)

    def do_HEAD(self): self.do_GET()

    def do_PUT(self):
        self.do_POST()

    def do_GET(self):
        try:
            req=self._request(); path=req.path
            route_path = path.rstrip("/") or "/"
            if path.startswith("/static/"):
                rel=urllib.parse.unquote(path[len("/static/"):]); target=(STATIC_DIR/rel).resolve()
                if not target.is_relative_to(STATIC_DIR.resolve()) or not target.is_file(): return self._send(404,"Not found")
                ctype=mimetypes.guess_type(target.name)[0] or "application/octet-stream"
                return self._send(200,target.read_bytes(),ctype)
            if path=="/health": return self._json({"status":"ok","service":"Classroom Submission Server","time":utc_now()})
            if path=="/login": return self._html(self._render("login.html",error=None))
            if path=="/":
                sess=get_session(req)
                if not sess: return self._redirect("/login")
                if sess["role"]=="admin": return self._redirect("/admin")
                student=self._get_user_record(sess); assignment=current_exam_for(sess["user_id"]); settings=read_json("settings.json")
                zip_state=zip_submission_eligibility(sess["user_id"],assignment,settings) if assignment and assignment.get("exam_file") and assignment.get("started_at") else None
                return self._html(self._render("student.html",session=sess,student=student,completion=exam_completion.completion_state(sess["user_id"]),published_exams=general_exams.published_for_students(sess["user_id"]),assignment=assignment,current_exam=general_exams.assignment_exam(assignment),settings=settings,home_view=req.query.get("view",[""])[0]=="home",remaining=remaining_seconds(assignment or {}) if assignment and assignment.get("started_at") else None,zip_submission=zip_state,websocket_port=WS_PORT))
            if path=="/student/results":
                sess=self._auth(req,"student"); student=self._get_user_record(sess)
                result=exam_completion.student_results(sess["user_id"],req.query.get("exam_id",[""])[0])
                return self._html(self._render("student-results.html",session=sess,student=student,result=result))
            if route_path=="/practice" or path=="/practice":
                sess=get_session(req)
                if not sess: return self._redirect("/login")
                if sess.get("role")!="student": raise ClientError(403,"Chỉ sinh viên mới có quyền truy cập trang luyện tập.")
                student=self._get_user_record(sess)
                return self._html(self._render("practice.html",session=sess,student=student,websocket_port=WS_PORT))
            admin_sections={
                "/admin/dashboard":"dashboard",
                "/admin/monitor":"monitor",
                "/admin/notifications":"notifications",
                "/admin/exam":"exam",
                "/admin/exams":"exams",
                "/admin/settings":"exam",
                "/admin/distribution":"exam",
                "/admin/accounts":"accounts",
                "/admin/submissions":"submissions",
                "/admin/server":"server",
                "/admin/admins":"admins",
                "/admin/exam-management":"exam-management",
            }
            if route_path=="/admin" or route_path in admin_sections:
                sess=self._auth(req,"admin")
                section=admin_sections.get(route_path, req.query.get("section", ["dashboard"])[0])
                if section in {"settings", "distribution"}:
                    section="exam"
                allowed={"dashboard","monitor","notifications","exam","exams","accounts","submissions","server","admins","exam-management"}
                if section not in allowed: section="dashboard"
                tab=req.query.get("tab", ["questions"])[0]
                if tab not in {"questions","papers","results"}: tab="questions"
                return self._html(self._render("admin.html",session=sess,section=section,tab=tab,exam_id=req.query.get("id",[""])[0],exam_files=list_exam_files(),settings=read_json("settings.json"),monitoring=monitoring_snapshot(),websocket_port=WS_PORT))
            if path=="/admin/accounts-template.txt":
                self._auth(req,"admin")
                content="21010001|01/02/2003|Nguyen Van A\n21010002|15/08/2003|Tran Thi B\n"
                return self._send(200,content,"text/plain; charset=utf-8",{"Content-Disposition":"attachment; filename=student_accounts_template.txt"})
            if path=="/api/admin/monitor": self._auth(req,"admin"); _notify_scheduled_ends(general_exams.reconcile_scheduled_ends()); return self._json(monitoring_snapshot())
            if path=="/api/admin/monitor/events":
                self._auth(req,"admin")
                student_ids=req.query.get("student_id",[]); release_ids=req.query.get("release_id",[])
                if not student_ids or not student_ids[0] or not release_ids or not release_ids[0]:
                    raise ClientError(400,"student_id and release_id are required.")
                try:
                    after_seq=int((req.query.get("after_seq") or ["0"])[0])
                    limit=int((req.query.get("limit") or ["100"])[0])
                except (TypeError,ValueError):
                    raise ClientError(400,"after_seq and limit must be integers.")
                if after_seq < 0 or not 1 <= limit <= 200:
                    raise ClientError(400,"after_seq must be non-negative and limit must be from 1 to 200.")
                return self._json(exam_monitoring.events_after(student_ids[0],release_ids[0],after_seq,limit))
            if path=="/api/admin/exams": self._auth(req,"admin"); return self._json({"exams":list_exam_files()})
            if path=="/api/admin/accounts":
                self._auth(req,"admin")
                participants=set(read_json("settings.json").get("exam_participants") or [])
                sessions=latest_student_sessions(read_json("sessions.json")); now=datetime.now(timezone.utc)
                attempts=read_json("login_attempts.json")
                return self._json({"students":[{"student_id":sid,"full_name":s.get("full_name"),"active":s.get("active",True),"logged_in":session_is_online(sessions.get(sid),now),"last_ip":s.get("last_ip"),"last_seen":s.get("last_seen"),"exam_participant":sid in participants,"login":login_state_from(attempts.get(sid.casefold()))} for sid,s in read_json("students.json").items()]})
            if path=="/api/admin/submissions":
                self._auth(req,"admin"); students=read_json("students.json"); records=read_json("submissions.json"); result=[]
                assignments=read_json("assignments.json"); exams=read_json("exams.json")
                exam_names_by_release={}
                exam_files_by_release_student={}
                for exam in exams.values():
                    release=exam.get("release") if isinstance(exam,dict) else None
                    if not isinstance(release,dict) or not release.get("release_id"):
                        continue
                    release_id=release["release_id"]
                    exam_names_by_release[release_id]=exam.get("title")
                    release_assignments=release.get("assignments")
                    if isinstance(release_assignments,dict):
                        for assigned_student,exam_file in release_assignments.items():
                            if exam_file:
                                exam_files_by_release_student[(release_id,assigned_student)]=exam_file
                for sid,attempts in records.items():
                    release_attempts={}
                    for item in attempts:
                        release_id=item.get("release_id")
                        attempt=None
                        if isinstance(release_id,str) and release_id:
                            release_attempts[release_id]=release_attempts.get(release_id,0)+1
                            attempt=release_attempts[release_id]
                        assigned_exam_file=exam_files_by_release_student.get((release_id,sid))
                        current_assignment=assignments.get(sid,{})
                        if not assigned_exam_file and current_assignment.get("release_id")==release_id:
                            assigned_exam_file=current_assignment.get("exam_file")
                        result.append({**item,"student_id":sid,"full_name":students.get(sid,{}).get("full_name",""),
                                       "attempt":attempt,"exam_name":exam_names_by_release.get(release_id) or "\u004b\u0068\u00f4\u006e\u0067 \u0078\u00e1\u0063 \u0111\u1ecb\u006e\u0068",
                                       "exam_file":assigned_exam_file or "\u004b\u0068\u00f4\u006e\u0067 \u0078\u00e1\u0063 \u0111\u1ecb\u006e\u0068"})
                result.sort(key=lambda x:x.get("submitted_at",""),reverse=True); return self._json({"submissions":result})
            if path=="/api/admin/admins":
                self._auth(req,"admin"); return self._json({"admins":[{"username":n,"active":d.get("active",True),"created_at":d.get("created_at"),"created_by":d.get("created_by")} for n,d in read_json("admins.json").items()]})
            if path=="/api/admin/questions":
                self._auth(req,"admin"); return self._json({"questions":list_questions()})
            if path=="/api/admin/papers":
                self._auth(req,"admin"); return self._json({"papers":list_papers()})
            if path.startswith("/api/admin/papers/"):
                self._auth(req,"admin")
                paper_path=urllib.parse.unquote(path[len("/api/admin/papers/"):]).strip("/")
                if paper_path.endswith("/preview") and paper_path.count("/")==1:
                    paper_id=paper_path[:-len("/preview")]
                    version_ids=req.query.get("version_id",[])
                    draft_preview=req.query.get("draft",[])
                    return self._json({"preview":preview_paper(
                        paper_id, version_ids[0] if version_ids else None,
                        draft_only=bool(draft_preview and draft_preview[0] in {"1","true"}),
                    )})
                if not paper_path or "/" in paper_path: raise ClientError(404,"Paper was not found.")
                return self._json({"paper":get_paper(paper_path)})
            if path.startswith("/api/admin/questions/"):
                self._auth(req,"admin")
                question_id = urllib.parse.unquote(path[len("/api/admin/questions/"):]).strip("/")
                if not question_id or "/" in question_id:
                    raise ClientError(404, "Question was not found.")
                question = get_question(question_id)
                if not question:
                    raise ClientError(404, "Question was not found.")
                return self._json({"question":question})
            if path=="/api/admin/exam-records":
                self._auth(req,"admin"); _notify_scheduled_ends(general_exams.reconcile_scheduled_ends()); return self._json({"exams":general_exams.list_exams()})
            if path.startswith("/api/admin/exam-records/"):
                self._auth(req,"admin")
                exam_id=urllib.parse.unquote(path[len("/api/admin/exam-records/"):]).strip("/")
                _notify_scheduled_ends(general_exams.reconcile_scheduled_ends())
                if exam_id.endswith("/preview") and exam_id.count("/")==1:
                    return self._json({"preview":general_exams.preview_exam(exam_id[:-len("/preview")])})
                if not exam_id or "/" in exam_id: raise ClientError(404,"Không tìm thấy kỳ thi.")
                return self._json({"exam":general_exams.get_exam(exam_id)})
            if path=="/api/admin/exam-results":
                self._auth(req,"admin"); _notify_scheduled_ends(general_exams.reconcile_scheduled_ends()); return self._json({"exams":general_exams.list_result_exams()})
            if path.startswith("/api/admin/exam-results/"):
                self._auth(req,"admin")
                _notify_scheduled_ends(general_exams.reconcile_scheduled_ends())
                exam_id=urllib.parse.unquote(path[len("/api/admin/exam-results/"):]).strip("/")
                if not exam_id or "/" in exam_id: raise ClientError(404,"Exam was not found.")
                student_ids=req.query.get("student_id",[]); question_ids=req.query.get("question_id",[])
                return self._json(general_exams.get_exam_results(exam_id,student_id=student_ids[0] if student_ids else None,question_id=question_ids[0] if question_ids else None))
            if path=="/api/admin/code-results":
                self._auth(req,"admin")
                exam_ids=req.query.get("exam_id",[])
                if not exam_ids or not exam_ids[0]: raise ClientError(400,"exam_id is required.")
                student_ids=req.query.get("student_id",[]); question_ids=req.query.get("question_id",[])
                return self._json(get_admin_code_results(exam_ids[0],student_id=student_ids[0] if student_ids else None,question_id=question_ids[0] if question_ids else None))
            if path=="/api/admin/server-info":
                self._auth(req,"admin"); addresses=self._lan_addresses(); scheme="https" if (os.getenv("CSS_TLS_CERT") and os.getenv("CSS_TLS_KEY")) else "http"
                return self._json({"addresses":sorted(addresses),"current_url":f"{scheme}://{self.headers.get('host',f'127.0.0.1:{PORT}')}","port":PORT,"scheme":scheme,"websocket_port":WS_PORT})
            if path=="/api/student/exam":
                sess=self._auth(req,"student"); item=current_exam_for(sess["user_id"]); settings=read_json("settings.json")
                if not settings.get("exam_released") or not item or item.get("release_id")!=settings.get("exam_release_id"): raise ClientError(403,"Lượt thi đã kết thúc hoặc chưa được phân phối.")
                if not item.get("started_at"): raise ClientError(403,"Chỉ xem được đề sau khi bắt đầu làm bài.")
                if remaining_seconds(item)<=0: raise ClientError(403,"Đã hết giờ làm bài.")
                if not item.get("exam_file"): raise ClientError(404,"Lượt thi này không có file đề ZIP/PDF; dùng endpoint đề code.")
                target=(EXAM_DIR/item["exam_file"]).resolve()
                if target.parent!=EXAM_DIR.resolve() or not target.is_file() or target.suffix.lower() not in {".pdf",".txt",".png",".jpg",".jpeg",".gif",".webp"}: raise ClientError(404,"File đề không còn tồn tại.")
                audit("exam.viewed",sess["user_id"],client_ip(req),{"exam_file":target.name})
                ctype=mimetypes.guess_type(target.name)[0] or "application/octet-stream"
                return self._send(200,target.read_bytes(),ctype,{"Content-Disposition":inline_filename_header(target.name)})
            if path=="/api/student/status":
                sess=self._auth(req,"student"); _notify_scheduled_ends(general_exams.reconcile_scheduled_ends()); item=current_exam_for(sess["user_id"]); settings=read_json("settings.json")
                _notify_monitoring()
                try: exam_monitoring.flush_start_precheck(sess["user_id"])
                except (OSError, RuntimeError): pass # Retain the durable Start outbox for retry.
                notifications=read_json("notifications.json", [])
                personal=[item for item in notifications if item.get("student_id") in (None, sess["user_id"])]
                zip_state=zip_submission_eligibility(sess["user_id"],item,settings) if item and item.get("exam_file") and item.get("started_at") else None
                return self._json({"completion":exam_completion.completion_state(sess["user_id"]),"assigned":bool(item),"started":bool(item and item.get("started_at")),"active_exam_attempt":is_active_exam_attempt(sess["user_id"], settings, item),"practice_locked":(is_active_exam_attempt(sess["user_id"], settings, item) or bool(zip_state and zip_state.get("eligible"))),"zip_submission":zip_state,"exam_file":item.get("exam_file") if item and item.get("started_at") else None,"status":item.get("status") if item else "not_assigned","release_id":item.get("release_id") if item else None,"remaining_seconds":remaining_seconds(item or {}) if item and item.get("started_at") else None,"started_at":item.get("started_at") if item else None,"ends_at":item.get("ends_at") if item else None,"server_time":utc_now(),"exam_state":settings.get("exam_state") or "idle","notifications":personal[-10:],"exam_password_enabled":settings.get("exam_password_enabled",False),                "accepted_submission_extensions":settings.get("accepted_submission_extensions",[".zip"]),"published_exams":general_exams.published_for_students(sess["user_id"])})
            if path=="/api/student/code-exam":
                sess=self._auth(req,"student"); return self._json(get_student_code_exam(sess["user_id"]))
            if path=="/api/student/code/submission":
                sess=self._auth(req,"student"); question_ids=req.query.get("question_id",[])
                if not question_ids or not question_ids[0]: raise ClientError(400,"question_id is required.")
                return self._json(get_student_submission(sess["user_id"],question_ids[0]))
            if path=="/api/student/practice/progress":
                sess=self._practice_student(req)
                questions_data=read_json("questions.json")
                progress=get_progress_with_availability(sess["user_id"],questions_data)
                return self._json({"ok":True,"progress":progress,"catalog_token":compute_catalog_token(questions_data)})
            if path.startswith("/api/student/practice/questions/") and path.endswith("/run-status"):
                sess=self._practice_student(req)
                question_id=urllib.parse.unquote(path[len("/api/student/practice/questions/"):-len("/run-status")].strip("/"))
                if not question_id or "/" in question_id: raise ClientError(404,"Question not found.")
                active=get_active_run(sess["user_id"],question_id)
                if active:
                    return self._json({"active":True,"attempt_id":active["attempt_id"],"practice_revision":active["practice_revision"]})
                return self._json({"active":False,"attempt_id":None,"practice_revision":None})
            if path=="/api/student/practice/questions":
                sess=self._practice_student(req)
                questions_data=read_json("questions.json")
                catalog=get_practice_catalog(questions_data)
                token=compute_catalog_token(questions_data)
                return self._json({"ok":True,"questions":catalog,"catalog_token":token})
            if path.startswith("/api/student/practice/questions/"):
                sess=self._practice_student(req)
                question_id=urllib.parse.unquote(path[len("/api/student/practice/questions/"):].strip("/"))
                if not question_id or "/" in question_id: raise ClientError(404,"Question was not found.")
                q=get_question(question_id)
                if not q or not is_practice_eligible(q): raise ClientError(404,"Question was not found.")
                return self._json({"ok":True,"question":practice_public_projection(q)})
            if path.startswith("/admin/submissions/"):
                sess=self._auth(req,"admin"); parts=[urllib.parse.unquote(x) for x in path.split("/")[3:]]
                if len(parts)!=2: raise ClientError(404,"Không tìm thấy file bài nộp.")
                sid,filename=parts; records=read_json("submissions.json")
                submission=next((x for x in records.get(sid,[]) if x.get("filename")==filename and x.get("payload_retained",True)),None)
                if not submission: raise ClientError(404,"Submission payload not found.")
                try: target=resolve_submission_path(submission)
                except ValueError: raise ClientError(404,"Submission payload not found.")
                if not target.is_file(): raise ClientError(404,"Submission payload not found.")
                audit("admin.submission_downloaded",sess["user_id"],client_ip(req),{"student_id":sid,"filename":filename})
                return self._send(200,target.read_bytes(),mimetypes.guess_type(target.name)[0] or "application/octet-stream",{"Content-Disposition":f'attachment; filename="{target.name}"'})
            return self._send(404,"Không tìm thấy trang.")
        except (ClientError, SecurityError, CodeExamError, QuestionError, PaperError, ExamError, PracticeError) as e: return self._handle_error(e)
        except Exception:
            traceback.print_exc(); return self._json({"detail":"Lỗi máy chủ nội bộ."},500)

    def _get_user_record(self, sess):
        source="admins.json" if sess["role"]=="admin" else "students.json"; record=read_json(source).get(sess["user_id"])
        if not record or not record.get("active",True): raise ClientError(401,"Tài khoản không còn hoạt động.")
        return record

    def _practice_student(self, req):
        sess = self._auth(req, "student")
        self._get_user_record(sess)
        with transaction():
            require_practice_access(sess["user_id"])
        return sess

    def do_POST(self):
        try:
            body,req=self._parse_body(); path=req.path; f=req.form; sess=None
            if path=="/login":
                username=f.get("username","").strip(); password=f.get("password",""); ip=client_ip(req); key=username.casefold()
                allowed,seconds=login_allowed(key)
                if not allowed:
                    audit("auth.login_locked",username,ip,{"retry_after_seconds":seconds}); return self._html(self._render("login.html",error=f"Tài khoản tạm khóa. Vui lòng thử lại sau {max(1,seconds//60+1)} phút."),429)
                admins,students=read_json("admins.json"),read_json("students.json")
                role="admin" if username in admins else "student" if username in students else None
                record=admins.get(username) if role=="admin" else students.get(username) if role=="student" else None
                allowed=False
                if record and record.get("active",True):
                    allowed=verify_password(password,record.get("password_hash"))
                if not allowed:
                    seconds=record_login_failure(key); audit("auth.login_failed",username,ip,{"lockout_seconds":seconds}); msg="Thông tin đăng nhập không đúng."
                    if seconds: msg += " Đã khóa tạm trong 15 phút sau 3 lần sai."
                    elif role=="student":
                        remaining=login_state_from(read_json("login_attempts.json").get(key))["remaining_attempts"]
                        msg += f" Bạn còn {remaining} lần thử."
                    return self._html(self._render("login.html",error=msg),401)
                clear_login_failures(key)
                if role=="student":
                    sessions=read_json("sessions.json"); revoked=[k for k,v in sessions.items() if v.get("role")=="student" and v.get("user_id")==username]
                    for k in revoked: sessions.pop(k,None)
                    if revoked: write_json("sessions.json",sessions); audit("auth.previous_session_revoked",username,ip,{"revoked_sessions":len(revoked)})
                token=new_session(username,role,ip,self.headers.get("user-agent",""))
                if role=="student":
                    students[username]["last_ip"]=ip; students[username]["last_seen"]=utc_now(); write_json("students.json",students)
                    _notify_presence()
                audit("auth.login_success",username,ip,{"role":role}); return self._redirect("/admin" if role=="admin" else "/",cookie=token)
            if path=="/logout":
                sess=get_session(req)
                if sess:
                    logout_session(sess["token"])
                    if sess.get("role")=="student": _notify_presence()
                    audit("auth.logout",sess["user_id"],client_ip(req),{})
                return self._redirect("/login",clear_cookie=True)
            if path=="/api/admin/questions":
                sess=self._auth(req,"admin"); payload=self._json_body(req)
                question=create_question(payload,sess["user_id"],client_ip(req))
                return self._json({"ok":True,"question":question},201)
            if path=="/api/admin/papers":
                sess=self._auth(req,"admin")
                paper=create_paper(self._json_body(req),sess["user_id"],client_ip(req))
                return self._json({"ok":True,"paper":paper},201)
            if path=="/api/admin/papers/independent":
                sess=self._auth(req,"admin")
                paper=create_independent_paper(self._json_body(req),sess["user_id"],client_ip(req))
                return self._json({"ok":True,"paper":paper},201)
            if path.startswith("/api/admin/papers/"):
                sess=self._auth(req,"admin")
                paper_path=urllib.parse.unquote(path[len("/api/admin/papers/"):]).strip("/")
                parts=paper_path.split("/")
                if not parts[0] or len(parts)>2: raise ClientError(404,"Paper endpoint was not found.")
                paper_id=parts[0]
                action=parts[1] if len(parts)==2 else None
                payload=self._json_body(req)
                if getattr(self,"command","POST")=="PUT" and action is None:
                    return self._json({"ok":True,"paper":update_paper(paper_id,payload,sess["user_id"],client_ip(req))})
                if action=="update":
                    return self._json({"ok":True,"paper":update_paper(paper_id,payload,sess["user_id"],client_ip(req))})
                if action=="publish":
                    return self._json({"ok":True,"paper":publish_paper(paper_id,payload,sess["user_id"],client_ip(req))})
                if action=="draft-copy":
                    return self._json({"ok":True,"paper":create_draft_copy(paper_id,payload,sess["user_id"],client_ip(req))},201)
                if action=="archive":
                    return self._json({"ok":True,"paper":archive_paper(paper_id,payload,sess["user_id"],client_ip(req))})
                if action=="revoke":
                    return self._json({"ok":True,"paper":revoke_paper(paper_id,payload,sess["user_id"],client_ip(req))})
                if action=="restore":
                    return self._json({"ok":True,"paper":restore_paper(paper_id,payload,sess["user_id"],client_ip(req))})
                if action=="delete":
                    delete_paper(paper_id,payload,sess["user_id"],client_ip(req))
                    return self._json({"ok":True})
                raise ClientError(404,"Paper endpoint was not found.")
            if path.startswith("/api/admin/questions/") and path.endswith("/update"):
                sess=self._auth(req,"admin")
                question_id=urllib.parse.unquote(path[len("/api/admin/questions/"):-len("/update")].strip("/"))
                if not question_id or "/" in question_id: raise ClientError(404,"Question was not found.")
                payload=self._json_body(req)
                existing=get_question(question_id)
                if existing and existing.get("status")=="published" and isinstance(payload,dict):
                    payload=dict(payload); sample=payload.pop("sample_source",None)
                    result=update_published_question(question_id,payload,sample,sess["user_id"],client_ip(req))
                    return self._json({**result,"ok":True})
                question=update_question(question_id,payload,sess["user_id"],client_ip(req))
                return self._json({"ok":True,"question":question})
            if path.startswith("/api/admin/questions/") and (path.endswith("/revoke") or path.endswith("/restore")):
                sess=self._auth(req,"admin"); action=path.rsplit("/",1)[1]
                question_id=urllib.parse.unquote(path[len("/api/admin/questions/"):-len("/"+action)].strip("/"))
                if not question_id or "/" in question_id: raise ClientError(404,"Question was not found.")
                change=revoke_question if action=="revoke" else restore_question
                return self._json({"ok":True,"question":change(question_id,self._json_body(req),sess["user_id"],client_ip(req))})
            if path.startswith("/api/admin/questions/") and path.endswith("/duplicate"):
                sess=self._auth(req,"admin")
                question_id=urllib.parse.unquote(path[len("/api/admin/questions/"):-len("/duplicate")].strip("/"))
                if not question_id or "/" in question_id: raise ClientError(404,"Question was not found.")
                question=duplicate_question(question_id,self._json_body(req),sess["user_id"],client_ip(req))
                return self._json({"ok":True,"question":question},201)
            if path.startswith("/api/admin/questions/") and path.endswith("/archive"):
                sess=self._auth(req,"admin")
                question_id=urllib.parse.unquote(path[len("/api/admin/questions/"):-len("/archive")].strip("/"))
                if not question_id or "/" in question_id: raise ClientError(404,"Question was not found.")
                question=archive_question(question_id,self._json_body(req),sess["user_id"],client_ip(req))
                return self._json({"ok":True,"question":question})
            if path.startswith("/api/admin/questions/") and path.endswith("/delete"):
                sess=self._auth(req,"admin")
                question_id=urllib.parse.unquote(path[len("/api/admin/questions/"):-len("/delete")].strip("/"))
                if not question_id or "/" in question_id: raise ClientError(404,"Question was not found.")
                delete_question(question_id,self._json_body(req),sess["user_id"],client_ip(req))
                return self._json({"ok":True})
            if path.startswith("/api/admin/questions/") and path.endswith("/validate"):
                sess=self._auth(req,"admin"); question_id=urllib.parse.unquote(path[len("/api/admin/questions/"):-len("/validate")].strip("/")); payload=self._json_body(req)
                if not question_id or "/" in question_id: raise ClientError(404,"Question was not found.")
                result=validate_question_sample(question_id,payload.get("sample_source"),payload,sess["user_id"],client_ip(req))
                infra=result.get("error_category") in {"INVALID_REQUEST","JDK_NOT_FOUND","JUDGE_INFRA_ERROR","PROTOCOL_ERROR"}
                return self._json({"ok":not infra,**result},503 if infra else 200)
            if path=="/api/admin/questions/validate-candidate":
                sess=self._auth(req,"admin"); payload=self._json_body(req)
                result=validate_question_candidate(payload,payload.get("sample_source"),sess["user_id"],client_ip(req))
                infra=result.get("error_category") in {"INVALID_REQUEST","JDK_NOT_FOUND","JUDGE_INFRA_ERROR","PROTOCOL_ERROR"}
                return self._json({"ok":not infra,**result},503 if infra else 200)
            if path=="/api/admin/questions/publish-candidate":
                sess=self._auth(req,"admin"); payload=self._json_body(req)
                result=publish_question_candidate(payload,payload.get("sample_source"),sess["user_id"],client_ip(req))
                infra=result.get("error_category") in {"INVALID_REQUEST","JDK_NOT_FOUND","JUDGE_INFRA_ERROR","PROTOCOL_ERROR"}
                return self._json({"ok":not infra,**result},503 if infra else 200)
            if path.startswith("/api/admin/questions/") and path.endswith("/publish"):
                sess=self._auth(req,"admin"); question_id=urllib.parse.unquote(path[len("/api/admin/questions/"):-len("/publish")].strip("/"))
                if not question_id or "/" in question_id: raise ClientError(404,"Question was not found.")
                question=publish_question(question_id,self._json_body(req),sess["user_id"],client_ip(req))
                return self._json({"ok":True,"question":question,"validation":question.get("validation")},200)
            if path.startswith("/api/admin/exam-results/"):
                sess=self._auth(req,"admin")
                parts=[urllib.parse.unquote(part) for part in path[len("/api/admin/exam-results/"):].strip("/").split("/")]
                if len(parts)!=2 or "/" in parts[0]: raise ClientError(404,"Endpoint was not found.")
                exam_id,action=parts
                if action not in {"regrade","regrade-student"}: raise ClientError(404,"Endpoint was not found.")
                payload=self._json_body(req)
                use_latest_spec=payload.get("use_latest_spec",False)
                if not isinstance(use_latest_spec,bool): raise ClientError(400,"use_latest_spec must be a boolean.")
                if action=="regrade":
                    submission_id=payload.get("submission_id")
                    if not isinstance(submission_id,str) or not submission_id: raise ClientError(400,"submission_id is required.")
                    result=general_exams.regrade_exam_submission(exam_id,submission_id,sess["user_id"],client_ip(req),use_latest_spec=use_latest_spec)
                    return self._json({"ok":True,"submission":result})
                student_id=payload.get("student_id"); question_id=payload.get("question_id")
                if not isinstance(student_id,str) or not student_id: raise ClientError(400,"student_id is required.")
                if question_id is not None and (not isinstance(question_id,str) or not question_id): raise ClientError(400,"question_id must be a non-empty string.")
                result=general_exams.regrade_exam_student(exam_id,student_id,sess["user_id"],client_ip(req),question_id=question_id,use_latest_spec=use_latest_spec)
                return self._json({"ok":True,"result":result})
            if path.startswith("/api/admin/code-results/") and path.endswith("/regrade-student"):
                sess=self._auth(req,"admin")
                exam_id=urllib.parse.unquote(path[len("/api/admin/code-results/"):-len("/regrade-student")].strip("/"))
                if not exam_id or "/" in exam_id: raise ClientError(404,"Code exam was not found.")
                payload=self._json_body(req)
                student_id=payload.get("student_id"); question_id=payload.get("question_id"); use_latest_spec=payload.get("use_latest_spec",False)
                if not isinstance(student_id,str) or not student_id: raise ClientError(400,"student_id is required.")
                if question_id is not None and (not isinstance(question_id,str) or not question_id): raise ClientError(400,"question_id must be a non-empty string.")
                if not isinstance(use_latest_spec,bool): raise ClientError(400,"use_latest_spec must be a boolean.")
                result=regrade_student_exam(exam_id,student_id,sess["user_id"],client_ip(req),question_id=question_id,use_latest_spec=use_latest_spec)
                _notify_student(student_id,"student_completion_changed"); _notify_monitoring()
                return self._json({"ok":True,"result":result})
            if path.startswith("/api/admin/code-results/") and path.endswith("/regrade"):
                sess=self._auth(req,"admin")
                exam_id=urllib.parse.unquote(path[len("/api/admin/code-results/"):-len("/regrade")].strip("/"))
                if not exam_id or "/" in exam_id: raise ClientError(404,"Code exam was not found.")
                payload=self._json_body(req)
                submission_id=payload.get("submission_id")
                if not isinstance(submission_id,str) or not submission_id:
                    raise ClientError(400,"submission_id is required.")
                use_latest_spec=payload.get("use_latest_spec",False)
                if not isinstance(use_latest_spec,bool):
                    raise ClientError(400,"use_latest_spec must be a boolean.")
                student_id=next((sid for sid,records in read_json("code_submissions.json").items()
                                 if any(item.get("id")==submission_id for item in records)),None)
                result=regrade_submission(exam_id,submission_id,sess["user_id"],client_ip(req),use_latest_spec=use_latest_spec)
                if student_id: _notify_student(student_id,"student_completion_changed")
                _notify_monitoring()
                return self._json({"ok":True,"submission":result})
            if path=="/api/admin/exam-records":
                sess=self._auth(req,"admin")
                return self._json({"ok":True,"exam":general_exams.create_exam(self._json_body(req),sess["user_id"],client_ip(req))},201)
            if path.startswith("/api/admin/exam-records/"):
                sess=self._auth(req,"admin"); parts=[urllib.parse.unquote(x) for x in path[len("/api/admin/exam-records/"):].strip("/").split("/")]
                if len(parts)!=2: raise ClientError(404,"Không tìm thấy endpoint.")
                exam_id,action=parts; actor=sess["user_id"]; ip=client_ip(req)
                if action=="update":
                    updated=general_exams.update_exam(exam_id,self._json_body(req),actor,ip)
                    _notify_release(updated); _notify_monitoring()
                    return self._json({"ok":True,"exam":updated})
                if action=="schedule":
                    _notify_scheduled_ends(general_exams.reconcile_scheduled_ends())
                    updated=general_exams.update_schedule(exam_id,self._json_body(req),actor,ip)
                    _notify_release(updated); _notify_monitoring()
                    return self._json({"ok":True,"exam":updated})
                actions={"publish":general_exams.publish_exam,"revoke":general_exams.revoke_exam,"start":general_exams.start_exam,"end":general_exams.end_exam,"copy":general_exams.copy_exam}
                if action in actions:
                    if action in {"start", "end"}: _notify_scheduled_ends(general_exams.reconcile_scheduled_ends())
                    changed=actions[action](exam_id,actor,ip)
                    if action in {"publish","revoke","start","end"}:
                        _notify_release(changed); _notify_monitoring()
                    return self._json({"ok":True,"exam":changed})
                if action=="delete":
                    deleted=general_exams.delete_exam(exam_id,actor,ip); _notify_monitoring()
                    return self._json({"ok":True,**deleted})
                raise ClientError(404,"Không tìm thấy endpoint.")
            if path=="/api/admin/accounts/import":
                sess=self._auth(req,"admin"); text=f.get("pasted_text",""); file=req.files.get("account_file")
                if file and file.get("filename"):
                    if not file["filename"].lower().endswith(".txt"): raise ClientError(400,"Chỉ chấp nhận file .txt.")
                    payload=file["data"]
                    if len(payload)>2*1024*1024: raise ClientError(413,"File danh sách vượt quá 2 MiB.")
                    try: text += "\n"+payload.decode("utf-8-sig",errors="strict")
                    except UnicodeDecodeError: raise ClientError(400,"File .txt phải được mã hóa UTF-8.")
                rows,errors=parse_accounts(text); students=read_json("students.json"); created=[]; duplicates=[]
                for row in rows:
                    sid=row["student_id"]
                    if sid in students: duplicates.append(sid); continue
                    students[sid]={"student_id":sid,"full_name":row["full_name"],"password_hash":hash_password(row["password"]),"password_kind":"dob","active":True,"created_at":utc_now(),"last_ip":None,"last_seen":None,"must_change_password":False}; created.append(sid)
                write_json("students.json",students); audit("admin.accounts_imported",sess["user_id"],client_ip(req),{"created":len(created),"duplicates":duplicates,"parse_errors":errors})
                return self._json({"created_count":len(created),"created":created,"duplicates":duplicates,"errors":errors,"valid_rows":len(rows)})
            if path=="/api/admin/exam-participants":
                sess=self._auth(req,"admin")
                raw = f.get("student_ids", "")
                ids = [item.strip() for item in raw.replace(",", "\n").splitlines() if item.strip()]
                if not ids:
                    raise ClientError(400, "Hãy chọn hoặc nhập ít nhất một MSSV.")
                if len(ids) > 10000 or any(len(item) > 80 or not item.isalnum() for item in ids):
                    raise ClientError(400, "Danh sách MSSV không hợp lệ.")
                ids = list(dict.fromkeys(ids))
                students = read_json("students.json")
                created = []
                for sid in ids:
                    if sid not in students:
                        students[sid] = {"student_id": sid, "full_name": "Chưa cập nhật", "password_hash": hash_password(sid), "password_kind": "student_id", "active": True, "created_at": utc_now(), "last_ip": None, "last_seen": None, "must_change_password": True}
                        created.append(sid)
                settings = read_json("settings.json")
                if settings.get("exam_state") == "started" or settings.get("exam_released"):
                    raise ClientError(409, "Không thể thay đổi danh sách dự thi khi kỳ thi đã bắt đầu.")
                settings["exam_participants"] = ids
                write_json("students.json", students)
                write_json("settings.json", settings)
                audit("admin.exam_participants_updated", sess["user_id"], client_ip(req), {"count": len(ids), "created": len(created)})
                return self._json({"ok": True, "student_ids": ids, "created": created, "count": len(ids)})
            if path.startswith("/api/admin/accounts/") and path.endswith("/reset-password"):
                sess=self._auth(req,"admin"); sid=urllib.parse.unquote(path[len("/api/admin/accounts/"):-len("/reset-password")].strip("/")); password=f.get("new_password","")
                if not password.strip() or len(password)>200: raise ClientError(400,"Mật khẩu mới không hợp lệ.")
                students=read_json("students.json")
                if sid not in students: raise ClientError(404,"Không tìm thấy MSSV.")
                students[sid]["password_hash"]=hash_password(password); students[sid]["password_kind"]="custom"; write_json("students.json",students)
                sessions={k:v for k,v in read_json("sessions.json").items() if not (v.get("role")=="student" and v.get("user_id")==sid)}; write_json("sessions.json",sessions)
                audit("admin.password_reset",sess["user_id"],client_ip(req),{"student_id":sid}); return self._json({"ok":True})
            if path.startswith("/api/admin/accounts/") and path.endswith("/unlock-login"):
                sess=self._auth(req,"admin"); sid=urllib.parse.unquote(path[len("/api/admin/accounts/"):-len("/unlock-login")].strip("/"))
                clear_login_failures(sid.casefold())
                audit("admin.login_lockout_cleared",sess["user_id"],client_ip(req),{"student_id":sid})
                return self._json({"ok":True})
            if path.startswith("/api/admin/accounts/") and path.endswith("/toggle"):
                sess=self._auth(req,"admin"); sid=urllib.parse.unquote(path[len("/api/admin/accounts/"):-len("/toggle")].strip("/")); students=read_json("students.json")
                if sid not in students: raise ClientError(404,"Không tìm thấy MSSV.")
                students[sid]["active"]=not students[sid].get("active",True); write_json("students.json",students)
                if not students[sid]["active"]:
                    sessions={k:v for k,v in read_json("sessions.json").items() if not (v.get("role")=="student" and v.get("user_id")==sid)}; write_json("sessions.json",sessions)
                _notify_presence()
                audit("admin.account_toggled",sess["user_id"],client_ip(req),{"student_id":sid,"active":students[sid]["active"]}); return self._json({"active":students[sid]["active"]})
            if path=="/api/admin/settings":
                sess=self._auth(req,"admin")
                try: duration=int(f.get("exam_duration_minutes","90")); max_sub=int(f.get("max_submissions","1"))
                except ValueError: raise ClientError(400,"Thời lượng hoặc số lần nộp không hợp lệ.")
                policy=f.get("submission_policy","once")
                if not 1<=duration<=1440: raise ClientError(400,"Thời lượng phải từ 1 đến 1440 phút.")
                if policy not in {"once","configurable"}: raise ClientError(400,"Chính sách nộp không hợp lệ.")
                if not 1<=max_sub<=20: raise ClientError(400,"Số lần nộp phải từ 1 đến 20.")
                settings=read_json("settings.json")
                if settings.get("exam_released"): raise ClientError(409,"Không thể thay đổi cấu hình khi kỳ thi đang được phát. Hãy kết thúc lượt thi trước.")
                enabled=f.get("exam_password_enabled","false").lower() in {"true","1","on","yes"}; password=f.get("exam_password","")
                if enabled and password: settings["exam_password_hash"]=hash_password(password)
                elif enabled and not settings.get("exam_password_hash"): raise ClientError(400,"Hãy nhập mật khẩu đề khi bật tùy chọn này.")
                elif not enabled: settings["exam_password_hash"]=None
                extension_values = f.get("accepted_submission_extensions", ".zip").replace(",", " ").split()
                accepted_extensions = sorted({value if value.startswith(".") else f".{value}" for value in extension_values if value})
                if not accepted_extensions or any(len(value) > 10 for value in accepted_extensions):
                    raise ClientError(400, "Danh sách loại file nộp không hợp lệ.")
                settings.update({"exam_duration_minutes":duration,"submission_policy":policy,"max_submissions":max_sub,"overwrite_previous":f.get("overwrite_previous","false").lower() in {"true","1","on","yes"},"exam_password_enabled":enabled,"accepted_submission_extensions":accepted_extensions}); write_json("settings.json",settings)
                audit("admin.settings_updated",sess["user_id"],client_ip(req),{"exam_duration_minutes":duration,"submission_policy":policy,"max_submissions":max_sub,"exam_password_enabled":enabled}); return self._json({"ok":True,"settings":settings})
            if path=="/api/admin/distribute":
                self._auth(req,"admin")
                raise ClientError(410,"Legacy distribution is disabled. Use the General Exam publish and release workflow.")
                sess=self._auth(req,"admin"); mode=f.get("mode","random"); config={}
                try:
                    selected_files = [value for value in f.get("exam_files", "").split(",") if value]
                    if mode=="selected": config={"exam_files":selected_files}
                    elif mode=="random": config={"exam_files":selected_files}
                    elif mode=="parity": config={"even_exam":f.get("even_exam",""),"odd_exam":f.get("odd_exam","")}
                    elif mode=="custom":
                        try:
                            modulus=int(f.get("custom_modulus","0"))
                        except ValueError:
                            raise ValueError("Số chia không hợp lệ.")
                        config={"last_digit_map":json.loads(f.get("last_digit_map","{}")),"custom_modulus":modulus,"exam_files":selected_files}
                    if f.get("code_exam_id"):
                        config["code_exam_id"]=f.get("code_exam_id").strip()
                        config["code_only"]=f.get("code_only","false").lower() in {"true","1","on","yes"}
                    result=distribute_exams(mode,config)
                except CodeExamError as e: raise ClientError(e.status,str(e))
                except (ValueError,json.JSONDecodeError) as e: raise ClientError(400,str(e))
                audit("admin.exam_distributed",sess["user_id"],client_ip(req),{"release_id":result["release_id"],"mode":mode}); return self._json(result)
            if path=="/api/admin/end-exam":
                sess=self._auth(req,"admin")
                try:
                    with transaction():
                        ended=end_exam_session()
                        release_student_exam_scores(ended["release_id"])
                except ValueError as e: raise ClientError(409,str(e))
                audit("admin.exam_ended",sess["user_id"],client_ip(req),{"release_id":ended["release_id"],"ended_at":ended["ended_at"]})
                _notify_release_id(ended["release_id"],"student_completion_changed"); _notify_monitoring()
                return self._json({"ok":True,"note":"Lượt thi đã kết thúc; các đề đã phát của lượt cũ vẫn được giữ trong log nhưng không còn cho phép bắt đầu mới."})
            if path=="/api/admin/start-exam":
                self._auth(req,"admin")
                raise ClientError(410,"Legacy exam start is disabled. Start the published Exam from Teacher Exam Management.")
                try: settings=start_exam_session()
                except ValueError as e: raise ClientError(409,str(e))
                return self._json({"ok":True,"state":settings["exam_state"],"started_at":settings["exam_started_at"]})
            if path.startswith("/api/admin/students/") and path.endswith("/force-submit"):
                sess=self._auth(req,"admin"); sid=urllib.parse.unquote(path[len("/api/admin/students/"):-len("/force-submit")])
                with transaction():
                    assignments=read_json("assignments.json"); item=assignments.get(sid)
                    if not item: raise ClientError(404,"Sinh viên không có bài thi đang hoạt động.")
                    if item.get("exam_file") and item.get("status") == "submitted":
                        zip_state=zip_submission_eligibility(sid,item,read_json("settings.json"))
                        if zip_state.get("reason") == "quota_exhausted":
                            return self._json({"ok":True,"already_complete":True})
                        if not zip_state.get("eligible"):
                            raise ClientError(409,"ZIP attempt is no longer eligible for Force Submit.")
                    elif item.get("status") not in {"assigned","in_progress"}:
                        raise ClientError(404,"Sinh viên không có bài thi đang hoạt động.")
                    if item.get("forced_submit") or item.get("finalized_at"):
                        raise ClientError(409,"The Student attempt is already terminated.")
                    item.update({"status":"submitted","forced_submit":True,"forced_submit_at":utc_now()}); assignments[sid]=item; write_json("assignments.json",assignments)
                audit("admin.forced_submission",sess["user_id"],client_ip(req),{"student_id":sid}); _notify_student(sid,"student_completion_changed"); _notify_monitoring(); return self._json({"ok":True})
            if path=="/api/admin/monitor/adjust-time":
                sess=self._auth(req,"admin")
                try: minutes=int(f.get("minutes",""))
                except (TypeError,ValueError): raise ClientError(400,"Số phút điều chỉnh phải là số nguyên.")
                if minutes < -1440 or minutes > 1440: raise ClientError(400,"Số phút điều chỉnh phải trong khoảng -1440 đến 1440.")
                changed_students=[]; unchanged=[]; skipped=[]
                with transaction():
                    now=datetime.now(timezone.utc)
                    settings=read_json("settings.json")
                    release_id=settings.get("exam_release_id")
                    if settings.get("exam_state")!="started" or not settings.get("exam_released") or not release_id:
                        raise ClientError(409,"Không có Release đang diễn ra để điều chỉnh.")
                    timing=general_exams.release_timing(release_id)
                    if not timing or not timing.get("scheduled_end_at"):
                        raise ClientError(409,"Release hiện tại không có Scheduled End hợp lệ.")
                    assignments=read_json("assignments.json")
                    submissions=read_json("submissions.json")
                    for sid,item in assignments.items():
                        if not isinstance(item,dict) or item.get("release_id")!=release_id:
                            continue
                        reason=None
                        if not item.get("started_at"):
                            reason="not_started"
                        elif item.get("forced_submit") or item.get("finalized_at"):
                            reason="finalized"
                        elif item.get("exam_file"):
                            zip_state=zip_submission_eligibility(sid,item,settings,submissions,now)
                            if not zip_state.get("eligible"):
                                reason={"deadline":"expired","quota_exhausted":"zip_quota_exhausted","not_started":"not_started"}.get(zip_state.get("reason"),"ineligible")
                        elif not is_active_exam_attempt(sid,settings,item,now):
                            try:
                                deadline=datetime.fromisoformat(item.get("ends_at",""))
                                if deadline.tzinfo is None: deadline=deadline.replace(tzinfo=timezone.utc)
                                reason="expired" if now>=deadline.astimezone(timezone.utc) else "ineligible"
                            except (TypeError,ValueError):
                                reason="no_valid_deadline"
                        if reason:
                            skipped.append({"student_id":sid,"reason":reason})
                            continue
                        try:
                            adjustment=general_exams.adjusted_effective_deadline(item["ends_at"],minutes,timing["scheduled_end_at"])
                            candidate=datetime.fromisoformat(adjustment["ends_at"])
                            if candidate.tzinfo is None: candidate=candidate.replace(tzinfo=timezone.utc)
                        except (KeyError,TypeError,ValueError,ExamError):
                            skipped.append({"student_id":sid,"reason":"no_valid_deadline"})
                            continue
                        if minutes<0 and candidate.astimezone(timezone.utc)<=now:
                            skipped.append({"student_id":sid,"reason":"adjustment_would_expire_attempt"})
                            continue
                        if not adjustment["changed"]:
                            unchanged.append({"student_id":sid,"reason":"deadline_unchanged_or_at_scheduled_end"})
                            continue
                        item["ends_at"]=adjustment["ends_at"]
                        assignments[sid]=item
                        changed_students.append({"student_id":sid,"applied_minutes":adjustment["applied_minutes"],"ends_at":item["ends_at"]})
                    if changed_students:
                        write_json("assignments.json",assignments)
                audit("admin.exam_time_bulk_adjusted",sess["user_id"],client_ip(req),{"release_id":release_id,"requested_minutes":minutes,"applied_count":len(changed_students),"unchanged_count":len(unchanged),"skipped_count":len(skipped)})
                for result in changed_students: _notify_student(result["student_id"],"student_deadline_changed")
                if changed_students: _notify_monitoring()
                return self._json({"ok":True,"release_id":release_id,"requested_minutes":minutes,"applied_count":len(changed_students),"unchanged_count":len(unchanged),"skipped_count":len(skipped),"applied":changed_students,"unchanged":unchanged,"skipped":skipped})
            if path.startswith("/api/admin/students/") and path.endswith("/adjust-time"):
                sess=self._auth(req,"admin"); sid=urllib.parse.unquote(path[len("/api/admin/students/"):-len("/adjust-time")]);
                try: minutes=int(f.get("minutes",""))
                except (TypeError,ValueError): raise ClientError(400,"Số phút điều chỉnh phải là số nguyên.")
                if minutes < -1440 or minutes > 1440: raise ClientError(400,"Số phút điều chỉnh không hợp lệ.")
                with transaction():
                    settings=read_json("settings.json"); assignments=read_json("assignments.json"); item=assignments.get(sid)
                    if not item or not item.get("ends_at"):
                        raise ClientError(409,"Cannot adjust time: the Student has no active exam attempt.")
                    if item.get("exam_file"):
                        eligible=zip_submission_eligibility(sid,item,settings).get("eligible",False)
                    else:
                        eligible=is_active_exam_attempt(sid, settings, item)
                    if item.get("forced_submit") or item.get("finalized_at") or not eligible:
                        raise ClientError(409,"Cannot adjust time: the attempt is unstarted, expired, submitted/finalized, or the Exam has ended.")
                    timing=general_exams.release_timing(item.get("release_id"))
                    if not timing or not timing.get("scheduled_end_at"):
                        raise ClientError(409,"Cannot adjust time: the active Release has no scheduled cutoff.")
                    adjustment=general_exams.adjusted_effective_deadline(item["ends_at"],minutes,timing["scheduled_end_at"])
                    item["ends_at"]=adjustment["ends_at"]; assignments[sid]=item
                    if adjustment["changed"]: write_json("assignments.json",assignments)
                applied_minutes=adjustment["applied_minutes"]
                audit("admin.exam_time_adjusted",sess["user_id"],client_ip(req),{"student_id":sid,"requested_minutes":minutes,"applied_minutes":applied_minutes,"ends_at":item["ends_at"]})
                if adjustment["changed"]: _notify_student(sid,"student_deadline_changed"); _notify_monitoring()
                return self._json({"ok":True,"changed":adjustment["changed"],"requested_minutes":minutes,"applied_minutes":applied_minutes,"ends_at":item["ends_at"]})
            if path=="/api/admin/notifications":
                sess=self._auth(req,"admin"); message=f.get("message","").strip(); raw_targets=f.get("student_ids","").strip()
                if not message or len(message)>1000: raise ClientError(400,"Nội dung thông báo không hợp lệ.")
                students=read_json("students.json")
                targets=[sid.strip() for sid in raw_targets.split(",") if sid.strip()] if raw_targets else [None]
                if any(target is not None and target not in students for target in targets): raise ClientError(404,"Không tìm thấy một hoặc nhiều MSSV.")
                notifications=read_json("notifications.json",[])
                notifications.extend({"id":secrets.token_hex(8),"student_id":target,"message":message,"created_at":utc_now(),"created_by":sess["user_id"]} for target in targets)
                write_json("notifications.json",notifications)
                audit("admin.notification_sent",sess["user_id"],client_ip(req),{"recipient_count":len(students) if targets == [None] else len(targets),"targeted":targets != [None]})
                return self._json({"ok":True,"recipient_count":len(students) if targets == [None] else len(targets)})
            if path.startswith("/api/student/practice/questions/") and path.endswith("/update"):
                sess=self._practice_student(req)
                question_id=urllib.parse.unquote(path[len("/api/student/practice/questions/"):-len("/update")].strip("/"))
                if not question_id or "/" in question_id: raise ClientError(404,"Question not found.")
                payload=self._json_body(req)
                update_question_progress(
                    sess["user_id"],question_id,
                    payload.get("expected_attempt_id"),
                    payload.get("old_practice_revision"),
                    payload.get("new_practice_revision"),
                )
                return self._json({"ok":True})
            if path=="/api/student/practice/run":
                sess=self._practice_student(req)
                payload=self._json_body(req)
                allowed={"question_id","expected_practice_revision","attempt_id","source_code"}
                if not isinstance(payload,dict) or set(payload)-allowed:
                    raise PracticeError("Request contains unsupported fields.",422,"INVALID_REQUEST")
                return self._json(run_practice(sess["user_id"],payload))
            if path=="/api/student/start":
                sess=self._auth(req,"student")
                precheck=f.get("confirmed_multiple_tabs", "false")
                if precheck not in {"true", "false"}: raise ClientError(400,"confirmed_multiple_tabs must be true or false.")
                try:
                    _notify_scheduled_ends(general_exams.reconcile_scheduled_ends())
                    with transaction():
                        settings=read_json("settings.json")
                        release_id=settings.get("exam_release_id")
                        timing=general_exams.release_timing(release_id) if release_id else None
                        if not timing:
                            raise ClientError(409,"This running release has no valid schedule and duration contract. Student Start is unavailable.")
                        item=start_exam(sess["user_id"],f.get("exam_password",""),client_ip(req),confirmed_multiple_tabs=precheck=="true",duration_minutes=timing["duration_minutes"],scheduled_end_at=timing["scheduled_end_at"])
                        general_exams.record_student_start(release_id,sess["user_id"],item["started_at"])
                        try: exam_monitoring.flush_start_precheck(sess["user_id"])
                        except (OSError, RuntimeError): pass # Durable assignment outbox retries on status/repeated Start.
                except PermissionError as e: raise ClientError(403,str(e))
                except ValueError as e: raise ClientError(400,str(e))
                _notify_student(sess["user_id"],"student_exam_changed"); _notify_monitoring()
                return self._json({"ok":True,"exam_file":item["exam_file"],"started_at":item["started_at"],"ends_at":item["ends_at"],"remaining_seconds":remaining_seconds(item)})
            if path=="/api/student/code/run":
                sess=self._auth(req,"student"); payload=self._json_body(req)
                question_id=payload.get("question_id"); source_code=payload.get("source_code")
                if not isinstance(question_id,str) or not question_id: raise ClientError(400,"question_id is required.")
                result=run_pretest(sess["user_id"],question_id,source_code,client_ip(req))
                infra=result.get("error_category") in {"INVALID_REQUEST","JDK_NOT_FOUND","JUDGE_INFRA_ERROR","PROTOCOL_ERROR"}
                return self._json({"ok":not infra,**result},503 if infra else 200)
            if path=="/api/student/code/submit":
                sess=self._auth(req,"student"); payload=self._json_body(req)
                question_id=payload.get("question_id"); source_code=payload.get("source_code")
                if not isinstance(question_id,str) or not question_id: raise ClientError(400,"question_id is required.")
                submission,graded=submit_code(sess["user_id"],question_id,source_code,client_ip(req))
                _notify_student(sess["user_id"],"student_completion_changed" if graded else "student_exam_changed"); _notify_monitoring()
                if not graded:
                    return self._json({"ok":False,"submission":submission},503)
                return self._json({"ok":True,"submission":submission},201)
            if path=="/api/student/code/submit-exam":
                sess=self._auth(req,"student"); payload=self._json_body(req)
                if not isinstance(payload.get("automatic",False),bool): raise ClientError(422,"automatic must be a boolean.")
                result=submit_code_exam(sess["user_id"],payload.get("answers"),client_ip(req),expected_exam_id=payload.get("exam_id"),automatic=payload.get("automatic",False))
                _notify_student(sess["user_id"],"student_completion_changed"); _notify_monitoring()
                return self._json(result)
            if path=="/api/student/code/draft":
                sess=self._auth(req,"student"); payload=self._json_body(req)
                return self._json(exam_completion.save_code_drafts(sess["user_id"],payload.get("exam_id"),payload.get("answers")))
            if path=="/api/student/finalize":
                sess=self._auth(req,"student")
                was_finalized=exam_completion.completion_state(sess["user_id"]).get("finalized",False)
                exam_completion.finalize_due_attempts(sess["user_id"])
                if not was_finalized and exam_completion.completion_state(sess["user_id"]).get("finalized"):
                    _notify_student(sess["user_id"],"student_completion_changed"); _notify_monitoring()
                return self._json(exam_completion.completion_state(sess["user_id"]))
            if path=="/api/student/submit":
                sess=self._auth(req,"student"); file=req.files.get("file")
                if not file or not file.get("filename") or not file["filename"].lower().endswith(".zip"): raise ClientError(400,"Chỉ chấp nhận file .zip.")
                data=file["data"]
                if len(data)>MAX_REQUEST_SIZE: raise ClientError(413,"File vượt giới hạn 50 MiB.")
                try: record=accept_submission(sess["user_id"],file["filename"],data,client_ip(req))
                except SubmissionStorageError as e: raise ClientError(500,str(e))
                except ValueError as e: raise ClientError(400,str(e))
                zip_state=zip_submission_eligibility(sess["user_id"])
                _notify_student(sess["user_id"],"student_exam_changed"); _notify_monitoring()
                return self._json({"ok":True,"submission":record,"zip_submission":zip_state})
            if path=="/api/student/telemetry":
                sess=self._auth(req,"student")
                settings=read_json("settings.json"); assignment=current_exam_for(sess["user_id"])
                if assignment and assignment.get("exam_file"):
                    return self._json({"ok":True,"recorded":False,"reason":"zip_exam"})
                if not is_active_exam_attempt(sess["user_id"], settings, assignment):
                    return self._json({"ok":True})
                sessions=read_json("sessions.json"); token_key=sess.get("token_key")
                current=sessions.get(token_key)
                if not current: raise ClientError(401,"Phiên đăng nhập không hợp lệ.")
                def flag(name, default=False):
                    return f.get(name, str(default)).lower() in {"true","1","on","yes"}
                try: tab_count=max(1,min(20,int(f.get("tab_count","1"))))
                except ValueError: tab_count=1
                current["telemetry"]={"visibility":"hidden" if f.get("visibility")=="hidden" else "visible","focused":flag("focused",True),"tab_count":tab_count,"browser":f.get("browser","")[:80],"updated_at":utc_now(),"release_id":assignment.get("release_id")}
                current["last_seen"]=utc_now(); sessions[token_key]=current; write_json("sessions.json",sessions)
                _notify_monitoring()
                return self._json({"ok":True})
            if path=="/api/student/telemetry/event":
                sess=self._auth(req,"student")
                if len(body)>4096: raise ClientError(413,"Telemetry event request exceeds 4 KiB.")
                payload=self._json_body(req)
                event_id=payload.get("event_id"); event_type=payload.get("event_type")
                client_time=payload.get("client_occurred_at")
                client_release_id=payload.get("release_id")
                if not isinstance(client_release_id,str) or not client_release_id or len(client_release_id)>160:
                    raise ClientError(400,"release_id must identify the browser event's active attempt.")
                with transaction():
                    settings=read_json("settings.json")
                    assignment=current_exam_for(sess["user_id"])
                    if assignment and assignment.get("exam_file"):
                        return self._json({"ok":True,"recorded":False,"reason":"zip_exam"})
                    if not is_active_exam_attempt(sess["user_id"],settings,assignment):
                        return self._json({"ok":True,"recorded":False,"reason":"inactive_attempt"})
                    if assignment.get("release_id")!=client_release_id:
                        return self._json({"ok":True,"recorded":False,"reason":"attempt_mismatch"})
                    try:
                        event,created=exam_monitoring.record_event(
                            sess["user_id"],assignment["release_id"],event_id,event_type,client_time
                        )
                    except exam_monitoring.MonitoringEventError as exc:
                        raise ClientError(400,str(exc)) from exc
                if created: _notify_monitoring()
                return self._json({"ok":True,"recorded":created,"event":event})
            if path=="/api/admin/admins":
                sess=self._auth(req,"admin"); username=f.get("username","").strip(); password=f.get("password","")
                if not username or len(username)>80 or not all(c.isalnum() or c in "._-@" for c in username): raise ClientError(400,"Tên Admin không hợp lệ.")
                if len(password)<10 or len(password)>200: raise ClientError(400,"Mật khẩu Admin phải dài ít nhất 10 ký tự.")
                admins=read_json("admins.json")
                if username in admins or username in read_json("students.json"): raise ClientError(409,"Tên tài khoản đã tồn tại.")
                admins[username]={"username":username,"password_hash":hash_password(password),"active":True,"created_at":utc_now(),"created_by":sess["user_id"]}; write_json("admins.json",admins); audit("admin.admin_created",sess["user_id"],client_ip(req),{"new_admin":username})
                return self._json({"ok":True,"username":username})
            return self._json({"detail":"Không tìm thấy endpoint."},404)
        except (ClientError, SecurityError, CodeExamError, QuestionError, PaperError, ExamError, PracticeError) as e: return self._handle_error(e)
        except Exception:
            traceback.print_exc(); return self._json({"detail":"Lỗi máy chủ nội bộ."},500)

    def do_DELETE(self):
        try:
            req=self._request(); path=req.path
            if path.startswith("/api/student/practice/progress/"):
                sess=self._practice_student(req)
                question_id=urllib.parse.unquote(path[len("/api/student/practice/progress/"):].strip("/"))
                if not question_id or "/" in question_id: raise ClientError(404,"Question not found.")
                delete_student_question_progress(sess["user_id"],question_id)
                return self._json({"ok":True})
            return self._json({"detail":"Không tìm thấy endpoint."},404)
        except (ClientError, SecurityError, CodeExamError, QuestionError, PaperError, ExamError, PracticeError) as e: return self._handle_error(e)
        except Exception:
            traceback.print_exc(); return self._json({"detail":"Lỗi máy chủ nội bộ."},500)

    def _handle_error(self,e):
        status=getattr(e,"status",500); detail=getattr(e,"detail",str(e)); code=getattr(e,"code",None); fields=getattr(e,"fields",None); extra=getattr(e,"extra",None) or {}
        if self.path.startswith("/api/") or self.path.startswith("/admin/submissions/") or self.path=="/api/student/exam": return self._json({"detail":detail,**({"code":code} if code else {}),**({"fields":fields} if fields else {}),**extra},status)
        return self._html("<!doctype html><meta charset='utf-8'><title>Lỗi</title><h1>Yêu cầu không thể xử lý</h1><p>"+html.escape(detail)+"</p><p><a href='/'>Quay lại</a></p>",status)

    @staticmethod
    def _lan_addresses():
        addresses=set()
        try:
            for item in socket.getaddrinfo(socket.gethostname(),None,socket.AF_INET,socket.SOCK_STREAM):
                ip=item[4][0]
                if not ip.startswith("127."): addresses.add(ip)
        except OSError: pass
        for target in ("192.0.2.1","8.8.8.8"):
            s=socket.socket(socket.AF_INET,socket.SOCK_DGRAM)
            try:
                s.connect((target,80)); ip=s.getsockname()[0]
                if not ip.startswith("127."): addresses.add(ip)
            except OSError: pass
            finally: s.close()
        return addresses

def main():
    for directory in (EXAM_DIR, UPLOAD_DIR, STATIC_DIR, TEMPLATE_DIR):
        directory.mkdir(parents=True, exist_ok=True)
    initialize()
    general_exams.reconcile()
    general_exams.reconcile_scheduled_ends()
    exam_completion.finalize_due_attempts()
    jdk = None
    if os.name == "nt":
        try:
            jdk = verify_jdk_configuration()
        except (JDKConfigurationError, JDKNotFoundError) as exc:
            print(f"WARNING   : Chấm mã nguồn cần JDK 17+ đang hoạt động: {exc}")
            print("INFO      : Code grading needs JDK 17+; the setup widget recommends Java 25 and Python 3.13.")
    cert,key=os.getenv("CSS_TLS_CERT"),os.getenv("CSS_TLS_KEY")
    scheme="https" if cert and key else "http"
    print("="*66); print("CLASSROOM SUBMISSION SERVER (Python standard-library HTTP server)"); print("="*66)
    print(f"Local URL : {scheme}://127.0.0.1:{PORT}")
    for ip in sorted(Handler._lan_addresses()): print(f"LAN URL   : {scheme}://{ip}:{PORT}")
    print(f"WebSocket : {('wss' if scheme == 'https' else 'ws')}://<same-host>:{WS_PORT} (invalidation only)")
    if not (cert and key): print("WARNING   : HTTP mode; LAN traffic is not encrypted. Use trusted TLS certs for HTTPS.")
    python_version = ".".join(str(part) for part in sys.version_info[:3])
    if sys.version_info < MINIMUM_PYTHON:
        print(f"WARNING   : Python {python_version} is below the supported minimum 3.10.")
    elif sys.version_info < RECOMMENDED_PYTHON:
        print(f"INFO      : Python {python_version} is supported; Python 3.13 is recommended.")
    if jdk:
        print(f"Java JDK  : {jdk.java_version} ({jdk.home})")
        if java_major(jdk.java_version) < REQUIRED_JAVA_MAJOR:
            print(f"INFO      : Java {REQUIRED_JAVA_MAJOR} is recommended; JDK 17+ remains sufficient for grading.")
    else:
        print("WARNING   : Code grading is unavailable outside Windows; ZIP submission remains enabled.")
    print(f"Exam dir  : {EXAM_DIR}"); print(f"Upload dir: {UPLOAD_DIR}"); print("Ctrl+C to stop. Keep this terminal open during the exam."); print("="*66)
    server=ThreadingHTTPServer((HOST,PORT),Handler); server.daemon_threads=True
    context=None
    if cert and key:
        context=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER); context.load_cert_chain(cert,key); server.socket=context.wrap_socket(server.socket,server_side=True)
    global _realtime_service
    _realtime_service=RealtimeService()
    try:
        _realtime_service.start(context)
    except Exception as exc:
        print(f"WARNING: WebSocket realtime is unavailable ({exc}); HTTP service remains active.")
    deadline_stop=threading.Event()
    def deadlines():
        while not deadline_stop.wait(2):
            try:
                _notify_scheduled_ends(general_exams.reconcile_scheduled_ends())
                before = read_json("assignments.json")
                candidates = [sid for sid, item in before.items() if item.get("started_at") and not item.get("finalized_at")]
                was_finalized = {sid: exam_completion.completion_state(sid).get("finalized", False) for sid in candidates}
                exam_completion.finalize_due_attempts()
                for sid in candidates:
                    if not was_finalized[sid] and exam_completion.completion_state(sid).get("finalized"):
                        _notify_student(sid,"student_completion_changed"); _notify_monitoring()
            except Exception: traceback.print_exc()
    threading.Thread(target=deadlines,name="exam-deadlines",daemon=True).start()
    try: server.serve_forever(poll_interval=0.5)
    except KeyboardInterrupt: print("\nStopping server...")
    finally:
        deadline_stop.set()
        if _realtime_service:
            _realtime_service.stop()
        server.server_close()

if __name__=="__main__": main()
