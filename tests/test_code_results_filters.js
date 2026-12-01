const fs = require('fs');
const path = require('path');
const vm = require('vm');
const assert = require('assert');

class Element {
  constructor(tag) {
    this.tagName = String(tag).toUpperCase();
    this.children = [];
    this.listeners = {};
    this.value = '';
    this.disabled = false;
    this.className = '';
    this.dataset = {};
    this.classValues = new Set();
    this.classList = {
      add: (name) => { this.classValues.add(name); this.className = [...this.classValues].join(' '); },
      remove: (name) => { this.classValues.delete(name); this.className = [...this.classValues].join(' '); },
      toggle: (name, force) => force ? this.classList.add(name) : this.classList.remove(name),
      contains: (name) => this.classValues.has(name),
    };
  }
  get options() { return this.children.filter((child) => child instanceof Element && child.tagName === 'OPTION'); }
  get lastChild() { return this.children.at(-1); }
  append(...items) { this.children.push(...items.filter((item) => item !== null && item !== undefined)); }
  replaceChildren(...items) { this.children = items.filter((item) => item !== null && item !== undefined); }
  addEventListener(type, callback) { this.listeners[type] = callback; }
  async dispatch(type) { if (!this.disabled && this.listeners[type]) await this.listeners[type]({ type, target: this }); }
  setAttribute(name, value) { this[name] = value; }
  get textContent() { return this.children.map((child) => child instanceof Element ? child.textContent : String(child)).join(''); }
  set textContent(value) { this.children = [String(value)]; }
  querySelector(selector) {
    if (selector !== 'button') return null;
    for (const child of this.children) {
      if (!(child instanceof Element)) continue;
      if (child.tagName === 'BUTTON') return child;
      const nested = child.querySelector(selector);
      if (nested) return nested;
    }
    return null;
  }
}

function descendants(node) {
  return node.children.flatMap((child) => child instanceof Element
    ? [...(child.tagName === 'BUTTON' || child.tagName === 'INPUT' || child.tagName === 'TEXTAREA' ? [child] : []), ...descendants(child)] : []);
}

