// Run the dashboard's presentation functions against the server's demo snapshot.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const data = JSON.parse(fs.readFileSync(0, "utf8"));
const code = fs.readFileSync(path.join(__dirname,"../tools/dispatcher/web/app.js"), "utf8");
const functions = code.split("const inventory = inventoryPage();")[0];
vm.runInNewContext(functions + `
  fleet = data;
  tasks = data.tasks;
  const matches = t=>matchesScope(t) && matchesState(t);
  const action = tasks.at(-1);
  const pendingTasks = tasks.filter(t=>phase(t)==="waiting");
  assert.equal(pendingTasks.length,2);
  assert.equal(phase(action),"needs_action");
  assert.equal(needsHelp(action),true);
  assert.equal(needsHelp({...action,stale_at:123}),false);
  assert.equal(phase({...action,draining:true}),"draining");
  assert.equal(phase({...action,state:"running",phase:"starting",guidance:{version:1,state:"checking"}}),"starting");
  assert.equal(phase({...action,state:"running",phase:"verification pending",guidance:{version:1,state:"checking"}}),"checking");
  filters = {state:"attention"};
  assert.equal(tasks.filter(matches).length,4);  // Failure, placement, question and long silence.
  assert.ok(tasks.filter(running).every(t=>t.state==="running"));
  const observed = tasks.filter(t=>signal(t));
  assert.equal(observed.length,tasks.filter(running).length);
  for (const state of ["working","idle","possibly_stalled","waiting_for_input","result_ready"]) {
    filters = {state};
    assert.ok(tasks.some(matches),state);
    assert.ok(tasks.filter(matches).every(t=>signal(t)===state));
    assert.ok(sessionFilters(tasks).includes('aria-pressed="true"'));
  }
  filters = {worker:"desktop-1"};
  assert.ok(!sessionFilters(tasks.filter(matchesScope)).includes('data-signal="waiting_for_input"'));
  filters = {state:"running"};
  assert.equal(tasks.filter(matches).length,observed.length);
  const quiet = tasks.find(t=>signal(t)==="possibly_stalled");
  assert.ok(taskDetails(quiet).includes("Quiet sessions keep their slots"));
  assert.ok(!needsHelp({...quiet,activity:{...quiet.activity,valid_until:5}}));
  assert.equal(phase({...quiet,stale_at:123}),"running");
  assert.equal(phase(tasks[0]),"result_ready");
  assert.ok(taskDetails(tasks[0]).includes("rally result "+tasks[0].id));
  assert.ok(issue(tasks[0]).includes("my-macbook"));
  assert.ok(!issue(tasks[0]).includes("laptop-1"));
  assert.ok(!issue({...tasks[0],source:"<private>"}).includes("<private>"));
  assert.ok(taskDetails(tasks[1]).includes("rally inbox"));
  assert.ok(!issue({...tasks[1],stale_at:1}).includes("rally inbox"));
  filters = {state:"queued"};
  assert.equal(tasks.filter(matches).length,3);
  filters = {state:"waiting"};
  assert.equal(tasks.filter(matches).length,2);
  assert.ok(pendingTasks.every(t=>!needsHelp(t)));
  assert.ok(taskDetails(pendingTasks[1]).includes("Reported reset"));
  assert.ok(taskDetails(tasks[0]).includes("my-macbook → laptop-1 · Accepted"));
  assert.ok(taskDetails(tasks[1]).includes("Offer expires"));
  assert.ok(taskDetails(tasks[1]).includes(tasks[1].work_id));
  assert.ok(!taskDetails({...tasks[0],owner:"<example>"}).includes("<example>"));
  const oldFilters = filters;
  filters = {};
  search = tasks[1].work_id;
  assert.equal(tasks.filter(matches).length,1);
  search = "";
  filters = oldFilters;
  for (const text of ["Needs action","Sender","Check the current project","Blocked since","Last check","Next check"]) {
    assert.ok(taskDetails(action).includes(text), text);
  }
  assert.ok(!issue({...action,blocker:"<example>"}).includes("<example>"));
  assert.equal(waitReason({...action,rejected:{other:["wrong"]}}),action.blocker);
  assert.equal(workerState(fleet.machines["office-pc"]),"blocked");
  assert.ok(offering(fleet.machines["home-server"]));
  assert.ok(!offering({...fleet.machines["home-server"],host_gate:{state:"checking"}}));
`, {data, assert, taskTerminal:{available:()=>false}}, {timeout:3000});
