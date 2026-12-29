"use strict";

// All plan entries stay in memory. A plan references one machine's exact
// observation, including its opaque change token, until explicitly applied.
function inventoryPage() {
  Object.assign(paths,{question:'M9 8a3 3 0 1 1 5 2l-2 2v2m0 3v.2',yes:'M5 12l5 5L20 6',minus:'M6 12h12',problem:'M12 5v9m0 4v.3',up:'M5 11l7-7 7 7M12 4v16',half:'M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18M12 3v18',pack:'M3 7l9-5 9 5v10l-9 5-9-5ZM3 7l9 5 9-5M12 12v10M7.5 4.5l9 5',book:'M12 6Q7 3 2 5v14q5-2 10 1 5-3 10-1V5q-5-2-10 1v14',plug:'M8 2v5m8-5v5M5 7h14v3a7 7 0 0 1-14 0zM12 17v5',build:'M4 18l12-12 3 3L7 21H4zM3 5l2-2 5 5-2 2zM14 16l2-2 5 5-2 2z',film:'M3 5h18v14H3zM10 9l5 3-5 3ZM3 10h3m12 4h3',view:'M2 12q10-16 20 0-10 16-20 0M9 12a3 3 0 1 0 6 0 3 3 0 1 0-6 0',pending:'M6 18l3-1L20 6l-3-3L6 14zM5 21h14'});
  const el = id => $("inv-"+id);
  const drawer = el("drawer");
  const kinds = {capability:["Capabilities","layers"],skill:["Skills","book"],mcp:["MCP servers","plug"]};
  const states = {
    ready:["Ready","yes"],detected:["Detected","view"],registered:["Registered","plug"],
    partial:["Partial","half"],missing:["Missing","minus"],attention:["Needs attention","problem"],
    update:["Update available","up"],disabled:["Disabled","pause"],unsupported:["Unsupported","close"],
    unknown:["Unknown","question"],offline:["Unavailable","clock"],planned:["Planned","pending"]
  };
  const validActions = ["install","update","uninstall"];
  const mark = state => `<span class="inv-mark ${state}" aria-hidden="true">${icon(states[state][1])}</span>`;
  const symbols = new Map([["git","branch"],["container runtime","pack"],["docker","pack"],
    ["mobile sdk","build"],["gpu compute","chip"],["python","terminal"],["python3","terminal"],
    ["media tools","film"],["ffmpeg","film"],["shell linter","shield"],["shellcheck","shield"],
    ["code review","branch"],["accessibility audit","view"],["test triage","pulse"],["api documentation","code"]]);
  const art = (kind,name="") => badge(symbols.get(name.toLowerCase())||kinds[kind][1],
    kind==="skill"?"violet":kind==="mcp"?"green":"");
  const label = str => str.charAt(0).toUpperCase()+str.slice(1);
  const scope = r => r.machine+" · "+(r.harness || "Machine");
  const keyOf = r => JSON.stringify([r.machine,r.kind,r.name,r.harness]);
  const headers = {"X-Rally-Dashboard":"1"};
  const pageSize = 30;
  const plan = new Map();
  let current = "", kind = "capability", page = 0, data, hosts, items, targets, engines;
  let reading = false, applying = false, stale = false, selected, focusHost, detailEngine;
  const active = () => current!=="";
  const history = () => current==="changes";
  const writable = () => data && !stale && (data.demo===true || data.writable===true);
  const issue = machine => Object.hasOwn(data.unavailable,machine) ? data.unavailable[machine] || "Unavailable" : "";
  const warning = machine => data.machines[machine]?.problem;
  const absent = machine => issue(machine) ? "offline" : "unknown";
  const options = (id,title,values) => {
    const menu = el(id), previous = menu.value;
    menu.replaceChildren(new Option(title,""),...values.map(([value,name])=>new Option(name,value)));
    if (values.some(([value])=>value===previous)) menu.value = previous;
  };
  function index() {
    hosts = unique([...Object.keys(data.machines),...Object.keys(data.unavailable)]);
    const entries = new Map(), clients = new Set();
    targets = new Map();
    for (const machine of hosts) {
      for (const input of data.machines[machine]?.rows || []) {
        if (!Object.hasOwn(kinds,input.kind) || typeof input.name!=="string") continue;
        const row = {...input,machine,harness:input.harness||""};
        if (issue(machine)) row.state="offline";
        if (!Object.hasOwn(states,row.state) || ["partial","planned"].includes(row.state)) row.state="unknown";
        const key = keyOf(row), id = JSON.stringify([row.kind,row.name]);
        if (targets.has(key)) {
          const ambiguous = targets.get(key);
          ambiguous.state="unknown";
          ambiguous.note="Conflicting entries. Check this machine.";
          ambiguous.actions=[];
          continue;
        }
        if (row.harness) clients.add(row.harness);
        row.index = targets.size;
        targets.set(key,row);
        if (!entries.has(id)) entries.set(id,{name:row.name,kind:row.kind,rows:new Map()});
        const rows = entries.get(id).rows;
        if (!rows.has(machine)) rows.set(machine,[]);
        rows.get(machine).push(row);
      }
    }
    engines = [...clients].sort();
    items = [...entries.values()].sort((a,b)=>a.name.localeCompare(b.name));
    items.forEach((item,i)=>item.id=i);
    options("host","All machines",hosts.map(name=>[name,name]));
    options("engine","All harnesses",engines.map(name=>[name,name]));
    const filters=Object.entries(states).map(([key,[name]])=>[key,name]);
    if (writable()) filters.unshift(["install","Available to install"],["uninstall","Can uninstall"]);
    options("filter","All states",filters);
    for (const [key,entry] of plan) {
      const row = targets.get(key);
      if (!row || entry.token!==row.token || !allowed(row).includes(entry.action)) plan.delete(key);
    }
  }
  function allowed(row) {
    if (!writable() || issue(row.machine) || typeof row.token!=="string" || !row.token ||
        !Array.isArray(row.actions) || ["unsupported","unknown","offline"].includes(row.state)) return [];
    return validActions.filter(a=>row.actions.includes(a));
  }
  function cell(item,machine,harness) {
    const rows = (item.rows.get(machine)||[]).filter(row=>!harness || row.harness===harness);
    const seen = new Set(rows.map(r=>r.state));
    const state = !rows.length ? absent(machine) : seen.size===1 ? rows[0].state :
      seen.has("attention") ? "attention" : seen.has("update") ? "update" : "partial";
    return {machine,rows,state,planned:rows.some(row=>plan.has(keyOf(row)))};
  }
  const evidence = r => [states[r.state][0],r.version,r.note].filter(Boolean).join(" · ");
  function pager(total) {
    if (total<=pageSize) return "";
    return `<div class="pager">${page*pageSize+1}–${Math.min(total,(page+1)*pageSize)} of ${total}
      <div class="inline"><button class="control" id="inv-prev" ${page===0?"disabled":""}>Previous</button>
      <button class="control" id="inv-next" ${(page+1)*pageSize>=total?"disabled":""}>Next</button></div></div>`;
  }
  function matrix() {
    const host=el("host").value, harness=el("engine").value, state=el("filter").value;
    const query=el("search").value.trim().toLowerCase();
    const visible=host?[host]:hosts;
    const groups=[];
    for (const item of items) {
      if (item.kind!==kind || !item.name.toLowerCase().includes(query)) continue;
      const cells=visible.map(name=>cell(item,name,harness));
      if (harness && !cells.some(c=>c.rows.length)) continue;
      if (state && !cells.some(c=>state==="planned" ? c.planned :
          c.state===state || c.rows.some(r=>r.state===state || allowed(r).includes(state)))) continue;
      groups.push({item,cells});
    }
    const narrow=visible.length===1;
    const heading=host ? '<button id="inv-all" class="text-btn">← All machines</button>' :
      esc(kinds[kind][0])+" / machines";
    const head=visible.map(machine=>{
      const m=data.machines[machine], off=issue(machine);
      return `<th scope="col" class="${off?"off":""}"><button data-host="${hosts.indexOf(machine)}"
        title="${esc(off || "Filter by "+machine)}"><span class="ellipsis"><span class="dot"></span>${esc(machine)}</span>
        <span class="sub">${esc(off?"Unavailable":m?.os||"Unknown OS")}</span></button></th>`;
    }).join("");
    const legend=new Set();
    page=Math.min(page,Math.max(0,Math.ceil(groups.length/pageSize)-1));
    const body=groups.slice(page*pageSize,(page+1)*pageSize).map(({item,cells})=>{
      const total=cells.filter(c=>!["offline","unsupported","unknown"].includes(c.state)).length;
      const present=cells.filter(c=>c.rows.some(r=>["ready","detected","registered","update"].includes(r.state))).length;
      const count=total ? "Found on "+present+" of "+total : "No observations";
      const columns=cells.map(c=>{
        const code=c.planned?"planned":c.state;
        legend.add(code);
        const text=[item.name,c.machine,states[code][0]].join(" · ");
        const more=c.rows.map(r=>[r.harness,evidence(r)].filter(Boolean).join(" · "));
        return `<td class="${c.state==="offline"?"off":""}">
          <button data-item="${item.id}" data-host="${hosts.indexOf(c.machine)}"
          title="${esc([text,...more].join("\n"))}" aria-label="${esc(text)}">
          ${mark(code)}${narrow?states[code][0]:""}</button></td>`;
      }).join("");
      return `<tr><td><button data-item="${item.id}" data-host="${hosts.indexOf(host)}">
        ${art(item.kind,item.name)}<span class="inv-grow"><span class="name">${esc(item.name)}</span>
        <span class="sub">${count}</span></span></button></td>${columns}</tr>`;
    }).join("");
    const grid=el("grid");
    const left=grid.firstElementChild?.scrollLeft || 0;
    grid.innerHTML=body ? `<div class="inv-scroll"><table class="${narrow?"narrow":""}" aria-label="${kinds[kind][0]} by machine">
      <thead><tr><th scope="col">${heading}</th>${head}</tr></thead><tbody>${body}</tbody></table></div>${pager(groups.length)}` :
      `<div class="empty">No matching items. <button class="text-btn" id="inv-clear">Clear filters</button></div>`;
    grid.firstElementChild.scrollLeft=left;
    el("legend").innerHTML=Object.keys(states).filter(k=>legend.has(k)).map(k=>
      `<span class="inline">${mark(k)}${states[k][0]}</span>`).join("");
  }
  function changes() {
    const query=el("search").value.trim().toLowerCase();
    const rows=data.changes.filter(r=>(!el("host").value || el("host").value===r.machine) &&
      [r.machine,r.name,r.action,r.harness,r.note].join(" ").toLowerCase().includes(query));
    page=Math.min(page,Math.max(0,Math.ceil(rows.length/pageSize)-1));
    const log=rows.slice(page*pageSize,(page+1)*pageSize).map(r=>`<div class="inv-line">
      ${Object.hasOwn(kinds,r.kind)?art(r.kind,r.name):badge("clock")}
      <div class="inv-grow"><b>${esc(label(r.action||"change"))} · ${esc(r.name)}</b>
      <span class="sub">${esc(scope(r))} · ${esc(stamp(r.at))}</span><span class="sub">${esc(r.note||"")}</span></div>
      <span class="pill ${r.ok===true?"running":"blocked"}">${r.ok===true?"Applied":"Needs attention"}</span></div>`).join("");
    el("grid").innerHTML=log ? `<div class="inv-log">${log}</div>${pager(rows.length)}` :
      '<div class="empty">No changes to show. <a class="text-btn" href="#inventory">Browse inventory</a></div>';
  }
  function draw() {
    if (!active()) return;
    const failed = el("error");
    el("panel").inert=reading || applying;
    $("mode").textContent=data?.demo ? "Interactive demo" : stale ? "Refresh failed" :
      !data ? "Connecting" : writable() ? "Live" : "Read only";
    $("mode").className="mode"+(data?.demo?" demo":stale||!writable()?" caution":"");
    el("refresh").disabled=reading || applying;
    el("reset").hidden=!data?.demo;
    el("review").hidden=!plan.size;
    el("review").disabled=reading || applying || !writable();
    el("review").textContent="Review ("+plan.size+")";
    el("panel").hidden=!data;
    if (!data) {
      el("tip").textContent="";
      el("summary").textContent=failed.hidden?"Reading inventory…":"Inventory unavailable";
      return;
    }
    const problems=hosts.filter(issue);
    const count=hosts.length-problems.length;
    const partial=hosts.filter(name=>!issue(name) && warning(name));
    el("summary").textContent=reading ? "Refreshing inventory…" : (history() ? data.changes.length+" reported changes" :
      count+" of "+hosts.length+" machines reporting")+
      (data.demo?" · Simulated data":!writable()?" · Read only":"");
    el("issues").innerHTML=[[problems,"unavailable",issue],[partial,"with partial inventory",warning]]
      .map(([list,reason,describe])=>list.length ? `<details class="notice"><summary>${list.length}
        machine${list.length===1?"":"s"} ${reason}</summary>${list.map(name=>
        `<p><b>${esc(name)}</b> · ${esc(describe(name))}</p>`).join("")}</details>` : "").join("");
    el("tabs").hidden=history();
    el("filter").hidden=el("legend").hidden=history();
    el("engine").hidden=history() || !engines.length ||
      !items.some(i=>i.kind===kind && [...i.rows.values()].some(rows=>rows.some(r=>r.harness)));
    el("tabs").innerHTML=Object.entries(kinds).map(([key,[title,symbol]])=>
      `<button data-kind="${key}" aria-pressed="${kind===key}">${icon(symbol)}${title}
       <small>${items.filter(item=>item.kind===key).length}</small></button>`).join("");
    el("search").placeholder="Search "+(history()?"changes":kinds[kind][0].toLowerCase());
    el("tip").textContent=data.demo ? "Demo changes stay in this tab. Nothing runs on a machine." :
      history() ? "Each machine reports its own changes." :
      "Select an item to inspect it. Counts exclude unavailable, unknown and unsupported machines.";
    if (history()) changes(); else matrix();
  }

  function sheet(title,body,footer,keep=false) {
    const scroll=keep?drawer.querySelector(".inv-middle")?.scrollTop:0;
    const previous=keep?document.activeElement?.dataset.row:null;
    drawer.innerHTML=`<div class="inv-sheet"><div class="inv-head">${title}
      <button class="icon-btn" id="inv-close" aria-label="Close">${icon("close")}</button></div>
      <div class="inv-middle">${body}</div><div class="inv-bottom">${footer}</div></div>`;
    if (!drawer.open) drawer.showModal();
    if (previous) drawer.querySelector(`[data-row="${previous}"]`)?.focus({preventScroll:true});
    drawer.querySelector(".inv-middle").scrollTop=scroll||0;
  }
  function detail(keep=false) {
    const item=selected;
    const title=`${art(item.kind,item.name)}<div class="inv-grow"><h2 id="inv-detail-title">${esc(item.name)}</h2>
      <span class="sub">${kinds[item.kind][0]}</span></div>`;
    const order=hosts.slice().sort((a,b)=>Number(b===focusHost)-Number(a===focusHost));
    const relevant=unique([...item.rows.values()].flat().map(row=>row.harness));
    let body=`<div class="inv-group"><h3>${relevant.length?"Machine & harness":"Machine checks"}</h3>
      ${relevant.length?'<select id="inv-detail-engine" aria-label="Detail harness"></select>':""}</div>`;
    for (const machine of order) {
      const c=cell(item,machine,detailEngine);
      const observed=stamp(data.machines[machine]?.at);
      const picked=machine===focusHost?" picked":"";
      if (issue(machine) || !c.rows.length) {
        body+=`<div class="inv-line${picked}">${mark(absent(machine))}<div class="inv-grow"><b>${esc(machine)}</b>
          <span class="sub">${esc(issue(machine)||"Unknown · No observation for this selection")}</span></div></div>`;
        continue;
      }
      for (const row of c.rows) {
        const planned=plan.get(keyOf(row));
        const buttons=(planned?["undo"]:allowed(row)).map(action=>
          `<button class="control ${action}" data-row="${row.index}" data-operation="${action}">
          ${planned?label(planned.action)+" · Undo":label(action)}</button>`).join("");
        body+=`<div class="inv-line${picked}">${mark(planned?"planned":row.state)}
          <div class="inv-grow"><b>${esc(scope(row))}</b><span class="sub">${esc(evidence(row))}</span>
          <span class="sub">${esc(observed)}</span></div>
          <div class="inv-command">${buttons}</div></div>`;
      }
    }
    body+=`<p class="inv-hint">${!writable()?"This inventory is read only. Open a dashboard with change access to manage items.":
      "Each machine offers items from its local library. Required and externally managed registrations are read only."}</p>`;
    sheet(title,body,`<span class="inv-grow note">${plan.size?plan.size+" planned":writable()?"Nothing selected":"Read only"}</span>
      <button class="control" id="inv-done">Done</button>${plan.size?'<button class="control inv-primary" id="inv-check">Review changes</button>':""}`,keep);
    if (relevant.length) {
      options("detail-engine","All harnesses",unique([...relevant,detailEngine]).map(n=>[n,n]));
      el("detail-engine").value=detailEngine;
    }
  }
  function review() {
    const title=`${badge("tasks")}<div class="inv-grow"><h2 id="inv-detail-title">Review changes</h2>
      <span class="sub">${plan.size} selected${data.demo?" · Demo only":""}</span></div>`;
    const body='<p class="inv-intro">Only these targets will change. Each machine reports its own result.</p>'+
      [...plan.values()].map((r,i)=>`<div class="inv-line">${art(r.kind,r.name)}
        <div class="inv-grow"><b>${label(r.action)} · ${esc(r.name)}</b><span class="sub">${esc(scope(r))}</span>
        <span class="sub">${kinds[r.kind][0]} · ${esc(evidence(r))}</span></div>
        <button class="text-btn" data-drop="${i}">Undo</button></div>`).join("");
    sheet(title,body,`<button class="control" id="inv-done">Back</button><span class="inv-grow"></span>
      <button class="control inv-primary" id="inv-apply">${data.demo?"Apply in demo":"Apply "+plan.size+" change"+(plan.size===1?"":"s")}</button>`);
  }
  async function read() {
    if (reading || applying) return;
    reading=true;
    draw();
    try {
      const response=await fetch("/api/inventory",{headers,cache:"no-store"});
      if ([401,403].includes(response.status)) {
        stale=true;
        plan.clear();
        data=targets=items=hosts=engines=selected=null;
        for (const id of ["output","issues","grid","engine","host","tabs","legend"]) el(id).replaceChildren();
        drawer.replaceChildren();
        el("error").hidden=false;
        el("error").textContent="Inventory requires the dashboard owner’s Tailscale login. Open the private dashboard as its owner or use rally dashboard --local for a read-only view.";
        return;
      }
      const snap=await response.json();
      if (!response.ok || snap.error || !snap.machines || !snap.unavailable || !Array.isArray(snap.changes)) throw new Error();
      const size=plan.size;
      if (data && data.demo!==snap.demo) plan.clear();
      data=snap.demo===true ? (data?.demo?data:sample()) : snap;
      stale=false;
      index();
      el("error").hidden=size===plan.size;
      if (size!==plan.size) el("error").textContent="Some selected targets changed or became unavailable. Review the current inventory and select them again.";
    } catch {
      stale=true;
      plan.clear();
      el("error").hidden=false;
      el("error").textContent="Could not refresh inventory. "+(data?"Showing the previous snapshot. Selections cleared. ":"")+"Check the dashboard and retry.";
      if (!targets) data=null;
    } finally {
      reading=false;
      draw();
    }
  }
  async function send(change) {
    const {machine,kind,name,harness,action,token}=change;
    try {
      const request=Array.from(crypto.getRandomValues(new Uint8Array(16)),b=>b.toString(16).padStart(2,"0")).join("");
      const response=await fetch("/api/inventory",{method:"POST",headers:{...headers,"Content-Type":"application/json"},
        body:JSON.stringify({machine,kind,name,harness,action,token,request}),cache:"no-store"});
      const result=await response.json();
      if (result.error || typeof result.ok==="boolean") return {
        ok:response.ok && result.ok===true && !result.error,note:result.error || result.note || "Check the change log."
      };
    } catch {}
    return {ok:false,note:"Delivery unconfirmed. Check Changes and refresh the machine’s inventory before trying again."};
  }
  async function apply() {
    if (reading || applying || !writable() || !plan.size || !drawer.open) return;
    const batch=[...plan.values()];
    applying=true;
    plan.clear();
    drawer.close();
    el("output").replaceChildren();
    el("progress").hidden=false;
    draw();
    const results=[];
    for (const change of batch) {
      el("progress").textContent=`Applying ${results.length+1} of ${batch.length} · ${change.name} · ${scope(change)}`;
      const result=data.demo===true?simulate(change):await send(change);
      results.push({...change,...result});
    }
    el("progress").hidden=true;
    const successes=results.filter(row=>row.ok).length;
    el("output").innerHTML=`<details class="notice inv-results" ${successes!==results.length?"open":""}>
      <summary>${data.demo?"Demo · ":""}${successes} of ${results.length} applied</summary>
      ${results.map(row=>`<p><b>${label(row.action)} · ${esc(row.name)} · ${esc(scope(row))}</b> ·
      ${row.ok?"Applied":"Needs attention"} · ${esc(row.note)}</p>`).join("")}</details>`;
    applying=false;
    if (data.demo) {index();draw();} else await read();
  }
  function sample() {
    const machines={};
    const names=["desktop-1","home-pc-1","office-pc","laptop-1","my-macbook","home-server"];
    const clients=[["Editor","Console"],["Editor","Console"],["Editor"],["Console"],["Editor","Console"]];
    const catalog=[
      ["capability","Container runtime","27.4","rramr"],["capability","Git","2.48","rrrrr"],
      ["capability","Mobile SDK","35.0","rmram"],["capability","GPU compute","","rxmdr"],
      ["capability","Python","3.12","rrrdr"],["capability","Media tools","7.1","rmrmr",true],
      ["capability","Shell linter","0.10","mrurm",true],
      ["skill","Code review","2.4.0","rr mr r m ru",true],["skill","Release notes","1.6.0","rm mm r r rr",true],
      ["skill","Accessibility audit","1.2.0","mm rr m m rm",true],["skill","Test triage","3.1.0","ru rr a r mm",true],
      ["skill","API documentation","1.1.0","mm mm m m mm",true],["skill","Local conventions","1.0.0","rr mm m m rr"],
      ["mcp","Source control","1.8.0","rr ar m r rr",true],["mcp","Issue tracker","2.2.0","rr mm a m rm",true],
      ["mcp","Documentation","1.5.0","rr rr m r rr",true],["mcp","Browser tools","1.4.0","mm rs r m mm",true],
      ["mcp","Local files","0.8.0","rr mm m m mm"]
    ];
    const codes={r:"ready",d:"detected",m:"missing",a:"attention",u:"update",s:"registered",x:"unsupported"};
    clients.forEach((list,i)=>{
      const rows=[];
      for (const [kind,name,version,pattern,managed] of catalog) {
        const sequence=kind==="capability"?pattern[i]:pattern.split(" ")[i];
        [...sequence].forEach((code,j)=>{
          const state=codes[code];
          const actions=!managed?[]:state==="missing"?["install"]:state==="update"?["update","uninstall"]:["uninstall"];
          rows.push({kind,name,harness:kind==="capability"?"":list[j],state,version,actions,
            note:state==="attention"?"Check local setup":state==="detected"?"Usability unverified":"",
            token:"demo"});
        });
      }
      machines[names[i]]={os:i===4?"macOS":"Linux",at:Date.now()/1000,rows};
    });
    return {machines,unavailable:{"home-server":"Machine offline"},demo:true,writable:true,changes:[]};
  }
  function simulate(change) {
    const {machine,kind,name,harness,action}=change;
    const host=data.machines[machine];
    const row=host.rows.find(r=>keyOf({...r,machine})===keyOf(change));
    row.state=action==="uninstall"?"missing":kind==="mcp"?"registered":"ready";
    row.actions=row.state==="missing"?["install"]:["uninstall"];
    row.note="Simulated change";
    host.at=Date.now()/1000;
    data.changes.unshift({machine,kind,name,harness,action,at:host.at,ok:true,note:row.note});
    return {ok:true,note:row.note};
  }

  function clearFilters() {
    el("search").value=el("filter").value=el("engine").value=el("host").value="";
    page=0;
  }
  function filter() {
    page=0;
    if (history()) changes(); else matrix();
  }
  el("search").oninput=filter;
  for (const id of ["host","engine","filter"]) el(id).onchange=filter;
  drawer.onchange=e=>{
    if (e.target.id==="inv-detail-engine") {
      detailEngine=e.target.value;
      detail();
      el("detail-engine").focus();
    }
  };
  function handle(event) {
    const button=event.target.closest("button");
    if (!button || !active() || applying) return;
    const d=button.dataset;
    if (button.id==="inv-refresh") {read();return;}
    if (reading || !data) return;
    if (d.item!==undefined) {
      selected=items[+d.item];
      focusHost=hosts[+d.host];
      detailEngine=el("engine").value;
      detail();
      return;
    }
    if (d.kind!==undefined) {
      kind=d.kind;
      const section=kind==="skill"?"/skills":kind==="mcp"?"/mcp":"";
      window.history.replaceState(null,"","#inventory"+section);
      el("search").value=el("filter").value=el("engine").value="";
      page=0;
    }
    if (d.host!==undefined) {
      el("host").value=hosts[+d.host];
      page=0;
    }
    if (d.row!==undefined) {
      const row=[...targets.values()][+d.row];
      if (!row) return;
      const action=d.operation;
      if (action==="undo") plan.delete(keyOf(row));
      else if (allowed(row).includes(action)) plan.set(keyOf(row),{...row,action});
      draw();
      detail(true);
      return;
    }
    if (d.drop!==undefined) {
      plan.delete([...plan.keys()][+d.drop]);
      draw();
      if (plan.size) review(); else drawer.close();
      return;
    }
    switch (button.id) {
      case "inv-clear": clearFilters(); break;
      case "inv-all": el("host").value="";page=0;break;
      case "inv-reset":
        if (data.demo!==true) return;
        data=sample();plan.clear();index();clearFilters();el("output").replaceChildren();break;
      case "inv-close":case "inv-done":drawer.close();return;
      case "inv-review":case "inv-check": if (plan.size && writable()) review(); return;
      case "inv-apply":apply();return;
      case "inv-next":page++;break;
      case "inv-prev":page--;break;
      default:if (d.kind===undefined && d.host===undefined) return;
    }
    draw();
  }
  for (const parent of [drawer,el("controls"),$("inv")]) parent.addEventListener("click",handle);
  drawer.onclick=e=>{if (e.target===drawer && e.clientX<drawer.getBoundingClientRect().left) drawer.close();};
  function visit(route,tab) {
    const wasActive=active();
    current=["inventory","changes"].includes(route)?route:"";
    if (current==="inventory") kind=tab||"capability";
    if (drawer.open) drawer.close();
    $("monitor").hidden=$("monitor-controls").hidden=active();
    $("inv").hidden=el("summary").hidden=el("controls").hidden=!active();
    if (active()) {
      clearFilters();
      draw();
      if (!wasActive) read();
    } else if (wasActive) {
      $("mode").textContent="Connecting";
      $("mode").className="mode";
    }
  }
  return {visit,active};
}