async function main() {
  const ids = ['code-results-view', 'cr-exam', 'cr-student', 'cr-question', 'cr-list', 'cr-detail',
    'cr-notice', 'cr-matrix', 'cr-refresh', 'cr-clear', 'cr-release-actions'];
  const elements = new Map(ids.map((id) => [id, new Element(id === 'cr-exam' || id === 'cr-student' || id === 'cr-question' ? 'select' : 'div')]));
  elements.get('code-results-view').dataset.role = 'admin';
  const requests = [];
  const operations = [];
  const questions = [{ question_id: 'q1', title: 'Question One', total_points: 10 }, { question_id: 'q2', title: 'Question Two', total_points: 5 }];
  const exam = { id: 'exam-1', title: 'Main Exam One', status: 'ended' };
  let manualScore = null;
  let releasedAt = null;
  const submission = { id: 'submission-1', exam_id: 'exam-1', student_id: 'student-1', question_id: 'q1', status: 'graded', score: 8,
    total_points: 10, attempt: 1, source_code: '<script>alert(1)</script>', results: [{ id: 'visible', is_visible: true, passed: true }] };
  const document = {
    getElementById: (id) => elements.get(id) || null,
    createElement: (tag) => new Element(tag),
    createTextNode: (text) => String(text),
  };
  const window = {
    confirm: () => true,
    addEventListener: () => {},
    cssRequest: async (url, options = {}) => {
      requests.push(url);
      if (options.method === 'POST') {
        const body = JSON.parse(options.body);
        operations.push({ url, body });
        if (url.endsWith('/manual-grade')) { manualScore = Number(body.score); return { ok: true }; }
        if (url.endsWith('/release')) { releasedAt = '2026-12-01T10:00:00+00:00'; return { release: { released_at: releasedAt } }; }
        if (url === '/api/admin/exam-results/exam-1/regrade') return { submission };
        if (url === '/api/admin/exam-results/exam-1/regrade-student') return { result: { regraded: [{ question_id: 'q1' }], failed: [], skipped: [] } };
        throw new Error(`Unexpected POST ${url}`);
      }
      if (url === '/api/admin/code-results') return { exams: [exam] };
      if (url.startsWith('/api/admin/code-results?')) {
        const params = new URL(url, 'http://local').searchParams;
        const filtered = params.has('question_id') ? (params.get('question_id') === 'q1' ? [submission] : []) : [submission];
        const rowQuestions = questions.filter((q) => !params.has('question_id') || q.question_id === params.get('question_id'));
        return { title: exam.title, status: exam.status, questions: rowQuestions, submissions: filtered,
          matrix: [{ student_id: 'student-1', full_name: 'Student One', total_score: manualScore ?? 8, total_points: 10,
            cells: [{ question_id: 'q1', status: 'graded', score: manualScore ?? 8, automatic_score: 8, manual_score: manualScore,
              manual_status: manualScore === null ? 'ungraded' : 'graded', total_points: 10, submission_id: 'submission-1', attempts: 1 },
              { question_id: 'q2', status: 'none', submission_id: null }] }],
          resolved_results: [{ student_id: 'student-1', complete: true, attempt_finalized_at: '2026-12-01T09:00:00+00:00', final_score: manualScore ?? 8,
            questions: rowQuestions.filter((q) => q.question_id === 'q1').map((q) => ({ question_id: q.question_id, submission_id: 'submission-1',
              total_points: 10, automatic_score: 8, manual_score: manualScore, manual_status: manualScore === null ? 'ungraded' : 'graded',
              final_score: manualScore ?? 8, feedback: manualScore === null ? '' : 'reviewed', grading_status: 'graded' })) }],
          result_release: releasedAt ? { released_at: releasedAt } : null };
      }
      if (url.startsWith('/api/admin/exam-results/exam-1?')) return { status: 'ended', questions, submissions: [submission], matrix: [] };
      throw new Error(`Unexpected API request: ${url}`);
    },
  };
  const context = { window, document, URLSearchParams, encodeURIComponent, Map, Promise, console };
  vm.createContext(context);
  vm.runInContext(fs.readFileSync(path.join(__dirname, '../static/js/code-results.js'), 'utf8'), context);
  await new Promise((resolve) => setImmediate(resolve));

  const examSelect = elements.get('cr-exam');
  const studentSelect = elements.get('cr-student');
  const questionSelect = elements.get('cr-question');
  const clear = elements.get('cr-clear');
  assert.deepStrictEqual(examSelect.options.map((option) => option.value), ['', 'exam-1']);
  examSelect.value = 'exam-1';
  await examSelect.dispatch('change');
  assert.strictEqual(clear.disabled, false);
  assert.strictEqual(new URL(requests.at(-1), 'http://local').pathname, '/api/admin/code-results');
  assert.deepStrictEqual([...new URL(requests.at(-1), 'http://local').searchParams.entries()], [['exam_id', 'exam-1']]);
  assert.deepStrictEqual(studentSelect.options.map((option) => option.value), ['', 'student-1']);
  assert.deepStrictEqual(questionSelect.options.map((option) => option.value), ['', 'q1', 'q2']);

  studentSelect.value = 'student-1';
  questionSelect.value = 'q2';
  await studentSelect.dispatch('change');
  assert.deepStrictEqual([...new URL(requests.at(-1), 'http://local').searchParams.entries()],
    [['exam_id', 'exam-1'], ['student_id', 'student-1'], ['question_id', 'q2']]);
  await clear.dispatch('click');
  assert.strictEqual(studentSelect.value, '');
  assert.strictEqual(questionSelect.value, '');
  assert.strictEqual(examSelect.value, 'exam-1');

  await elements.get('cr-list').querySelector('button').dispatch('click');
  assert(elements.get('cr-detail').textContent.includes('<script>alert(1)</script>'), 'source is placed as text, not parsed as HTML');
  assert(elements.get('cr-detail').textContent.includes('Automatic: 8 / 10'));
  let controls = descendants(elements.get('cr-detail'));
  const scoreInput = controls.find((item) => item.tagName === 'INPUT');
  const saveButton = controls.find((item) => item.tagName === 'BUTTON' && item.textContent === 'Save manual grade');
  scoreInput.value = '9.25';
  await scoreInput.dispatch('input');
  assert.strictEqual(saveButton.disabled, false, 'a score inside snapshot max is accepted');
  await saveButton.dispatch('click');
  assert.deepStrictEqual(operations.find((item) => item.url.endsWith('/manual-grade')), {
    url: '/api/admin/code-results/exam-1/manual-grade',
    body: { student_id: 'student-1', question_id: 'q1', submission_id: 'submission-1', score: '9.25', feedback: '' },
  });
  assert(elements.get('cr-list').textContent.includes('graded'), 'saved manual status is reflected after reload');

  const releaseButton = descendants(elements.get('cr-release-actions')).find((item) => item.textContent === 'Release exam results');
  await releaseButton.dispatch('click');
  assert(operations.some((item) => item.url === '/api/admin/code-results/exam-1/release'));
  assert(elements.get('cr-release-actions').textContent.includes('released at'));
  await elements.get('cr-list').querySelector('button').dispatch('click');
  controls = descendants(elements.get('cr-detail'));
  await controls.find((item) => item.tagName === 'BUTTON' && item.textContent === 'Regrade').dispatch('click');
  assert.deepStrictEqual(operations.find((item) => item.url.endsWith('/regrade')), {
    url: '/api/admin/exam-results/exam-1/regrade',
    body: { submission_id: 'submission-1', use_latest_spec: false },
  });
  assert(!requests.some((url) => url === '/api/admin/accounts' || url === '/api/admin/exam-results'));
  console.log('PASS Teacher code review, safe source rendering, manual grade save, release action, and scoped filters');
}

main().catch((error) => { console.error(error); process.exitCode = 1; });
