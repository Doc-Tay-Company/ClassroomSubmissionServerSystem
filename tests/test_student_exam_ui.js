const assert = require('assert');
const fs = require('fs');
const vm = require('vm');
const tick = () => new Promise(resolve => setImmediate(resolve));

const deadlineClock = {textContent:""};
const display = { window: {}, Intl, Date, document: {querySelector: selector => selector === "[data-effective-deadline]" ? deadlineClock : null} };
vm.runInNewContext(fs.readFileSync('static/js/student-display.js', 'utf8'), display);
assert.equal(display.window.formatExamClock('2026-11-17T10:17:15+00:00'), '17:17:15');
assert.equal(display.window.formatExamClock('2026-11-17T10:17:15+07:00'), '10:17:15');
assert.equal(display.window.formatExamClock('invalid'), '—');
assert.equal(display.window.formatExamClock(''), '—');
display.window.refreshExamDeadlineClock('2026-11-17T10:17:15+07:00');
assert.equal(deadlineClock.textContent, '10:17:15');
const template = fs.readFileSync('templates/student.html', 'utf8');
assert(!template.includes('id="code-submit"'));
assert(template.includes('id="code-submit-all"'));
assert(template.includes("data-effective-deadline"));
assert(template.includes('class="page-wrap student-shell ui-page'));
assert(template.includes('id="countdown" role="timer" aria-live="off"'));
assert(template.includes('id="code-sync-status"'));
for (const script of ['exam-telemetry.js', 'exam-entry.js', 'student.js', 'student-code.js']) {
  assert(template.includes(`/static/js/${script}`), `${script} remains on the Student page`);
}
const studentCss = fs.readFileSync('static/css/student-code.css', 'utf8');
assert(studentCss.includes('@media(max-width:640px)'));
assert(studentCss.includes('min-height:clamp(390px,62vh,760px)'));
assert(!/https?:\/\//.test(studentCss), 'Student UI assets remain local for offline use');
assert(template.includes("'in_progress':'Đã bắt đầu'"));

function setup({remaining = 20, finalized = true, failed = false, failDrafts = 0} = {}) {
  const nodes = {}, intervals = [], timers = [], requests = [], cache = new Map();
  function element() {
    const classes = new Set();
    return {dataset:{}, children:[], handlers:{}, value:'', textContent:'',
      classList:{add(...names){names.forEach(n=>classes.add(n));},remove(...names){names.forEach(n=>classes.delete(n));},toggle(n,v){if(v)classes.add(n);else classes.delete(n);}},
      addEventListener(t,fn){this.handlers[t]=fn;}, append(...items){this.children.push(...items);},
      replaceChildren(...items){this.children=items;}, querySelector(){return null;}, focus(){}, setSelectionRange(){},setAttribute(){},removeAttribute(){}};
  }
  for (const match of template.matchAll(/id="([^"]+)"/g)) nodes[match[1]]=element();
  nodes['student-code-root'].dataset={studentId:'s',assignedExamId:'exam'};
  const question = {question_id:'q', title:'Question',language:'python',grading_mode:'stdio',starter_code:'starter',total_points:10,tests:[]};
  const secondQuestion = {question_id:'q2', title:'Second question',language:'python',grading_mode:'stdio',starter_code:'starter 2',total_points:5,tests:[]};
  cache.set('css-code-draft-v1:s:exam:q',JSON.stringify({source_code:'latest local work',starter_code:'starter'}));
  let completed = 0;
  const window = {
    confirm:()=>true, addEventListener(){},
    setTimeout(fn,ms){timers.push({fn,ms});return timers.length;},clearTimeout(){},
    setInterval(fn,ms){intervals.push({fn,ms});return intervals.length;},
    completeOfficialExam:async()=>{completed++;},
    refreshExamDeadlineClock:()=>{},
    cssRequest:async(path,options)=>{
      requests.push({path,payload:options?.body && JSON.parse(options.body)});
      if(path==='/api/student/code-exam') return {exam_id:'exam',title:'Exam',questions:[question,secondQuestion],progress:[],drafts:{}};
      if(path==='/api/student/status') return {remaining_seconds:remaining,exam_state:'started'};
      if(path.includes('/submission?')) throw {status:404};
      if(path==='/api/student/code/draft') {
        if(failDrafts > 0) { failDrafts--; throw Error('offline'); }
        return {ok:true};
      }
      if(path==='/api/student/code/submit-exam') {
        if(failed) throw {status:503,detail:'temporarily unavailable'};
        return {ok:true,finalized,progress:[]};
      }
      throw Error('unexpected request '+path);
    },
  };
  const document={getElementById:id=>nodes[id]||null,createElement:element,createTextNode:t=>({textContent:t})};
  vm.runInNewContext(fs.readFileSync('static/js/student-code.js','utf8'),{window,document,localStorage:{getItem:k=>cache.get(k)||null,setItem:(k,v)=>cache.set(k,v)},
    console,Date,performance:{now:()=>0},Set,Map,Number,Math,encodeURIComponent});
  return {nodes,intervals,timers,requests,cache,completed:()=>completed};
}

(async()=>{
  const active=setup();await tick();await tick();
  assert.equal(active.nodes['student-code-editor'].value,'latest local work');
  assert(!active.nodes['student-code-editor'].disabled);
  const nav=active.nodes['code-question-nav'];
  assert.equal(nav.children.length,2,'question navigation lists every question');
  active.nodes['student-code-editor'].value='current editor';
  nav.children[1].handlers.click();await tick();await tick();
  assert.equal(active.nodes['student-code-editor'].value,'starter 2','switching question loads its own starter/draft');
  assert.equal(JSON.parse(active.cache.get('css-code-draft-v1:s:exam:q')).source_code,'current editor','switching question preserves the previous local draft');
  active.nodes['student-code-editor'].value='second answer';
  active.nodes['student-code-editor'].handlers.blur();
  for (const timer of active.timers.filter(item=>item.ms===1000)) timer.fn();
  await tick();await tick();
  assert.equal(active.nodes['code-sync-status'].dataset.state,'synced','successful draft checkpoint is visible');
  nav.children[0].handlers.click();await tick();await tick();
  assert.equal(active.nodes['student-code-editor'].value,'current editor','returning to a question restores its local draft');
  await active.nodes['code-submit-all'].handlers.click();await tick();
  const manual=active.requests.find(r=>r.path==='/api/student/code/submit-exam');
  assert.equal(manual.payload.answers.q,'current editor');
  assert.strictEqual(manual.payload.automatic,false);
  assert.equal(active.completed(),1);
  const expired=setup({remaining:0});await tick();await tick();
  assert(expired.nodes['student-code-editor'].disabled);
  assert.equal(expired.requests.find(r=>r.path==='/api/student/code/submit-exam').payload.automatic,true);
  assert.equal(expired.completed(),1);
  const failure=setup({remaining:0,failed:true});await tick();await tick();
  assert.equal(failure.completed(),0,'failure must not announce success or navigate');
  assert(failure.nodes['student-code-editor'].disabled);
  assert(JSON.parse(failure.cache.get('css-code-draft-v1:s:exam:q')).source_code==='latest local work');
  const sent=failure.requests.filter(r=>r.path==='/api/student/code/submit-exam').length;
  failure.intervals.find(t=>t.ms===1000).fn();await tick();
  assert.equal(failure.requests.filter(r=>r.path==='/api/student/code/submit-exam').length,sent,'retry is bounded');
  const pending=setup({remaining:0,finalized:false});await tick();await tick();
  assert.equal(pending.completed(),0,'unconfirmed completion must not navigate');
  const reconnect=setup({failDrafts:1});await tick();await tick();
  reconnect.nodes['student-code-editor'].value='offline work';
  reconnect.nodes['student-code-editor'].handlers.blur();
  reconnect.timers.find(t=>t.ms===1000).fn();await tick();await tick();
  assert.equal(reconnect.nodes['code-sync-status'].dataset.state,'local','failed sync keeps the local copy and reports it');
  const retry=reconnect.intervals.filter(t=>t.ms===5000)[1];await retry.fn();await tick();
  assert.equal(reconnect.nodes['code-sync-status'].dataset.state,'synced','later polling retries and confirms the checkpoint');
  console.log('PASS Official Exam UI: local clock, controls, manual/automatic completion, failure/retry, draft recovery');
})().catch(error=>{console.error(error);process.exitCode=1;});
