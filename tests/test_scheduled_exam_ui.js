const assert = require("assert");
const fs = require("fs");

const source = fs.readFileSync("static/js/exams.js", "utf8");
const start = source.indexOf("function scheduleProblem(");
const end = source.indexOf("\n    }", start);
assert(start >= 0 && end > start, "scheduleProblem helper exists");
const validator = source.slice(start, end);

for (const message of [
  "Thời gian kết thúc phải sau thời gian bắt đầu.",
  "Khoảng thời gian tổ chức kỳ thi phải tối thiểu 1 giờ.",
  "Thời lượng làm bài không được vượt quá khung thời gian tổ chức kỳ thi.",
]) assert(validator.includes(message), `specific validation feedback exists: ${message}`);
assert(validator.indexOf("if (end <= start)") < validator.indexOf("end - start < 60"), "ordering error takes precedence over minimum window");
assert(validator.indexOf("end - start < 60") < validator.indexOf("duration * 60 * 1000 > end - start"), "minimum window takes precedence over duration fit");

const autosaveStart = source.indexOf("function scheduleAutosave()");
const autosaveEnd = source.indexOf("// Mirrors the backend publish rules", autosaveStart);
const autosave = source.slice(autosaveStart, autosaveEnd);
assert(autosave.indexOf("scheduleProblem(") < autosave.indexOf("setTimeout(async") && autosave.indexOf("scheduleProblem(") < autosave.indexOf("persist(true)"),
  "draft autosave validates before sending incomplete schedule values");

const updateStart = source.indexOf("saveChanges: guard(async () => {");
const updateEnd = source.indexOf("cancel: guard(async () =>", updateStart);
const updateHandler = source.slice(updateStart, updateEnd);
assert(updateHandler.indexOf("scheduleProblem(") < updateHandler.indexOf("persist(false)"),
  "manual updates show schedule validation before the API request");

console.log("PASS scheduled exam UI validation and autosave guards");
