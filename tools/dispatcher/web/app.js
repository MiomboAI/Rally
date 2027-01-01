"use strict";

// All SVG geometry is local. Fleet-provided strings are escaped before rendering.
const paths = {
  terminal:"M3 4h18v16H3zM7 9l3 3-3 3m6 0h4",
  expand:"M4 10V4h6m4 0h6v6m0 4v6h-6m-4 0H4v-6",
  shrink:"M10 4v6H4m16 0h-6V4m0 16v-6h6M4 14h6v6",
  overview:"M3 3h7v7H3zM14 3h7v7h-7zM3 14h7v7H3zM14 14h7v7h-7z",
  machine:"M4 3h16a1 1 0 0 1 1 1v6H3V4a1 1 0 0 1 1-1ZM3 14h18v6a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1zM6 6.5h1M6 17.5h1",
  laptop:"M4 17V5h16v12m-18 0h20l-2 3H4z",
  flow:"M9 3h6v5H9zM2 16h6v5H2zM16 16h6v5h-6zM12 8v4M5 16v-4h14v4",
  tasks:"M9 5h12M9 12h12M9 19h12M2 5l1.5 1.5L6 3.5M2 12l1.5 1.5L6 10.5M2 19l1.5 1.5L6 17.5",
  moon:"M20 14A9 9 0 0 1 10 3a9.2 9.2 0 1 0 10 11Z",
  sun:"M7 12a5 5 0 1 0 10 0a5 5 0 1 0-10 0M12 1v2m0 18v2M1 12h2m18 0h2M4 4l1.5 1.5m13 13L20 20M20 4l-1.5 1.5m-13 13L4 20",
  search:"M17 10.5a6.5 6.5 0 1 0-13 0a6.5 6.5 0 1 0 13 0ZM15.5 15.5 21 21",
  refresh:"M20.4 9A9 9 0 0 0 4.5 7M21 3v6h-6M3.6 15a9 9 0 0 0 15.9 2M3 21v-6h6",
  pause:"M8 5v14M16 5v14", play:"M6 4v16l14-8Z",
  filter:"M3 7h4m4 0h10M3 17h11m4 0h3M7 4h4v6H7zM14 14h4v6h-4z",
  shield:"M12 2 3.5 6v5Q4 18 12 22q8-4 8.5-11V6ZM8 12l2.5 2.5L16 9",
  right:"m9 6 6 6-6 6",close:"M6 6l12 12M18 6 6 18",
  bolt:"M14 2 4 14h7l-1 8 10-12h-7Z",
  chip:"M5 5h14v14H5zM9 9h6v6H9zM9 2v3m6-3v3m0 14v3m-6-3v3M2 9h3m-3 6h3m14-6h3m-3 6h3",
  clock:"M21 12a9 9 0 1 1-18 0a9 9 0 1 1 18 0M12 7v5l4 2.5",
  demo:"M8 3h8m-6 0v6L4 19q-1 2 2 2h12q3 0 2-2L14 9V3M8 14h8",
  branch:"M5 3v11m0 0a3 3 0 1 1 0 6a3 3 0 1 1 0-6ZM18 3a3 3 0 1 1 0 6a3 3 0 1 1 0-6ZM8 17q10 0 10-8",
  layers:"m12 3 10 5-10 5L2 8Zm-10 9 10 5 10-5M2 16l10 5 10-5",
  code:"m7 7-5 5 5 5m10 0 5-5-5-5M14 4l-4 16",
  copy:"M8 8h12v13H8zM4 16H3V3h12v1",
  folder:"M3 5h7l2 3h9v11H3z",
  pulse:"M1 12h6l3-9 4 18 3-9h6",
  question:"M4 4h16v12H9l-5 4zM10 8a2 2 0 1 1 3 1.7q-1 .4-1 1.3m0 2v.1",
  result:"M3 13v7h18v-7M6 7l5 5 8-9",
};
const $ = id => document.getElementById(id);
const icon = key => `<svg aria-hidden="true" class="icon" viewBox="0 0 24 24"><path d="${paths[key]}"/></svg>`;
const esc = value => String(value ?? "—").replace(/[&<>"']/g, c =>
  ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const trim = text => `<span class="ellipsis" title="${esc(text)}">${esc(text)}</span>`;
const badge = (key, color="") => `<span class="badge ${color}">${icon(key)}</span>`;
const dot = '<span class="dot"></span>';
const unique = values => [...new Set(values.filter(Boolean))].sort();
const stamp = t => t ? new Date(1000*t).toLocaleString() : "—";
const harness = t => t.harness_label || t.harness;
const workerOf = t => t.machine || t.target;
function terminalNotice(t) {
  // A prior observation may coexist with the successor during a handoff.
  // Never pick a worker by row order when a task ID is ambiguous.
  if (!$("error").hidden || !fleet.tasks.includes(t) || t.stale_at ||
      fleet.machines[t.machine]?.stale_at || fleet.unavailable[t.machine]?.tasks) {
    return "Wait for a current task and worker update before attaching.";
  }
  if (fleet.tasks.some(other=>other!==t && other.id===t.id)) return "Waiting for a single worker to confirm this task.";
  if (fleet.demo) return "";
  if (fleet.terminals==="no-owner") {
    return "This dashboard has no Tailscale user owner. Run Rally on an untagged device owned by your account and allow that host on the worker.";
  }
  if (fleet.terminals!=="1") {
    return location.protocol==="https:"
      ? "Live terminals require the dashboard owner’s Tailscale login."
      : "Local dashboards show task details only. Open the private HTTPS dashboard for live terminals.";
  }
  const worker = fleet.machines[t.machine];
  if (worker?.unreachable) return "The worker is offline. Check its connection before attaching.";
  if (!worker || worker.state==="checking") return "Checking this worker’s terminal availability.";
  // Older Linux receivers predate the streaming capability flag.
  if (worker.terminal_stream===true ||
      (worker.terminal_stream===undefined && worker.os==="Linux")) return "";
  if (worker.terminal_stream===undefined) return "Update the worker to a Rally release with terminal support.";
  return "Terminal access is unavailable. Check this worker’s terminal_hosts and runtime support.";
}
const interactive = t => taskTerminal.available(t) && !terminalNotice(t);
const cap = row => ["idle","busy","full"].includes(row.state);
const machineBlocker = m => m.blocker || (m.pools?.length && m.pools.every(p=>p.blocker) ? m.pools[0].blocker : null);
const offering = m => cap(m) && m.host_gate?.state==="open" && !machineBlocker(m) && !m.unreachable && !m.stale_at;
const workerState = m => m.unreachable ? "offline" : m.host_gate?.state==="checking" ? "checking" :
  machineBlocker(m) || m.host_gate?.state==="blocked" ? "blocked" : m.state;
const isActive = t => ["running","queued","held"].includes(t.state) || t.draining;
function waitReason(t) {
  if (t.state!=="queued") return t.blocker;
  const reasons = t.rejected||{};
  const target = reasons[workerOf(t)];
  const first = Array.isArray(target) ? target[0] : !workerOf(t) && Object.values(reasons).flat()[0];
  return first || t.blocker;
}
const activities = {
  waiting_for_input:["Waiting for input","question"], result_ready:["Result ready","result"],
  possibly_stalled:["Possibly stalled","clock"], idle:["Idle","pause"], working:["Recent activity","pulse"]
};
function signal(t) {
  const a = t.activity;
  if (t.stale_at || t.draining && t.state!=="succeeded" || a?.version!==1 || !Object.hasOwn(activities,a.state)) return "";
  if (a.valid_until && a.valid_until<=Date.now()/1000) return "";
  return a.state;
}
function guidance(t) {
  const hint = t.guidance;
  if (hint?.version!==1) return null;
  if (["inspect_session","read_question","read_result"].includes(hint.action) && !signal(t)) return null;
  return hint;
}
function sessionFilters(rows) {
  const values = rows.map(signal);
  const items = Object.entries(activities).map(([state,[label,key]]) => {
    const n = values.filter(value=>value===state).length;
    if (!n && filters.state!==state) return "";
    return `<button class="activity-filter ${state}" data-signal="${state}" aria-pressed="${state===filters.state}">
      ${icon(key)}${label}<b>${n}</b></button>`;
  });
  return items.join("");
}
const running = t => t.state==="running" && !t.draining && !["starting","verification pending"].includes(t.phase);
function signalNote(t) {
  const state = signal(t);
  if (state==="result_ready" && t.state==="succeeded") return "Result ready";
  if (state==="waiting_for_input" || state==="result_ready") return t.source;
  if (state==="working") return t.activity.signal==="cpu" ? "CPU active" : "Terminal active";
  if (state!=="idle" && state!=="possibly_stalled") return "";
  const min = Math.floor(t.activity.quiet_seconds / 60);
  return (min>=60 ? Math.floor(min/60)+"h "+min%60 : min)+"m quiet";
}
const needsHelp = t => !t.stale_at && (guidance(t) ? ["needs_action","failed"].includes(t.guidance.state) :
  Boolean(waitReason(t)) || t.state==="held" || t.state==="failed");
const phase = t => t.draining ? "draining" :
  t.phase==="verification pending" && guidance(t)?.state==="checking" ? "checking" :
  (t.state==="queued" || t.state==="held") && guidance(t) ? t.guidance.state :
  running(t) && signal(t) && signal(t)!=="working" ? signal(t) :
  needsHelp(t) && isActive(t) ? "blocked" : t.phase || t.state;
const titleCase = s => Object.hasOwn(activities,s) ? activities[s][0] :
  s==="needs_action" ? "Needs action" : s ? s.charAt(0).toUpperCase()+s.slice(1) : "Unknown";
const pill = state => `<span class="pill ${esc(state)}">${dot}${esc(titleCase(state))}</span>`;
function observation(state,row) {
  if (!row.stale_at) return pill(state);
  return `<span class="stale" title="Last update · ${esc(stamp(row.stale_at))}">${pill(state)}<small>Last seen</small></span>`;
}
const staleNotice = row => row.stale_at
  ? `<p class="notice">Last reported ${esc(stamp(row.stale_at))}. Waiting for a fresh update.</p>` : "";
const labels = {overview:"Fleet overview",machines:"Machines",workflows:"Workflows",tasks:"Tasks",inventory:"Fleet inventory",changes:"Changes"};
const controls = ["state","worker","workflow","agent","parent-filter"];
const limit = 20;
let view, fleet, page = 0, historyMode = false, paused = false, pending = false, timer, selection;
let tasks = [];
const archive = {rows:new Map(), before:null, at:null, unavailable:{}, pending:false, error:false};
let filters = {};
let search = "";

function elapsed(t) {
  const seconds = Math.max(0,Math.floor((t.finished || t.stale_at || fleet.at)-(t.started || t.created)));
  if (!Number.isFinite(seconds)) return "—";
  const m = Math.floor(seconds/60);
  if (m >= 1440) return Math.floor(m/1440)+"d "+Math.floor(m%1440/60)+"h";
  if (m >= 60) return Math.floor(m/60)+"h "+m%60+"m";
  return m ? m+"m "+seconds%60+"s" : seconds+"s";
}
function slots(m) {
  if (!cap(m) || !m.slots) return '<span class="faint">—</span>';
  const n = Math.min(m.slots,32);
  const filled = Math.round(n * m.occupied / m.slots);
  return `<div class="meter" aria-hidden="true">${Array.from({length:n},(_,i) =>
    `<i class="${i<filled?"used":""}"></i>`).join("")}</div>`;
}
function capacity(m) {
  return cap(m) ? `<strong>${esc(m.occupied)}</strong> / ${esc(m.slots)}` : "—";
}
function role(m) {
  return m.role === "initiator-only" || m.state === "initiator-only" ? "Initiator-only" : "Worker";
}
function rowName(name,m) {
  return `<span class="row-title">${icon(role(m)==="Worker"?"machine":"laptop")}${trim(name)}</span>`;
}
function metric(label,value,key,action,note) {
  return `<button class="metric" data-action="${action}"><span class="metric-label">${label}</span>
    ${badge(key)}<span class="value">${value}</span><span class="metric-note">${esc(note)}</span></button>`;
}
function stats(workers,tasks) {
  const current = workers.filter(([,m])=>!m.stale_at && !m.unreachable && !["checking","offline"].includes(m.state));
  const known = current.filter(([,m])=>cap(m));
  const sum = key => known.reduce((a,[,m])=>a+Number(m[key]||0),0);
  const free = known.reduce((a,[,m])=>a+(offering(m)?Math.max(0,m.slots-m.occupied):0),0);
  const total = (a,b) => `${a}<small> / ${b}</small>`;
  const listed = workers.filter(([name])=>!fleet.unavailable[name]?.tasks).length;
  const count = predicate => listed ? tasks.filter(t=>!t.stale_at && predicate(t)).length : "—";
  const coverage = listed===workers.length ? "All workers" : `${listed} of ${workers.length} reporting`;
  const pending = workers.filter(([,m])=>m.stale_at || m.state==="checking").length;
  return metric("Workers online",total(current.length,workers.length),"machine","machines",
      pending ? pending+" refreshing" : "Current connections") +
    metric("Occupied slots",known.length ? total(sum("occupied"),sum("slots")) : "—","chip","machines",
      known.length ? free+" free on unblocked workers" : "No current readings") +
    metric("Running tasks",count(running),"pulse","running",coverage) +
    metric("Needs attention",count(needsHelp),"clock","attention",coverage);
}
function panel(title,link,body) {
  return `<section class="panel"><div class="panel-heading"><h2>${title}</h2>${link ?
    `<a class="text-btn" href="#${link}">View all ${icon("right")}</a>` : ""}</div>${body}</section>`;
}
function empty(message, key="tasks") {
  return `<div class="empty">${icon(key)}${esc(message)}</div>`;
}
function capacityPanel(workers) {
  const rows = workers.slice(0,5).map(([name,m]) => `<button class="row-btn" data-machine="${esc(name)}">
    ${rowName(name,m)}${slots(m)}<span class="numbers">${capacity(m)}</span>${observation(workerState(m),m)}</button>`).join("");
  return panel("Worker capacity", "machines", rows ? `<div class="rows">${rows}</div>` : empty("No workers in the roster.","machine"));
}
const mib = n => n == null ? null : n + " MiB";

function workflows(tasks,short) {
  const groups = new Map();
  for (const t of tasks) {
    if (!t.workflow) continue;
    if (!groups.has(t.workflow)) groups.set(t.workflow, []);
    groups.get(t.workflow).push(t);
  }
  const flows = [...groups].slice(0,short ? 3 : groups.size).map(([id,items],i) => {
    const agents = unique(items.map(t=>t.orchestrator)).join(", ") || "Unassigned";
    const n = unique(items.map(workerOf)).length;
    const current = items.filter(t=>!t.stale_at);
    const blocked = current.filter(needsHelp).length;
    const count = current.filter(running).length;
    const status = blocked ? blocked+(blocked===1?" needs":" need")+" attention" : count ? count+" running" : "Pending";
    return `<button class="flow-item" data-flow="${esc(id)}">
      ${badge(["branch","layers","code"][i%3],["","violet","green"][i%3])}
      <span class="ellipsis"><span class="name">${trim(id)}</span><span class="sub ellipsis">${esc(agents)} · ${n} worker${n===1?"":"s"}</span></span>
      <span class="flow-count">${items.length} task${items.length===1?"":"s"}
        <span class="sub ${blocked?"amber":count?"green":""}">${current.length===items.length ? status : (items.length-current.length)+" refreshing"}</span>
      </span>${icon("right")}</button>`;
  }).join("");
  return panel("Active workflows",short?"workflows":null,flows || empty("No active tasks have a workflow label.","flow"));
}

function options() {
  const sets = {
    state:["running",...Object.keys(activities),"starting","queued","waiting","checking","attention",
           "succeeded","failed","cancelled","draining"],
    worker:Object.keys(fleet.machines).filter(name=>role(fleet.machines[name])==="Worker"),
    workflow:unique(tasks.map(t=>t.workflow)),
    agent:unique(tasks.map(t=>t.orchestrator)),
    "parent-filter":unique(tasks.map(t=>t.parent_task))
  };
  const names = {state:"All states",worker:"All workers",workflow:"All workflows",agent:"All orchestrators",
    "parent-filter":"All parents"};
  for (const id of controls) {
    const select = $(id);
    if (document.activeElement===select && select.value===(filters[id]||"")) continue;
    const values = sets[id];
    if (filters[id] && !values.includes(filters[id])) values.push(filters[id]);
    select.replaceChildren(new Option(names[id],""));
    for (const value of values) {
      const name = id==="state" ? value==="attention" ? "Needs attention" : titleCase(value) : value;
      const item = new Option(id==="parent-filter" ? value.slice(0,12)+"…" : name,value);
      item.title = name;
      select.add(item);
    }
    select.value = filters[id] || "";
  }
  const count = Object.values(filters).filter(Boolean).length;
  $("filters").innerHTML = icon("filter")+"Filters"+(count ? " ("+count+")":"");
}
function matchesScope(t) {
  const query = [t.id,t.kind,t.project,t.harness,t.harness_label,t.model,t.source,t.workflow,t.orchestrator,
    t.owner,t.work_id,t.handoff?.recipient,t.handoff?.state,signal(t) && titleCase(signal(t)),signalNote(t),
    t.group,t.parent_task,workerOf(t),t.state,titleCase(phase(t)),waitReason(t),t.fallback,guidance(t)?.next].join(" ").toLowerCase();
  return (!filters.worker || workerOf(t)===filters.worker) &&
    (!filters.workflow || t.workflow===filters.workflow) &&
    (!filters.agent || t.orchestrator===filters.agent) &&
    (!filters["parent-filter"] || t.parent_task===filters["parent-filter"]) &&
    (!search || query.includes(search.toLowerCase()));
}
function matchesState(t) {
  const state = filters.state;
  if (!state) return true;
  if (state==="attention") return needsHelp(t);
  if (state==="running") return running(t);
  if (state==="queued") return t.state==="queued";
  return Object.hasOwn(activities,state) ? signal(t)===state : phase(t)===state;
}
function table() {
  const bar = $("signals");
  const focused = document.activeElement?.dataset?.signal;
  const scoped = tasks.filter(matchesScope);
  bar.innerHTML = sessionFilters(scoped);
  bar.hidden = !bar.childElementCount;
  if (focused) Array.from(bar.children).find(el=>el.dataset.signal===focused)?.focus({preventScroll:true});
  const rows = scoped.filter(matchesState);
  const id = search.trim().toLowerCase();
  $("lookup").hidden = !/^[0-9a-f]{32}$/.test(id);
  $("lookup").onclick = () => inspect(id);
  const size = view==="overview" ? 6 : limit;
  page = Math.max(0,Math.min(page,Math.ceil(rows.length/size)-1));
  const offset = page*size;
  const body = rows.slice(offset,offset+size).map(t=>`<tr class="task-row" data-task="${esc(t.id)}">
    <td><div class="row-title">${badge(t.scope==="read-only"?"search":"code", t.scope==="read-only"?"":"violet")}
      <div class="ellipsis"><button class="name ellipsis">${esc(t.project)} · ${esc(titleCase(t.kind))}</button>
      <span class="sub ellipsis"><span class="mono">${esc(t.id.slice(0,8))}</span><span class="mobile-harness"> · ${esc(harness(t))}</span></span></div></div></td>
    <td>${observation(phase(t),t)}
      ${signalNote(t) ? `<span class="sub ellipsis">${esc(signalNote(t))}</span>` : ""}
      ${isActive(t) && waitReason(t) ? `<span class="wait-reason">${esc(waitReason(t))}</span>`:""}
    </td><td>${trim(workerOf(t))}</td>
    <td class="compact">${trim(t.workflow)}<span class="sub ellipsis">${esc(t.orchestrator||t.source)}</span></td>
    <td class="compact">${trim(harness(t))}<span class="sub ellipsis">${esc(t.model)} · ${esc(t.effort)}</span></td>
    <td class="compact">${elapsed(t)}</td><td>${interactive(t) ?
      `<button class="icon-btn quick-attach" title="Open terminal" aria-label="Open ${esc(harness(t))} terminal on ${esc(t.machine)}" data-attach="${esc(t.id)}">${icon("terminal")}</button>`
      : icon("right")}</td>
  </tr>`).join("");
  const pager = rows.length>size ? `<div class="pager">${offset+1}–${Math.min(rows.length,offset+size)} of ${rows.length} tasks
    <div class="inline"><button class="control" data-action="back" ${!page?"disabled":""}>Previous</button>
    <button class="control" data-action="next" ${offset+size>=rows.length?"disabled":""}>Next</button></div></div>`:"";
  $("table").innerHTML = body ? `<div class="table-wrap"><table><thead><tr><th>Task</th><th>Status</th><th>Worker</th>
    <th class="compact">Workflow</th><th class="compact">Harness / model</th><th class="compact">Elapsed</th><th></th>
    </tr></thead><tbody>${body}</tbody></table></div>${pager}` :
    empty(search || Object.values(filters).some(Boolean) ? "No tasks match these filters." :
      fleet.refreshing?.length ? "Waiting for task updates…" :
      Object.keys(fleet.unavailable).length ? "No tasks reported by reachable workers." : "No tasks to show.");
}

function section(title, entries) {
  return `<section class="drawer-section"><h3>${esc(title)}</h3><dl>${entries.filter(([,v]) =>
    v!=null && v!=="").map(([k,v]) => `<dt>${esc(k)}</dt><dd>${esc(v)}</dd>`).join("")}</dl></section>`;
}
const bool = b => b==null ? undefined : b ? "On" : "Off";
function issue(row) {
  const reason = waitReason(row);
  const hint = !row.stale_at && guidance(row);
  if (hint && hint.actor!=="none") {
    const sender = ["read_result","read_question"].includes(hint.action) ? "Original sender" :
      row.owner && row.owner!==row.source ? "Desk owner" : "Sender";
    const owner = {sender,worker_owner:"Worker owner",rally:"Rally"}[hint.actor];
    const reset = row.provider_wait?.reset_at;
    if (["read_result","read_question"].includes(hint.action)) {
      const command = row.activity.signal==="review" && /^[a-f0-9]{32}$/.test(row.id) ? "rally result "+row.id : "rally inbox";
      const what = {review:"Read the review",changes:"Inspect the changes",question:"Read and answer the question"};
      return `<div class="notice exchange ${signal(row)}"><strong>${esc(what[row.activity.signal])}</strong>
        <p>Use the original sender, <b>${esc(row.source)}</b>. Only that sender can open the private content.</p>
        <div class="inline"><code>${command}</code><button class="icon-btn" data-copy="${command}"
          aria-label="Copy command">${icon("copy")}</button></div></div>`;
    }
    return `<div class="notice reason"><strong>${esc(owner)}</strong> · ${esc(hint.next)}
      ${reason ? `<p>${esc(reason)}</p>` : ""}
      ${reset && row.provider_wait.valid_until>Date.now()/1000 ? `<p>Reported reset · ${esc(stamp(reset))}. Rally will check again.</p>` : ""}</div>`;
  }
  return reason || row.fallback ? `<div class="notice reason">${esc(reason || row.fallback)}
    ${reason && row.fallback ? `<p>${esc(row.fallback)}</p>`:""}</div>`:"";
}
function sessionDetails(t) {
  if (t.stale_at || !running(t)) return "";
  const a = t.activity;
  if (!signal(t)) return a ? '<p class="note">No recent activity reading for this attempt.</p>' : "";
  if (!a.last_activity_at) return "";
  return section("Session activity",[
    ["Last signal",a.signal==="cpu" ? "Workload CPU" : "Terminal update"],
    ["Last active",stamp(a.last_activity_at)],["Observed",stamp(a.observed_at)]
  ]) + '<p class="note">Rally marks a session idle after five quiet minutes and flags it for a check after an hour. Quiet sessions keep their slots.</p>';
}
function taskDetails(t) {
  if (!t) return empty(selection?.note || "Looking up task…");
  const verified = taskTerminal.available(t);
  const unavailable = verified ? terminalNotice(t) : !selection?.linked ? "" :
    t.finished || !isActive(t) ? "This task has ended. Its terminal is closed." :
    "A terminal is available only while this task is running with verified execution.";
  const canOpen = verified && !unavailable;
  const v = t.verification, settings = v?.settings;
  const rejected = Object.entries(t.rejected||{}).flatMap(([name,items])=>
    items.filter(item=>name!==workerOf(t) || item!==waitReason(t)).map(item=>[name,item]));
  const parent = t.parent_task;
  const children = tasks.filter(child=>child.parent_task===t.id);
  const settingsRows = s => [["Harness",s?.harness===t.harness ? harness(t) : s?.harness],["Model",s?.model],["Effort",s?.effort],
    ["Fast mode",bool(s?.fast)],["Saved session",bool(s?.persistent)]];
  return `<div class="detail-title">${esc(t.project)} · ${esc(titleCase(t.kind))} ${observation(phase(t),t)}</div>
    ${staleNotice(t)}
    <div class="id-line mono">${esc(t.id)}<button class="icon-btn" data-copy="${esc(t.id)}" aria-label="Copy task ID">${icon("copy")}</button></div>
    ${canOpen && selection?.linked ? `<p class="note">You can send input to attempt ${esc(t.generation)} on <b>${esc(t.machine)}</b>. Closing the terminal leaves the task running.</p>` : ""}
    ${canOpen ? `<button class="control" id="open-terminal" aria-label="Open terminal">${icon("terminal")}Open ${esc(harness(t))} terminal</button>` : ""}
    ${unavailable ? `<p class="note">${esc(unavailable)}</p>` : ""}
    ${issue(t)}
    ${sessionDetails(t)}
    ${rejected.length ? section("Other placement blockers",rejected) : ""}
    ${section("Placement",[["State",t.state],["Worker",workerOf(t)],["Automatic placement",bool(t.automatic)],
      ["Moved from",t.moved_from],["Corrections",t.revisions||null],["Sent from",t.source],["Desk owner",t.owner||t.source],
      ["Handoff",t.handoff ? t.handoff.sender+" → "+t.handoff.recipient+" · "+titleCase(t.handoff.state) : null],
      ["Offer expires",t.handoff?.state==="pending" ? stamp(t.handoff.expires_at) : null],
      ["Work ID",t.work_id],["Orchestrator",t.orchestrator],
      ["Workflow",t.workflow],["Parent task",parent],["Agent group",t.group!==t.id || t.member>1 ? t.group:null],
      ["Scope",t.scope],["Memory budget",mib(t.mib)],["Attempt",t.generation||"Awaiting placement"]])}
    ${t.workflow?`<button class="text-btn drawer-section" data-flow="${esc(t.workflow)}">See workflow tasks ${icon("right")}</button>`:""}
    ${parent ? `<button class="text-btn drawer-section" data-parent="${esc(parent)}">Inspect parent task ${icon("right")}</button>`:""}
    ${children.length?`<button class="text-btn drawer-section" data-children="${esc(t.id)}">Child tasks (${children.length}) ${icon("right")}</button>`:""}
    ${section("Requested settings",settingsRows(t))}
    ${v ? section("Execution evidence", [...settingsRows(settings),["Version",v.version],["Confinement",v.confined?"Verified":"Unconfirmed"],
        ["Resumable",v.resumable?"Verified":"Unconfirmed"],["Evidence",v.execution]]) :
        '<div class="drawer-section"><h3>Execution evidence</h3><p class="note">No verified execution reported.</p></div>'}
    ${section("Timeline",[["Created",stamp(t.created)],["Started",stamp(t.started)],
      ["Blocked since",t.blocked_since && stamp(t.blocked_since)],["Last check",t.checked_at && stamp(t.checked_at)],
      ["Next check",t.retry_at ? stamp(t.retry_at) : null],["Finished",stamp(t.finished)]])}`;
}
function machineDetails(id,m) {
  if (!m) return empty("No current observation for this machine.");
  const canRun = role(m)==="Worker";
  const last = m.last_known;
  return `<div class="detail-title">${rowName(id,m)}${canRun?observation(workerState(m),m):""}</div>
    ${staleNotice(m)}
    ${issue({blocker:machineBlocker(m)})}
    ${canRun && m.host_gate ? section("Host checks",[["Activity",titleCase(m.state)],["Host gate",titleCase(m.host_gate.state)],
      ["Reasons",m.host_gate.reason_codes.map(c=>({probe:"Waiting for a fresh reading",offline:"Offline",load:"Load limit",
        memory:"Memory limit",session_limit:"Session limit"}[c])).join(", ")]]) : ""}
    ${canRun?resources.history(m):""}
    ${canRun?resources.subscriptions(m):""}
    ${Object.entries(m.provider_blockers||{}).map(([h,b])=>{
      const sibling = (m.pools||[]).some(p=>p.harness===h);
      return section(sibling?"Other "+titleCase(h)+" pool":titleCase(h),[["Blocker",b]]);
    }).join("")}
    ${canRun?resources.readings(m):""}
    ${section("Peer",[["Role",role(m)],["Operating system",m.os],["Receiver revision",m.receiver_revision],
      ["Launcher revision",m.launcher_revision]])}
    ${m.receiver_revision && m.launcher_revision && m.receiver_revision!==m.launcher_revision
      ? '<p class="notice">The receiver and launcher revisions differ. Check the worker with rally doctor.</p>' : ""}
    ${last ? section("Last known observation",[["Observed",stamp(last.at)],["State",last.state],
      ["Occupied slots",last.occupied+" / "+last.slots]]) : ""}
    ${m.reason?section("Connection",[["Reason",m.reason]]):""}
    ${canRun?`<div class="drawer-section"><button class="control" data-worker="${esc(id)}">View worker tasks ${icon("right")}</button></div>`:
      '<p class="note drawer-section">This peer can submit orders and monitor the fleet. It does not receive work.</p>'}`;
}
function inspect(id) {
  if (!tasks.some(t=>t.id===id)) changeHistory(true);
  details("task",id);
}
function details(kind,id) {
  if (selection?.kind!==kind || selection.id!==id) selection = {kind,id};
  $("detail-title").textContent = selection.linked ? "Task terminal" : kind==="task" ? "Task details" : "Machine details";
  const row = selection.waiting ? null : tasks.find(t=>t.id===id) || selection.found;
  $("detail-content").innerHTML = kind==="task" ? taskDetails(row) : machineDetails(id,fleet.machines[id]);
  if ($("open-terminal")) $("open-terminal").onclick = () => {
    if (interactive(row)) taskTerminal.open(row, fleet.demo);
  };
  if (!$("detail").open) $("detail").showModal();
  if (kind==="task" && !row && !selection.note) lookup(selection);
}
async function lookup(target) {
  target.note = "Looking up task…";
  try {
    const data = await readView("/api/all", {"X-Rally-Task":target.id});
    target.found = data.tasks.find(t=>t.id===target.id);
    const missing = Object.keys(data.unavailable);
    target.note = missing.length ? "Task not found. Could not query "+missing.join(", ")+"."
      : "No task with this ID was returned by reachable workers.";
  } catch {
    target.note = "Task lookup failed. Close the details and retry.";
  }
  if (selection===target && $("detail").open) details("task",target.id);
}
function historyPanel() {
  $("archive").hidden = !historyMode;
  if (!historyMode) return;
  const older = $("older");
  older.hidden = !archive.before;
  older.disabled = $("history-refresh").disabled = archive.pending;
  const failed = Object.entries(archive.unavailable);
  const info = $("history-note");
  info.textContent = archive.pending ? "Loading history…" : archive.error ? "History refresh failed. Retry to update." :
    (archive.before?"More history available":"History loaded") + " · " + stamp(archive.at);
  if (failed.length) info.textContent += " · Incomplete history for " +
    failed.map(([name,reason])=>name+" ("+reason+")").join(", ");
}
function visibleTasks(live) {
  if (!historyMode) return live;
  // A live row takes precedence if a task is active again.
  const merged = new Map(archive.rows);
  for (const t of live) merged.set(t.id,t);
  return [...merged.values()].sort((a,b)=>b.created-a.created || b.id.localeCompare(a.id));
}
function render() {
  document.querySelector("h1").textContent = labels[view];
  document.title = "Rally · "+labels[view];
  document.querySelectorAll("nav a").forEach(a=>a.hash==="#"+view ?
      a.setAttribute("aria-current","page") : a.removeAttribute("aria-current"));
  if (!fleet || inventory.active()) return;
  const all = Object.entries(fleet.machines);
  const workers = all.filter(([,m])=>role(m)==="Worker");
  const active = fleet.tasks.filter(isActive);
  tasks = visibleTasks(active);
  historyPanel();
  const missing = Object.entries(fleet.unavailable);
  const checking = fleet.refreshing?.length;
  const failed = fleet.failed?.length ?? missing.length;
  const issues = [
    failed ? failed+" worker"+(failed===1?"":"s")+" failed to report" : "",
    checking ? "Waiting for updates from "+fleet.refreshing.map(esc).join(", ") : ""
  ].filter(Boolean).join(" · ");
  const coverage = $("coverage");
  const opened = coverage.querySelector("details")?.open;
  coverage.innerHTML = !missing.length ? "" : `<details class="notice" ${opened?"open":""}><summary>
    Partial data · ${issues}</summary>
    ${missing.map(([name,errors])=>`<p><b>${esc(name)}</b> · ${Object.entries(errors).map(([k,v])=>esc(k+" — "+v)).join(" · ")}</p>`).join("")}
    </details>`;
  $("loading").hidden = true;
  $("mode").className = "mode"+(fleet.demo?" demo":paused||missing.length?" caution":"");
  $("mode").innerHTML = fleet.demo ? icon("demo")+"Demo data" : dot+(paused?"Paused":missing.length?"Partial data":"Live");
  if (!$("error").hidden) {
    $("mode").className = "mode caution";
    $("mode").textContent = "Refresh failed";
  }
  $("updated").textContent = (paused?"Paused · ":"Updated ")+new Date(fleet.at*1000).toLocaleTimeString();
  $("frequency").textContent = checking ? "Checking remaining workers…" :
    paused ? "Refresh paused" : "Refreshes every "+fleet.interval+"s";
  $("stats").innerHTML = view==="overview" ? stats(workers,active) : "";
  $("panels").className = view==="overview"?"":"single";
  $("panels").innerHTML = view==="overview" ? capacityPanel(workers)+workflows(active,true) :
    view==="machines" ? resources.members(all) : view==="workflows" ? workflows(active,false) : "";
  $("task-panel").hidden = view==="machines";
  $("activity-title").textContent = view==="tasks" ? "Fleet tasks" : "Task activity";
  $("search").value = search;
  document.querySelectorAll("[data-history]").forEach(b=>b.setAttribute("aria-pressed",String(historyMode===(b.dataset.history==="all"))));
  if (!$("task-panel").hidden) {options(); table();}
  if ($("detail").open && selection) details(selection.kind,selection.id);
}

function filtersVisible(visible) {
  $("options").hidden = !visible;
  $("filters").setAttribute("aria-expanded",String(visible));
}
function navigate(label, initial={}) {
  if ($("terminal").open) $("terminal").close();
  if ($("detail").open) $("detail").close();
  selection = null;
  const leavingInventory = inventory.active();
  // Fragments select views only. Never accept a host, generation, command
  // or inventory operation from a link. A terminal still needs a user click.
  const task = /^terminal\/([a-f0-9]{32})$/.exec(label)?.[1];
  const tab = label==="inventory/skills" ? "skill" : label==="inventory/mcp" ? "mcp" : null;
  const active = label==="activity" || !!task;
  view = tab ? "inventory" : active ? "tasks" : Object.hasOwn(labels,label)?label:"overview";
  if (active) historyMode = false;
  inventory.visit(view,tab);
  const hash = "#"+(tab || active ? label : view);
  if (location.hash!==hash) {
    if (label!==view) history.replaceState(null,"",hash);
    else history.pushState(null,"",hash);
  }
  filters = initial;
  search = "";
  page = 0;
  filtersVisible(Object.keys(initial).length>0 || (view==="tasks" && !active));
  render();
  if (task) {
    // Do not offer a terminal from the last snapshot left behind by a
    // paused dashboard, a background tab or a visit to inventory.
    selection = {kind:"task",id:task,linked:true,waiting:true,note:"Checking the current task…"};
    details("task",task);
  }
  if (inventory.active()) clearTimeout(timer);
  else if (active || (leavingInventory && (!paused || !fleet))) refresh();
  window.scrollTo(0,0);
}

function schedule() {
  clearTimeout(timer);
  const polling = fleet?.refreshing?.length && $("error").hidden;
  if (!inventory.active() && !document.hidden && (!paused || polling)) {
    timer = setTimeout(()=>refresh(paused && polling),polling ? 1000 : (fleet?.interval||10)*1000);
  }
}
async function readView(path,extra={}) {
  const response = await fetch(path,{headers:{"X-Rally-Dashboard":"1",...extra},cache:"no-store"});
  const data = await response.json();
  if (!response.ok || data.error) throw new Error("unavailable");
  data.terminals = response.headers.get("X-Rally-Terminals");
  data.dispatch = response.headers.get("X-Rally-Dispatch");
  return data;
}
async function readHistory(older=false) {
  if (archive.pending || (older && !archive.before)) return;
  archive.pending = true;
  historyPanel();
  try {
    const data = await readView("/api/all",older ? {"X-Rally-Before":archive.before} : {});
    if (!older) {
      archive.rows.clear();
      archive.unavailable = {};
      if (historyMode) page = 0;
    }
    for (const t of data.tasks) if (!isActive(t)) archive.rows.set(t.id,t);
    for (const [name,issue] of Object.entries(data.unavailable)) {
      if (issue.tasks) archive.unavailable[name] = issue.tasks;
    }
    archive.at = data.at;
    archive.before = data.before;
    archive.error = false;
  } catch {
    archive.error = true;
  } finally {
    archive.pending = false;
    if (historyMode) render();
  }
}
async function refresh(collect=false) {
  if (pending || inventory.active()) return;
  pending = true;
  clearTimeout(timer);
  $("refresh").disabled = true;
  const oldFocus = document.activeElement;
  const previous = fleet;
  try {
    const next = await readView("/api/active",collect ? {"X-Rally-Collect":"1"} : {});
    taskDispatch.access(next.dispatch==="1" && !next.demo);
    if (selection?.waiting) {
      selection.waiting = false;
      selection.note = "";
    } else if ($("error").hidden && fleet?.at===next.at && fleet.terminals===next.terminals &&
        fleet.dispatch===next.dispatch && fleet.demo===next.demo) return;
    fleet = next;
    $("error").hidden = true;
    render();
    if (oldFocus && !oldFocus.isConnected && document.activeElement===document.body) {
      const {task,machine,flow} = oldFocus.closest("[data-task],[data-machine],[data-flow]")?.dataset||{};
      const key = task?"task":machine?"machine":flow?"flow":null;
      if (key) {
        const row = document.querySelector(`[data-${key}="${CSS.escape(task||machine||flow)}"]`);
        (row?.querySelector("button") || row)?.focus({preventScroll:true});
      }
    }
  } catch {
    fleet = previous;
    if (inventory.active()) return;
    $("loading").hidden = true;
    $("mode").className = "mode caution";
    $("mode").textContent = "Refresh failed";
    if (!fleet) $("updated").textContent = "No data received";
    $("error").hidden = false;
    if (selection?.waiting) {
      selection.note = "Could not check this task. Close the details and refresh to retry.";
      details("task",selection.id);
    }
    if (fleet) render();
    $("error").textContent = "Could not refresh the fleet. "+(fleet?"Showing the last successful snapshot. ":"")+"Check the local dashboard service and retry.";
  } finally {
    pending = false;
    $("refresh").disabled = false;
    schedule();
  }
}
function changeHistory(enabled) {
  if (historyMode===enabled) return;
  historyMode = enabled;
  page = 0;
  render();
  if (enabled) readHistory();
}

function theme(mode) {
  document.documentElement.dataset.theme = mode;
  $("theme").innerHTML = icon(mode==="dark"?"sun":"moon");
  $("theme").title = mode==="dark"?"Use light theme":"Use dark theme";
  try { localStorage.setItem("rally-theme",mode); } catch {}
}
const inventory = inventoryPage();
document.querySelectorAll("[data-icon]").forEach(el=>el.insertAdjacentHTML("afterbegin",icon(el.dataset.icon)));
let initialTheme;
try { initialTheme = localStorage.getItem("rally-theme"); } catch {}
theme(initialTheme==="dark"?"dark":"light");
$("theme").onclick = () => theme(document.documentElement.dataset.theme==="dark"?"light":"dark");
$("filters").onclick = () => filtersVisible($("options").hidden);
$("search").oninput = e => {search=e.target.value;page=0;table();};
for (const id of controls) $(id).onchange = () => {filters[id]=$(id).value;page=0;options();table();};
$("close").onclick = () => $("detail").close();
$("detail").onclose = () => {
  // A second fragment can open another detail before this event arrives.
  if ($("detail").open) return;
  if (selection?.linked && location.hash==="#terminal/"+selection.id) history.replaceState(null,"","#activity");
  selection = null;
};
$("detail").onclick = e => {if (e.target===$("detail") && e.clientX<$("detail").getBoundingClientRect().left) $("detail").close();};
$("pause").onclick = () => {
  paused = !paused;
  const button = $("pause");
  button.innerHTML = icon(paused?"play":"pause");
  button.title = paused ? "Resume updates" : "Pause updates";
  button.setAttribute("aria-label",button.title);
  button.setAttribute("aria-pressed",String(paused));
  if (paused) schedule(); else refresh();
  render();
};
$("refresh").onclick = ()=>refresh();
$("older").onclick = () => readHistory(true);
$("history-refresh").onclick = () => readHistory();
document.addEventListener("visibilitychange",()=>{
  if (!document.hidden && (!paused || fleet?.refreshing?.length)) refresh(paused);
  else clearTimeout(timer);
});
window.addEventListener("hashchange",()=>navigate(location.hash.slice(1)));
document.addEventListener("click",async event => {
  const attach = event.target.closest("[data-attach]");
  if (attach) {
    const task = tasks.find(t=>t.id===attach.dataset.attach);
    if (task && interactive(task)) taskTerminal.open(task,fleet.demo);
    return;
  }
  const el = event.target.closest("[data-action],[data-signal],[data-history],[data-machine],[data-task],[data-flow],[data-worker],[data-copy],[data-parent],[data-children]");
  if (!el || !fleet) return;
  const d = el.dataset;
  if (d.task) details("task",d.task);
  if (d.machine) details("machine",d.machine);
  if (d.flow) navigate("tasks",{workflow:d.flow});
  if (d.worker) navigate("tasks",{worker:d.worker});
  if (d.children) navigate("tasks",{"parent-filter":d.children});
  if (d.parent) inspect(d.parent);
  if (d.copy) {
    try {
      await navigator.clipboard.writeText(d.copy);
      el.innerHTML = icon("tasks"); el.title = "Copied";
    } catch {el.title="Select the task ID to copy it";}
  }
  if (d.signal) {
    filters.state = filters.state===d.signal ? "" : d.signal;
    page = 0;
    options();
    table();
  }
  if (d.history) changeHistory(d.history==="all");
  if (d.action==="machines") navigate("machines");
  if (["running","attention"].includes(d.action)) {
    changeHistory(false);
    navigate("tasks",{state:d.action});
  }
  if (d.action==="clear") {filters={};search="";page=0;render();}
  if (d.action==="back" || d.action==="next") {page+=d.action==="back"?-1:1;table();}
});
navigate(location.hash.slice(1));
refresh();
