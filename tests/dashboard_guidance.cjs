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
  assert.equal(tasks.filter(matches).length,2);  // Failed and needs action.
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
