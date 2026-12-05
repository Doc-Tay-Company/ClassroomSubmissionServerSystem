(() => {
  "use strict";

  const listRoot = document.getElementById("exams-root");
  const detailRoot = document.getElementById("exam-root");
  if (!listRoot && !detailRoot) return;

  const { h, errorBox, errorText, setNotice } = window.cssUi;
  const request = window.cssRequest;
  const API = "/api/admin/exam-records";
  const STATUS = {
    draft: ["Nháp", "status-gray"],
    distributed: ["Đã phát đề", "status-amber"],
    started: ["Đang diễn ra", "status-green"],
    ended: ["Đã kết thúc", "status-gray"],
  };
  const TAGS = { "": "Không nhãn", midterm: "Giữa kỳ", final: "Cuối kỳ" };

  const post = (path, body) => request(`${API}${path}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body || {}),
  });
  const toast = (message, isError) => {
    if (isError && window.cssToast) window.cssToast(message, "error");
    else if (window.cssToast) window.cssToast(message);
  };
  const pill = (status) => {
    const [label, cls] = STATUS[status] || [status, "status-gray"];
    return h("span", { class: `status-pill ${cls}` }, label);
  };
  const tagPill = (tag) => (tag ? h("span", { class: "section-badge" }, TAGS[tag]) : null);
  const examUrl = (id, edit) => `/admin?section=exam${id ? `&id=${encodeURIComponent(id)}` : ""}${edit ? "&mode=edit" : ""}`;

  function formatRemaining(seconds) {
    const minutes = Math.max(1, Math.ceil(seconds / 60));
    const hours = Math.floor(minutes / 60);
    return hours ? `${hours} giờ ${minutes % 60} phút` : `${minutes} phút`;
  }

  function vietnamLocalInput(value) {
    if (!value) return "";
    const date = new Date(value);
    if (!Number.isFinite(date.getTime())) return "";
    const parts = Object.fromEntries(new Intl.DateTimeFormat("en-CA", {
      timeZone: "Asia/Ho_Chi_Minh", year: "numeric", month: "2-digit", day: "2-digit",
      hour: "2-digit", minute: "2-digit", hourCycle: "h23",
    }).formatToParts(date).map((part) => [part.type, part.value]));
    return `${parts.year}-${parts.month}-${parts.day}T${parts.hour}:${parts.minute}`;
  }

  function vietnamTimestamp(value) {
    const date = new Date(value);
    return Number.isFinite(date.getTime())
      ? new Intl.DateTimeFormat("vi-VN", { timeZone: "Asia/Ho_Chi_Minh", dateStyle: "short", timeStyle: "short" }).format(date)
      : "Chưa thiết lập";
  }

  function parseVietnamInput(value) {
    const match = /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})$/.exec(value || "");
    if (!match) return NaN;
    const [, y, mo, d, h, mi] = match.map(Number);
    const date = new Date(Date.UTC(y, mo - 1, d, h, mi));
    if (date.getUTCFullYear() !== y || date.getUTCMonth() !== mo - 1 || date.getUTCDate() !== d || h > 23 || mi > 59) return NaN;
    return date.getTime() - 7 * 60 * 60 * 1000;
  }

  function confirmDialog(message, okLabel, danger) {
    return new Promise((resolve) => {
      const close = (value) => { overlay.remove(); resolve(value); };
      const overlay = h("div", { class: "modal-overlay", role: "dialog", "aria-modal": "true" },
        h("div", { class: "modal-box" },
          h("p", {}, message),
          h("div", { class: "form-actions" },
            h("button", { type: "button", class: "btn btn-ghost", on: { click: () => close(false) } }, "Hủy"),
            h("button", { type: "button", class: `btn ${danger ? "btn-danger" : "btn-primary"}`, on: { click: () => close(true) } }, okLabel || "Xác nhận"))));
      document.body.append(overlay);
      overlay.querySelector(".btn-ghost").focus();
    });
  }

  // Lifecycle actions shared by the list cards and the detail page.
  const ACTIONS = {
    revoke: { label: "Thu hồi", icon: "fa-undo", confirm: () => "Thu hồi kỳ thi về trạng thái Nháp? Sinh viên sẽ không còn thấy kỳ thi này.", ok: "Thu hồi", done: "Đã thu hồi kỳ thi." },
    start: { label: "Bắt đầu kỳ thi", icon: "fa-play", cls: "btn-primary", confirm: () => "Bắt đầu kỳ thi ngay bây giờ?", ok: "Bắt đầu", done: "Kỳ thi đã bắt đầu." },
    end: {
      label: "Kết thúc kỳ thi", icon: "fa-stop", cls: "btn-danger", danger: true, ok: "Dừng kỳ thi", done: "Kỳ thi đã kết thúc.",
      confirm: (exam) => `Kỳ thi còn ${formatRemaining(exam.remaining_seconds ?? exam.config.duration_minutes * 60)}, bạn có muốn dừng kỳ thi lại không?`,
    },
    delete: {
      label: "Xóa", icon: "fa-trash", cls: "btn-danger", danger: true, ok: "Xóa", done: "Đã xóa kỳ thi.",
      confirm: (exam) => (exam.status === "ended"
        ? "Xóa kỳ thi này khỏi danh sách? Bài nộp và điểm chấm đã có vẫn được giữ lại trên server."
        : "Xóa kỳ thi này? Thao tác không thể hoàn tác."),
    },
    copy: { label: "Sao chép", icon: "fa-copy", confirm: null, done: "Đã tạo bản sao ở trạng thái Nháp." },
  };

  async function runAction(name, exam) {
    const spec = ACTIONS[name];
    if (spec.confirm && !(await confirmDialog(spec.confirm(exam), spec.ok, spec.danger))) return null;
    try {
      const data = await post(`/${encodeURIComponent(exam.id)}/${name}`);
      toast(spec.done);
      return data;
    } catch (error) {
      toast(errorText(error), true);
      return null;
    }
  }

  const actionButton = (name, exam, onDone, disabled) => {
    const spec = ACTIONS[name];
    return h("button", {
      type: "button",
      class: `btn btn-small ${spec.cls || "btn-secondary"}`,
      disabled: disabled || false,
      on: { click: async (event) => { event.stopPropagation(); const data = await runAction(name, exam); if (data) onDone(data, name); } },
    }, h("i", { class: `fa ${spec.icon}` }), ` ${spec.label}`);
  };

  const link = (href, icon, label, cls) => h("a", { class: `btn btn-small ${cls || "btn-secondary"}`, href }, h("i", { class: `fa ${icon}` }), ` ${label}`);

  // ------------------------------------------------------------------ list page
  function initList() {
    const filters = { q: "", tag: "", status: "" };
    let exams = [];
    const grid = h("div", { class: "exam-card-grid" });
    const status = h("div", { class: "notice hidden" });

    const search = h("input", { type: "search", placeholder: "Nhập tên kỳ thi", "aria-label": "Tìm kỳ thi", on: { input: (e) => { filters.q = e.target.value; render(); } } });
    const tagSelect = h("select", { "aria-label": "Lọc theo nhãn", on: { change: (e) => { filters.tag = e.target.value; render(); } } },
      h("option", { value: "" }, "Tất cả nhãn"), h("option", { value: "midterm" }, "Giữa kỳ"), h("option", { value: "final" }, "Cuối kỳ"));
    const statusSelect = h("select", { "aria-label": "Lọc theo trạng thái", on: { change: (e) => { filters.status = e.target.value; render(); } } },
      h("option", { value: "" }, "Tất cả trạng thái"), ...Object.entries(STATUS).map(([value, [label]]) => h("option", { value }, label)));

    listRoot.append(
      h("div", { class: "panel-heading" },
        h("div", {}, h("h2", {}, h("i", { class: "fa fa-calendar" }), " Danh sách kỳ thi"),
          h("p", { class: "muted" }, "Tạo kỳ thi, phát đề, bắt đầu và kết thúc kỳ thi. Chỉ một kỳ thi được diễn ra tại một thời điểm.")),
        link(examUrl(), "fa-plus", "Tạo kỳ thi mới", "btn-primary")),
      h("div", { class: "exam-filters", role: "search", "aria-label": "Lọc danh sách kỳ thi" },
        h("label", { class: "exam-filter-field" }, h("span", {}, "Tìm kỳ thi"), search),
        h("label", { class: "exam-filter-field" }, h("span", {}, "Nhãn"), tagSelect),
        h("label", { class: "exam-filter-field" }, h("span", {}, "Trạng thái"), statusSelect)),
      status, grid);

    function card(exam) {
      const running = exams.some((item) => item.status === "started");
      const code = exam.items.find((item) => item.type === "code");
      const zip = exam.items.find((item) => item.type === "zip");
      const parts = [];
      if (code) parts.push(code.distribution
        ? `${code.distribution.paper_versions.length} Paper · ${code.distribution.mode.toUpperCase()}`
        : `${(code.question_ids || []).length} câu code (cũ)`);
      if (zip) parts.push("Nộp file");
      const refresh = () => load();
      const buttons = [];
      if (exam.status === "draft") buttons.push(actionButton("copy", exam, refresh), actionButton("delete", exam, refresh));
      if (exam.status === "distributed") {
        buttons.push(link(examUrl(exam.id, true), "fa-pencil", "Chỉnh sửa"), actionButton("copy", exam, refresh), actionButton("revoke", exam, refresh),
          actionButton("start", exam, refresh, running || exam.can_teacher_start !== true), actionButton("delete", exam, refresh));
      }
      if (exam.status === "started") buttons.push(link("/admin?section=monitor", "fa-eye", "Giám sát"), actionButton("end", exam, refresh));
      if (exam.status === "ended") buttons.push(actionButton("copy", exam, refresh), actionButton("delete", exam, refresh));
      const article = h("article", { class: `exam-card exam-card-${exam.status}`, on: { click: (event) => { if (!event.target.closest("a, button")) location.href = examUrl(exam.id); } } },
        h("div", { class: "exam-card-main" },
          h("div", { class: "exam-card-head" },
            h("a", { class: "exam-card-title", href: examUrl(exam.id) }, exam.title),
            h("div", { class: "exam-card-meta" }, pill(exam.status), tagPill(exam.tag))),
          h("p", { class: "muted" }, `${exam.config.duration_minutes} phút · ${exam.config.participants.length || "Tất cả"} sinh viên · ${parts.join(" + ") || "Chưa có bài"}`),
          exam.scheduled_start_at || exam.release?.scheduled_start_at
            ? h("p", { class: "fine-print muted" }, `Lịch: ${vietnamTimestamp(exam.release?.scheduled_start_at || exam.scheduled_start_at)} – ${vietnamTimestamp(exam.release?.scheduled_end_at || exam.scheduled_end_at)} (giờ Việt Nam)`)
            : null),
        h("div", { class: "exam-card-actions" }, buttons));
      return article;
    }

    function render() {
      const q = filters.q.trim().toLowerCase();
      const rows = exams.filter((exam) => (!q || exam.title.toLowerCase().includes(q)) && (!filters.tag || exam.tag === filters.tag) && (!filters.status || exam.status === filters.status));
      grid.replaceChildren(...(rows.length ? rows.map(card) : [h("p", { class: "muted" }, exams.length ? "Không có kỳ thi nào khớp bộ lọc." : "Chưa có kỳ thi nào. Hãy bấm “Tạo kỳ thi mới”.")]));
    }

    async function load() {
      try {
        exams = (await request(API)).exams;
        setNotice(status, "");
        render();
      } catch (error) {
        grid.replaceChildren(errorBox(error, load));
      }
    }
    load();
    window.setInterval(() => { if (!document.hidden) void load(); }, 15000);
  }

  // ---------------------------------------------------------------- detail page
  function initDetail() {
    const params = new URLSearchParams(location.search);
    let exam = null;
    let examId = detailRoot.dataset.examId || "";
    let editing = false;
    let ref = { accounts: [], files: [], questions: [], papers: [] };
    let form = null;
    let saveTimer = null;
    let saving = false;
    let dirty = false;
    let showErrors = false;
    let previewState = null;
    let rejection = null;
    const QSTATUS = { draft: ["Nháp", "status-gray"], published: ["Đã xuất bản", "status-green"], archived: ["Lưu trữ", "status-gray"] };
    const statusPill = (status) => { const [label, cls] = QSTATUS[status] || [status, "status-gray"]; return h("span", { class: `status-pill ${cls}` }, label); };
    const blank = () => ({
      title: "", tag: "", duration: 90, policy: "configurable", maxSub: 1, overwrite: true, ext: ".zip", pwEnabled: false, pw: "", hasPw: false,
      scheduledStart: "", scheduledEnd: "",
      participants: new Set(), itemType: null, code: null, zip: null, legacyConflict: null, accountQuery: "", questionQuery: "",
      pick: { search: "", language: "", mode: "", status: "published", category: "", usage: "" },
    });

    function fromExam(source) {
      const f = blank();
      const c = source.config;
      Object.assign(f, {
        title: source.title, tag: source.tag || "", duration: c.duration_minutes, policy: c.submission_policy, maxSub: c.max_submissions,
        overwrite: c.overwrite_previous, ext: c.accepted_submission_extensions.join(" "), pwEnabled: c.password_enabled, hasPw: c.has_password,
        participants: new Set(c.participants),
        scheduledStart: vietnamLocalInput(source.release?.scheduled_start_at || source.scheduled_start_at),
        scheduledEnd: vietnamLocalInput(source.release?.scheduled_end_at || source.scheduled_end_at),
      });
      const items = Array.isArray(source.items) ? source.items : [];
      let unsupportedItems = [];
      for (const item of items) {
        if (item && item.type === "code") {
          f.code = {
            item_id: item.item_id,
            legacy: !item.distribution,
            legacyQuestionIds: item.distribution ? [] : [...(item.question_ids || [])],
            mode: item.distribution?.mode || "common",
            paperVersions: (item.distribution?.paper_versions || []).map((ref) => ({ ...ref })),
            final: item.show_final_score_immediately,
            pretest: item.allow_pretest,
            maxRuns: item.max_pretest_runs,
            cooldown: item.pretest_cooldown_seconds,
          };
        } else if (item && item.type === "zip") {
          const cfg = item.distribution_config || {};
          const modulus = (cfg.exam_files || []).length;
          const map = {};
          for (const [digit, file] of Object.entries(cfg.last_digit_map || {})) if (modulus) map[Number(digit) % modulus] = file;
          f.zip = { item_id: item.item_id, mode: item.distribution_mode, files: new Set(cfg.exam_files || []), even: cfg.even_exam || "", odd: cfg.odd_exam || "", map };
        } else {
          unsupportedItems.push(item);
        }
      }
      if (items.length > 1 || unsupportedItems.length) {
        f.legacyConflict = { code: f.code, zip: f.zip, unsupported: unsupportedItems };
        f.code = null;
        f.zip = null;
      } else if (f.code) {
        f.itemType = "code";
      } else if (f.zip) {
        f.itemType = "zip";
      }
      return f;
    }

    const clampPretest = (value) => {
      const n = Number(value);
      return Number.isFinite(n) ? Math.min(20, Math.max(1, n)) : 1;
    };

    function toPayload() {
      const items = [];
      if (form.itemType === "code" && form.code) {
        items.push({
          item_id: form.code.item_id, type: "code",
          ...(form.code.legacy
            ? { question_ids: [...form.code.legacyQuestionIds] }
            : { distribution: { mode: form.code.mode, paper_versions: form.code.paperVersions.map((ref) => ({ ...ref })) } }),
          show_final_score_immediately: form.code.final,
          allow_pretest: form.code.pretest, max_pretest_runs: Math.round(clampPretest(form.code.maxRuns)), pretest_cooldown_seconds: clampPretest(form.code.cooldown),
        });
      }
      else if (form.itemType === "zip" && form.zip) {
        const files = [...form.zip.files];
        let distribution = { exam_files: files };
        if (form.zip.mode === "parity") distribution = { even_exam: form.zip.even, odd_exam: form.zip.odd };
        if (form.zip.mode === "custom") {
          const map = {};
          for (let digit = 0; digit < 10; digit += 1) map[String(digit)] = form.zip.map[digit % Math.max(files.length, 1)] || "";
          distribution = { exam_files: files, custom_modulus: files.length, last_digit_map: map };
        }
        items.push({ item_id: form.zip.item_id, type: "zip", distribution_mode: form.zip.mode, distribution_config: distribution });
      }
      const config = {
        duration_minutes: Number(form.duration), submission_policy: form.policy, max_submissions: Number(form.maxSub), overwrite_previous: form.overwrite,
        accepted_submission_extensions: form.ext, password_enabled: form.pwEnabled, participants: [...form.participants],
      };
      if (form.pw) config.password = form.pw;
      return { title: form.title, tag: form.tag, config, items,
        scheduled_start_at: form.scheduledStart, scheduled_end_at: form.scheduledEnd,
        ...(exam ? { expected_revision: exam.revision || 1 } : {}) };
    }

    function scheduleProblem(startValue = form.scheduledStart, endValue = form.scheduledEnd, allowEmpty = false) {
      if (allowEmpty && !startValue && !endValue) return null;
      const start = parseVietnamInput(startValue);
      const end = parseVietnamInput(endValue);
      if (!Number.isFinite(start) || !Number.isFinite(end)) return "Hãy nhập Scheduled Start và Scheduled End hợp lệ.";
      if (end <= start) return "Thời gian kết thúc phải sau thời gian bắt đầu.";
      if (end - start < 60 * 60 * 1000) return "Khoảng thời gian tổ chức kỳ thi phải tối thiểu 1 giờ.";
      const duration = Number(form.duration);
      if (Number.isInteger(duration) && duration > 0 && duration * 60 * 1000 > end - start) {
        return "Thời lượng làm bài không được vượt quá khung thời gian tổ chức kỳ thi.";
      }
      return null;
    }

    async function openPreview() {
      try {
        if (mode() === "edit" && (!exam || exam.status === "draft") && (dirty || !exam)) await persist(true);
        previewState = { loading: true };
        render();
        previewState = (await request(`${API}/${encodeURIComponent(examId)}/preview`)).preview;
      } catch (error) {
        previewState = null;
        toast(errorText(error), true);
      }
      render();
    }

    function previewPanel() {
      if (previewState.loading) return h("p", { class: "muted" }, h("i", { class: "fa fa-spinner fa-spin" }), " Đang tải bản xem trước…");
      if (Array.isArray(previewState.paper_versions)) {
        return h("div", { class: "qb-preview", role: "region", "aria-label": "Xem trước các Paper đã chọn" },
          h("div", { class: "qb-preview-head" }, h("h4", {}, `Xem trước Paper (${previewState.distribution_mode?.toUpperCase() || ""})`),
            h("button", { type: "button", class: "btn btn-small btn-ghost", on: { click: () => { previewState = null; render(); } } }, h("i", { class: "fa fa-times" }), " Đóng")),
          ...previewState.paper_versions.map((paper) => h("section", { class: "qb-preview-item" },
            h("h5", {}, paper.title),
            ...(paper.questions || []).map((question, index) => h("article", {},
              h("h5", {}, `Câu ${index + 1}: ${question.title}`),
              h("p", { class: "fine-print" }, [question.category, question.language, `${Number(question.total_points) || 0} điểm`].filter(Boolean).join(" · ")),
              h("div", { class: "qb-statement" }, question.statement || ""),
              question.starter_code ? h("pre", { class: "qb-code" }, question.starter_code) : null)))));
      }
      const checkLabel = (check) => `${check.kind}${check.name || check.method ? `: ${check.name || check.method}` : ""} (${Number(check.points) || 0} điểm)`;
      return h("div", { class: "qb-preview", role: "region", "aria-label": "Xem trước đề thi" },
        h("div", { class: "qb-preview-head" }, h("h4", {}, "Xem trước đề thi (chỉ đọc)"),
          h("button", { type: "button", class: "btn btn-small btn-ghost", on: { click: () => { previewState = null; render(); } } }, h("i", { class: "fa fa-times" }), " Đóng")),
        previewState.missing.length ? h("p", { class: "qb-warning" }, `Có ${previewState.missing.length} câu hỏi không còn trong Ngân hàng câu hỏi nên không hiển thị.`) : null,
        previewState.questions.length ? previewState.questions.map((question, index) => h("article", { class: "qb-preview-item" },
          h("h5", {}, `Câu ${index + 1}: ${question.title}`),
          h("p", { class: "fine-print" }, [question.category, question.language, `${Number(question.total_points) || 0} điểm`].filter(Boolean).join(" · ")),
          h("div", { class: "qb-statement" }, question.statement || ""),
          question.starter_code ? h("pre", { class: "qb-code" }, question.starter_code) : null,
          (question.checks || question.tests || []).length ? h("ul", { class: "qb-checks" }, ...(question.checks || question.tests).map((check) => h("li", {}, checkLabel(check)))) : null))
          : h("p", { class: "muted" }, "Chưa có câu hỏi để xem trước."));
    }

    const notice = h("div", { class: "notice hidden", role: "status" });
    const autosave = h("span", { class: "muted fine-print" });
    const body = h("div", {});
    detailRoot.append(body);

    const mode = () => {
      if (!exam) return "edit";
      if (exam.status === "draft") return "edit";
      if (exam.status === "distributed" && editing) return "edit";
      return "view";
    };

    async function persist(quiet) {
      if (saving) return exam;
      if (form.legacyConflict) throw new Error("Bản nháp có nhiều hoặc có loại bài không được hỗ trợ. Hãy chọn rõ Bài code hoặc Bài nộp file để sửa trước khi lưu.");
      saving = true;
      clearTimeout(saveTimer);
      try {
        const data = exam ? await post(`/${encodeURIComponent(examId)}/update`, toPayload()) : await post("", toPayload());
        exam = data.exam;
        examId = exam.id;
        form.pw = "";
        form.hasPw = exam.config.has_password;
        dirty = false;
        if (!params.get("id")) history.replaceState(null, "", examUrl(examId));
        if (quiet) autosave.textContent = `Đã lưu nháp lúc ${new Date().toLocaleTimeString("vi-VN")}`;
        return exam;
      } finally {
        saving = false;
      }
    }

    const mark = (key, el) => { el.dataset.field = key; return el; };

    function scheduleAutosave() {
      dirty = true;
      if (showErrors) applyErrors(publishProblems());
      if (!exam || exam.status !== "draft") return;
      clearTimeout(saveTimer);
      if (form.legacyConflict) {
        autosave.textContent = "Hãy chọn rõ loại bài để sửa bản nháp cũ trước khi lưu.";
        return;
      }
      const scheduleError = scheduleProblem(form.scheduledStart, form.scheduledEnd, true);
      if (scheduleError) {
        autosave.textContent = `Chưa lưu: ${scheduleError}`;
        return;
      }
      autosave.textContent = "Đang chờ lưu…";
      saveTimer = setTimeout(async () => {
        try { await persist(true); } catch (error) { autosave.textContent = `Không thể tự lưu: ${errorText(error)}`; }
      }, 1500);
    }

    // Mirrors the backend publish rules; keys match the `fields` returned by the API.
    function publishProblems() {
      const problems = [];
      const inRange = (value, min, max) => Number.isInteger(Number(value)) && String(value).trim() !== "" && Number(value) >= min && Number(value) <= max;
      const scheduleError = scheduleProblem(form.scheduledStart, form.scheduledEnd, false);
      if (scheduleError) return [["scheduledStart", scheduleError]];
      if (!form.title.trim()) problems.push(["title", "tên kỳ thi"]);
      if (!inRange(form.duration, 1, 1440)) problems.push(["duration", "thời lượng (1–1440 phút)"]);
      if (!inRange(form.maxSub, 1, 20)) problems.push(["maxSub", "số lần nộp tối đa (1–20)"]);
      if (!form.ext.replace(/[,\s]/g, "")) problems.push(["ext", "loại file được chấp nhận"]);
      if (form.pwEnabled && !form.pw && !form.hasPw) problems.push(["password", "mật khẩu đề thi (đang bật yêu cầu mật khẩu)"]);
      if (!form.participants.size) problems.push(["participants", "danh sách sinh viên dự thi"]);
      if (form.legacyConflict) problems.push(["items", "chọn rõ một loại bài để sửa bản nháp cũ có cấu hình không hợp lệ"]);
      else if (!form.itemType) problems.push(["items", "chọn Bài code hoặc Bài nộp file"]);
      else if (form.itemType === "code" && form.code && !form.code.legacy) {
        const count = form.code.paperVersions.length;
        if (!count) problems.push(["code", "Paper cho bài code"]);
        if (form.code.mode === "common" && count !== 1) problems.push(["code", "chính xác một Paper cho chế độ COMMON"]);
      }
      return problems;
    }

    function applyErrors(problems) {
      body.querySelectorAll(".field-invalid").forEach((el) => el.classList.remove("field-invalid"));
      problems.forEach(([key]) => body.querySelectorAll(`[data-field="${key}"]`).forEach((el) => el.classList.add("field-invalid")));
    }

    function showProblems(problems) {
      showErrors = true;
      applyErrors(problems);
      const scheduleError = problems.find(([key]) => key === "scheduledStart");
      toast(scheduleError ? scheduleError[1] : `Chưa thể phát đề. Còn thiếu: ${problems.map(([, label]) => label).join("; ")}.`, true);
      const first = body.querySelector(".field-invalid");
      if (first) {
        first.scrollIntoView({ behavior: "smooth", block: "center" });
        if (/^(INPUT|SELECT|TEXTAREA)$/.test(first.tagName)) first.focus({ preventScroll: true });
      }
    }

    const field = (label, control, hint) => h("div", {}, h("label", {}, label), control, hint ? h("p", { class: "fine-print" }, hint) : null);
    const rowField = (label, control) => h("div", { class: "exam-row" }, h("label", {}, label), control);
    const stackField = (label, control) => h("div", { class: "exam-row exam-row-stack" }, h("label", {}, label), control);

    function selectItemType(type) {
      if (form.itemType === type && !form.legacyConflict) return;
      const legacy = form.legacyConflict;
      form.itemType = type || null;
      form.code = type === "code"
        ? (legacy?.code || { item_id: undefined, legacy: false, mode: "common", paperVersions: [], final: false, pretest: true, maxRuns: 20, cooldown: 2 })
        : null;
      form.zip = type === "zip"
        ? (legacy?.zip || { item_id: undefined, mode: "random", files: new Set(), even: "", odd: "", map: {} })
        : null;
      form.legacyConflict = null;
      scheduleAutosave();
      render();
    }

    function itemTypeSelector() {
      const options = [
        ["", "Chưa chọn loại bài"],
        ["code", "Bài code (chấm tự động)"],
        ["zip", "Bài nộp file (đề ZIP/PDF)"],
      ];
      const legacyNotice = form.legacyConflict
        ? h("div", { class: "alert alert-warning", role: "alert" },
          h("strong", {}, "Bản nháp cũ có lựa chọn loại bài không hợp lệ."),
          h("p", {}, "Chọn rõ một loại bên dưới để tiếp tục. Cấu hình được chọn sẽ được giữ; cấu hình còn lại sẽ bị loại khỏi bản nháp khi lưu."),
          h("p", { class: "fine-print" }, `Dữ liệu cũ: ${[
            form.legacyConflict.code ? "Bài code" : "",
            form.legacyConflict.zip ? "Bài nộp file" : "",
            form.legacyConflict.unsupported.length ? `${form.legacyConflict.unsupported.length} loại bài không hỗ trợ` : "",
          ].filter(Boolean).join(", ") || "không xác định"}.`))
        : null;
      return mark("items", h("section", { class: "exam-form-section", "aria-label": "Loại bài thi" },
        h("h3", {}, "Loại bài thi"),
        h("div", { role: "radiogroup", "aria-label": "Chọn một loại bài thi" },
          ...options.map(([value, label]) => h("label", { class: "checkbox-row" },
            h("input", {
              type: "radio", name: "exam-item-type", value, checked: (form.itemType || "") === value,
              disabled: Boolean(form.legacyConflict && !value),
              on: { change: (event) => { if (event.target.checked) selectItemType(value); } },
            }), ` ${label}`))),
        legacyNotice));
    }
    const bind = (key, type) => (event) => {
      const t = event.target;
      form[key] = type === "bool" ? t.checked : type === "yesno" ? t.value === "true" : t.value;
      scheduleAutosave();
    };

    function configSection() {
      return h("section", { class: "exam-form-section" },
        h("h3", {}, h("i", { class: "fa fa-sliders" }), " Thông tin và cấu hình"),
        h("div", { class: "exam-row exam-row-title" }, h("label", {}, "Tên kỳ thi"), mark("title", h("input", { value: form.title, maxlength: 200, placeholder: "Ví dụ: Thi giữa kỳ JSD", on: { input: bind("title") } }))),
        h("div", { class: "exam-grid" },
          stackField("Nhãn", h("select", { value: form.tag, on: { change: bind("tag") } },
            ...Object.entries(TAGS).map(([value, label]) => h("option", { value, selected: form.tag === value }, label)))),
          stackField("Thời lượng (phút)", mark("duration", h("input", { type: "number", min: 1, max: 1440, value: form.duration, on: { input: bind("duration") } }))),
        ),
        h("label", { class: "checkbox-row" }, h("input", { type: "checkbox", checked: form.pwEnabled, on: { change: (e) => { form.pwEnabled = e.target.checked; scheduleAutosave(); render(); } } }), " Yêu cầu mật khẩu đề thi"),
        form.pwEnabled
          ? stackField("Mật khẩu đề thi", mark("password", h("input", { type: "password", autocomplete: "new-password", value: form.pw, placeholder: form.hasPw ? "Đã có mật khẩu — chỉ nhập khi muốn đổi" : "Nhập mật khẩu", on: { input: bind("pw") } })))
          : null);
    }

    function scheduleSection() {
      return h("section", { class: "exam-form-section", "aria-label": "Lịch kỳ thi" },
        h("h3", {}, h("i", { class: "fa fa-clock-o" }), " Lịch kỳ thi"),
        h("p", { class: "muted fine-print" }, "Nhập theo giờ Việt Nam (Asia/Ho_Chi_Minh). Lịch tối thiểu 1 giờ, không giới hạn tối đa; thời lượng làm bài không được vượt khung lịch."),
        h("div", { class: "exam-grid" },
          stackField("Scheduled Start", mark("scheduledStart", h("input", { type: "datetime-local", value: form.scheduledStart, on: { input: bind("scheduledStart") } }))),
          stackField("Scheduled End", mark("scheduledEnd", h("input", { type: "datetime-local", value: form.scheduledEnd, on: { input: bind("scheduledEnd") } }))),
        ));
    }

    function activeScheduleSection() {
      if (!exam || exam.status !== "started") return null;
      const release = exam.release || {};
      const endInput = h("input", { type: "datetime-local", value: vietnamLocalInput(release.scheduled_end_at), disabled: !exam.can_extend_schedule });
      const save = h("button", { type: "button", class: "btn btn-primary", disabled: !exam.can_extend_schedule, on: { click: async () => {
        if (!endInput.value) { toast("Hãy nhập Scheduled End mới.", true); return; }
        const scheduleError = scheduleProblem(vietnamLocalInput(release.scheduled_start_at), endInput.value, false);
        if (scheduleError) { toast(scheduleError, true); return; }
        try {
          const data = await post(`/${encodeURIComponent(examId)}/schedule`, { scheduled_end_at: endInput.value, expected_revision: exam.revision || 1 });
          exam = data.exam; form = fromExam(exam); toast("Đã gia hạn Scheduled End. Deadline từng Student không thay đổi."); render();
        } catch (error) { toast(errorText(error), true); }
      } } }, h("i", { class: "fa fa-clock-o" }), " Gia hạn Scheduled End");
      return h("section", { class: "exam-form-section", "aria-label": "Gia hạn lịch thi" },
        h("h3", {}, "Lịch Release đang chạy"),
        h("p", { class: "muted" }, `Scheduled Start: ${vietnamTimestamp(release.scheduled_start_at)} · Scheduled End: ${vietnamTimestamp(release.scheduled_end_at)}`),
        h("div", { class: "exam-grid" }, stackField("Scheduled End mới (giờ Việt Nam)", endInput), h("div", { class: "exam-row exam-row-stack" }, h("span", {}, "Chỉ có thể gia hạn trước giờ kết thúc hiện tại."), save)));
    }

    function participantsSection() {
      const count = h("span", { class: "section-badge" });
      const list = h("div", { class: "participant-list" });
      const paste = h("textarea", { rows: 6, class: "paste-input", placeholder: "Nhập mỗi dòng một MSSV hoặc phân cách bằng dấu phẩy" });
      const refreshList = () => {
        const query = form.accountQuery.trim().toLowerCase();
        const known = new Set(ref.accounts.map((row) => row.student_id));
        const rows = [...ref.accounts, ...[...form.participants].filter((sid) => !known.has(sid)).map((sid) => ({ student_id: sid, full_name: "(chưa có tài khoản — sẽ tự tạo khi phát đề)" }))]
          .filter((row) => !query || `${row.student_id} ${row.full_name || ""}`.toLowerCase().includes(query));
        list.replaceChildren(...(rows.length ? rows.map((row) => h("label", { class: "student-option" },
          h("input", { type: "checkbox", checked: form.participants.has(row.student_id), on: { change: (e) => { e.target.checked ? form.participants.add(row.student_id) : form.participants.delete(row.student_id); refreshCount(); scheduleAutosave(); } } }),
          h("span", {}, h("strong", {}, row.student_id), h("small", {}, row.full_name || "")))) : [h("span", { class: "muted" }, "Không tìm thấy sinh viên.")]));
        refreshCount();
      };
      const refreshCount = () => { count.textContent = `${form.participants.size} sinh viên`; };
      const setVisible = (value) => {
        const query = form.accountQuery.trim().toLowerCase();
        list.querySelectorAll(".student-option").forEach((row) => {
          if (!query || row.textContent.toLowerCase().includes(query)) row.querySelector("input").checked = value;
        });
        list.querySelectorAll("input").forEach((input) => {
          const sid = input.closest("label").querySelector("strong").textContent;
          if (input.checked) form.participants.add(sid); else if (!value) form.participants.delete(sid);
        });
        refreshCount();
        scheduleAutosave();
      };
      const clearAll = () => {
        form.participants.clear();
        refreshList();
        scheduleAutosave();
      };
      refreshList();
      return h("section", { class: "exam-form-section" },
        h("h3", {}, h("i", { class: "fa fa-user-check" }), " Đối tượng được vào thi ", count),
        h("p", { class: "muted" }, "Cần chọn ít nhất một sinh viên để phát đề. MSSV chưa có tài khoản sẽ được tạo tự động (mật khẩu ban đầu là MSSV) khi phát đề."),
        mark("participants", h("div", { class: "participant-block" },
          h("div", {},
            h("label", { class: "exam-search-field" }, h("span", {}, "Tìm sinh viên"),
              h("input", { type: "search", value: form.accountQuery, placeholder: "Nhập MSSV hoặc họ tên", on: { input: (e) => { form.accountQuery = e.target.value; refreshList(); } } })),
            list,
            h("div", { class: "form-actions" },
              h("button", { type: "button", class: "btn btn-ghost btn-small", on: { click: () => setVisible(true) } }, "Chọn tất cả kết quả"),
              h("button", { type: "button", class: "btn btn-ghost btn-small", on: { click: () => setVisible(false) } }, "Bỏ chọn kết quả"),
              h("button", { type: "button", class: "btn btn-ghost btn-small", on: { click: clearAll } }, "Bỏ chọn tất cả"))),
          h("div", { class: "paste-block" }, paste,
            h("button", {
              type: "button", class: "btn btn-secondary btn-small",
              on: { click: () => {
                const ids = paste.value.split(/[\s,;]+/).map((s) => s.trim()).filter(Boolean);
                ids.forEach((sid) => form.participants.add(sid));
                paste.value = "";
                refreshList();
                scheduleAutosave();
              } },
            }, "Thêm vào danh sách")))));
    }

    function codeSection() {
      if (form.itemType !== "code" || !form.code) return null;
      const code = form.code;
      const canEdit = !exam || exam.status === "draft" || exam.status === "distributed";
      const currentPool = ref.papers.filter((paper) => paper.status === "published" && (paper.schema_version >= 2 || paper.current_version_id));
      const pairKey = (item) => `${item.paper_id}::${item.paper_version_id || "@paper"}`;
      const currentSelection = code.paperVersions;
      const warnings = currentSelection.filter((item) => !currentPool.some((paper) => paper.id === item.paper_id && (item.paper_version_id ? paper.current_version_id === item.paper_version_id : paper.schema_version >= 2)));
      const togglePaper = (paper, checked) => {
        const refItem = paper.schema_version >= 2 ? { paper_id: paper.id } : { paper_id: paper.id, paper_version_id: paper.current_version_id };
        if (code.mode === "common") code.paperVersions = checked ? [refItem] : [];
        else if (checked && !code.paperVersions.some((item) => pairKey(item) === pairKey(refItem))) code.paperVersions.push(refItem);
        else if (!checked) code.paperVersions = code.paperVersions.filter((item) => pairKey(item) !== pairKey(refItem));
        scheduleAutosave(); render();
      };
      const legacyPanel = code.legacy ? h("div", { class: "alert alert-warning", role: "alert" },
        h("strong", {}, "Kỳ thi này có lựa chọn câu hỏi theo cấu hình cũ."),
        h("p", {}, "Danh sách cũ được giữ nguyên khi lưu. Tạo Paper trước nếu muốn chuyển cấu hình; việc chuyển sẽ bỏ lựa chọn question-based khỏi bản nháp."),
        h("button", { type: "button", class: "btn btn-small btn-secondary", disabled: !canEdit, on: { click: () => { code.legacy = false; code.legacyQuestionIds = []; code.mode = "common"; code.paperVersions = []; scheduleAutosave(); render(); } },
        }, "Bỏ cấu hình cũ và chọn Paper"),
        h("p", { class: "fine-print" }, `Câu hỏi cũ: ${code.legacyQuestionIds.join(", ") || "không có"}`)) : null;
      const distributionMode = h("select", { class: "exam-select-wide", disabled: !canEdit,
        on: { change: (e) => { code.mode = e.target.value; if (code.mode === "common") code.paperVersions = code.paperVersions.slice(0, 1); scheduleAutosave(); render(); } } },
      h("option", { value: "common" }, "COMMON — cùng một Paper cho mọi sinh viên"),
      h("option", { value: "random" }, "RANDOM — máy chủ chọn một Paper trong pool cho từng sinh viên"));
      // The shared h() helper sets select.value before appending options. Set it
      // after construction so a re-render cannot default RANDOM to COMMON.
      distributionMode.value = code.mode;
      const distributionControls = !code.legacy ? h("div", { class: "exam-rows" },
        rowField("Chế độ phân phối Paper", distributionMode),
        h("p", { class: "fine-print" }, code.mode === "common"
          ? "Chọn chính xác một Paper version."
          : "Chọn pool Paper versions; máy chủ gán một Paper hoàn chỉnh cho mỗi sinh viên. Câu hỏi bên trong Paper không bị xáo trộn."),
        warnings.length ? h("div", { class: "alert alert-warning", role: "alert" }, "Một số Paper đã chọn không còn là version hiện hành hoặc Paper không còn Published. Gỡ chúng hoặc khôi phục trạng thái trước khi phát.",
          h("ul", {}, ...warnings.map((item) => {
            const paper = ref.papers.find((entry) => entry.id === item.paper_id);
            return h("li", {}, `${paper?.title || "Paper không còn khả dụng"} · Không còn Published/version hiện hành`);
          }))) : null,
        h("div", { class: "paper-choice-list" }, ...(currentPool.length ? currentPool.map((paper) => {
          const item = paper.schema_version >= 2 ? { paper_id: paper.id } : { paper_id: paper.id, paper_version_id: paper.current_version_id };
          const checked = currentSelection.some((selected) => pairKey(selected) === pairKey(item));
          return h("label", { class: "paper-choice" },
            h("input", { type: "checkbox", checked, disabled: !canEdit, on: { change: (e) => togglePaper(paper, e.target.checked) } }),
            h("span", {}, h("strong", {}, paper.title), h("small", {}, `${paper.question_count} câu · Đã xuất bản`)));
        }) : [h("p", { class: "muted" }, "Chưa có Paper Published. Tạo và xuất bản Paper trong tab Quản lý đề thi.")])),
        currentSelection.length ? h("p", { class: "fine-print" }, `Đã chọn ${currentSelection.length} Paper version${code.mode === "common" ? " (COMMON yêu cầu đúng 1)" : " trong pool RANDOM"}.`,
          h("button", { type: "button", class: "btn btn-small btn-secondary", on: { click: () => openPreview() } }, h("i", { class: "fa fa-eye" }), " Xem trước Paper đã chọn")) : null,
        currentSelection.length ? h("ol", { class: "qb-selected-list", "aria-label": "Paper versions đã chọn" }, ...currentSelection.map((selected, index) => {
          const paper = ref.papers.find((entry) => entry.id === selected.paper_id);
          const current = paper?.status === "published" && (selected.paper_version_id ? paper.current_version_id === selected.paper_version_id : paper.schema_version >= 2);
          return h("li", { class: `qb-selected${current ? "" : " qb-warn"}` },
            h("span", { class: "qb-index" }, `${index + 1}.`),
            h("span", { class: "qb-main" }, h("strong", {}, paper?.title || "Paper không còn khả dụng"), h("small", {}, current ? "Published hiện hành" : "Không còn Published/version hiện hành")),
            h("button", { type: "button", class: "btn btn-small btn-ghost", disabled: !canEdit, "aria-label": `Gỡ ${paper?.title || "Paper không còn khả dụng"} khỏi Exam`, on: { click: () => { code.paperVersions = code.paperVersions.filter((_, selectedIndex) => selectedIndex !== index); scheduleAutosave(); render(); } } }, "Gỡ"));
        })) : null) : null;
      const clampInput = (input, assign, integer) => {
        const raw = input.value.trim();
        if (raw === "" || Number.isNaN(Number(raw))) return;
        let value = Number(raw);
        if (integer) value = Math.round(value);
        const fixed = clampPretest(value);
        if (fixed !== Number(raw)) input.value = String(fixed);
        assign(fixed);
        scheduleAutosave();
      };
      const settle = (input, assign, integer) => {
        if (input.value.trim() === "") input.value = "1";
        clampInput(input, assign, integer);
      };
      const runsInput = h("input", { type: "number", min: 1, max: 20, step: 1, value: clampPretest(code.maxRuns), disabled: !code.pretest });
      const cooldownInput = h("input", { type: "number", min: 1, max: 20, step: "0.5", value: clampPretest(code.cooldown), disabled: !code.pretest });
      code.maxRuns = runsInput.value;
      code.cooldown = cooldownInput.value;
      const setRuns = (value) => { code.maxRuns = value; };
      const setCooldown = (value) => { code.cooldown = value; };
      runsInput.addEventListener("input", () => clampInput(runsInput, setRuns, true));
      runsInput.addEventListener("change", () => settle(runsInput, setRuns, true));
      cooldownInput.addEventListener("input", () => clampInput(cooldownInput, setCooldown, false));
      cooldownInput.addEventListener("change", () => settle(cooldownInput, setCooldown, false));
      const previewButton = h("button", {
        type: "button", class: "btn btn-small btn-secondary",
        on: { click: () => openPreview() },
      }, h("i", { class: "fa fa-eye" }), " Xem trước kỳ thi");
      return h("section", { class: "exam-form-section" },
        h("h3", {}, h("i", { class: "fa fa-code" }), " Bài code"),
        legacyPanel,
        distributionControls,
        h("div", { class: "qb-preview-bar" }, previewButton),
        previewState ? previewPanel() : null,
        h("div", { class: "exam-rows" },
          h("label", { class: "checkbox-row" }, h("input", { type: "checkbox", checked: code.pretest, on: { change: (e) => { code.pretest = e.target.checked; runsInput.disabled = cooldownInput.disabled = !code.pretest; scheduleAutosave(); } } }), " Cho phép chạy thử (pretest)"),
          h("label", { class: "checkbox-row" }, h("input", { type: "checkbox", checked: code.final, on: { change: (e) => { code.final = e.target.checked; scheduleAutosave(); } } }), " Hiện điểm cuối cho sinh viên ngay sau khi nộp"),
          rowField("Số lần chạy thử tối đa", runsInput),
          rowField("Thời gian chờ giữa các lần chạy thử (giây)", cooldownInput)));
    }

    function zipSection() {
      const heading = h("h3", {}, h("i", { class: "fa fa-file-archive-o" }), " Bài nộp file");
      if (form.itemType !== "zip" || !form.zip) return null;
      const zip = form.zip;
      const names = ref.files.map((file) => file.name);
      const fileOptions = (selected, onChange) => h("select", { on: { change: onChange } }, h("option", { value: "" }, "— Chọn đề —"), ...names.map((name) => h("option", { value: name, selected: name === selected }, name)));
      const extra = [];
      if (zip.mode === "parity") {
        extra.push(h("div", { class: "two-cols" },
          field("Đề cho MSSV chẵn", fileOptions(zip.even, (e) => { zip.even = e.target.value; scheduleAutosave(); })),
          field("Đề cho MSSV lẻ", fileOptions(zip.odd, (e) => { zip.odd = e.target.value; scheduleAutosave(); }))));
      } else {
        extra.push(h("fieldset", {}, h("legend", {}, "Đề dùng để phân phối"),
          names.length ? h("div", { class: "two-cols" }, names.map((name) => h("label", { class: "checkbox-row" }, h("input", {
            type: "checkbox", checked: zip.files.has(name),
            on: { change: (e) => { e.target.checked ? zip.files.add(name) : zip.files.delete(name); scheduleAutosave(); if (zip.mode === "custom") render(); } },
          }), ` ${name}`))) : h("div", { class: "alert alert-warning" }, "Chưa có file đề hợp lệ trong thư mục de-thi/.")));
      }
      if (zip.mode === "custom") {
        const selected = [...zip.files];
        extra.push(h("fieldset", {}, h("legend", {}, `Chữ số cuối MSSV chia ${selected.length || 0} dư…`),
          selected.length < 2 ? h("p", { class: "fine-print" }, "Chọn từ 2 đến 10 đề để gán theo số dư.") : null,
          ...(selected.length >= 2 ? selected.map((_, remainder) => h("label", { class: "remainder-row" }, h("span", {}, `Dư ${remainder}`),
            h("select", { on: { change: (e) => { zip.map[remainder] = e.target.value; scheduleAutosave(); } } },
              h("option", { value: "" }, "— Chọn đề —"), ...selected.map((name) => h("option", { value: name, selected: zip.map[remainder] === name }, name))))) : [])));
      }
      return mark("items", h("section", { class: "exam-form-section" }, heading,
        rowField("Chế độ phân phối", h("select", { class: "exam-select-wide", on: { change: (e) => { zip.mode = e.target.value; scheduleAutosave(); render(); } } },
          h("option", { value: "random", selected: zip.mode === "random" }, "Ngẫu nhiên (xa nhau theo IP) trong các đề được chọn"),
          h("option", { value: "selected", selected: zip.mode === "selected" }, "Luân phiên trong các đề được chọn"),
          h("option", { value: "parity", selected: zip.mode === "parity" }, "Chẵn/lẻ theo chữ số cuối MSSV"),
          h("option", { value: "custom", selected: zip.mode === "custom" }, "Quy tắc tùy chỉnh theo chữ số cuối MSSV"))),
        ...extra,
        h("div", { class: "exam-grid" },
          stackField("Chính sách nộp bài", h("select", { on: { change: bind("policy") } },
            h("option", { value: "once", selected: form.policy === "once" }, "Một lần duy nhất"),
            h("option", { value: "configurable", selected: form.policy === "configurable" }, "Theo số lần Admin cấu hình"))),
          stackField("Số lần nộp tối đa", mark("maxSub", h("input", { type: "number", min: 1, max: 20, value: form.maxSub, on: { input: bind("maxSub") } }))),
          stackField("Khi nộp lại", h("select", { on: { change: bind("overwrite", "yesno") } },
            h("option", { value: "true", selected: form.overwrite }, "Ghi đè file trước"),
            h("option", { value: "false", selected: !form.overwrite }, "Giữ các file trước"))),
          stackField("Loại file được chấp nhận", mark("ext", h("input", { value: form.ext, placeholder: ".zip .pdf .docx", on: { input: bind("ext") } }))))));
    }

    let busy = false;
    const syncBusy = () => body.querySelectorAll("[data-guard]").forEach((b) => { b.disabled = busy; });
    const guard = (fn) => async () => {
      if (busy) return;
      busy = true;
      syncBusy();
      try { await fn(); } finally { busy = false; syncBusy(); }
    };
    const needSave = async () => {
      if (!form.title.trim()) { toast("Hãy nhập tên kỳ thi.", true); return false; }
      const scheduleError = scheduleProblem(form.scheduledStart, form.scheduledEnd, true);
      if (scheduleError) { toast(scheduleError, true); return false; }
      try { await persist(false); return true; } catch (error) { toast(errorText(error), true); return false; }
    };
    const handlers = {
      saveDraft: guard(async () => { if (await needSave()) { toast("Đã lưu nháp."); render(); } }),
      publish: guard(async () => {
        const problems = publishProblems();
        if (problems.length) { showProblems(problems); return; }
        showErrors = false;
        applyErrors([]);
        if (!(await confirmDialog("Phát đề cho kỳ thi này? Sinh viên được chọn sẽ thấy kỳ thi trong danh sách đã phát đề.", "Phát đề"))) return;
        if (!(await needSave())) return;
        try {
          const data = await post(`/${encodeURIComponent(examId)}/publish`);
          rejection = null;
          exam = data.exam; toast("Đã phát đề."); history.replaceState(null, "", examUrl(examId)); render();
        } catch (error) {
          toast(errorText(error), true);
          rejection = error && error.body && Array.isArray(error.body.invalid_questions) && error.body.invalid_questions.length ? error.body : null;
          if (rejection) { render(); const panel = body.querySelector(".qb-rejection"); if (panel) panel.scrollIntoView({ behavior: "smooth", block: "center" }); }
          const keys = error && error.body && Array.isArray(error.body.fields) ? error.body.fields : [];
          if (keys.length) applyErrors(keys.map((key) => [key, ""]));
        }
      }),
      saveChanges: guard(async () => {
        if (!form.title.trim()) { toast("Hãy nhập tên kỳ thi.", true); return; }
        const scheduleError = scheduleProblem(form.scheduledStart, form.scheduledEnd, false);
        if (scheduleError) { toast(scheduleError, true); return; }
        try {
          const priorReleaseId = exam?.release?.release_id;
          await persist(false);
          toast(priorReleaseId && exam?.release?.release_id === priorReleaseId
            ? "Đã lưu cấu hình và lịch; Release hiện tại được giữ nguyên."
            : "Đã lưu thay đổi và phát hành Release mới.");
          editing = false; history.replaceState(null, "", examUrl(examId)); render();
        } catch (error) { toast(errorText(error), true); }
      }),
      cancel: guard(async () => { form = fromExam(exam); editing = false; dirty = false; history.replaceState(null, "", examUrl(examId)); render(); }),
    };
    const guarded = (label, icon, cls, onClick) => {
      const button = h("button", { type: "button", class: `btn ${cls}`, disabled: busy, on: { click: onClick } }, h("i", { class: `fa ${icon}` }), ` ${label}`);
      button.dataset.guard = "1";
      return button;
    };

    // Only the editing actions are repeated at the bottom; destructive actions stay in the top bar.
    function editButtons() {
      const status = exam ? exam.status : "new";
      if (mode() === "edit" && status === "distributed") {
        return [guarded("Hủy bỏ", "fa-times", "btn-ghost", handlers.cancel), guarded("Lưu thay đổi", "fa-save", "btn-primary", handlers.saveChanges)];
      }
      if (mode() === "edit" && (status === "new" || status === "draft")) {
        return [guarded("Lưu nháp", "fa-save", "btn-secondary", handlers.saveDraft), guarded("Phát đề", "fa-paper-plane", "btn-primary", handlers.publish)];
      }
      return [];
    }

    function bottomBar() {
      const buttons = editButtons();
      return buttons.length ? h("div", { class: "exam-action-bar exam-action-bottom" }, ...(exam && exam.status === "draft" || !exam ? [...buttons].reverse() : buttons)) : null;
    }

    function actionBar() {
      const bar = h("div", { class: "exam-action-bar" });
      const reload = () => { location.href = examUrl(examId); };
      const running = ref.running;
      const btn = (label, icon, cls, onClick, disabled) => h("button", { type: "button", class: `btn ${cls}`, disabled: disabled || false, on: { click: onClick } }, h("i", { class: `fa ${icon}` }), ` ${label}`);
      const status = exam ? exam.status : "new";

      const editing_ = editButtons();
      if (editing_.length) {
        bar.append(...editing_);
        if (exam && status === "draft") bar.append(actionButton("delete", exam, () => { location.href = "/admin?section=exams"; }));
        return bar;
      }
      if (status === "distributed") {
        bar.append(
          btn("Chỉnh sửa", "fa-pencil", "btn-secondary", () => { editing = true; history.replaceState(null, "", examUrl(examId, true)); render(); }),
          actionButton("copy", exam, (data) => { location.href = examUrl(data.exam.id); }),
          actionButton("revoke", exam, () => reload()),
          actionButton("start", exam, () => reload(), running || exam.can_teacher_start !== true),
          actionButton("delete", exam, () => { location.href = "/admin?section=exams"; }));
        if (running) bar.append(h("span", { class: "muted fine-print" }, "Đang có kỳ thi khác diễn ra."));
        return bar;
      }
      if (status === "started") {
        bar.append(link("/admin?section=monitor", "fa-eye", "Giám sát", "btn-secondary"), actionButton("end", exam, () => reload()));
        return bar;
      }
      bar.append(actionButton("delete", exam, () => { location.href = "/admin?section=exams"; }));
      return bar;
    }

    function render() {
      const readOnly = mode() === "view";
      const warningText = !readOnly || !exam ? "" : exam.status === "distributed"
        ? "Kỳ thi đã phát đề. Chỉ thay đổi cấu hình nội dung mới tạo Release khác; lưu riêng lịch sẽ giữ nguyên phân công và bản chụp."
        : "Kỳ thi ở chế độ chỉ xem.";
      body.replaceChildren(...[
        h("div", { class: "exam-detail-head" },
          h("div", { class: "exam-detail-status" }, pill(exam ? exam.status : "draft"), actionBar()),
          link("/admin?section=exams", "fa-arrow-left", "Danh sách kỳ thi", "btn-ghost")),
        warningText.trim() ? h("div", { class: "alert alert-warning" }, warningText) : null,
        h("fieldset", { class: "exam-form", disabled: readOnly }, configSection(), scheduleSection(), participantsSection(), itemTypeSelector(), codeSection(), zipSection()),
        activeScheduleSection(),
        mode() === "edit" && (!exam || exam.status === "draft") ? autosave : null,
        bottomBar(), notice,
      ].filter((node) => node !== null));
      if (showErrors && mode() === "edit") applyErrors(publishProblems());
    }

    async function init() {
      body.replaceChildren(h("p", { class: "muted" }, h("i", { class: "fa fa-spinner fa-spin" }), " Đang tải…"));
      try {
        const [accounts, files, questions, papers, list] = await Promise.all([
          request("/api/admin/accounts"), request("/api/admin/exams"), request("/api/admin/questions"), request("/api/admin/papers"), request(API),
        ]);
        ref = { accounts: accounts.students || [], files: files.exams || [], questions: questions.questions || [], papers: papers.papers || [], running: list.exams.some((item) => item.status === "started") };
        if (examId) exam = (await request(`${API}/${encodeURIComponent(examId)}`)).exam;
        editing = params.get("mode") === "edit";
        form = exam ? fromExam(exam) : blank();
        render();
      } catch (error) {
        body.replaceChildren(errorBox(error, init));
      }
    }
    async function refreshLifecycleState() {
      if (!examId || !exam || !["distributed", "started"].includes(exam.status) || (editing && dirty)) return;
      try {
        const latest = (await request(`${API}/${encodeURIComponent(examId)}`)).exam;
        if (latest.revision !== exam.revision || latest.status !== exam.status ||
            latest.can_teacher_start !== exam.can_teacher_start || latest.can_extend_schedule !== exam.can_extend_schedule ||
            latest.release?.scheduled_end_at !== exam.release?.scheduled_end_at) {
          exam = latest;
          if (!editing) form = fromExam(exam);
          render();
        }
      } catch (_) { /* The backend remains authoritative; retry on the next reconciliation. */ }
    }
    window.setInterval(() => { void refreshLifecycleState(); }, 15000);
    document.addEventListener("visibilitychange", () => { if (!document.hidden) void refreshLifecycleState(); });
    window.addEventListener("beforeunload", (event) => { if (dirty && mode() === "edit") event.preventDefault(); });
    init();
  }

  if (listRoot) initList();
  if (detailRoot) initDetail();
})();
