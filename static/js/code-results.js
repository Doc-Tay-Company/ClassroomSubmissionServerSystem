(() => {
  "use strict";
  const root = document.getElementById("code-results-view");
  if (!root) return;

  const $ = (id) => document.getElementById(id);
  const examSelect = $("cr-exam");
  const studentSelect = $("cr-student");
  const questionSelect = $("cr-question");
  const clearFiltersButton = $("cr-clear");
  const list = $("cr-list");
  const detail = $("cr-detail");
  const notice = $("cr-notice");
  const releaseActions = $("cr-release-actions");
  const isTeacher = root.dataset.role === "teacher";
  let exams = [];
  let students = new Map();
  let submissions = [];
  let matrix = [];
  let selectedExam = null;
  let selectedSubmission = null;
  let resolvedResults = [];
  let resultRelease = null;
  const manualDrafts = new Map();
  let resultsGeneration = 0;

  const el = (tag, text, className) => {
    const node = document.createElement(tag);
    if (text !== undefined && text !== null) node.textContent = String(text);
    if (className) node.className = className;
    return node;
  };
  const text = (value) => value === undefined || value === null || value === "" ? "â€”" : String(value);

  function setNotice(message, error = false) {
    notice.textContent = message || "";
    notice.classList.toggle("hidden", !message);
    notice.classList.toggle("notice-error", error);
  }

  function requestError(error, retry) {
    const box = el("div", error.message || "YÃªu cáº§u khÃ´ng thÃ nh cÃ´ng.", "alert alert-warning");
    const button = el("button", "Thá»­ láº¡i", "btn btn-secondary btn-small");
    button.type = "button";
    button.addEventListener("click", retry);
    box.append(document.createTextNode(" "), button);
    return box;
  }

  function table(headers, rows) {
    const result = el("table");
    const thead = el("thead");
    const headRow = el("tr");
    headers.forEach((value) => headRow.append(el("th", value)));
    thead.append(headRow);
    const tbody = el("tbody");
    rows.forEach((row) => tbody.append(row));
    result.append(thead, tbody);
    return result;
  }

  function verdictLabel(verdict) {
    const messages = {
      AC: "Äáº¡t yÃªu cáº§u",
      WA: "ChÆ°a Ä‘áº¡t",
      CE: "Lá»—i biÃªn dá»‹ch",
      TLE: "QuÃ¡ thá»i gian",
      MLE: "QuÃ¡ bá»™ nhá»›",
      RE: "Lá»—i thá»±c thi",
      OLE: "QuÃ¡ giá»›i háº¡n output",
      JUDGE_INFRA_ERROR: "Lá»—i háº¡ táº§ng cháº¥m",
      PROTOCOL_ERROR: "Lá»—i giao thá»©c cháº¥m",
    };
    return messages[verdict] || text(verdict);
  }

  function renderCheckResults(results) {
    if (!Array.isArray(results) || !results.length) return el("p", "MÃ¡y chá»§ khÃ´ng tráº£ chi tiáº¿t check cho bÃ i ná»™p nÃ y.", "muted");
    return table(
      ["Check", "Hiá»ƒn thá»‹", "Káº¿t quáº£", "Äiá»ƒm", "Ká»³ vá»ng", "Thá»±c táº¿", "Lá»—i"],
      results.map((item) => {
        const row = el("tr");
        [
          item.id,
          item.is_visible ? "CÃ´ng khai" : "áº¨n",
          item.passed ? "Äáº¡t" : verdictLabel(item.verdict || "WA"),
          item.points_earned,
          item.expected,
          item.actual,
          item.error,
        ].forEach((value, index) => row.append(el("td", text(value), index >= 4 ? "code-result-value" : "")));
        return row;
      }),
    );
  }

  function renderHistory(record) {
    if (!Array.isArray(record.grading_history) || !record.grading_history.length) return null;
    const container = el("details", undefined, "grading-history");
    container.append(el("summary", `Lá»‹ch sá»­ cháº¥m (${record.grading_history.length})`));
    record.grading_history.forEach((entry, index) => {
      const section = el("section", undefined, "history-entry");
      section.append(el("h4", `Káº¿t quáº£ cÅ© ${index + 1}`));
      section.append(el("p", `Thá»i gian: ${text(entry.graded_at)} Â· Spec: ${text(entry.grading_spec_version)} Â· ${verdictLabel(entry.verdict)} Â· Äiá»ƒm ${text(entry.score)}/${text(entry.total_points)}`));
      section.append(renderCheckResults(entry.results));
      container.append(section);
    });
    return container;
  }

  function resolvedQuestion(record) {
    const student = resolvedResults.find((item) => item.student_id === record.student_id);
    const question = student?.questions?.find((item) => item.question_id === record.question_id);
    return question ? { ...question, attempt_finalized_at: student.attempt_finalized_at } : null;
  }

  function manualDraftKey(record) {
    return `${record.student_id}:${record.question_id}:${record.id}`;
  }

  function renderManualPanel(record, resolved) {
    const panel = el("section", undefined, "manual-grade-panel");
    panel.append(el("h4", "Manual grading"));
    const isOfficial = Boolean(resolved?.submission_id && resolved.submission_id === record.id);
    if (!isOfficial) {
      panel.append(el("p", `Automatic score for this submission: ${text(record.score)} / ${text(record.total_points)}`));
      panel.append(el("p", "This submission is not the official final submission. Manual grading is disabled.", "alert alert-warning"));
      return panel;
    }
    const maxScore = resolved?.total_points ?? record.total_points;
    const automaticScore = resolved?.automatic_score ?? (record.score === undefined ? null : record.score);
    const manualScore = resolved?.manual_score;
    panel.append(el("p", `Automatic: ${text(automaticScore)} / ${text(maxScore)} | Manual: ${text(manualScore)} | Final: ${text(resolved?.final_score_display || resolved?.final_score)} / ${text(maxScore)}`));
    const manualStatus = resolved?.manual_status || "ungraded";
    panel.append(el("p", `Manual status: ${manualStatus}${resolved?.graded_by ? ` | Graded by ${resolved.graded_by} at ${text(resolved.graded_at)}` : ""}`, "fine-print"));
    if (resolved?.feedback) panel.append(el("p", `Feedback: ${resolved.feedback}`));
    if (manualStatus === "stale") panel.append(el("p", "The saved manual grade is stale and is not applied.", "alert alert-warning"));

    const finalized = Boolean(resolved?.attempt_finalized_at);
    if (!finalized) {
      panel.append(el("p", "Manual grading is available after the attempt is finalized.", "muted"));
      return panel;
    }

    const key = manualDraftKey(record);
    const draft = manualDrafts.get(key) || { score: manualScore === null || manualScore === undefined ? "" : String(manualScore), feedback: resolved?.feedback || "" };
    const scoreLabel = el("label", "Manual score");
    const scoreInput = el("input");
    scoreInput.type = "number";
    scoreInput.min = "0";
    scoreInput.max = String(maxScore ?? "");
    scoreInput.step = "any";
    scoreInput.inputMode = "decimal";
    scoreInput.value = draft.score;
    scoreInput.setAttribute("aria-label", "Manual score");
    scoreLabel.append(scoreInput);
    const feedbackLabel = el("label", "Feedback");
    const feedbackInput = el("textarea");
    feedbackInput.maxLength = 10000;
    feedbackInput.value = draft.feedback;
    feedbackInput.setAttribute("aria-label", "Teacher feedback");
    feedbackLabel.append(feedbackInput);
    const save = el("button", "Save manual grade", "btn btn-primary btn-small");
    save.type = "button";
    const validate = () => {
      const value = scoreInput.value.trim();
      const numeric = value !== "" && Number.isFinite(Number(value)) && Number(value) >= 0 && Number(value) <= Number(maxScore);
      scoreInput.setAttribute("aria-invalid", String(value !== "" && !numeric));
      save.disabled = !numeric || feedbackInput.value.length > 10000;
      manualDrafts.set(key, { score: scoreInput.value, feedback: feedbackInput.value, dirty: true });
    };
    scoreInput.addEventListener("input", validate);
    feedbackInput.addEventListener("input", validate);
    save.disabled = !draft.score || Number(draft.score) < 0 || Number(draft.score) > Number(maxScore);
    save.addEventListener("click", async () => {
      if (!scoreInput.reportValidity?.() && scoreInput.validity && !scoreInput.validity.valid) return;
      if (!window.confirm("Save this manual grade for the official submission?")) return;
      save.disabled = true;
      setNotice("Saving manual grade...", false);
      try {
        await window.cssRequest(`/api/admin/code-results/${encodeURIComponent(selectedExam.id)}/manual-grade`, {
          method: "POST", headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ student_id: record.student_id, question_id: record.question_id,
            submission_id: record.id, score: scoreInput.value, feedback: feedbackInput.value }),
        });
        manualDrafts.delete(key);
        await loadResults();
        const updated = submissions.find((item) => item.id === record.id);
        if (updated) renderDetail(updated);
        setNotice("Manual grade saved.", false);
      } catch (error) {
        setNotice(error.message || "Unable to save manual grade.", true);
        save.disabled = false;
      }
    });
    panel.append(scoreLabel, feedbackLabel, save);
    return panel;
  }

  function renderDetail(record) {
    selectedSubmission = record;
    detail.replaceChildren();
    detail.classList.remove("hidden");
    const heading = el("div", undefined, "submission-detail-heading");
    heading.append(el("h3", `Submission ${record.id || ""}`), el("button", "Close", "btn btn-ghost btn-small"));
    heading.querySelector("button").type = "button";
    heading.querySelector("button").addEventListener("click", () => detail.classList.add("hidden"));
    detail.append(heading);
    const questionGrid = el("nav", undefined, "submission-question-grid");
    questionGrid.setAttribute("aria-label", "Questions in this exam");
    const studentRow = matrix.find((entry) => entry.student_id === record.student_id);
    const questions = selectedExam.questions || [];
    questions.forEach((question, index) => {
      const cell = studentRow?.cells.find((item) => item.question_id === question.question_id);
      if (cell?.status === "not_assigned") return;
      const button = el("button", String(index + 1), "question-nav-button");
      button.type = "button";
      const status = cell ? cellLabel(cell) : "No status";
      const label = `Question ${index + 1}: ${question.title || question.question_id} | ${status}`;
      button.title = label;
      button.setAttribute("aria-label", label);
      if (question.question_id === record.question_id) button.setAttribute("aria-current", "true");
      button.disabled = !cell?.submission_id;
      button.addEventListener("click", async () => {
        const existing = submissions.find((item) => item.id === cell.submission_id);
        if (existing) { renderDetail(existing); return; }
        const examId = selectedExam.id;
        const generation = resultsGeneration;
        const params = new URLSearchParams({ exam_id: examId, student_id: record.student_id, question_id: question.question_id });
        button.disabled = true;
        try {
          const response = await window.cssRequest(`/api/admin/code-results?${params}`);
          if (resultsGeneration !== generation || selectedSubmission !== record || detail.classList.contains("hidden")) return;
          resolvedResults = response.resolved_results || [];
          const match = response.submissions?.find((item) => item.id === cell.submission_id);
          if (!match) throw new Error("Submission not found for this question.");
          renderDetail(match);
        } catch (error) {
          if (resultsGeneration === generation && selectedSubmission === record) setNotice(error.message, true);
        } finally { button.disabled = false; }
      });
      questionGrid.append(button);
    });
    if (questions.length) detail.append(questionGrid);
    detail.append(el("p", `${students.get(record.student_id) || "Student"} | ID ${record.student_id || "-"} | Attempt ${text(record.attempt)} | ${text(record.submitted_at)}`));
    detail.append(el("p", `Submission status: ${text(record.status)} | ${verdictLabel(record.verdict)} | Auto ${text(record.score)} / ${text(record.total_points)} | Spec ${text(record.grading_spec_version)}`));
    if (record.error) detail.append(el("div", `${record.error_category ? record.error_category + ": " : ""}${record.error}`, "alert alert-warning"));
    const source = el("pre", record.source_code || "No source code was stored.");
    source.className = "code-block submission-source";
    detail.append(el("h4", "Submitted source code"), source);
    const resolved = resolvedQuestion(record);
    detail.append(renderManualPanel(record, resolved));
    detail.append(el("h4", "Automatic check results"));
    detail.append(renderCheckResults(record.results));
    if (record.compile_result) {
      const diagnostics = record.compile_result.stderr || record.compile_result.error;
      if (diagnostics) detail.append(el("pre", diagnostics, "code-block"));
    }
    const history = renderHistory(record);
    if (history) detail.append(history);

    if (!isTeacher) {
      const regradeForm = el("div", undefined, "regrade-controls");
      const mode = el("select");
      const snapshotOption = el("option", "Use released exam snapshot");
      snapshotOption.value = "false";
      const latestOption = el("option", "Use latest published question version");
      latestOption.value = "true";
      mode.append(snapshotOption, latestOption);
      const regradeButton = el("button", "Regrade", "btn btn-secondary btn-small");
      regradeButton.type = "button";
      const examEnded = selectedExam?.status === "ended";
      regradeButton.disabled = !examEnded || !record.id || !["graded", "error"].includes(record.status);
      regradeButton.addEventListener("click", () => regrade(record, mode.value, regradeButton));
      regradeForm.append(el("p", "Regrading is available after the exam ends; prior grading history is retained."), mode, regradeButton);
      if (!examEnded) regradeForm.append(el("p", "The exam has not ended.", "fine-print"));
      detail.append(regradeForm);
    }
  }

  async function regrade(record, latestValue, button) {
    const latest = latestValue === "true";
    const specChoice = latest ? "phiÃªn báº£n má»›i nháº¥t Ä‘Ã£ xuáº¥t báº£n" : "snapshot Ä‘Ã£ phÃ¡t";
    if (!window.confirm(`Cháº¥m láº¡i bÃ i ${record.id} cá»§a sinh viÃªn ${record.student_id} báº±ng ${specChoice}?`)) return;
    button.disabled = true;
    setNotice("Äang yÃªu cáº§u mÃ¡y chá»§ cháº¥m láº¡i...", false);
    try {
      const response = await window.cssRequest(`/api/admin/exam-results/${encodeURIComponent(selectedExam.id)}/regrade`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ submission_id: record.id, use_latest_spec: latest }),
      });
      const updated = response.submission;
      setNotice("MÃ¡y chá»§ Ä‘Ã£ xÃ¡c nháº­n cháº¥m láº¡i. Äang táº£i danh sÃ¡ch cáº­p nháº­t.");
      await loadResults();
      if (updated) renderDetail(updated);
    } catch (error) {
      setNotice(error.message || "KhÃ´ng thá»ƒ cháº¥m láº¡i bÃ i.", true);
      button.disabled = false;
    }
  }

  function renderList() {
    detail.classList.add("hidden");
    const exam = selectedExam;
    const questionTitles = new Map((exam?.questions || []).map((q) => [q.question_id, q.title]));
    if (!submissions.length) {
      list.replaceChildren(el("p", "No code submissions match this exam and filters.", "empty-cell"));
      return;
    }
    const rows = submissions.map((record) => {
      const row = el("tr");
      const studentCell = el("td");
      studentCell.append(el("strong", students.get(record.student_id) || record.student_id || "-"));
      studentCell.append(el("div", `ID: ${record.student_id || "-"}`, "fine-print"));
      row.append(studentCell);
      row.append(el("td", questionTitles.get(record.question_id) || record.question_id));
      row.append(el("td", text(record.submitted_at)));
      row.append(el("td", `${text(record.status)} | ${verdictLabel(record.verdict)}`));
      const resolved = resolvedQuestion(record);
      const official = resolved?.submission_id === record.id;
      const finalScore = official ? (resolved?.final_score_display || resolved?.final_score) : record.score;
      row.append(el("td", `${text(finalScore)} / ${text(record.total_points)}`));
      row.append(el("td", official ? (resolved?.manual_status || "ungraded") : "not official"));
      row.append(el("td", text(record.attempt)));
      const actions = el("td");
      const open = el("button", "Review", "btn btn-secondary btn-small");
      open.type = "button";
      open.addEventListener("click", () => renderDetail(record));
      actions.append(open);
      row.append(actions);
      return row;
    });
    list.replaceChildren(table(["Student", "Question", "Submitted", "Status / verdict", "Final score", "Manual status", "Attempt", ""], rows));
  }

  function cellLabel(cell) {
    if (cell.status === "not_assigned") return "Not assigned";
    if (cell.status === "unknown") return "Unknown assignment";
    if (cell.status === "none") return "No submission";
    if (cell.status === "error" || cell.status === "grading_error") return "Grading error";
    if (cell.status === "recovery_required") return "Recovery required";
    if (cell.status === "unresolved_official_submission") return "Official submission unresolved";
    if (cell.status === "unanswered") return "Unanswered (0)";
    if (cell.status !== "graded") return "Grading pending";
    return `${cell.score}/${cell.total_points}`;
  }

  function participationLabel(status) {
    return ({
      submitted: "ÄÃ£ ná»™p",
      started_no_submission: "ÄÃ£ báº¯t Ä‘áº§u Â· ChÆ°a cÃ³ bÃ i",
      not_started: "ChÆ°a báº¯t Ä‘áº§u",
      no_show: "KhÃ´ng dá»± thi",
      unknown: "KhÃ´ng rÃµ lá»‹ch sá»­ tham gia",
    })[status] || "";
  }

  const specMode = el("select");
  specMode.setAttribute("aria-label", "PhiÃªn báº£n Ä‘á» dÃ¹ng khi cháº¥m láº¡i");
  for (const [value, label] of [["false", "Cháº¥m láº¡i báº±ng snapshot Ä‘Ã£ phÃ¡t"], ["true", "Cháº¥m láº¡i báº±ng phiÃªn báº£n cÃ¢u há»i má»›i nháº¥t"]]) {
    const option = el("option", label);
    option.value = value;
    specMode.append(option);
  }

  async function bulkRegrade(studentId, questionId, buttons) {
    const latest = specMode.value === "true";
    const scope = questionId ? "cÃ¢u há»i nÃ y" : "toÃ n bá»™ Ä‘á»";
    if (!window.confirm(`Cháº¥m láº¡i ${scope} cá»§a sinh viÃªn ${studentId} báº±ng ${latest ? "phiÃªn báº£n má»›i nháº¥t Ä‘Ã£ xuáº¥t báº£n" : "snapshot Ä‘Ã£ phÃ¡t"}? Káº¿t quáº£ cÅ© Ä‘Æ°á»£c lÆ°u vÃ o lá»‹ch sá»­ cháº¥m.`)) return;
    buttons.forEach((button) => { button.disabled = true; });
    setNotice("Äang yÃªu cáº§u mÃ¡y chá»§ cháº¥m láº¡i...", false);
    try {
      const response = await window.cssRequest(`/api/admin/exam-results/${encodeURIComponent(selectedExam.id)}/regrade-student`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ student_id: studentId, ...(questionId ? { question_id: questionId } : {}), use_latest_spec: latest }),
      });
      const result = response.result;
      const titles = new Map((selectedExam.questions || []).map((q) => [q.question_id, q.title || q.question_id]));
      const parts = [`ÄÃ£ cháº¥m láº¡i ${result.regraded.length} cÃ¢u.`];
      if (result.skipped.length) parts.push(`Bá» qua ${result.skipped.length} cÃ¢u chÆ°a cÃ³ bÃ i ná»™p Ä‘Ã£ cháº¥m.`);
      if (result.failed.length) parts.push(`Tháº¥t báº¡i ${result.failed.length} cÃ¢u (káº¿t quáº£ cÅ© Ä‘Æ°á»£c giá»¯): ${result.failed.map((item) => `${titles.get(item.question_id)} â€” ${item.error}`).join("; ")}`);
      await loadResults();
      setNotice(parts.join(" "), result.failed.length > 0);
    } catch (error) {
      setNotice(error.message || "KhÃ´ng thá»ƒ cháº¥m láº¡i.", true);
      buttons.forEach((button) => { button.disabled = false; });
    }
  }

  function renderMatrix() {
    const host = $("cr-matrix");
    if (!host) return;
    host.replaceChildren();
    if (!selectedExam || !matrix.length) return;
    host.append(el("h3", "Scores by student and question"));
    if (!isTeacher) {
      const controls = el("div", undefined, "regrade-controls");
      controls.append(specMode);
      if (selectedExam.status !== "ended") controls.append(el("p", "Regrading is available after the exam ends.", "fine-print"));
      host.append(controls);
    }
    const questions = selectedExam.questions || [];
    const rows = matrix.map((entry) => {
      const row = el("tr");
      const who = el("td");
      who.append(el("strong", entry.full_name || students.get(entry.student_id) || entry.student_id), el("div", `ID: ${entry.student_id}`, "fine-print"));
      const participation = participationLabel(entry.participation_status);
      if (participation) who.append(el("div", participation, "fine-print"));
      row.append(who);
      const buttons = [];
      entry.cells.forEach((cell) => {
        const td = el("td");
        const manual = cell.manual_status ? ` | Manual: ${cell.manual_status}` : "";
        td.append(el("div", cellLabel(cell)), el("div", `${verdictLabel(cell.verdict)}${manual}`, "fine-print"));
        const detailRecord = submissions.find((record) => record.id === cell.submission_id);
        if (detailRecord) {
          const open = el("button", "Review", "btn btn-ghost btn-small");
          open.type = "button";
          open.addEventListener("click", () => renderDetail(detailRecord));
          td.append(open);
        }
        if (!isTeacher && cell.submission_id) {
          const one = el("button", "Regrade question", "btn btn-ghost btn-small");
          one.type = "button";
          one.disabled = selectedExam.status !== "ended";
          one.addEventListener("click", () => bulkRegrade(entry.student_id, cell.question_id, buttons));
          buttons.push(one);
          td.append(one);
        }
        row.append(td);
      });
      row.append(el("td", entry.total_score === null ? "-" : `${entry.total_score}/${entry.total_points}`));
      if (!isTeacher) {
        const actions = el("td");
        const all = el("button", "Regrade exam", "btn btn-secondary btn-small");
        all.type = "button";
        all.disabled = selectedExam.status !== "ended";
        buttons.push(all);
        all.addEventListener("click", () => bulkRegrade(entry.student_id, null, buttons));
        actions.append(all);
        row.append(actions);
      }
      return row;
    });
    host.append(el("div", undefined, "table-scroll"));
    host.lastChild.append(table(["Student", ...questions.map((q) => `${q.title || q.question_id} (${q.total_points} points)`), "Total", ...(!isTeacher ? [""] : [])], rows));
  }

  function populateStudents() {
    const current = studentSelect.value;
    studentSelect.replaceChildren(el("option", "All students"));
    studentSelect.options[0].value = "";
    for (const [id, name] of students) {
      const option = el("option", `${name} (${id})`);
      option.value = id;
      studentSelect.append(option);
    }
    studentSelect.value = [...studentSelect.options].some((option) => option.value === current) ? current : "";
  }

  function renderReleaseActions() {
    if (!releaseActions) return;
    releaseActions.replaceChildren();
    if (!selectedExam) return;
    const releasedAt = resultRelease?.released_at;
    const status = el("p", releasedAt ? `Results released at ${releasedAt}.` : "Results have not been released.", "release-status");
    releaseActions.append(status);
    const exportLink = el("a", "Download XLSX", "btn btn-secondary btn-small");
    exportLink.href = `/api/admin/code-results/${encodeURIComponent(selectedExam.id)}/export.xlsx`;
    exportLink.setAttribute("aria-label", `Download ${selectedExam.title} results as Excel workbook`);
    releaseActions.append(exportLink);
    if (releasedAt) return;
    const button = el("button", "Release exam results", "btn btn-primary btn-small");
    button.type = "button";
    button.disabled = selectedExam.status !== "ended";
    button.title = button.disabled ? "End the exam before publishing results." : "Publishing makes resolved results visible to students.";
    button.addEventListener("click", async () => {
      if (!window.confirm("Release the resolved results for this exam to students?")) return;
      button.disabled = true;
      try {
        const response = await window.cssRequest(`/api/admin/code-results/${encodeURIComponent(selectedExam.id)}/release`, { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" });
        resultRelease = response.release;
        setNotice("Exam results released.", false);
        await loadResults();
      } catch (error) {
        setNotice(error.message || "Unable to release results.", true);
        button.disabled = selectedExam.status !== "ended";
      }
    });
    releaseActions.append(button);
  }

  async function loadResults() {
    const generation = ++resultsGeneration;
    if (!examSelect.value) {
      detail.classList.add("hidden");
      submissions = [];
      matrix = [];
      resolvedResults = [];
      renderMatrix();
      renderReleaseActions();
      list.replaceChildren(el("p", "Select a code exam to review.", "empty-cell"));
      setNotice("", false);
      return;
    }
    selectedExam = exams.find((exam) => exam.id === examSelect.value);
    if (!selectedExam) return;
    detail.classList.add("hidden");
    const params = new URLSearchParams({ exam_id: selectedExam.id });
    if (studentSelect.value) params.set("student_id", studentSelect.value);
    if (questionSelect.value) params.set("question_id", questionSelect.value);
    list.replaceChildren(el("p", "Loading submissions..."));
    matrix = [];
    renderMatrix();
    try {
      const response = await window.cssRequest(`/api/admin/code-results?${params}`);
      if (generation !== resultsGeneration) return;
      submissions = response.submissions || [];
      matrix = response.matrix || [];
      resolvedResults = response.resolved_results || [];
      resultRelease = response.result_release || null;
      selectedExam = { ...selectedExam, title: response.title || selectedExam.title,
        status: response.status || selectedExam.status, questions: response.questions || [] };
      for (const item of matrix) if (item.student_id) students.set(item.student_id, item.full_name || item.student_id);
      populateStudents();
      updateQuestionFilter();
      renderMatrix();
      renderReleaseActions();
      renderList();
      if (studentSelect.value || questionSelect.value) setNotice(submissions.length ? "" : "No submissions match these filters.", false);
      else setNotice("", false);
    } catch (error) {
      if (generation !== resultsGeneration) return;
      list.replaceChildren(requestError(error, loadResults));
      setNotice(error.status === 403 ? "You are not assigned to this exam." : error.message, error.status === 403);
    }
  }

  function updateQuestionFilter() {
    const current = questionSelect.value;
    questionSelect.replaceChildren(el("option", "Táº¥t cáº£ cÃ¢u há»i"));
    questionSelect.options[0].value = "";
    for (const question of selectedExam?.questions || []) {
      const option = el("option", `${question.title || question.question_id} (${question.question_id})`);
      option.value = question.question_id;
      questionSelect.append(option);
    }
    questionSelect.value = [...questionSelect.options].some((option) => option.value === current) ? current : "";
  }

  async function initialize() {
    list.replaceChildren(el("p", "Loading assigned code exams..."));
    try {
      const examData = await window.cssRequest("/api/admin/code-results");
      exams = examData.exams || [];
      examSelect.replaceChildren(el("option", "Select an exam"));
      examSelect.options[0].value = "";
      for (const exam of exams) {
        const option = el("option", `${exam.title} | ${exam.status}`);
        option.value = exam.id;
        examSelect.append(option);
      }
      populateStudents();
      if (!exams.length) {
        setNotice("No code exams are assigned to this account.", false);
        list.replaceChildren(el("p", "No code exams available.", "empty-cell"));
        return;
      }
      list.replaceChildren(el("p", "Select an exam, student, or question and load the matching submissions.", "empty-cell"));
    } catch (error) {
      list.replaceChildren(requestError(error, initialize));
      setNotice(error.status === 403 ? "You are not assigned to any code exam." : error.message, true);
    }
  }

  examSelect.addEventListener("change", () => {
    selectedExam = exams.find((exam) => exam.id === examSelect.value);
    clearFiltersButton.disabled = !examSelect.value;
    updateQuestionFilter();
    return loadResults();
  });
  studentSelect.addEventListener("change", loadResults);
  questionSelect.addEventListener("change", loadResults);
  $("cr-refresh").addEventListener("click", loadResults);
  clearFiltersButton.addEventListener("click", () => {
    if (!examSelect.value) return;
    studentSelect.value = "";
    questionSelect.value = "";
    return loadResults();
  });
  window.addEventListener?.("beforeunload", (event) => {
    if (![...manualDrafts.values()].some((draft) => draft.dirty)) return;
    event.preventDefault();
    event.returnValue = "Unsaved manual grade changes will be lost.";
  });
  initialize();
})();
