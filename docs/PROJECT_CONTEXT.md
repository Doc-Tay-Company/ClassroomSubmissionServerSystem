# Bối cảnh dự án

> Source-checked on 2026-11-29 for the workflows described here. This is a product/context summary, not a deployment or operational acceptance claim. Follow the [documentation index](README.md) for reading order and document ownership.

## Mục đích và môi trường

ClassroomSubmissionServerSystem hỗ trợ Giáo viên quản lý câu hỏi, bài luyện tập, Paper, Exam, bài nộp và kết quả. Ứng dụng cung cấp giao diện web tiếng Việt và lưu dữ liệu chủ yếu trong JSON/JSONL cùng các tệp liên quan.

Server mặc định bind `0.0.0.0:8080` (`app/config.py`); `app/main.py::main()` dùng `ThreadingHTTPServer` và in URL LAN. Runner dùng Windows Job Objects (`app/windows_job.py`), vì vậy execution cần môi trường Windows và toolchain Java/Python phù hợp. Đây là khả năng source biểu thị, không phải chứng nhận bảo mật hay production readiness.

## Vai trò

| Vai trò | Trách nhiệm |
|---|---|
| Teacher / Admin | Quản lý Question Bank, Practice eligibility, Paper, Exam, phân phối, Start/End, tài khoản, monitoring, submissions và regrade. |
| Student | Xem Exam được phép, bắt đầu sau Teacher Start, làm/nộp bài; truy cập Practice Library và chạy câu hỏi đủ điều kiện. |

Authentication dựa trên session cookie; route authorization nằm trong `app/security.py` và `app/main.py`.

## Luồng tính năng

### Question Bank
Teacher tạo hoặc nhập JSON vào Question Editor, sửa cấu hình, kiểm tra sample/spec rồi publish. `app/questions.py` xác thực tổ hợp `java/reflection`, `java/stdio`, `python/stdio` và quản lý lifecycle/revisions. Import/export do `static/js/questions.js` thực hiện; backend vẫn là validator cuối cùng. Metadata validation/revision do server quản lý theo contract trong `questions.py`.

### Practice Mode
Practice dùng cùng Question Bank nhưng có eligibility riêng: `status == published`, `practice_enabled == true`, `practice_revision` hợp lệ (`app/practice.py::is_practice_eligible()`). Student xem projection an toàn, sửa code cục bộ và chạy Practice Run. Practice chỉ chấm visible tests/checks và lưu progress theo Student; không tạo Official Exam assignment hoặc dùng Official Submit.

### Paper Management
Paper định nghĩa nội dung, câu hỏi và constraints. Paper schema v2 là entity độc lập có Paper ID, revision, content hiện tại và lifecycle status. Draft được lưu với zero hoặc incomplete question selection; Publish và Published Save Changes yêu cầu selected count bằng chính xác `question_limit`. Paper mới không có nested version collection. Legacy Paper/version pair vẫn được đọc bằng reference tường minh.

### Exam Distribution
Exam là entity riêng chọn một hoặc nhiều Paper, hoặc file Exam. Paper Code item có Common/Random distribution. Release lưu lựa chọn per-Student và dữ liệu snapshot cần cho lịch sử. Source Paper thay đổi sau release không được dùng để diễn giải lại release cũ.

### Official Exam lifecycle
Exam có các trạng thái chính Draft, Published/Distributed, Started, Ended:

1. Draft cho phép Teacher cấu hình.
2. Publish tạo release/hiển thị Exam cho Student đủ điều kiện nhưng chưa cho phép bắt đầu làm.
3. Teacher chủ động Start; backend ghi `official_started_at`, `official_deadline`, và `duration_minutes` trong Release.
4. Student thực hiện Student Start riêng; backend kiểm tra Teacher state, assignment/release, deadline chính thức và password nếu cấu hình. Assignment ghi `started_at` của Student và đặt `ends_at` theo deadline chung. Student vào muộn chỉ còn thời gian còn lại; Start lần đầu tại/sau deadline bị từ chối. Time adjustment hợp lệ chỉ đổi effective deadline của assignment.
5. Published-not-Started có thể sửa nếu release chưa có Student activity làm mất tính toàn vẹn. Started/Ended không được sửa.
6. End đóng quyền làm bài theo release. Bài Code được hoàn tất theo effective `assignment.ends_at`; deadline sweep hiện có xử lý attempt đã Start. Student chưa Start không nhận attempt/submission giả.

