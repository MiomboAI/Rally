"use strict";

// One dialog owns one task attempt. Reattaching always gets a fresh socket
// and renderer, and never replays a key whose delivery might be uncertain.
const taskTerminal = (() => {
  const dialog = document.getElementById("terminal");
  const el = name => document.getElementById("term-"+name);
  const screen = el("screen");
  const encoder = new TextEncoder();
  const keys = {Escape:"\x1b",Tab:"\t",Interrupt:"\x03",Enter:"\r",
                Left:"\x1b[D",Right:"\x1b[C",Up:"\x1b[A",Down:"\x1b[B"};
  let active;

  function available(t) {
    return t.state==="running" && !t.draining && !t.finished && t.verification?.confined===true &&
      Boolean(t.machine) && Number.isInteger(t.generation) && t.generation>0;
  }
  const current = session => active===session && dialog.open && !session.stopped;
  const live = session => current(session) && session.ready && session.socket.readyState===WebSocket.OPEN;

  function status() {
    if (!active) return;
    const state = active.stopped ? "failed" : active.ready ? "live" : "starting";
    dialog.dataset.state = state;
    el("state").textContent = state==="failed" ? "Disconnected" : state==="starting" ? "Connecting" :
      screen.contains(document.activeElement) ? "Input live" : "Attached";
  }
  function notice(session,message) {
    if (active!==session) return;
    clearTimeout(session.note);
    el("note").textContent = message;
    session.note = setTimeout(()=>el("note").textContent="",3000);
  }
  function focus() {
    if (active && live(active)) active.host.querySelector("textarea").focus({preventScroll:true});
  }
  function stop(session) {
    session.stopped = true;
    clearTimeout(session.timeout);
    clearTimeout(session.resize);
    session.observer?.disconnect();
    if (session.term) session.term.options.disableStdin = true;
    if (session.socket) {
      const ws = session.socket;
      ws.onopen = ws.onmessage = ws.onclose = ws.onerror = null;
      ws.close();
    }
  }
  function fail(session,message) {
    if (!current(session)) return;
    stop(session);
    status();
    el("loading").hidden = true;
    el("error").textContent = message;
    el("problem").hidden = false;
  }
  function dispose() {
    const session = active;
    if (!session) return;
    active = null;
    stop(session);
    clearTimeout(session.note);
    session.term?.dispose();
    screen.replaceChildren();
    el("note").textContent = el("error").textContent = el("size").textContent = "";
  }

  function send(session,text) {
    if (!live(session) || session.rendering || !text) return;
    const bytes = encoder.encode(text);
    const ws = session.socket;
    // Reject the whole paste before sending its opening bracket if congested.
    if (bytes.length+ws.bufferedAmount>262144) {
      notice(session,"Input too large or connection busy. Nothing sent.");
      return;
    }
    session.term.scrollToBottom();
    for (let i=0;i<bytes.length;i+=4096) ws.send(bytes.subarray(i,i+4096));
  }

  async function copy(session) {
    const term = session.term;
    const selection = term.getSelection();
    const buffer = term.buffer.active;
    const start = buffer.length-term.rows-Math.floor(term.getViewportY());
    const text = selection || Array.from({length:term.rows},(_,i)=>
      buffer.getLine(start+i)?.translateToString(true) || "").join("\n").trimEnd();
    if (!text) return notice(session,"Nothing to copy");
    try {
      await navigator.clipboard.writeText(text);
      notice(session,selection ? "Selection copied" : "Screen copied");
    } catch {
      notice(session,"Clipboard access unavailable");
    }
  }

  function controls(session) {
    const {term,host} = session;
    // The pinned build auto-copies a mouse selection. Require an explicit
    // copy gesture instead, and let normal browser paste events supply text.
    term.selectionManager.copyToClipboard = () => {};
    host.addEventListener("paste",event=>{
      const text = event.clipboardData?.getData("text/plain");
      if (!text || !/[\n\r]/.test(text)) return;
      // An existing tmux pane may predate this client and its paste-mode flag.
      event.preventDefault();
      event.stopImmediatePropagation();
      send(session,"\x1b[200~"+text.replaceAll("\x1b","")+"\x1b[201~");
    },true);
    term.attachCustomKeyEventHandler(event=>{
      if ((event.metaKey || event.ctrlKey) && event.code==="KeyC") {
        if (term.hasSelection() || event.metaKey || event.shiftKey) copy(session);
        else send(session,"\x03");
        return true;
      }
      if (event.key==="Enter" && (event.shiftKey || event.ctrlKey)) {
        send(session,event.ctrlKey ? "\x1b[13;5u" : "\x1b[13;2u");
        return true;
      }
      if (event.shiftKey && ["PageUp","PageDown"].includes(event.key)) {
        term.scrollPages(event.key==="PageUp" ? -1 : 1);
        return true;
      }
      return false;
    });
    term.onData(data=>send(session,data));
    term.onScroll(offset=>el("bottom").hidden = offset<=0);
    host.addEventListener("focusin",status);
    host.addEventListener("focusout",status);

    // Drag through scrollback on phones. A tap still opens the soft keyboard.
    let lastY, dragging;
    host.addEventListener("touchstart",event=>{
      lastY = event.touches[0].clientY;
      dragging = false;
    },{passive:true});
    host.addEventListener("touchmove",event=>{
      if (event.touches.length!==1 || term.buffer.active.type!=="normal") return;
      const dy = lastY-event.touches[0].clientY;
      const lines = Math.trunc(dy/16);
      if (!lines) return;
      event.preventDefault();
      dragging = true;
      lastY -= lines*16;
      term.scrollLines(lines);
    },{passive:false});
    host.addEventListener("touchend",event=>{
      if (dragging) event.stopPropagation();
    },true);
  }

  function dimensions(session) {
    const {cols,rows} = session.fit.proposeDimensions() || session.term;
    return {cols:Math.min(500,Math.max(20,cols)),rows:Math.min(200,Math.max(5,rows))};
  }
  function resize(session) {
    if (!live(session)) return;
    const size = dimensions(session);
    if (size.cols===session.requested.cols && size.rows===session.requested.rows) return;
    session.requested = size;
    session.socket.send(JSON.stringify(size));
  }
  function receive(session,data) {
    const {term} = session;
    if (data instanceof ArrayBuffer && session.ready) {
      // tmux already answers terminal queries. Ghostty emits replies from
      // write() synchronously, so suppress them on this output-only path.
      session.rendering = true;
      try {
        const offset = term.getViewportY();
        const before = term.buffer.active.length;
        term.write(new Uint8Array(data));
        if (offset>0) term.scrollToLine(offset+term.buffer.active.length-before);
      } finally {
        session.rendering = false;
      }
      return;
    }
    const {ready,cols,rows,error} = JSON.parse(data);
    if (typeof error==="string") return fail(session,error);
    if ((!session.ready && ready!==true) || !Number.isInteger(cols) || cols<20 || cols>500 ||
        !Number.isInteger(rows) || rows<5 || rows>200) {
      return fail(session,"The worker returned invalid terminal dimensions.");
    }
    // Another tmux client may constrain the real pane. Only apply sizes
    // confirmed by the worker, and never echo a peer resize back to it.
    term.resize(cols,rows);
    el("size").textContent = cols+" × "+rows;
    if (session.ready) return;
    clearTimeout(session.timeout);
    session.ready = true;
    session.host.inert = false;
    term.options.disableStdin = false;
    el("loading").hidden = true;
    el("copy").disabled = false;
    status();
    session.observer = new ResizeObserver(()=>{
      clearTimeout(session.resize);
      session.resize = setTimeout(()=>resize(session),75);
    });
    session.observer.observe(session.host);
    if (matchMedia("(pointer:fine)").matches) focus();
  }

  async function attach(target) {
    dispose();
    const session = active = {target,host:document.createElement("div")};
    el("copy").disabled = el("problem").hidden = el("bottom").hidden = true;
    el("loading").hidden = false;
    status();
    session.timeout = setTimeout(()=>fail(session,"Timed out attaching to this task."),20000);
    try {
      const {Ghostty,Terminal,FitAddon} = await import("/ghostty-web.js");
      // Do not reuse WASM memory or scrollback across sessions.
      const ghostty = await Ghostty.load();
      if (!current(session)) return;
      const host = session.host;
      host.className = "term-host";
      host.inert = true;
      host.spellcheck = false;
      screen.replaceChildren(host);
      const term = session.term = new Terminal({
        ghostty,disableStdin:true,scrollback:10000,
        fontSize:matchMedia("(max-width:730px)").matches ? 12 : 14,
        fontFamily:"ui-monospace, SFMono-Regular, Menlo, Consolas, monospace",
        cursorBlink:!matchMedia("(prefers-reduced-motion:reduce)").matches,
        theme:{background:"#090f1e",foreground:"#eef2ff",cursor:"#ffecc9",selectionBackground:"#344a89"}
      });
      session.fit = new FitAddon();
      term.loadAddon(session.fit);
      term.open(host);
      controls(session);
    } catch {
      return fail(session,"Could not start Ghostty. Check WebAssembly support and reload.");
    }
    const protocol = location.protocol==="https:" ? "wss:" : "ws:";
    try {
      const ws = session.socket = new WebSocket(protocol+"//"+location.host+"/api/terminal/live","rally.terminal.v1");
      ws.binaryType = "arraybuffer";
      ws.onopen = ()=>{
        if (!current(session)) return;
        session.requested = dimensions(session);
        ws.send(JSON.stringify({...target,...session.requested}));
      };
      ws.onmessage = event=>{
        if (!current(session)) return;
        try { receive(session,event.data); }
        catch { fail(session,"Could not render the terminal stream."); }
      };
      ws.onerror = ws.onclose = ()=>fail(session,session.ready
        ? "Connection lost. Check the last input before sending it again."
        : "Could not attach. Check the dashboard identity and the task status.");
    } catch {
      fail(session,"Could not connect to this dashboard’s terminal service.");
    }
  }

  el("copy").onclick = ()=>{copy(active);focus();};
  el("bottom").onclick = ()=>{active.term.scrollToBottom();focus();};
  el("reconnect").onclick = ()=>attach(active.target);
  el("expand").onclick = ()=>{
    const full = dialog.classList.toggle("expanded");
    const button = el("expand");
    button.setAttribute("aria-pressed",String(full));
    button.title = full ? "Restore terminal" : "Expand terminal";
    button.setAttribute("aria-label",button.title);
    button.querySelector("path").setAttribute("d",full ? paths.shrink : paths.expand);
    focus();
  };
  for (const button of dialog.querySelectorAll("[data-key]")) {
    button.onmousedown = event=>event.preventDefault();
    button.onclick = ()=>{send(active,keys[button.dataset.key]);focus();};
  }
  el("close").onclick = ()=>dialog.close();
  dialog.onclose = ()=>{if (!dialog.open) dispose();};
  window.addEventListener("pagehide",()=>{
    if (dialog.open) dialog.close();
    dispose();
  });
  function viewport() {
    const view = window.visualViewport;
    if (!dialog.open || !view || view.scale!==1) return;
    dialog.style.setProperty("--term-height",view.height+"px");
    dialog.style.setProperty("--term-top",view.offsetTop+"px");
  }
  window.visualViewport?.addEventListener("resize",viewport);
  window.visualViewport?.addEventListener("scroll",viewport);
  function open(task,demo) {
    if (!available(task) || dialog.open) return;
    const {machine,id,generation} = task;
    el("title").textContent = (task.harness_label || task.harness)+" · "+machine;
    el("label").textContent = (demo ? "Demo · " : "")+task.project+" · "+id.slice(0,8)+" · Attempt "+generation;
    dialog.showModal();
    viewport();
    attach({machine,task:id,generation});
  }
  return {available,open};
})();
