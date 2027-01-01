"use strict";

// The server grants access per viewer and issues the one request ID for a preview.
// The browser never chooses a destination in automatic mode.
const taskDispatch = (() => {
  const dialog = document.getElementById("dispatch");
  const el = name => document.getElementById("dispatch-"+name);
  const form = el("form"), plan = el("plan"), send = el("send"), check = el("preview");
  const brief = el("task"), trigger = el("open");
  const validID = id => typeof id==="string" && /^[0-9a-f]{32}$/.test(id);
  let checking, preview, receipt, sending = false;

  // A lost reply or a reload must not turn a recovery into a second order.
  // Only the sender and the opaque request ID survive a reload in this tab.
  const storage = "rally-pending-dispatch";
  function remember(value) {
    try {
      if (value) sessionStorage.setItem(storage,JSON.stringify(value));
      else sessionStorage.removeItem(storage);
    } catch {} // In-memory recovery still works without browser storage.
  }
  function recover() {
    try {
      const item = JSON.parse(sessionStorage.getItem(storage));
      if (validID(item?.request) && typeof item.source==="string") return item;
    } catch {}
  }

  function access(allowed) {
    trigger.hidden = !allowed;
    if (!allowed) {
      if (dialog.open) dialog.close();
      return;
    }
    if (!receipt) receipt = recover();
    trigger.classList.toggle("dispatch-resume",Boolean(receipt));
    trigger.querySelector("span").textContent = receipt ? "View receipt" : "New task";
  }

  async function post(action,body,controller=new AbortController()) {
    // Aborting a slow reply doesn't cancel the order. Recover it by request ID.
    const timer = setTimeout(()=>controller.abort(),60000);
    try {
      const response = await fetch("/api/dispatch/"+action,{
        method:"POST",mode:"same-origin",redirect:"error",cache:"no-store",signal:controller.signal,
        headers:{"Content-Type":"application/json","X-Rally-Dashboard":"1"},body:JSON.stringify(body)
      });
      return {status:response.status,data:await response.json()};
    } finally {
      clearTimeout(timer);
    }
  }

  function options() {
    const values = {scope:el("scope").value};
    for (const key of ["project","repo","harness","target"]) {
      const value = el(key).value.trim();
      if (value) values[key] = value;
    }
    return values;
  }

  function clearPreview() {
    preview = null;
    check.classList.add("dispatch-primary");
    check.textContent = "Preview placement";
    check.disabled = send.disabled = false;
    el("error").textContent = "";
    plan.hidden = send.hidden = true;
    el("hint").hidden = false;
    plan.replaceChildren();
  }
  form.oninput = event => {
    if (event.target!==brief) clearPreview();
    brief.setCustomValidity("");
    el("error").textContent = "";
  };

  function placement(data) {
    const {target,source,workers,harness,model} = data;
    const rows = Object.entries(workers);
    if (data.ready && target && validID(data.request)) {
      preview = {request:data.request,source,options:options(),until:Date.now()+300000};
    }
    const chosen = workers[target], machine = fleet.machines[target];
    const pools = machine?.pools?.filter(p=>p.harness===harness && p.model===model);
    const quota = pools?.length===1 ? resources.quota(machine,pools[0]) : "—";
    const comparison = rows.map(([name,worker]) =>
      '<div class="dispatch-worker"><strong>'+esc(name)+'</strong><span class="sub">'+
      esc(worker.ready?"Ready":[...worker.reasons,worker.guidance?.next].filter(Boolean).join(" · ") || "Unavailable")+'</span></div>'
    ).join("");
    const evidence = [
      ["Agent",harness && titleCase(harness)],["Model",model],
      ["Memory budget",chosen?.mib && resources.size(chosen.mib)],
      ["Latest quota left",quota==="—"?null:quota]
    ].filter(([,v])=>v).map(([name,v])=>"<dt>"+name+"</dt><dd>"+esc(v)+"</dd>").join("");
    plan.innerHTML = '<div class="dispatch-report"><h3>'+esc(target || "No matching worker")+
      (preview?pill("ready"):pill("blocked"))+'</h3>'+
      '<p class="note">'+(preview ? (el("target").value ? "Required worker" : "Best available match")+
        " · Sending from "+esc(source) : esc(chosen?.reasons.join(" · ") || "No worker is ready. Check the details and try again."))+'</p>'+
      (evidence?"<dl>"+evidence+"</dl>":"")+'</div>'+
      (rows.length?'<details '+(preview?"":"open")+'><summary>Worker checks ('+rows.length+')</summary>'+comparison+'</details>':"")+
      (preview?'<p class="note">Sending uses the worker’s provider account. '+
      (el("target").value ? "This worker may queue the task." : "Rally checks again and may choose a different worker.")+'</p>':"");
    plan.hidden = false;
    el("hint").hidden = true;
    check.classList.toggle("dispatch-primary",!preview);
    check.textContent = "Check again";
    send.hidden = !preview;
    plan.focus();
    if (preview) send.scrollIntoView({block:"nearest"});
  }

  form.onsubmit = async event => {
    event.preventDefault();
    if (checking || receipt || trigger.hidden) return;
    clearPreview();
    const controller = checking = new AbortController();
    el("fields").disabled = check.disabled = true;
    check.textContent = "Checking workers…";
    try {
      const {status,data} = await post("preflight",options(),controller);
      if (controller.signal.aborted) return;
      if (status===200 && data.workers) placement(data);
      else el("error").textContent = data.error || "Check failed. No work was sent.";
    } catch {
      if (checking===controller) el("error").textContent = "Could not check workers. No work was sent.";
    } finally {
      if (checking===controller) {
        checking = null;
        el("fields").disabled = check.disabled = false;
        if (plan.hidden) check.textContent = "Preview placement";
      }
    }
  };

  function showReceipt() {
    const {source,request,id,target,state,blocker} = receipt;
    const accepted = validID(id);
    el("title").textContent = "Task receipt";
    form.hidden = true;
    el("result").hidden = false;
    el("done").disabled = sending;
    el("view").hidden = !accepted;
    el("receipt").innerHTML = '<div class="dispatch-report"><h3>'+
      (sending?"Sending task…":accepted?"Task accepted":receipt.pending?"Delivery pending":"Delivery unconfirmed")+
      (state?pill(state):"")+'</h3><dl><dt>Sent from</dt><dd>'+esc(source)+'</dd>'+
      (target?'<dt>Worker</dt><dd>'+esc(target)+'</dd>':"")+
      (accepted?'<dt>Task ID</dt><dd class="mono">'+esc(id)+'</dd>':"")+
      '<dt>Request ID</dt><dd class="mono">'+esc(request)+'</dd></dl></div>'+
      (blocker?"<p>"+esc(blocker)+"</p>":"")+
      (sending?"":'<p>'+(accepted?"Recover this receipt":"Avoid sending another task. Recover or retry this request")+
        ' on <strong>'+esc(source)+'</strong>.</p><code class="mono">rally receipt '+esc(request)+'</code>');
    if (dialog.open) el("receipt").focus();
  }

  send.onclick = async () => {
    if (!preview || receipt || checking || trigger.hidden) return;
    if (Date.now()>=preview.until || JSON.stringify(options())!==JSON.stringify(preview.options)) {
      clearPreview();
      el("error").textContent = "Preview expired. Check placement again.";
      check.focus();
      return;
    }
    const task = brief.value;
    if (!task.trim() || new TextEncoder().encode(task).length>16384) {
      brief.setCustomValidity("Enter a task of up to 16,384 bytes.");
      brief.reportValidity();
      return;
    }
    const {request,source} = preview;
    sending = true;
    receipt = {request,source};
    remember(receipt);
    brief.value = "";
    clearPreview();
    access(true);
    showReceipt();
    try {
      const {status,data} = await post("submit",{request,task});
      if (status===400) {
        // Validation failed before delivery. Keep the draft only in this open form.
        receipt = null;
        remember(null);
        if (dialog.open) {
          el("title").textContent = "New task";
          form.hidden = false;
          el("result").hidden = true;
          brief.value = task;
          el("error").textContent = data.error || "Invalid task. Check the details and preview again.";
          brief.focus();
        }
      } else if (data.request===request && data.source===source && !data.error &&
          ((status===200 && validID(data.id)) || (status===202 && data.pending))) {
        receipt = data;
        if (status===200) remember(null);
      } else {
        receipt.blocker = data.error;
      }
    } catch {
      // Leave the original request ID available for manual recovery.
    } finally {
      sending = false;
      access(!trigger.hidden);
      if (receipt && dialog.open) showReceipt();
      if (receipt?.id) refresh();
    }
  };

  trigger.onclick = () => {
    if (receipt) showReceipt();
    else {
      const workers = Object.entries(fleet.machines).filter(([,m])=>role(m)==="Worker");
      const agents = unique(workers.flatMap(([,m])=>(m.pools||[]).map(p=>p.harness)));
      el("target").replaceChildren(new Option("Automatic",""),
        ...workers.map(([name])=>new Option(name,name)));
      el("harness").replaceChildren(new Option("Automatic",""),
        ...agents.map(h=>new Option(titleCase(h),h)));
      el("title").textContent = "New task";
      form.hidden = false;
      el("result").hidden = true;
    }
    dialog.showModal();
    if (receipt) el("receipt").focus();
  };
  el("close").onclick = () => dialog.close();
  window.addEventListener("pagehide", () => {
    brief.value = "";
    if (dialog.open) dialog.close();
  });
  dialog.onclose = () => {
    checking?.abort();
    checking = null;
    el("fields").disabled = false;
    form.reset();
    brief.setCustomValidity("");
    clearPreview();
    el("receipt").replaceChildren();
  };
  function done() {
    remember(null);
    receipt = null;
    dialog.close();
    access(true);
  }
  el("done").onclick = done;
  el("view").onclick = () => {
    const id = receipt.id;
    done();
    inspect(id);
  };
  return {access};
})();
