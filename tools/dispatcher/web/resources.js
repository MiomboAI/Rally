"use strict";

// Local presentation only. The worker owns all admission decisions.
const resources = (() => {
  const measured = value => Number.isFinite(value) && value >= 0;
  const quantity = value => measured(value) ? +value.toFixed(2) : "—";
  const percent = value => measured(value) && value <= 100 ? quantity(value)+"%" : "—";
  const size = value => !measured(value) ? "—" : value < 1024 ?
    quantity(value)+" MiB" : +(value/1024).toFixed(1)+" GiB";
  const pair = (used,total,format=quantity) => measured(total) ? format(used)+" / "+format(total) : format(used);
  const clock = at => new Date(at*1000).toLocaleTimeString();
  const label = pool => pool.harness ? titleCase(pool.harness) : "Subscription";
  const cached = row => row.stale_at || row.unreachable || !$("error").hidden;
  const current = m => cap(m) && !cached(m);
  const pressure = m => [["CPU",m.cpu_pressure_pct],["Memory",m.memory_pressure_pct],["I/O",m.io_pressure_pct]]
    .filter(([,v])=>measured(v)).map(([name,v])=>name+" "+percent(v)).join(" · ");

  function quota(m,p) {
    const amount = percent(p.quota_pct);
    if (amount==="—" && !measured(p.quota_at)) return "—";
    if (!current(m) || measured(p.quota_at) && p.quota_at>fleet.at ||
        measured(p.quota_until) && fleet.at>=p.quota_until ||
        measured(p.quota_resets_at) && fleet.at>=p.quota_resets_at) return "Stale";
    return measured(p.quota_at) ? amount : "Undated";
  }
  function allowances(m) {
    return (m.pools||[]).map(p=>{
      const left = quota(m,p);
      return `<span class="allowance ${p.blocker?"amber":""}" title="${esc(p.blocker || label(p))}">
        <span class="ellipsis">${esc(label(p))}</span><strong>${esc(left)}</strong></span>`;
    }).join("") || "—";
  }
  function draining(m, row) {
    if (!current(m) || !row.draining) return [];
    const cancelled = row.cancelled_draining;
    return [["Awaiting exit",row.draining+" included in reserved"],
      ["Cancelled / completed",cancelled+" / "+(row.draining-cancelled)]];
  }
  function subscriptions(m) {
    return (m.pools||[]).map(p=>{
      const left = quota(m,p);
      const dated = left==="Stale" || left==="Undated";
      const validWindow = (reset,idle,amount) => idle===true ? amount===100 && reset===undefined :
        measured(reset) && reset>=p.quota_until;
      const visible = (amount, reset, idle) => !dated && left!=="—" && measured(p.quota_until)
        && validWindow(p.quota_resets_at,p.quota_idle,p.quota_pct)
        && measured(amount) && amount>=p.quota_pct && amount<=100 && validWindow(reset,idle,amount);
      const short = visible(p.five_hour_pct,p.five_hour_resets_at,p.five_hour_idle);
      const weekly = visible(p.weekly_pct,p.weekly_resets_at,p.weekly_idle);
      const windows = left==="—" ? [["Quota remaining","Unreported"]] :
        [[short||weekly?"Lowest remaining":"Quota remaining",dated && measured(p.quota_pct) ? left+" · last value "+percent(p.quota_pct) : left],
         ["Window resets",stamp(p.quota_resets_at)],
         ...(short?[["5-hour remaining",percent(p.five_hour_pct)],["5-hour reset",stamp(p.five_hour_resets_at)]]:[]),
         ...(weekly?[["Weekly remaining",percent(p.weekly_pct)],["Weekly reset",stamp(p.weekly_resets_at)]]:[]),
         ["Measured",stamp(p.quota_at)],
         ["Fresh until",p.quota_until ? stamp(p.quota_until) : null]];
      return section(label(p),[["Model",p.model],...windows,
        ["Provider slots",p.provider_slots],["Local slot limit",p.local_limit],["Worker allocation",p.worker_share],
        ["Reserved",p.reserved],...draining(m,p),[p.local_limit==null?"Available slots":"Available local slots",
          offering(m) && current(m) && !dated && !p.blocker ? p.free : "—"],
        ["Blocker",p.blocker],["Advisory",p.registration_warning],
        ["Installed",m.current?.[p.harness]],["Latest",m.latest?.[p.harness]]]);
    }).join("");
  }
  function members(machines) {
    const headings = ["Machine","State","Sessions","Queued","CPU","Load / limit","Spare RAM","Swap used","Quota left"];
    const rows = machines.map(([name,m])=>{
      const worker = role(m)==="Worker";
      const values = [
        capacity(m)+(m.draining && current(m) ? '<span class="sub amber">'+esc(m.draining)+' awaiting exit</span>' : ""),
        quantity(m.queued),percent(m.cpu_pct),pair(m.load,m.max_load),
        size(m.spare_mib),size(m.swap_used_mib),allowances(m)
      ];
      const cells = values.map((value,i)=>
        `<td data-label="${headings[i+2]}">${worker && current(m) ? value : "—"}</td>`).join("");
      const alert = m.blocker || (m.pools||[]).find(p=>p.blocker)?.blocker;
      return `<tr class="machine ${worker?"":"initiator"}" data-machine="${esc(name)}">
        <td><button class="name">${rowName(name,m)}</button>
          <span class="sub">${esc(role(m))}${worker && m.cpus ? " · "+esc(m.cpus)+" CPUs" : ""}</span></td>
        <td>${worker?observation(workerState(m),m):"—"}
          ${alert && !cached(m) ? `<span class="sub amber ellipsis" title="${esc(alert)}">${esc(alert)}</span>`:""}</td>
        ${cells}<td>${icon("right")}</td></tr>`;
    }).join("");
    return panel("Fleet members",null,`<div class="table-wrap"><table class="resources">
      <thead><tr>${headings.map(h=>"<th>"+h+"</th>").join("")}<th></th></tr></thead><tbody>${rows}</tbody>
      </table></div><p class="resource-tip note">Select a machine for resource history, quota resets and placement details.</p>`);
  }

  // The graph's horizontal scale is elapsed time. Missing measurements and
  // long pauses break the line instead of implying uninterrupted coverage.
  function plot(history,key,ceiling,threshold,format) {
    const first = history[0]?.at, last = history[history.length-1]?.at;
    const values = history.map(r=>r[key]).filter(measured);
    if (values.length<2 || first>=last) return '<span class="note">Awaiting samples</span>';
    const high = Math.max(1,measured(ceiling)?ceiling:0,...values);
    const y = n => +(41-38*n/high).toFixed(1);
    let previous, end, path = "";
    for (const row of history) {
      if (!measured(row[key])) { previous = null; continue; }
      const x = +(3+224*(row.at-first)/(last-first)).toFixed(1);
      const joined = previous && row.at-previous<=Math.max(45,3*fleet.interval);
      end = [x,y(row[key])];
      path += (joined?"L":"M")+end.join(" ");
      previous = row.at;
    }
    const range = "Low "+format(Math.min(...values))+" · High "+format(Math.max(...values));
    const guide = measured(threshold) ? `<path class="guide" d="M3 ${y(threshold)}h224"/>` : "";
    return `<svg class="trace" viewBox="0 0 230 44" preserveAspectRatio="none" role="img" aria-label="${esc(range)}">
      <title>${esc(range)}</title><path class="baseline" d="M3 41h224 M3 22h224"/>${guide}
      <path d="${path}"/><circle cx="${end[0]}" cy="${end[1]}" r="2.6"/></svg>`;
  }
  function history(m) {
    const samples = m.resource_history||[];
    const last = samples[samples.length-1];
    if (!cap(m) && !last) return "";
    const latest = current(m) ? m : last;
    if (!latest) return "";
    const metrics = [
      ["cpu_pct","CPU busy",percent,100],
      ["available_mib","RAM available",size,m.total_mib],
      ["swap_used_mib","Swap used",size,m.swap_total_mib],
      ["load","1 min load",quantity,m.max_load,m.max_load],
      ["occupied","Sessions",quantity,m.slots]
    ];
    const rows = metrics.filter(([key])=>measured(latest[key]) || samples.some(s=>measured(s[key])))
      .map(([key,name,format,ceiling,threshold])=>`<div class="metric-history ${key}">
          <div>${name}<strong>${esc(format(latest[key]))}</strong></div>
          ${plot(samples,key,ceiling,threshold,format)}</div>`).join("");
    if (!rows) return "";
    const range = samples.length>1 ?
      `<div class="time-scale"><span>${esc(clock(samples[0].at))}</span><span>${esc(clock(last.at))}</span></div>` : "";
    return `<section class="drawer-section">
      <h3>Resource history</h3>
      <p class="note">${current(m)?"Observed":"Last seen"} ${esc(stamp(latest.at))}</p>
      <div class="traces">${rows}${range}</div>
      ${measured(m.max_load) ? '<p class="note">Dashed line · load limit '+esc(quantity(m.max_load))+'</p>' : ""}
    </section>`;
  }
  function readings(m) {
    if (!current(m)) return "";
    const notes = m.resource_notes || [];
    const detail = notes.length ? section("Resource diagnostics",notes.map((line,i)=>
      [i ? "" : "Observed",line])) : "";
    return detail + section("Capacity",[
      ["Sessions",pair(m.occupied,m.slots)],["Reserved",m.active],...draining(m,m),["Queued",m.queued],
      ["Logical CPUs",m.cpus],["CPU busy",percent(m.cpu_pct)],["Load / limit",pair(m.load,m.max_load)],
      ["Stall time · 1 min",pressure(m)],["RAM available",pair(m.available_mib,m.total_mib,size)],
      ["Swap used",pair(m.swap_used_mib,m.swap_total_mib,size)],
      ["System reserve",size(m.reserve_mib)],["Granted since probe",size(m.pending_mib)],
      ["Spare RAM",size(m.spare_mib)],["Default budget",size(m.default_mib)],["Per-task limit",size(m.max_mib)]
    ]);
  }

  return {members,history,readings,subscriptions,quota,size};
})();
