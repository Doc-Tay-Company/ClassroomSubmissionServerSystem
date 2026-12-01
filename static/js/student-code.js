(() => {
  "use strict";

  const root = document.getElementById("student-code-root");
  if (!root) return;

  const $ = (id) => document.getElementById(id);
  const loading = $("student-code-loading");
  const alertBox = $("student-code-alert");
  const content = $("student-code-content");
  const editor = $("student-code-editor");
  const runButton = $("code-run");
  const submitButton = $("code-submit");
  const submitAllButton = $("code-submit-all");
  const homeLink = $("code-home");
  const countdown = $("countdown");
  const reportedErrors = new Set();
  const verdictMessages = {
    AC: "Bài làm đạt các yêu cầu kiểm tra",
    WA: "Bài làm chưa đáp ứng kết quả mong đợi",
    CE: "Code có lỗi biên dịch",
    TLE: "Chương trình vượt quá thời gian cho phép",
    MLE: "Chương trình vượt quá giới hạn bộ nhớ",
    RE: "Chương trình gặp lỗi khi thực thi",
    OLE: "Chương trình tạo ra lượng đầu ra vượt giới hạn",
  };
  let question;
  let exam;
  let starterCode = "";
  let storageKey = "";
  let draftReady = false;
  let latestSubmissionId = null;
  let requestPending = false;
  let submissionUnknown = false;
  let serverRemaining = 0;
  let serverAnchor = 0;
  let storageTimer = 0;
  let checkpointTimer = 0;
  let checkpointInFlight = null;
  let checkpointPayload = null;
  let initialized = false;
  let finalizing = false;
  let nextFinalizeAt = 0;
  const questionStates = new Map();
  const progress = new Map();
  const navButtons = new Map();
  const SUPPORTED = (q) => (q.language === "java" && ["reflection", "stdio"].includes(q.grading_mode))
    || (q.language === "python" && q.grading_mode === "stdio");

  function reportBackgroundError(scope, error) {
    if (reportedErrors.has(scope)) return;
    reportedErrors.add(scope);
    console.warn(`${scope} request failed`, error);
  }

  function node(tag, className, text) {
    const element = document.createElement(tag);
    if (className) element.className = className;
    if (text !== undefined && text !== null) element.textContent = String(text);
    return element;
  }

  function showAlert(message, kind = "warning") {
    alertBox.replaceChildren();
    alertBox.className = `alert alert-${kind}`;
    alertBox.textContent = message;
    alertBox.classList.remove("hidden");
  }

  function clearAlert() {
    alertBox.textContent = "";
    alertBox.className = "hidden";
  }

  function errorMessage(error) {
    if (error.status === 401) return "Phiên đăng nhập đã hết hạn. Hãy đăng nhập lại.";
    if (error.status === 403) return "Kỳ thi chưa bắt đầu, đã kết thúc hoặc thời gian làm bài đã hết.";
    if (error.status === 409) return "Thao tác không được phép ở trạng thái hiện tại hoặc đã hết lượt nộp.";
    if (error.status === 429) return "Máy chủ đang xử lý nhiều bài. Vui lòng chờ rồi thử lại.";
    if (error.status === 503) return "Dịch vụ chấm đang gặp sự cố. Hãy báo giảng viên; không thể xác nhận kết quả lúc này.";
    if (!error.status) return "Không kết nối được với máy chủ. Hãy kiểm tra trạng thái bài trước khi thử lại.";
    return error.detail || error.message || "Yêu cầu không thành công.";
  }

  function showLoginLink() {
    if (alertBox.querySelector("a")) return;
    const link = node("a", "btn btn-secondary btn-small", "Đăng nhập lại");
    link.href = "/login";
    alertBox.append(document.createTextNode(" "));
    alertBox.append(link);
  }

  function revealContent() {
    loading.classList.add("hidden");
    content.classList.remove("hidden");
  }

  function setPending(value) {
    requestPending = value;
    updateControls();
    for (const button of navButtons.values()) button.disabled = value;
  }

  function currentRemaining() {
    return Math.max(0, Math.floor(serverRemaining - (performance.now() - serverAnchor) / 1000));
  }

  function updateControls() {
    const expired = currentRemaining() <= 0 || exam?.read_only === true;
    const unavailable = expired || requestPending || submissionUnknown || !draftReady;
    editor.disabled = expired || !draftReady;
    $("code-restore-starter").disabled = expired || requestPending || !draftReady;
    runButton.disabled = unavailable;
    if (submitButton) submitButton.disabled = unavailable;
    submitAllButton.disabled = unavailable;
    if (expired) {
      $("code-exam-state").textContent = "Đã khóa";
      $("code-exam-state").className = "status-pill status-gray";
    }
  }

  function formatTime(seconds) {
    const minutes = Math.floor(seconds / 60);
    const remainder = seconds % 60;
    return `${String(minutes).padStart(2, "0")}:${String(remainder).padStart(2, "0")}`;
  }

  function drawCountdown() {
    if (!countdown) return;
    const remaining = currentRemaining();
    countdown.textContent = remaining > 0 ? formatTime(remaining) : "Hết giờ";
    countdown.classList.toggle("countdown-warning", remaining <= 300);
    updateControls();
    if (initialized && remaining > 0 && remaining <= 3) void checkpointDrafts().catch(() => {});
    if (initialized && (remaining <= 0 || exam?.read_only)) void submitWholeExam(true);
  }

  async function syncServerStatus() {
    const status = await window.cssRequest("/api/student/status");
    window.refreshExamDeadlineClock(status.ends_at);
    if (status.completion?.finalized) { await window.completeOfficialExam(); return; }
    if (status.remaining_seconds === null || status.remaining_seconds === undefined) {
      serverRemaining = 0;
    } else {
      serverRemaining = Math.max(0, Number(status.remaining_seconds) || 0);
    }
    serverAnchor = performance.now();
    if (status.exam_state && status.exam_state !== "started") exam.read_only = true;
    if (serverRemaining <= 0) exam.read_only = true;
    drawCountdown();
  }

  function resultTable(results) {
    if (!Array.isArray(results) || !results.length) return node("p", "muted", "Máy chủ không trả về check hiển thị nào.");
    const table = node("table", "data-table");
    const head = node("thead");
    const header = node("tr");
    for (const label of ["Check", "Kết quả", "Kỳ vọng", "Thực tế", "Thông tin"]) {
      header.append(node("th", "", label));
    }
    head.append(header);
    const body = node("tbody");
    for (const result of results) {
      const row = node("tr");
      row.append(node("td", "", result.id || ""));
      row.append(node("td", "", result.passed ? "Đạt" : (result.verdict || "Chưa đạt")));
      row.append(node("td", "code-result-value", result.expected ?? ""));
      row.append(node("td", "code-result-value", result.actual ?? ""));
      row.append(node("td", "code-result-value", result.error || ""));
      body.append(row);
    }
    table.append(head, body);
    return table;
  }

  function showRunResult(result) {
    const host = $("code-run-result");
    host.replaceChildren();
    host.classList.remove("hidden");
    host.append(node("h3", "", "Kết quả chạy thử — chưa phải điểm cuối"));
    const verdict = result.verdict;
    host.append(node("p", "code-verdict", verdictMessages[verdict] || (verdict ? `Kết quả: ${verdict}` : "Máy chủ chưa trả verdict.")));
    if (result.error_category && ["JDK_NOT_FOUND", "JUDGE_INFRA_ERROR", "PROTOCOL_ERROR", "INVALID_REQUEST"].includes(result.error_category)) {
      host.append(node("div", "alert alert-warning", "Lỗi hạ tầng chấm. Kết quả này không phải lỗi bài làm; hãy báo giảng viên."));
    } else if (result.error_category) {
      host.append(node("p", "fine-print", `Loại lỗi: ${result.error_category}`));
    }
    host.append(resultTable(result.results));
    const compilerText = result.compile_result?.stderr || result.compile_result?.error;
    if (compilerText && verdict === "CE") {
      const details = node("details", "code-diagnostic");
      details.append(node("summary", "", "Chi tiết lỗi biên dịch"));
      details.append(node("pre", "code-block", compilerText));
      host.append(details);
    }
  }

  function showRunFailure(message) {
    const host = $("code-run-result");
    host.replaceChildren();
    host.classList.remove("hidden");
    host.append(node("h3", "", "Kết quả chạy thử — chưa phải điểm cuối"));
    host.append(node("p", "alert alert-warning", message));
  }

  function showSubmission(record, message) {
    const host = $("code-submission-result");
    host.replaceChildren();
    host.classList.remove("hidden");
    host.append(node("h3", "", "Trạng thái bài nộp"));
    const status = record?.status || "unknown";
    if (record?.verdict) {
      host.append(node("p", "code-verdict", verdictMessages[record.verdict] || `Kết quả: ${record.verdict}`));
    } else if (status === "submitted" || status === "grading") {
      host.append(node("p", "code-verdict", "Đã nộp"));
    } else {
      host.append(node("p", "code-verdict", `Trạng thái: ${status}`));
    }
    if (record?.score !== undefined && record?.total_points !== undefined) {
      host.append(node("p", "", `Điểm: ${record.score}/${record.total_points}`));
    } else if (status === "submitted" || status === "grading") {
      host.append(node("p", "muted", "Điểm sẽ được hiển thị theo cài đặt của kỳ thi."));
    }
    if (record?.submitted_at) host.append(node("p", "fine-print", `Thời gian nộp: ${record.submitted_at}`));
    if (message) host.append(node("p", "alert alert-warning", message));
    if (Array.isArray(record?.results)) host.append(resultTable(record.results));
    if (record?.error && record?.error_category && ["JDK_NOT_FOUND", "JUDGE_INFRA_ERROR", "PROTOCOL_ERROR"].includes(record.error_category)) {
      host.append(node("p", "alert alert-warning", "Máy chủ chưa thể hoàn tất chấm bài. Hãy báo giảng viên."));
    }
  }

  function showExamSubmission(result) {
    const host = $("code-submission-result");
    host.replaceChildren();
    host.classList.remove("hidden");
    host.append(node("h3", "", "Kết quả nộp cả bài"));

    if (result.exam_score !== undefined) {
      host.append(node("p", "code-verdict", `Tổng điểm: ${result.exam_score}/${result.exam_total_points}`));
    } else if (result.all_questions_submitted) {
      host.append(node("p", "code-verdict", "Đã nộp toàn bộ bài làm."));
      host.append(node("p", "muted", "Điểm sẽ được hiển thị theo cài đặt của kỳ thi."));
    } else {
      host.append(node("p", "code-verdict", "Một số câu chưa nộp hoặc chưa chấm xong."));
    }

    const submissions = new Map((result.submissions || []).map((item) => [item.question_id, item]));
    const progressById = new Map((result.progress || []).map((item) => [item.question_id, item]));
    const table = node("table", "data-table");
    const head = node("thead");
    const header = node("tr");
    for (const label of ["Câu hỏi", "Trạng thái", "Kết quả", "Điểm"]) header.append(node("th", "", label));
    head.append(header);
    const body = node("tbody");
    exam.questions.forEach((q) => {
      const entry = progressById.get(q.question_id) || {};
      const submission = submissions.get(q.question_id);
      const submitted = Boolean(entry.submitted || submission);
      let statusText = submitted ? "Đã nộp" : "Chưa nộp";
      let resultText = "";
      if (submission?.error_category) {
        statusText = "Lỗi chấm";
        resultText = "Hãy báo giảng viên hoặc nộp lại câu này.";
      } else if (submission?.verdict) {
        resultText = verdictMessages[submission.verdict] || submission.verdict;
      } else if (entry.verdict) {
        resultText = verdictMessages[entry.verdict] || entry.verdict;
      }
      const score = entry.score ?? submission?.score;
      const total = entry.total_points ?? submission?.total_points ?? q.total_points;
      const row = node("tr");
      row.append(node("td", "", q.title || q.question_id));
      row.append(node("td", "", statusText));
      row.append(node("td", "code-result-value", resultText));
      row.append(node("td", "", score !== undefined ? `${score}/${total}` : "—"));
      body.append(row);
    });
    table.append(head, body);
    host.append(table);

    if ((result.skipped_question_ids || []).length) {
      host.append(node("p", "fine-print", "Các câu đã nộp trước đó được giữ nguyên."));
    }
    if (result.all_questions_submitted) {
      const actions = node("div", "code-result-actions");
      const home = node("a", "btn btn-primary", "Quay về màn hình chính");
      home.href = "/?view=home";
      actions.append(home);
      host.append(actions);
    }
  }

  function showExamSubmissionFailure(message) {
    const host = $("code-submission-result");
    host.replaceChildren();
    host.classList.remove("hidden");
    host.append(node("h3", "", "Kết quả nộp cả bài"));
    host.append(node("p", "alert alert-warning", message));
  }

  function starterFilename(q) {
    if (q.target_file) return q.target_file;
    if (q.language === "python") return "solution.py";
    const className = String(q.target_class || "").split(".").pop();
    return className ? `${className}.java` : "Tệp Java";
  }

  function visibleTests(q) {
    const tests = Array.isArray(q.tests) ? q.tests : [];
    if (!tests.length) return null;
    const box = node("div", "visible-tests");
    box.append(node("h4", "", "Ví dụ kiểm tra hiển thị"));
    for (const test of tests) {
      const item = node("div", "visible-test");
      item.append(node("strong", "", test.id || "Ví dụ"));
      item.append(node("div", "fine-print", "Đầu vào:"), node("pre", "code-block", test.stdin ?? ""));
      item.append(node("div", "fine-print", "Đầu ra mong đợi:"), node("pre", "code-block", test.expected_stdout ?? ""));
      box.append(item);
    }
    return box;
  }

  function renderQuestionInfo(q) {
    $("code-exam-title").textContent = exam.title || "Bài thi code";
    $("code-filename").textContent = `Tệp: ${starterFilename(q)}`;
    $("code-editor-label").textContent = q.language === "python" ? "Mã nguồn Python" : "Mã nguồn Java";
    const info = $("code-question-information");
    info.replaceChildren();
    info.append(node("h3", "", q.title || "Câu hỏi"));
    info.append(node("p", "fine-print", `${q.total_points ?? 0} điểm`));
    info.append(node("div", "code-statement", q.statement || "Đề bài không có nội dung mô tả."));
    const rows = q.language === "python"
      ? [["Tên file", starterFilename(q)], ["Kiểu chấm", "Nhập/xuất chuẩn (STDIO)"]]
      : [
        ["Package bắt buộc", q.target_package || "(không khai báo)"],
        ["Class cần cài đặt", q.target_class || "Không có thông tin"],
        ["Tên file", starterFilename(q)],
        ["Kiểu chấm", q.grading_mode === "stdio" ? "Nhập/xuất chuẩn (STDIO)" : "Kiểm tra qua Reflection"],
      ];
    const details = node("dl", "code-question-meta");
    for (const [label, value] of rows) details.append(node("dt", "", label), node("dd", "", value));
    info.append(details);
    if (q.language === "java") {
      info.append(node("div", "alert alert-info", "Tên public class phải trùng tên file; package phải đúng theo đề. Bài làm hiện hỗ trợ một file Java và một public class."));
    }
    const tests = q.grading_mode === "stdio" ? visibleTests(q) : null;
    if (tests) info.append(tests);
    if (q.starter_code) {
      const block = node("details", "starter-code-details");
      block.append(node("summary", "", "Xem mã khởi tạo"));
      block.append(node("pre", "code-block", q.starter_code));
      info.append(block);
    } else {
      info.append(node("p", "muted", "Đề không cung cấp mã khởi tạo; vùng soạn thảo bắt đầu trống."));
    }
  }

  function navStatus(entry) {
    if (!entry || !entry.submitted) return ["Chưa nộp", ""];
    const times = entry.submission_count ? ` (${entry.submission_count} lần)` : "";
    if (entry.score !== undefined && entry.score !== null) return [`Đã nộp${times} · ${entry.score}/${entry.total_points}`, "code-nav-submitted"];
    return [`Đã nộp${times}`, "code-nav-submitted"];
  }

  function allQuestionsSubmitted() {
    return Boolean(exam) && exam.questions.every((q) => {
      const entry = progress.get(q.question_id);
      return Boolean(entry && entry.submitted);
    });
  }

  function updateHomeLink() {
    if (!homeLink) return;
    homeLink.classList.toggle("hidden", !allQuestionsSubmitted());
  }

  function renderNav() {
    const nav = $("code-question-nav");
    nav.replaceChildren();
    navButtons.clear();
    exam.questions.forEach((q, index) => {
      const button = node("button", "question-nav-button", String(index + 1));
      button.type = "button";
      const [statusText, statusClass] = navStatus(progress.get(q.question_id));
      if (statusClass) button.classList.add(statusClass);
      const label = `Câu ${index + 1}: ${q.title || q.question_id} · ${q.total_points ?? 0} điểm · ${statusText}`;
      button.title = label;
      button.setAttribute("aria-label", label);
      if (question && q.question_id === question.question_id) button.setAttribute("aria-current", "true");
      button.disabled = requestPending;
      button.addEventListener("click", () => switchQuestion(q.question_id));
      navButtons.set(q.question_id, button);
      nav.append(button);
    });
    const summary = [`${exam.questions.length} câu`, `tổng ${exam.total_points ?? 0} điểm`];
    if (exam.exam_score !== undefined) summary.push(`điểm của bạn: ${exam.exam_score}/${exam.total_points}`);
    $("code-exam-summary").textContent = summary.join(" · ");
    updateHomeLink();
  }

  async function refreshProgress() {
    try {
      const fresh = await window.cssRequest("/api/student/code-exam");
      progress.clear();
      for (const entry of fresh.progress || []) progress.set(entry.question_id, entry);
      exam.total_points = fresh.total_points;
      if (fresh.exam_score !== undefined) exam.exam_score = fresh.exam_score; else delete exam.exam_score;
    } catch (error) {
      if (error.status === 401) showLoginLink();
      reportBackgroundError("Student code progress refresh", error);
    }
    renderNav();
  }

  async function switchQuestion(questionId) {
    if (requestPending || (question && question.question_id === questionId)) return;
    const next = exam.questions.find((q) => q.question_id === questionId);
    if (!next) return;
    if (question) {
      window.clearTimeout(storageTimer);
      saveDraft();
      questionStates.set(question.question_id, { submissionUnknown, latestSubmissionId });
    }
    await showQuestion(next);
  }

  async function showQuestion(q) {
    question = q;
    clearAlert();
    for (const id of ["code-run-result", "code-submission-result", "code-draft-notice"]) {
      $(id).replaceChildren();
      $(id).classList.add("hidden");
    }
    const saved = questionStates.get(q.question_id);
    submissionUnknown = saved ? saved.submissionUnknown : false;
    latestSubmissionId = saved ? saved.latestSubmissionId : null;
    draftReady = false;
    renderQuestionInfo(q);
    initializeDraft(q);
    runButton.classList.toggle("hidden", exam.allow_pretest === false || q.allow_pretest === false);
    renderNav();
    updateControls();
    await loadLatestSubmission(q);
  }

  function storageNotice(message, error = false) {
    const notice = $("code-draft-notice");
    notice.textContent = message;
    notice.classList.remove("hidden", "notice-error");
    if (error) notice.classList.add("notice-error");
  }

  function setDraftSyncStatus(state, message) {
    const status = $("code-sync-status");
    if (!status) return;
    status.dataset.state = state;
    status.textContent = message;
  }

  function readDraft() {
    try {
      const raw = localStorage.getItem(storageKey);
      if (!raw) return null;
      const value = JSON.parse(raw);
      return value && typeof value.source_code === "string" ? value : null;
    } catch (error) {
      storageNotice("Không đọc được bản nháp trong trình duyệt. Mã khởi tạo vẫn được giữ nguyên.", true);
      return null;
    }
  }

  function saveDraft() {
    if (!draftReady || !storageKey) return;
    try {
      localStorage.setItem(storageKey, JSON.stringify({
        source_code: editor.value,
        starter_code: starterCode,
        saved_at: new Date().toISOString(),
      }));
      setDraftSyncStatus("syncing", "Đã lưu bản nháp trên thiết bị; đang đồng bộ lên máy chủ.");
      storageNotice("Bản nháp được lưu trên trình duyệt này.", false);
    } catch (error) {
      setDraftSyncStatus("error", "Không lưu được bản nháp trên thiết bị này.");
      storageNotice("Không lưu được bản nháp trong trình duyệt. Hãy giữ nguyên trang để tránh mất mã.", true);
    }
    window.clearTimeout(checkpointTimer);
    checkpointTimer = window.setTimeout(() => checkpointDrafts().catch(() => {}), 1000);
  }

  function checkpointDrafts(force = false) {
    if (checkpointInFlight) return checkpointInFlight;
    if (!exam || !draftReady || (!force && (exam.read_only || currentRemaining() <= 0))) return Promise.resolve();
    const answers = {};
    for (const q of exam.questions) answers[q.question_id] = sourceForQuestion(q);
    const body = JSON.stringify({exam_id:exam.exam_id, answers});
    if (body === checkpointPayload) {
      setDraftSyncStatus("synced", "Máy chủ đã nhận bản nháp hiện tại.");
      return Promise.resolve();
    }
    checkpointInFlight = window.cssRequest("/api/student/code/draft", {
      method: "POST", headers: { "Content-Type": "application/json" }, body,
    }).then(() => {
      checkpointPayload = body;
      const currentAnswers = {};
      for (const q of exam.questions) currentAnswers[q.question_id] = sourceForQuestion(q);
      const currentBody = JSON.stringify({exam_id:exam.exam_id, answers:currentAnswers});
      setDraftSyncStatus(currentBody === body ? "synced" : "local", currentBody === body
        ? "Máy chủ đã nhận bản nháp hiện tại." : "Bản sửa mới vẫn được lưu trên thiết bị và đang chờ đồng bộ.");
    }).catch((error) => {
      setDraftSyncStatus("local", "Bản nháp vẫn được lưu trên thiết bị nhưng chưa đồng bộ lên máy chủ.");
      storageNotice("Bản nháp còn trên trình duyệt nhưng chưa đồng bộ lên máy chủ. Khi hết hạn, chỉ phần đã được máy chủ tiếp nhận đúng hạn mới có thể tự nộp.", true);
      throw error;
    }).finally(() => { checkpointInFlight = null; });
    return checkpointInFlight;
  }

  function selectDraft(cached) {
    editor.value = cached.source_code;
    draftReady = true;
    updateControls();
    saveDraft();
    $("code-draft-notice").classList.remove("hidden");
  }

  function useStarterCode() {
    editor.value = starterCode;
    draftReady = true;
    updateControls();
    saveDraft();
  }

  function storageKeyFor(q) {
    return [
      "css-code-draft-v1",
      root.dataset.studentId,
      exam.exam_id,
      q.question_id,
    ].map((part) => encodeURIComponent(part || "")).join(":");
  }

  function sourceForQuestion(q) {
    if (question && q.question_id === question.question_id) return editor.value;
    try {
      const raw = localStorage.getItem(storageKeyFor(q));
      if (raw) {
        const value = JSON.parse(raw);
        if (value && typeof value.source_code === "string") return value.source_code;
      }
    } catch (error) {
      reportBackgroundError("Student code draft read", error);
    }
    return exam.drafts?.[q.question_id]?.source_code ?? (typeof q.starter_code === "string" ? q.starter_code : "");
  }

  function initializeDraft(q) {
    starterCode = typeof q.starter_code === "string" ? q.starter_code : "";
    storageKey = storageKeyFor(q);
    const cached = readDraft() || (exam.drafts?.[q.question_id] ? {source_code:exam.drafts[q.question_id].source_code, starter_code:starterCode} : null);
    if (!cached) {
      editor.value = starterCode;
      draftReady = true;
      return;
    }
    if (cached.starter_code === starterCode) {
      selectDraft(cached);
      storageNotice("Đã khôi phục bản nháp đã lưu trên trình duyệt này.", false);
      return;
    }
    editor.value = starterCode;
    draftReady = false;
    updateControls();
    const notice = $("code-draft-notice");
    notice.replaceChildren(
      document.createTextNode("Mã khởi tạo của đề đã thay đổi nhưng vẫn có một bản nháp đã lưu. Chọn rõ ràng nội dung cần khôi phục: "),
      button("Khôi phục bản nháp", () => selectDraft(cached)),
      button("Dùng mã khởi tạo mới", useStarterCode),
    );
    notice.classList.remove("hidden");
  }

  function button(label, action) {
    const element = node("button", "btn btn-secondary btn-small", label);
    element.type = "button";
    element.addEventListener("click", action);
    return element;
  }

  function installEditor() {
    editor.addEventListener("input", () => {
      window.clearTimeout(storageTimer);
      storageTimer = window.setTimeout(saveDraft, 250);
    });
    editor.addEventListener("blur", saveDraft);
    editor.addEventListener("keydown", (event) => {
      if (event.key !== "Tab" || editor.disabled) return;
      event.preventDefault();
      const start = editor.selectionStart;
      const end = editor.selectionEnd;
      editor.setRangeText("    ", start, end, "end");
      editor.dispatchEvent(new Event("input", { bubbles: true }));
    });
    $("code-restore-starter").addEventListener("click", () => {
      if (editor.value && editor.value !== starterCode
          && !window.confirm("Khôi phục mã khởi tạo sẽ thay thế toàn bộ mã đang soạn. Tiếp tục?")) return;
      useStarterCode();
    });
    window.addEventListener("beforeunload", saveDraft);
  }

  async function loadLatestSubmission(q) {
    try {
      const result = await window.cssRequest(`/api/student/code/submission?question_id=${encodeURIComponent(q.question_id)}`);
      const submission = result.submission || result;
      latestSubmissionId = submission.submission_id || submission.id || null;
      showSubmission(submission);
    } catch (error) {
      if (error.status === 404) return;
      if (error.status === 401) showLoginLink();
      showAlert(errorMessage(error));
    }
  }

  async function checkUncertainSubmission(previousId) {
    try {
      const result = await window.cssRequest(`/api/student/code/submission?question_id=${encodeURIComponent(question.question_id)}`);
      const submission = result.submission || result;
      latestSubmissionId = submission.submission_id || submission.id || null;
      if (latestSubmissionId && latestSubmissionId !== previousId) {
        submissionUnknown = false;
        showSubmission(submission, "Máy chủ đã nhận bài; phản hồi ban đầu bị gián đoạn.");
        updateControls();
        return;
      }
    } catch (error) {
      if (error.status === 401) showLoginLink();
    }
    submissionUnknown = true;
    showSubmission(null, "Chưa xác nhận được trạng thái. Để tránh nộp trùng, nút nộp đã khóa. Tải lại trang để kiểm tra bài nộp mới nhất trước khi tiếp tục.");
    updateControls();
  }

  async function runPretest() {
    if (requestPending || currentRemaining() <= 0) return;
    setPending(true);
    clearAlert();
    const host = $("code-run-result");
    host.replaceChildren(node("p", "muted", "Đang chạy các check hiển thị..."));
    host.classList.remove("hidden");
    try {
      const result = await window.cssRequest("/api/student/code/run", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ question_id: question.question_id, source_code: editor.value }),
      });
      showRunResult(result);
    } catch (error) {
      if (error.status === 401) showLoginLink();
      const message = errorMessage(error);
      if (error.body && Array.isArray(error.body.results)) {
        showRunResult(error.body);
        showAlert(message);
      } else {
        showRunFailure(message);
      }
      if (error.status === 403) {
        exam.read_only = true;
        syncServerStatus().catch((statusError) => reportBackgroundError("Student code status refresh", statusError));
      }
    } finally {
      setPending(false);
    }
  }

  function collectExamAnswers(automatic = false) {
    saveDraft();
    const answers = {};
    for (const q of exam.questions) {
      const source = sourceForQuestion(q);
      const alreadySubmitted = Boolean(progress.get(q.question_id)?.submitted);
      if (!automatic && !source.trim() && !alreadySubmitted) return { missing: q };
      answers[q.question_id] = source;
    }
    return { answers };
  }

  async function submitWholeExam(automatic = false) {
    if (finalizing || requestPending || (!automatic && (submissionUnknown || currentRemaining() <= 0)) || (automatic && Date.now() < nextFinalizeAt)) return;
    const collected = collectExamAnswers(automatic);
    if (collected.missing) {
      showAlert(`Câu "${collected.missing.title || collected.missing.question_id}" chưa có mã nguồn. Hãy hoàn thành câu này trước khi nộp cả bài.`);
      await switchQuestion(collected.missing.question_id);
      return;
    }
    if (!automatic && !window.confirm("Bạn chắc chắn muốn nộp cả bài? Tất cả câu chưa nộp sẽ được chấm theo quy định của kỳ thi; các câu đã nộp trước đó được giữ nguyên.")) return;
    finalizing = true;
    nextFinalizeAt = Date.now() + 5000;
    setPending(true);
    clearAlert();
    const host = $("code-submission-result");
    host.replaceChildren(node("p", "muted", "Đang nộp và chấm toàn bộ bài thi..."));
    host.classList.remove("hidden");
    try {
      if (automatic) { try { await checkpointDrafts(true); } catch (_) {} }
      const result = await window.cssRequest("/api/student/code/submit-exam", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ answers: collected.answers, exam_id:exam.exam_id, automatic }),
      });
      if (result.finalized) { await window.completeOfficialExam(); return; }
      showExamSubmission(result);
    } catch (error) {
      if (error.status === 401) showLoginLink();
      const message = errorMessage(error);
      if (error.body && Array.isArray(error.body.submissions)) {
        showExamSubmission(error.body);
        showAlert(message);
      } else {
        showExamSubmissionFailure(message);
      }
      if (error.status === 403) {
        exam.read_only = true;
        syncServerStatus().catch((statusError) => reportBackgroundError("Student code status refresh", statusError));
      }
    } finally {
      finalizing = false;
      setPending(false);
      await refreshProgress();
    }
  }

  async function submitAnswer() {
    if (requestPending || submissionUnknown || currentRemaining() <= 0) return;
    if (!editor.value.trim()) {
      showAlert("Hãy nhập mã nguồn trước khi nộp.");
      return;
    }
    if (!window.confirm("Bạn chắc chắn muốn nộp mã nguồn này? Máy chủ sẽ chấm bài theo các quy định của kỳ thi.")) return;
    saveDraft();
    const previousId = latestSubmissionId;
    setPending(true);
    clearAlert();
    try {
      const response = await window.cssRequest("/api/student/code/submit", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ question_id: question.question_id, source_code: editor.value }),
      });
      const submission = response.submission || response;
      latestSubmissionId = submission.submission_id || submission.id || latestSubmissionId;
      showSubmission(submission);
    } catch (error) {
      if (error.body?.submission) {
        const submission = error.body.submission;
        latestSubmissionId = submission.submission_id || submission.id || latestSubmissionId;
        showSubmission(submission, errorMessage(error));
      } else if (!error.status || error.status >= 500) {
        showAlert(errorMessage(error));
        await checkUncertainSubmission(previousId);
      } else {
        showAlert(errorMessage(error));
        if (error.status === 401) showLoginLink();
        if (error.status === 403) {
          exam.read_only = true;
          syncServerStatus().catch((statusError) => reportBackgroundError("Student code status refresh", statusError));
        }
      }
    } finally {
      setPending(false);
      await refreshProgress();
    }
  }

  async function initialize() {
    installEditor();
    try {
      const assignedId = root.dataset.assignedExamId;
      exam = await window.cssRequest("/api/student/code-exam");
      if (exam.exam_id !== assignedId) {
        throw new Error("Đề code hiện tại không khớp với phân công của tài khoản.");
      }
      const questions = Array.isArray(exam.questions) ? exam.questions : [];
      if (!questions.length) {
        loading.classList.add("hidden");
        showAlert("Đề thi code chưa có câu hỏi.");
        return;
      }
      if (!questions.every(SUPPORTED)) {
        loading.classList.add("hidden");
        showAlert("Đề thi có loại câu hỏi chưa được hỗ trợ trên giao diện này. Vui lòng liên hệ giáo viên.");
        return;
      }
      for (const entry of exam.progress || []) progress.set(entry.question_id, entry);
      runButton.addEventListener("click", runPretest);
      submitAllButton.addEventListener("click", () => submitWholeExam(false));
      await syncServerStatus();
      revealContent();
      await showQuestion(questions[0]);
      initialized = true;
      drawCountdown();
      window.setInterval(drawCountdown, 1000);
      window.setInterval(() => syncServerStatus().catch((error) => {
        if (error.status === 401) showLoginLink();
        reportBackgroundError("Student code status polling", error);
      }), 5000);
      window.setInterval(() => checkpointDrafts().catch(() => {}), 5000);
    } catch (error) {
      loading.classList.add("hidden");
      showAlert(errorMessage(error));
      if (error.status === 401) showLoginLink();
    }
  }

  initialize();
})();