Code Exam có Pretest và Submit chính thức; ZIP/file Exam có luồng access/upload riêng. ZIP upload được lưu ngay sau khi server chấp nhận. `once` có một lượt; `configurable` có quota theo Student + Release. ZIP `submitted` vẫn có thể resubmit khi quota/thời gian còn và chưa bị terminate; `overwrite_previous` có thể xóa payload cũ nhưng giữ metadata lịch sử. ZIP không đi qua Code grader. Teacher End, Force Submit, hết hạn hoặc hết quota chặn upload mới.

### Grading
Runner hỗ trợ Java Reflection, Java STDIO, Python STDIO. Practice chỉ chạy visible checks; Official Exam chạy grading đầy đủ theo snapshot, gồm hidden checks nếu cấu hình. `app/grading.py` chuẩn hóa/tổng hợp điểm; execution nằm ở `app/code_exams.py`, `app/code_runner.py`, `app/java_runner.py`, `app/windows_job.py`.

### Official Exam completion and results
Code Exam drafts accepted by the server are checkpointed separately from browser-local drafts. Manual submit or the server deadline/finalization path creates official submissions from eligible saved work; detailed Student results are available only when the Exam's score-visibility setting allows it. Teacher Results uses the Release roster and its student_started_at markers to distinguish not-started, no-show, started-without-submission and submitted states without creating synthetic attempts or grades. ZIP/file Exam submissions remain a separate upload flow and cannot be recovered if the file was never uploaded.

### Teacher Monitoring
Presence and monitoring are separate. Authenticated Student status requests refresh session presence. The current Student page sends telemetry snapshots/events only for active Code Exam attempts; ZIP exams retain heartbeat, status polling, deadlines and Practice Lock but do not create behavioral violations. Event history and counters persist in `exam_monitoring.json`. Teacher Monitoring polls the current snapshot and fetches event history incrementally. The tab signal is an approximate same-origin page count, not a complete browser-tab inventory. Intervals and recovery behavior are listed in [Architecture](ARCHITECTURE.md#46-http-polling-local-timers-and-server-work).

The Student entry flow includes a multi-page precheck and a fullscreen gate. Practice endpoints and UI are locked for that Student while an Official Exam attempt is active; this does not change another Student's Practice access. These UI signals and stored technical events are not independent proof of misconduct.

## Practice và Official Exam

| | Practice | Official Exam |
|---|---|---|
| Nguồn | Question Bank hiện hành, nếu đủ Practice eligibility | Paper/Exam và release snapshot |
| Quyền | `published && practice_enabled && valid practice_revision` | Assignment/release, Teacher Start, Student Start, deadline |
| Run | Visible-only, lưu Practice progress | Pretest tùy cấu hình; Submit chính thức chạy đầy đủ checks |
| Tách biệt | Không cần Paper, release, official assignment/submit | Không phụ thuộc `practice_enabled` |

## Scope boundaries and remaining proposals

Exam-scoped telemetry, event history, tab precheck/fullscreen entry for Code Exams, Practice lock, release-scoped timing, and server-side Code Exam completion are implemented in current source. Their existence does not by itself establish browser acceptance or deployment readiness. JSON writes are atomic per file with process-local synchronization; multi-file crash atomicity and cross-process locking are not provided. Other roadmap ideas such as public hosting, multi-process storage, or a database migration remain outside this project description unless separately approved. The [monitoring plan](EXAM_MONITORING_IMPLEMENTATION_PLAN.md) records the approved scope and implementation status; the [Telemetry Audit](TELEMETRY_ARCHITECTURE_AUDIT.md) is historical.

## Tài liệu liên quan
- [Architecture](ARCHITECTURE.md), [Decisions](DECISIONS.md), [Known Issues](KNOWN_ISSUES.md), [Engineering Lessons](ENGINEERING_LESSONS.md).
- [Exam Code Guide](EXAM_DISTRIBUTION_CODE_GUIDE.md), [Technical Handoff](EXAM_DISTRIBUTION_TECHNICAL_HANDOFF.md), [Merge Contract](EXAM_DISTRIBUTION_MERGE_CONTRACT.md).
- [Practice–Exam Premerge Compatibility](PRACTICE_EXAM_PREMERGE_COMPATIBILITY.md): bối cảnh tích hợp; đối chiếu source trước khi dùng.
